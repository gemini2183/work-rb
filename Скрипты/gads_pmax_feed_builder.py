#!/usr/bin/env python
# coding: utf-8
"""Performance Max с фидом Merchant Center и отбором товаров, любой клиент - Google Ads API.

Зачем: общий сборщик новой розничной PMax. Всё клиентское лежит в YAML-конфиге (--config), привязок к клиенту в коде нет.

Что делает ОДНОЙ атомарной операцией (GoogleAdsService.mutate, временные id, всё или ничего): бюджет, кампания (ВСЕГДА PAUSED,
shopping_setting.merchant_id и необязательный feed_label), гео / языки / расписание / минус-слова, логотип и название бизнеса
(уровень кампании, brand guidelines) и необязательный звонковый ассет, Audience-сигнал и поисковые темы, одна группа ассетов
(тексты и картинки из конфига; можно без них - тогда объявления только из фида), ДЕРЕВО ТОВАРОВ группы ассетов (отобранные
item_id включены, «всё остальное» исключено). Расширение URL и автогенерация текстов / видео / картинок выключены всегда.
Без отбора кампания не создаётся.

Не делает: включение кампании, цели конверсий (отдельно gads_set_campaign_custom_goal.py или gads_set_campaign_goals.py),
общий лимит расхода и сторож, Ringostat / GTM, загрузку новых картинок и видео.

Режимы:
  без флагов          - validate_only: чтение фида и аккаунта, план «было -> станет», Google проверяет весь атомарный запрос,
                        ничего не создаётся;
  --execute           - запись (кампания на паузе) + чтение обратно; отказ, если кампания с таким именем уже есть;
  --read-back [<id>]  - только чтение; без id кампания ищется по имени из конфига.
Ключи API берутся из gads_stats.GOOGLE_ADS_YAML (запускать из папки Скрипты), в вывод не печатаются.

Конфиг (YAML), ключи: customer_id, campaign_name, budget_per_day, bidding {strategy: MAXIMIZE_CONVERSIONS, target_cpa (необяз.)},
merchant_id, feed_label (необяз.), product_filter {dimension: product_item_id, values: [...] ЛИБО select: {statuses, any_of:
[{условие}, ...]}, export_csv} (пункты условий - как в gads_dg_product_builder.py), asset_group {name, final_url, path1, path2,
headlines, long_headlines, descriptions, images {marketing: [asset id], square: [...], portrait: [...]}}, brand
{logo_asset_id, business_name_asset_id}, call_asset_id (необяз.), audience {include {user_lists, custom_audiences,
user_interests}}, exclude_user_lists (необяз., исключение на уровне кампании), search_themes, geo_ids, geo_mode PRESENCE|PRESENCE_OR_INTEREST, languages, schedule [{days, start, end}],
negative_keywords {match: PHRASE|EXACT|BROAD, texts: [...]}, final_url_suffix, tracking_url_template (необяз.),
forbidden_texts: [...] (если строка встречается в любом тексте кампании - отказ).

ВАЖНО: в кампанию попадает снимок списка item_id на момент создания, новые товары фида сами не добавятся.
Дерево строится только по item_id (любое правило отбора превращается в список item_id).

Пример: Клиенты/EkspertAgro/Работы/2026-12-14_волна1_быстрые/pmax_40x20.yaml

Использование (из папки Скрипты, PYTHONUTF8=1):
    python gads_pmax_feed_builder.py --config <config.yaml>                # проверка (validate_only)
    python gads_pmax_feed_builder.py --config <config.yaml> --execute      # запись, на паузе
    python gads_pmax_feed_builder.py --config <config.yaml> --read-back    # чтение по имени из конфига (или --read-back <id>)

Дата создания: 2026-12-14.
"""
import argparse
from collections import Counter
from datetime import datetime
from pathlib import Path

from gads_dg_product_builder import (MIN_NUM, config_filter_check, print_coverage, print_errors, read_feed, resolve_filter,
                                     select_products, validate_select)
from gads_dg_yt_builder import find_campaign, is_todo, load_config, schedule_rows
from gads_pmax_listing_filter import fill_listing_node

SCRIPT = "gads_pmax_feed_builder"
AUTOMATION = ("TEXT_ASSET_AUTOMATION", "GENERATE_IMAGE_ENHANCEMENT", "GENERATE_IMAGE_EXTRACTION",
              "GENERATE_ENHANCED_YOUTUBE_VIDEOS", "FINAL_URL_EXPANSION_TEXT_ASSET_AUTOMATION")
TEXT_FIELDS = {"headlines": ("HEADLINE", 30, 3, 15), "long_headlines": ("LONG_HEADLINE", 90, 1, 5),
               "descriptions": ("DESCRIPTION", 90, 2, 5)}  # ключ: (тип поля, знаков, минимум, максимум)
IMAGE_FIELDS = {"marketing": "MARKETING_IMAGE", "square": "SQUARE_MARKETING_IMAGE", "portrait": "PORTRAIT_MARKETING_IMAGE"}
MATCH_TYPES = ("PHRASE", "EXACT", "BROAD")


# ---------------------------------------------------------------- конфиг

def images_of(ag):
    return [(int(a), field) for key, field in IMAGE_FIELDS.items() for a in (ag.get("images") or {}).get(key) or []]


def has_assets(ag):
    return bool(images_of(ag) or any(ag.get(k) for k in TEXT_FIELDS))


def validate_config(cfg):
    for key in ("customer_id", "campaign_name", "budget_per_day", "merchant_id", "product_filter", "asset_group", "brand",
                "geo_ids", "languages", "final_url_suffix"):
        if is_todo(cfg.get(key)) or cfg.get(key) in ([], {}):
            raise SystemExit(f"в конфиге нет обязательного ключа: {key}"
                             + (" (без отбора товаров кампания не создаётся)" if key == "product_filter" else ""))
    pf = cfg["product_filter"]
    if pf.get("dimension") != "product_item_id":
        raise SystemExit("product_filter.dimension: только product_item_id (правило отбора задаётся в select)")
    if pf.get("select") is not None:
        validate_select(pf)
    else:
        values = pf.get("values") or []
        if not values or any(is_todo(v) for v in values):
            raise SystemExit("product_filter.values пуст или с заглушкой: без отбора товаров кампания не создаётся")
        if len({str(v).strip().lower() for v in values}) != len(values):
            raise SystemExit("product_filter.values: повторяющиеся значения")
    bid = cfg.get("bidding") or {}
    if bid.get("strategy") != "MAXIMIZE_CONVERSIONS":
        raise SystemExit("bidding.strategy: только MAXIMIZE_CONVERSIONS (tCPA - через target_cpa)")
    if cfg.get("geo_mode", "PRESENCE") not in ("PRESENCE", "PRESENCE_OR_INTEREST"):
        raise SystemExit("geo_mode: PRESENCE или PRESENCE_OR_INTEREST")
    ag = cfg["asset_group"]
    for key in ("name", "final_url"):
        if is_todo(ag.get(key)):
            raise SystemExit(f"asset_group.{key} не заполнен")
    for key in ("path1", "path2"):
        if ag.get(key) and len(str(ag[key])) > 15:
            raise SystemExit(f"asset_group.{key}: больше 15 знаков")
    if has_assets(ag):
        for key, (_, lim, low, high) in TEXT_FIELDS.items():
            texts = ag.get(key) or []
            if not low <= len(texts) <= high:
                raise SystemExit(f"asset_group.{key}: {len(texts)} шт., нужно {low}-{high} (или убрать все тексты и картинки)")
            long = [t for t in texts if len(t) > lim]
            if long:
                raise SystemExit(f"asset_group.{key}: длиннее {lim} знаков: {long}")
        for key in ("marketing", "square"):
            if not (ag.get("images") or {}).get(key):
                raise SystemExit(f"asset_group.images.{key}: нужна хотя бы одна картинка (или убрать все тексты и картинки)")
    for key in ("logo_asset_id", "business_name_asset_id"):
        if is_todo(cfg["brand"].get(key)):
            raise SystemExit(f"brand.{key} не заполнен")
    neg = cfg.get("negative_keywords") or {}
    if neg.get("texts") and neg.get("match") not in MATCH_TYPES:
        raise SystemExit(f"negative_keywords.match: один из {MATCH_TYPES}")
    names = f"{cfg['campaign_name']} {cfg['final_url_suffix']} {cfg.get('tracking_url_template') or ''}".lower()
    if "claude" in names:
        raise SystemExit("в метках и имени кампании не должно быть слова «claude»")
    schedule_rows(cfg)


def forbidden_hits(cfg, texts):
    """[(запрещённая строка, текст)] - сравнение без учёта регистра и пробелов."""
    def norm(s):
        return "".join(str(s).split()).lower()
    return [(f, t) for f in cfg.get("forbidden_texts") or [] for t in texts if norm(f) in norm(t)]


# ---------------------------------------------------------------- операции

def build_operations(client, cfg):
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    E = client.enums
    cid = str(cfg["customer_id"]).replace("-", "")
    name, ag_cfg, bid = cfg["campaign_name"], cfg["asset_group"], cfg["bidding"]
    budget_rn = f"customers/{cid}/campaignBudgets/-1"
    campaign_rn = f"customers/{cid}/campaigns/-2"
    ag_id = -3
    ag_rn = f"customers/{cid}/assetGroups/{ag_id}"
    audience_rn = f"customers/{cid}/audiences/-4"
    ops = []

    def new_op():
        op = client.get_type("MutateOperation")
        ops.append(op)
        return op

    b = new_op().campaign_budget_operation.create
    b.resource_name = budget_rn
    b.name = f"{name} budget {ts}"
    b.amount_micros = int(round(float(cfg["budget_per_day"]) * 1_000_000))
    b.delivery_method = E.BudgetDeliveryMethodEnum.STANDARD
    b.explicitly_shared = False

    c = new_op().campaign_operation.create
    c.resource_name = campaign_rn
    c.name = name
    c.status = E.CampaignStatusEnum.PAUSED  # всегда пауза; включение - отдельное согласование
    c.advertising_channel_type = E.AdvertisingChannelTypeEnum.PERFORMANCE_MAX
    c.campaign_budget = budget_rn
    c.maximize_conversions.SetInParent()
    if bid.get("target_cpa"):
        c.maximize_conversions.target_cpa_micros = int(round(float(bid["target_cpa"]) * 1_000_000))
    c.shopping_setting.merchant_id = int(cfg["merchant_id"])
    if not is_todo(cfg.get("feed_label")):
        c.shopping_setting.feed_label = str(cfg["feed_label"])
    c.brand_guidelines_enabled = True
    c.final_url_suffix = cfg["final_url_suffix"]
    if cfg.get("tracking_url_template"):
        c.tracking_url_template = cfg["tracking_url_template"]
    c.geo_target_type_setting.positive_geo_target_type = getattr(E.PositiveGeoTargetTypeEnum, cfg.get("geo_mode", "PRESENCE"))
    c.geo_target_type_setting.negative_geo_target_type = E.NegativeGeoTargetTypeEnum.PRESENCE
    c.contains_eu_political_advertising = E.EuPoliticalAdvertisingStatusEnum.DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING
    for typ in AUTOMATION:
        s = c.asset_automation_settings.add()
        s.asset_automation_type = getattr(E.AssetAutomationTypeEnum, typ)
        s.asset_automation_status = E.AssetAutomationStatusEnum.OPTED_OUT

    def criterion():
        cc = new_op().campaign_criterion_operation.create
        cc.campaign = campaign_rn
        return cc

    for geo in cfg["geo_ids"]:
        criterion().location.geo_target_constant = f"geoTargetConstants/{geo}"
    for lang in cfg["languages"]:
        criterion().language.language_constant = f"languageConstants/{lang}"
    for d, sh, sm, eh, em in schedule_rows(cfg):
        cc = criterion()
        cc.ad_schedule.day_of_week = getattr(E.DayOfWeekEnum, d)
        cc.ad_schedule.start_hour = sh
        cc.ad_schedule.start_minute = getattr(E.MinuteOfHourEnum, sm)
        cc.ad_schedule.end_hour = eh
        cc.ad_schedule.end_minute = getattr(E.MinuteOfHourEnum, em)
    neg = cfg.get("negative_keywords") or {}
    for text in neg.get("texts") or []:
        cc = criterion()
        cc.negative = True
        cc.keyword.text = text
        cc.keyword.match_type = getattr(E.KeywordMatchTypeEnum, neg["match"])
    for ul in cfg.get("exclude_user_lists") or []:
        cc = criterion()
        cc.negative = True
        cc.user_list.user_list = f"customers/{cid}/userLists/{ul}"

    def campaign_asset(asset_id, field):
        ca = new_op().campaign_asset_operation.create
        ca.campaign = campaign_rn
        ca.asset = f"customers/{cid}/assets/{int(asset_id)}"
        ca.field_type = getattr(E.AssetFieldTypeEnum, field)

    campaign_asset(cfg["brand"]["logo_asset_id"], "LOGO")
    campaign_asset(cfg["brand"]["business_name_asset_id"], "BUSINESS_NAME")
    if not is_todo(cfg.get("call_asset_id")):
        campaign_asset(cfg["call_asset_id"], "CALL")

    inc = (cfg.get("audience") or {}).get("include") or {}
    if any(inc.values()):
        au = new_op().audience_operation.create
        au.resource_name = audience_rn
        au.name = f"{name} signal {ts}"
        au.description = (cfg["audience"].get("description") or f"{name}: сигнал из конфига")
        dim = au.dimensions.add()
        for ul in inc.get("user_lists") or []:
            dim.audience_segments.segments.add().user_list.user_list = f"customers/{cid}/userLists/{ul}"
        for ca in inc.get("custom_audiences") or []:
            dim.audience_segments.segments.add().custom_audience.custom_audience = f"customers/{cid}/customAudiences/{ca}"
        for ui in inc.get("user_interests") or []:
            dim.audience_segments.segments.add().user_interest.user_interest_category = f"customers/{cid}/userInterests/{ui}"

    # тексты создаются ДО группы, привязки - сразу за операцией группы (Google проверяет минимум ассетов по этому порядку)
    text_assets = {}
    for key in TEXT_FIELDS:
        for text in ag_cfg.get(key) or []:
            if text not in text_assets:
                rn = f"customers/{cid}/assets/-{1000 + len(text_assets)}"
                a = new_op().asset_operation.create
                a.resource_name = rn
                a.text_asset.text = text
                text_assets[text] = rn

    ag = new_op().asset_group_operation.create
    ag.resource_name = ag_rn
    ag.name = ag_cfg["name"]
    ag.campaign = campaign_rn
    ag.final_urls.append(ag_cfg["final_url"])
    if ag_cfg.get("path1"):
        ag.path1 = ag_cfg["path1"]
    if ag_cfg.get("path2"):
        ag.path2 = ag_cfg["path2"]
    ag.status = E.AssetGroupStatusEnum.ENABLED

    def link(asset_rn, field):
        aga = new_op().asset_group_asset_operation.create
        aga.asset_group = ag_rn
        aga.asset = asset_rn
        aga.field_type = getattr(E.AssetFieldTypeEnum, field)

    for key, (field, *_) in TEXT_FIELDS.items():
        for text in ag_cfg.get(key) or []:
            link(text_assets[text], field)
    for asset_id, field in images_of(ag_cfg):
        link(f"customers/{cid}/assets/{asset_id}", field)

    def signal():
        sig = new_op().asset_group_signal_operation.create
        sig.asset_group = ag_rn
        return sig

    for theme in cfg.get("search_themes") or []:
        signal().search_theme.text = theme
    if any(inc.values()):
        signal().audience.audience = audience_rn

    # --- дерево товаров: корень SUBDIVISION, отобранные item_id включены, «всё остальное» исключено
    T = E.ListingGroupFilterTypeEnum
    root = -10000

    def node(tmp_id, typ, **kw):
        n = new_op().asset_group_listing_group_filter_operation.create
        fill_listing_node(client, n, cid, ag_id, tmp_id, typ, **kw)

    values = cfg["product_filter"]["values"]
    node(root, T.SUBDIVISION)
    for i, item in enumerate(values, 1):
        node(root - i, T.UNIT_INCLUDED, parent=root, item=str(item))
    node(root - len(values) - 1, T.UNIT_EXCLUDED, parent=root, catch_all=True)
    return ops


# ---------------------------------------------------------------- план и проверки

def print_plan(cfg, cid):
    ag, bid = cfg["asset_group"], cfg["bidding"]
    inc = (cfg.get("audience") or {}).get("include") or {}
    neg = cfg.get("negative_keywords") or {}
    rows = schedule_rows(cfg)
    print(f"=== План (аккаунт {cid}): было - кампании нет -> станет ===")
    print(f"кампания: {cfg['campaign_name']} | Performance Max | ПАУЗА | бюджет в день {cfg['budget_per_day']} (валюта аккаунта)")
    print(f"стратегия: {bid['strategy']}, tCPA {bid.get('target_cpa') or 'не задан'} | цели конверсий: не задаются (отдельный скрипт)")
    print(f"Merchant Center: {cfg['merchant_id']} | feed_label: {cfg.get('feed_label') or 'не задан (все фиды)'}")
    print(f"гео: {cfg['geo_ids']} ({cfg.get('geo_mode', 'PRESENCE')}); языки {cfg['languages']}")
    print("расписание:", "без расписания" if not rows else
          "; ".join(f"{d} {sh}:{MIN_NUM[sm]:02d}-{eh}:{MIN_NUM[em]:02d}" for d, sh, sm, eh, em in rows))
    print(f"минус-слова ({neg.get('match')}): {neg.get('texts') or '-'}")
    print(f"исключённые списки (уровень кампании): {cfg.get('exclude_user_lists') or 'нет'}")
    print(f"суффикс: {cfg['final_url_suffix']} | шаблон отслеживания: {cfg.get('tracking_url_template') or 'не задаётся'}")
    print("расширение URL и автогенерация текстов / видео / картинок: выключены")
    print(f"сигналы: аудитория {({k: v for k, v in inc.items() if v}) or '-'}; поисковые темы {cfg.get('search_themes') or '-'}")
    print(f"группа ассетов: {ag['name']} | URL {ag['final_url']}" + ("" if has_assets(ag) else " | БЕЗ текстов и картинок (только фид)"))
    for key, (field, lim, *_) in TEXT_FIELDS.items():
        for i, text in enumerate(ag.get(key) or [], 1):
            print(f"  {field} {i}: «{text}» ({len(text)}/{lim})")


def check_assets(ga, E, cid, cfg):
    """Читает существующие ассеты из конфига (тип, текст, размер, телефон). Возвращает их тексты для проверки forbidden."""
    want = {int(cfg["brand"]["logo_asset_id"]): "IMAGE", int(cfg["brand"]["business_name_asset_id"]): "TEXT"}
    want.update({a: "IMAGE" for a, _ in images_of(cfg["asset_group"])})
    if not is_todo(cfg.get("call_asset_id")):
        want[int(cfg["call_asset_id"])] = "CALL"
    q = ("SELECT asset.id, asset.name, asset.type, asset.text_asset.text, asset.call_asset.phone_number, "
         "asset.image_asset.full_size.width_pixels, asset.image_asset.full_size.height_pixels FROM asset "
         f"WHERE asset.id IN ({', '.join(map(str, want))})")
    found, texts = {}, []
    for r in ga.search(customer_id=cid, query=q):
        a = r.asset
        found[a.id] = E.AssetTypeEnum.AssetType.Name(a.type_)
        s = a.image_asset.full_size
        desc = a.text_asset.text or a.call_asset.phone_number or f"{s.width_pixels}x{s.height_pixels}"
        texts += [t for t in (a.text_asset.text,) if t]
        print(f"ассет {a.id} {found[a.id]}: {desc}")
    bad = {i: (t, found.get(i, "не найден")) for i, t in want.items() if found.get(i) != t}
    if bad:
        raise SystemExit(f"ассеты из конфига не того типа или не найдены (id: ожидали, есть): {bad}")
    return texts


# ---------------------------------------------------------------- чтение обратно

def read_back(client, ga, cid, campaign_id, cfg):
    E = client.enums
    q = lambda query: ga.search(customer_id=cid, query=query)
    print(f"\n=== Чтение из аккаунта: кампания {campaign_id} ===")
    rows = list(q(
        "SELECT campaign.id, campaign.name, campaign.status, campaign.primary_status, campaign.advertising_channel_type, "
        "campaign.bidding_strategy_type, campaign.maximize_conversions.target_cpa_micros, campaign.shopping_setting.merchant_id, "
        "campaign.shopping_setting.feed_label, campaign.brand_guidelines_enabled, campaign.asset_automation_settings, "
        "campaign.geo_target_type_setting.positive_geo_target_type, campaign.final_url_suffix, campaign.tracking_url_template, "
        f"campaign_budget.amount_micros FROM campaign WHERE campaign.id = {campaign_id}"))
    if not rows:
        raise SystemExit(f"кампания {campaign_id} не найдена")
    r = rows[0]
    c = r.campaign
    merchant, feed_label = c.shopping_setting.merchant_id, c.shopping_setting.feed_label
    print(f"кампания: {c.name} | {E.CampaignStatusEnum.CampaignStatus.Name(c.status)} | primary "
          f"{E.CampaignPrimaryStatusEnum.CampaignPrimaryStatus.Name(c.primary_status)} | "
          f"{E.AdvertisingChannelTypeEnum.AdvertisingChannelType.Name(c.advertising_channel_type)}")
    print(f"бюджет в день: {r.campaign_budget.amount_micros / 1e6:g} | стратегия: "
          f"{E.BiddingStrategyTypeEnum.BiddingStrategyType.Name(c.bidding_strategy_type)} | tCPA "
          f"{c.maximize_conversions.target_cpa_micros / 1e6:g}")
    print(f"Merchant Center: {merchant or 'НЕТ'} | feed_label: {feed_label or 'не задан'} | brand guidelines: {c.brand_guidelines_enabled}")
    print(f"гео-режим: {E.PositiveGeoTargetTypeEnum.PositiveGeoTargetType.Name(c.geo_target_type_setting.positive_geo_target_type)}")
    print(f"суффикс URL: {c.final_url_suffix or '-'} | шаблон: {c.tracking_url_template or '-'}")
    print("автоматизация ассетов:", {E.AssetAutomationTypeEnum.AssetAutomationType.Name(s.asset_automation_type):
                                     E.AssetAutomationStatusEnum.AssetAutomationStatus.Name(s.asset_automation_status)
                                     for s in c.asset_automation_settings})

    loc, lang, sched, neg, excluded_lists, other = [], [], [], [], [], Counter()
    for x in q("SELECT campaign_criterion.type, campaign_criterion.negative, campaign_criterion.location.geo_target_constant, "
               "campaign_criterion.language.language_constant, campaign_criterion.keyword.text, "
               "campaign_criterion.keyword.match_type, campaign_criterion.user_list.user_list, "
               "campaign_criterion.ad_schedule.day_of_week, "
               "campaign_criterion.ad_schedule.start_hour, campaign_criterion.ad_schedule.start_minute, "
               "campaign_criterion.ad_schedule.end_hour, campaign_criterion.ad_schedule.end_minute FROM campaign_criterion "
               f"WHERE campaign.id = {campaign_id} AND campaign_criterion.status != 'REMOVED'"):
        k = x.campaign_criterion
        t = E.CriterionTypeEnum.CriterionType.Name(k.type_)
        if t == "LOCATION":
            loc.append(("-" if k.negative else "") + k.location.geo_target_constant.split("/")[-1])
        elif t == "LANGUAGE":
            lang.append(k.language.language_constant.split("/")[-1])
        elif t == "USER_LIST" and k.negative:
            excluded_lists.append(k.user_list.user_list.split("/")[-1])
        elif t == "KEYWORD" and k.negative:
            neg.append((k.keyword.text, E.KeywordMatchTypeEnum.KeywordMatchType.Name(k.keyword.match_type)))
        elif t == "AD_SCHEDULE":
            s = k.ad_schedule
            sm = E.MinuteOfHourEnum.MinuteOfHour.Name(s.start_minute)
            em = E.MinuteOfHourEnum.MinuteOfHour.Name(s.end_minute)
            sched.append(f"{E.DayOfWeekEnum.DayOfWeek.Name(s.day_of_week)[:3]} {s.start_hour}:{MIN_NUM.get(sm, 0):02d}-"
                         f"{s.end_hour}:{MIN_NUM.get(em, 0):02d}")
        else:
            other[t] += 1
    print(f"гео: {loc} | языки: {lang}")
    print(f"расписание: {sched or 'без расписания'}" + (f" | прочие критерии: {dict(other)}" if other else ""))
    print(f"минус-слова кампании: {len(neg)} {neg[:20]}")
    print(f"исключённые списки: {excluded_lists or 'нет'}")

    all_texts = []
    for x in q("SELECT campaign.id, campaign_asset.field_type, asset.id, asset.text_asset.text, asset.call_asset.phone_number "
               f"FROM campaign_asset WHERE campaign.id = {campaign_id} AND campaign_asset.status != 'REMOVED'"):
        all_texts.append(x.asset.text_asset.text)
        print(f"ассет кампании {E.AssetFieldTypeEnum.AssetFieldType.Name(x.campaign_asset.field_type)}: {x.asset.id} "
              f"{x.asset.text_asset.text or x.asset.call_asset.phone_number}")

    groups = {x.asset_group.id: x.asset_group for x in q(
        "SELECT campaign.id, asset_group.id, asset_group.name, asset_group.status, asset_group.final_urls, asset_group.path1, "
        f"asset_group.path2 FROM asset_group WHERE campaign.id = {campaign_id} AND asset_group.status != 'REMOVED'")}
    pf = dict((cfg or {}).get("product_filter") or {})
    if pf.get("select") is not None and merchant:
        pf["values"] = list(select_products(read_feed(ga, E, cid, merchant, feed_label or None), pf["select"]))
        print(f"правило отбора из конфига сейчас даёт товаров: {len(pf['values'])}")
    feed = read_feed(ga, E, cid, merchant, feed_label or None) if merchant else []

    for gid, g in groups.items():
        print(f"\nгруппа {gid} | {g.name} | {E.AssetGroupStatusEnum.AssetGroupStatus.Name(g.status)} | URL {list(g.final_urls)} "
              f"| путь {g.path1}/{g.path2}")
        cnt = Counter()
        for x in q("SELECT asset_group.id, asset_group_asset.field_type, asset.id, asset.text_asset.text FROM asset_group_asset "
                   f"WHERE asset_group.id = {gid} AND asset_group_asset.status != 'REMOVED'"):
            field = E.AssetFieldTypeEnum.AssetFieldType.Name(x.asset_group_asset.field_type)
            cnt[field] += 1
            if x.asset.text_asset.text:
                all_texts.append(x.asset.text_asset.text)
                print(f"  {field}: «{x.asset.text_asset.text}»")
        print(f"  ассеты: {dict(cnt) or 'нет (только фид)'}")
        for x in q("SELECT asset_group.id, asset_group_signal.search_theme.text, asset_group_signal.audience.audience "
                   f"FROM asset_group_signal WHERE asset_group.id = {gid}"):
            s = x.asset_group_signal
            if s.search_theme.text:
                print(f"  сигнал: тема «{s.search_theme.text}»")
                continue
            for y in q("SELECT audience.id, audience.name, audience.dimensions FROM audience "
                       f"WHERE audience.resource_name = '{s.audience.audience}'"):
                segs = [seg for d in y.audience.dimensions for seg in d.audience_segments.segments]
                ids = [(seg.user_list.user_list or seg.custom_audience.custom_audience
                        or seg.user_interest.user_interest_category).split("customers/")[-1].split("/", 1)[-1] for seg in segs]
                print(f"  сигнал: аудитория {y.audience.id} | {y.audience.name} | {ids}")

        nodes = [{"rn": f.resource_name, "parent": f.parent_listing_group_filter,
                  "type": E.ListingGroupFilterTypeEnum.ListingGroupFilterType.Name(f.type_), "item": f.case_value.product_item_id.value}
                 for f in (x.asset_group_listing_group_filter for x in q(
                     "SELECT asset_group.id, asset_group_listing_group_filter.resource_name, "
                     "asset_group_listing_group_filter.type, asset_group_listing_group_filter.parent_listing_group_filter, "
                     "asset_group_listing_group_filter.case_value.product_item_id.value "
                     f"FROM asset_group_listing_group_filter WHERE asset_group.id = {gid}"))]
        included = {n["item"].lower() for n in nodes if n["parent"] and n["item"] and n["type"] == "UNIT_INCLUDED"}
        excluded = {n["item"].lower() for n in nodes if n["parent"] and n["item"] and n["type"] == "UNIT_EXCLUDED"}
        rest = [n["type"] for n in nodes if n["parent"] and not n["item"]]
        roots = [n["type"] for n in nodes if not n["parent"]]
        print(f"  дерево товаров: узлов {len(nodes)}, корень {roots}, включено item_id {len(included)}, "
              f"исключено item_id {len(excluded)}, «всё остальное» {rest or 'нет'}")
        if pf.get("values"):
            want = {str(v).strip().lower() for v in pf["values"]}
            ok = included == want and rest == ["UNIT_EXCLUDED"]
            print(f"  сверка с конфигом: {'СОВПАДАЕТ' if ok else 'НЕ СОВПАДАЕТ - проверить до включения'}"
                  + ("" if ok else f" (в конфиге, нет в дереве: {len(want - included)}; в дереве, нет в конфиге: {len(included - want)})"))
        if feed and nodes:
            if rest == ["UNIT_EXCLUDED"]:
                print_coverage(feed, lambda p: p["product_item_id"].lower() in included)
            elif roots == ["UNIT_INCLUDED"] or rest == ["UNIT_INCLUDED"]:
                print_coverage(feed, lambda p: p["product_item_id"].lower() not in excluded)

    goals = list(q("SELECT conversion_goal_campaign_config.goal_config_level, conversion_goal_campaign_config.custom_conversion_goal "
                   f"FROM conversion_goal_campaign_config WHERE campaign.id = {campaign_id}"))
    for x in goals:
        g = x.conversion_goal_campaign_config
        print(f"\nцели: уровень {E.GoalConfigLevelEnum.GoalConfigLevel.Name(g.goal_config_level)}, пользовательская цель "
              f"{g.custom_conversion_goal.split('/')[-1] or 'нет'}")
    hits = forbidden_hits(cfg or {}, [t for t in all_texts if t])
    print(f"запрещённые строки {(cfg or {}).get('forbidden_texts') or []}: найдено {len(hits)} {hits}")


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="Performance Max с фидом Merchant Center: кампания на паузе, запись только с --execute")
    ap.add_argument("--config", required=True, help="YAML-конфиг (ключи в шапке скрипта)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true", help="Реально создать объекты. Без флага - validate_only")
    mode.add_argument("--read-back", metavar="CAMPAIGN_ID", type=int, nargs="?", const=0,
                      help="только прочитать кампанию (без id - по имени из конфига)")
    args = ap.parse_args()

    config_path = Path(args.config).resolve()
    cfg = load_config(config_path)
    if is_todo(cfg.get("customer_id")):
        raise SystemExit("в конфиге нет customer_id")
    cid = str(cfg["customer_id"]).replace("-", "").strip()
    reading = args.read_back is not None
    if not reading:
        validate_config(cfg)

    from google.ads.googleads.client import GoogleAdsClient
    from google.ads.googleads.errors import GoogleAdsException
    from gads_stats import GOOGLE_ADS_YAML
    from gads_quota_ledger import record_mutate, wrap_ga

    client = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    ga = wrap_ga(client.get_service("GoogleAdsService"), SCRIPT)
    E = client.enums
    try:
        if reading:
            ids = [args.read_back] if args.read_back else [x[0] for x in find_campaign(client, cid, cfg["campaign_name"])]
            if not ids:
                print(f"кампании «{cfg['campaign_name']}» в аккаунте нет")
            for campaign_id in ids:
                read_back(client, ga, cid, campaign_id, cfg)
            return
        print_plan(cfg, cid)
        exist = find_campaign(client, cid, cfg["campaign_name"])
        if exist:
            print("\nБыло: кампания с таким именем уже есть:", exist)
            raise SystemExit("остановлено: дубль не создаю (для чтения - --read-back)")
        print(f"\nБыло: кампании «{cfg['campaign_name']}» нет (проверено по аккаунту)")
        feed = read_feed(ga, E, cid, cfg["merchant_id"], cfg.get("feed_label"))
        if not feed:
            raise SystemExit(f"в shopping_product нет товаров merchant {cfg['merchant_id']} - кампания не создаётся")
        resolve_filter(feed, cfg, config_path.parent)
        config_filter_check(feed, cfg["product_filter"])
        texts = check_assets(ga, E, cid, cfg)
        texts += [t for k in TEXT_FIELDS for t in cfg["asset_group"].get(k) or []]
        hits = forbidden_hits(cfg, texts)
        print(f"запрещённые строки {cfg.get('forbidden_texts') or []}: текстов проверено {len(texts)}, найдено {len(hits)}")
        if hits:
            raise SystemExit(f"в текстах есть запрещённые строки, кампания не создаётся: {hits}")
        ops = build_operations(client, cfg)
        request = client.get_type("MutateGoogleAdsRequest")
        request.customer_id = cid
        request.mutate_operations.extend(ops)
        request.validate_only = not args.execute
        kinds = Counter(op.WhichOneof("operation").replace("_operation", "") for op in ops)
        print(f"\nатомарный запрос: {len(ops)} операций {dict(kinds)}")
        record_mutate(SCRIPT, len(ops), validate_only=not args.execute)
        response = client.get_service("GoogleAdsService").mutate(request=request)
    except GoogleAdsException as ex:
        print("ОШИБКА от Google Ads" + ("" if reading else " (запрос атомарный: ничего не создано)") + ":")
        print_errors(ex)
        raise SystemExit(1)

    if not args.execute:
        print("Проверка пройдена. НИЧЕГО не создано (validate_only).")
        print("Не проверяется в этом режиме: модерация, показ.")
        return

    campaign_id = None
    for r in response.mutate_operation_responses:
        kind = r.WhichOneof("response")
        if kind == "campaign_result":
            campaign_id = r.campaign_result.resource_name.split("/")[-1]
    print(f"Создано на ПАУЗЕ: кампания {campaign_id}, операций {len(ops)}")
    print("Дальше: цели ставок (gads_set_campaign_custom_goal.py) и сторож. Если чтение ниже упадёт - повторно --execute "
          "НЕ запускать, а использовать --read-back.")
    read_back(client, ga, cid, int(campaign_id), cfg)


if __name__ == "__main__":
    main()
