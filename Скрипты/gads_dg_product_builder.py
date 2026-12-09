#!/usr/bin/env python
# coding: utf-8
"""Demand Gen «только товары из Merchant Center» (объявление demand_gen_product_ad), любой клиент - Google Ads API.

Зачем: готовые DG-сборщики делают картинки или видео; товарного объявления с фильтром товаров среди них нет.
Всё клиентское лежит в YAML-конфиге (--config), привязок к клиенту в коде нет.

Что делает ОДНОЙ атомарной операцией (GoogleAdsService.mutate, временные id, всё или ничего): бюджет, кампания (ВСЕГДА PAUSED,
shopping_setting.merchant_id и необязательный feed_label), гео / языки / расписание, группа (каналы через channel_controls,
оптимизированный таргетинг), ДЕРЕВО ТОВАРОВ listing group на группе объявлений (выбранные значения включены, «всё остальное»
исключено), Audience (включения / исключения), ассет кнопки, товарное объявление. Без фильтра кампания не создаётся: нет
product_filter в конфиге или под значение нет ни одного допущенного товара - отказ до обращения к записи; отклонит Google
дерево - не создастся ничего (запрос атомарный).
Источник по фильтру: https://developers.google.com/google-ads/api/docs/demand-gen/product-ads (ShoppingSetting у кампании,
дерево ListingGroupInfo у группы объявлений, как в Shopping).

ВТОРЫМ шагом (кампания уже создана и стоит на паузе): цели кампании - вызовом gads_set_campaign_goals.py (снимок «до», чтение
обратно). Если второй шаг упал, кампания остаётся на паузе, команда повтора печатается.
Не делает: включение кампании, общий лимит расхода и сторож, Ringostat / GTM. Канал Maps в API v23 не задаётся (П-051).

Режимы:
  без флагов            - validate_only: чтение фида и аккаунта, план «было -> станет», Google проверяет весь атомарный запрос,
                          ничего не создаётся (шаг целей без созданной кампании проверить нельзя);
  --execute             - запись (кампания на паузе) + цели + чтение обратно; отказ, если кампания с таким именем уже есть;
  --read-back <id>      - только чтение: статус, бюджет, стратегия, merchant, каналы, дерево товаров, объявление, аудитория, гео,
                          языки, расписание, цели, шаблон отслеживания и счёт товаров shopping_product под фильтром.
Ключи API берутся из gads_stats.GOOGLE_ADS_YAML (запускать из папки Скрипты), в вывод не печатаются.

Конфиг (YAML), ключи: customer_id, campaign_name, budget_per_day, bidding {strategy: TARGET_CPA|MAXIMIZE_CONVERSIONS, target_cpa},
merchant_id, feed_label (необяз.), product_filter {dimension: product_type|product_item_id|product_brand|product_custom_attribute|
product_condition, level: 1-5 (для product_type), index: 0-4 (для custom_attribute), values: [...]
ЛИБО (только product_item_id) select: {statuses: [ELIGIBLE], any_of: [{условие}, ...]}, export_csv: путь от папки конфига},
ad_group {name, status, optimized_targeting}, channels {youtube_in_stream, youtube_in_feed, youtube_shorts, discover, gmail,
display}, audience {include {user_lists, custom_audiences, user_interests}, exclude {user_lists}}, geo_ids, geo_exclude_ids,
geo_mode PRESENCE|PRESENCE_OR_INTEREST, languages, schedule [{days, start, end}], ad {name, headline, description,
business_name, logo_asset_id, final_url, path1, path2, call_to_action | call_to_action_asset_id}, tracking_url_template,
goals {on: [КАТЕГОРИЯ:ИСТОЧНИК], off: [...]}, snapshot_dir.

Отбор по правилу (select): item_id берутся из shopping_product при каждом запуске. Товар отобран, если его статус в statuses
(по умолчанию ELIGIBLE) и выполнено любое условие из any_of; внутри условия все пункты сразу. Пункты: product_type_level1..5,
brand, custom_attribute0..4 (точное совпадение без учёта регистра, "" - поле пустое), title_starts_with, title_contains.
Список пишется в export_csv (с отличиями от прошлой выгрузки). ВАЖНО: в кампанию попадает снимок списка на момент создания,
новые товары фида сами не добавятся (--read-back показывает расхождение правила с деревом).

Пример: Клиенты/EkspertAgro/Работы/2026-12-07_DG_товарный_фид/config.yaml

Использование (из папки Скрипты, PYTHONUTF8=1):
    python gads_dg_product_builder.py --config <config.yaml>                    # проверка (validate_only)
    python gads_dg_product_builder.py --config <config.yaml> --execute          # запись, на паузе
    python gads_dg_product_builder.py --config <config.yaml> --read-back <id>   # чтение

Дата создания: 2026-12-07.
"""
import argparse
import csv
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from gads_dg_yt_builder import find_campaign, is_todo, load_config, schedule_rows

SCRIPT = "gads_dg_product_builder"
HERE = Path(__file__).resolve().parent
CHANNEL_KEYS = ("youtube_in_stream", "youtube_in_feed", "youtube_shorts", "discover", "gmail", "display")
LIMITS = {"headline": 40, "description": 90, "business_name": 25, "path1": 15, "path2": 15}
DIMENSIONS = ("product_type", "product_item_id", "product_brand", "product_custom_attribute", "product_condition")
MIN_NUM = {"ZERO": 0, "FIFTEEN": 15, "THIRTY": 30, "FORTY_FIVE": 45}
ELIGIBLE = ("ELIGIBLE", "ELIGIBLE_LIMITED")


# ---------------------------------------------------------------- конфиг

def read_config(path):
    """YAML читает неэкранированные ключи on / off как True / False - возвращаем им имена, иначе цели молча пропадут."""
    cfg = load_config(path)
    if cfg.get("goals"):
        cfg["goals"] = {{True: "on", False: "off"}.get(k, k): v for k, v in cfg["goals"].items()}
    return cfg


def condition_field(name):
    """Имя пункта условия -> поле строки read_feed (None - пункт неизвестен)."""
    fields = {f"product_type_level{i}": f"product_type:{i}" for i in range(1, 6)}
    fields.update({f"custom_attribute{i}": f"product_custom_attribute:{i}" for i in range(5)})
    fields.update({"brand": "product_brand", "title_starts_with": "title", "title_contains": "title"})
    return fields.get(name)


def validate_select(pf):
    sel = pf["select"]
    if pf.get("dimension") != "product_item_id":
        raise SystemExit("product_filter.select работает только с dimension: product_item_id")
    if pf.get("values"):
        raise SystemExit("product_filter: задать что-то одно - values или select")
    conditions = sel.get("any_of") or []
    if not conditions or not all(isinstance(c, dict) and c for c in conditions):
        raise SystemExit("product_filter.select.any_of пуст: без фильтра товаров кампания не создаётся")
    for cond in conditions:
        for name, value in cond.items():
            if not condition_field(name):
                raise SystemExit(f"select.any_of: неизвестный пункт {name}")
            if value is None or (name.startswith("title_") and not str(value).strip()):
                raise SystemExit(f"select.any_of: пустое значение у {name} (пустое поле товара записывается как \"\")")
    bad = [s for s in sel.get("statuses") or [] if s not in (*ELIGIBLE, "NOT_ELIGIBLE")]
    if bad:
        raise SystemExit(f"select.statuses: неизвестные статусы {bad}")


def matches(product, cond):
    for name, value in cond.items():
        have, want = str(product.get(condition_field(name), "")).strip().lower(), str(value).strip().lower()
        if name == "title_starts_with":
            ok = have.startswith(want)
        elif name == "title_contains":
            ok = want in have
        else:
            ok = have == want
        if not ok:
            return False
    return True


def select_products(feed, sel):
    """{item_id: (товар, номер сработавшего условия с 1)}."""
    statuses = sel.get("statuses") or ["ELIGIBLE"]
    out = {}
    for p in feed:
        if p["status"] not in statuses:
            continue
        rule = next((i for i, c in enumerate(sel["any_of"], 1) if matches(p, c)), None)
        if rule:
            out.setdefault(p["product_item_id"], (p, rule))
    return out


def export_selection(selected, path):
    """CSV отобранных товаров; печатает отличия от прошлой выгрузки в этом же файле."""
    if path.exists():
        with open(path, encoding="utf-8-sig", newline="") as f:
            old = {r["item_id"] for r in csv.DictReader(f)}
        added, removed = sorted(set(selected) - old), sorted(old - set(selected))
        print(f"  против прошлой выгрузки: добавилось {len(added)} {added[:10]}, ушло {len(removed)} {removed[:10]}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["item_id", "title", "status", "product_type_level1", "rule"])
        for item_id, (p, rule) in sorted(selected.items(), key=lambda kv: kv[1][0]["title"]):
            w.writerow([item_id, p["title"], p["status"], p["product_type:1"], rule])
    print(f"  список товаров фильтра: {path}")


def resolve_filter(feed, cfg, config_dir):
    """Отбор по правилу превращает select в values (item_id из фида на момент запуска)."""
    pf = cfg["product_filter"]
    if pf.get("select") is None:
        return
    sel = pf["select"]
    selected = select_products(feed, sel)
    print(f"\nотбор по правилу: статусы {sel.get('statuses') or ['ELIGIBLE']}, любое из условий:")
    for i, cond in enumerate(sel["any_of"], 1):
        print(f"  условие {i}: {cond} -> товаров {sum(1 for _, r in selected.values() if r == i)}")
    if not selected:
        raise SystemExit("правило отбора не нашло ни одного товара - кампания не создаётся")
    pf["values"] = list(selected)
    if pf.get("export_csv"):
        path = Path(pf["export_csv"])
        export_selection(selected, path if path.is_absolute() else config_dir / path)


def validate_config(cfg):
    for key in ("customer_id", "campaign_name", "budget_per_day", "merchant_id", "product_filter", "ad_group", "channels",
                "geo_ids", "languages", "ad", "tracking_url_template"):
        if is_todo(cfg.get(key)) or cfg.get(key) in ([], {}):
            raise SystemExit(f"в конфиге нет обязательного ключа: {key}"
                             + (" (без фильтра товаров кампания не создаётся)" if key == "product_filter" else ""))
    pf = cfg["product_filter"]
    if pf.get("dimension") not in DIMENSIONS:
        raise SystemExit(f"product_filter.dimension: один из {DIMENSIONS}")
    if pf.get("select") is not None:
        validate_select(pf)
    else:
        values = pf.get("values") or []
        if not values or any(is_todo(v) for v in values):
            raise SystemExit("product_filter.values пуст или с заглушкой: без фильтра товаров кампания не создаётся")
        if len({str(v).strip().lower() for v in values}) != len(values):
            raise SystemExit("product_filter.values: повторяющиеся значения")
    if pf["dimension"] == "product_type" and pf.get("level", 1) not in (1, 2, 3, 4, 5):
        raise SystemExit("product_filter.level: 1-5")
    if pf["dimension"] == "product_type" and pf.get("level", 1) != 1:
        raise SystemExit("product_filter.level 2-5: дерево с вложенными уровнями скрипт не строит (только level 1)")
    if pf["dimension"] == "product_custom_attribute" and pf.get("index") not in (0, 1, 2, 3, 4):
        raise SystemExit("product_filter.index: 0-4")
    bid = cfg.get("bidding") or {}
    if bid.get("strategy") not in ("TARGET_CPA", "MAXIMIZE_CONVERSIONS"):
        raise SystemExit("bidding.strategy: TARGET_CPA или MAXIMIZE_CONVERSIONS")
    if bid["strategy"] == "TARGET_CPA" and not bid.get("target_cpa"):
        raise SystemExit("bidding.strategy TARGET_CPA требует target_cpa")
    if cfg.get("geo_mode", "PRESENCE") not in ("PRESENCE", "PRESENCE_OR_INTEREST"):
        raise SystemExit("geo_mode: PRESENCE или PRESENCE_OR_INTEREST")
    ch = cfg["channels"]
    unknown = [k for k in ch if k not in CHANNEL_KEYS]
    if unknown:
        raise SystemExit(f"channels: неизвестные ключи {unknown} (Maps через API не задаётся)")
    if not any(ch.get(k) for k in CHANNEL_KEYS):
        raise SystemExit("channels: не включён ни один канал")
    if cfg["ad_group"].get("status", "ENABLED") not in ("ENABLED", "PAUSED"):
        raise SystemExit("ad_group.status: ENABLED или PAUSED")
    ad = cfg["ad"]
    for key in ("headline", "description", "business_name", "logo_asset_id", "final_url"):
        if is_todo(ad.get(key)):
            raise SystemExit(f"ad.{key} не заполнен")
    for key, lim in LIMITS.items():
        if ad.get(key) and len(str(ad[key])) > lim:
            raise SystemExit(f"ad.{key}: {len(str(ad[key]))} знаков > {lim}")
    if ad.get("path2") and not ad.get("path1"):
        raise SystemExit("ad.path2 без path1")
    tt = cfg["tracking_url_template"]
    if "{lpurl}" not in tt or " " in tt:
        raise SystemExit("tracking_url_template: нужен {lpurl} и не должно быть пробелов")
    if "claude" in (tt + cfg["campaign_name"]).lower():
        raise SystemExit("в метках и имени кампании не должно быть слова «claude»")
    schedule_rows(cfg)


# ---------------------------------------------------------------- фид и фильтр

def read_feed(ga, E, cid, merchant_id, feed_label=None):
    q = ("SELECT shopping_product.merchant_center_id, shopping_product.feed_label, shopping_product.language_code, "
         "shopping_product.item_id, shopping_product.title, shopping_product.status, shopping_product.brand, "
         "shopping_product.condition, shopping_product.product_type_level1, shopping_product.product_type_level2, "
         "shopping_product.product_type_level3, shopping_product.product_type_level4, shopping_product.product_type_level5, "
         "shopping_product.custom_attribute0, shopping_product.custom_attribute1, shopping_product.custom_attribute2, "
         "shopping_product.custom_attribute3, shopping_product.custom_attribute4 FROM shopping_product")
    out = []
    for r in ga.search(customer_id=cid, query=q):
        p = r.shopping_product
        if p.merchant_center_id != int(merchant_id) or (feed_label and p.feed_label.upper() != str(feed_label).upper()):
            continue
        row = {"product_item_id": p.item_id, "title": p.title, "feed_label": p.feed_label, "language": p.language_code,
               "status": E.ProductStatusEnum.ProductStatus.Name(p.status), "product_brand": p.brand,
               "product_condition": E.ProductConditionEnum.ProductCondition.Name(p.condition)}
        for i in range(1, 6):
            row[f"product_type:{i}"] = getattr(p, f"product_type_level{i}")
        for i in range(5):
            row[f"product_custom_attribute:{i}"] = getattr(p, f"custom_attribute{i}")
        out.append(row)
    return out


def filter_key(pf):
    d = pf["dimension"]
    if d == "product_type":
        return f"product_type:{pf.get('level', 1)}"
    if d == "product_custom_attribute":
        return f"product_custom_attribute:{pf['index']}"
    return d


def type_label(p):
    return p["product_type:1"] or "(без типа)"


def print_coverage(feed, included, title_note=True):
    """feed - товары merchant; included - функция товар -> True/False/None (None: посчитать не умею)."""
    elig = [p for p in feed if p["status"] in ELIGIBLE]
    flags = [(p, included(p)) for p in feed]
    unknown = sum(1 for _, f in flags if f is None)
    inside = [p for p, f in flags if f]
    inside_el = [p for p in inside if p["status"] in ELIGIBLE]
    out_el = [p for p, f in flags if f is False and p["status"] in ELIGIBLE]
    print(f"товары (shopping_product, merchant кампании): всего строк {len(feed)}, допущенных {len(elig)}")
    if unknown:
        print(f"  ВНИМАНИЕ: для {unknown} строк принадлежность фильтру не вычислена (измерение не поддержано)")
    print(f"  под фильтром: {len(inside)} строк, из них допущенных {len(inside_el)}; типы: {dict(Counter(map(type_label, inside)))}")
    print(f"  вне фильтра: {len(feed) - len(inside) - unknown} строк, из них допущенных {len(out_el)}; "
          f"типы допущенных вне: {dict(Counter(map(type_label, out_el)))}")
    print(f"  типы всех вне фильтра: {dict(Counter(type_label(p) for p, f in flags if f is False))}")
    if title_note and out_el:
        print("  примеры допущенных ВНЕ фильтра (первые 5): " + "; ".join(p["title"][:60] for p in out_el[:5]))
        words = Counter((p["title"].split() or ["?"])[0] for p in out_el)
        print(f"  первое слово названия у допущенных вне фильтра: {dict(words.most_common(5))}")
    return len(inside_el)


def config_filter_check(feed, pf):
    key = filter_key(pf)
    values = [str(v).strip() for v in pf["values"]]
    low = {v.lower() for v in values}
    many = len(values) > 10
    print(f"\nфильтр: {key}, значений {len(values)}" + ("" if many else f" {values}") + "; всё остальное исключено")
    for v in values:
        n_all = [p for p in feed if str(p[key]).lower() == v.lower()]
        n_el = [p for p in n_all if p["status"] in ELIGIBLE]
        if not many:
            print(f"  значение «{v}»: товаров {len(n_all)}, допущенных {len(n_el)}")
        if not n_el and not (pf.get("select") and n_all):
            raise SystemExit(f"под значение «{v}» нет ни одного допущенного товара - проверить фильтр; кампания не создаётся")
    return print_coverage(feed, lambda p: str(p[key]).lower() in low)


# ---------------------------------------------------------------- операции

def set_dimension(client, case_value, pf, value=None):
    """value=None - узел «всё остальное»: измерение задано, значение пустое."""
    d = pf["dimension"]
    E = client.enums
    dim = getattr(case_value, d)
    dim.SetInParent()
    if d == "product_type":
        dim.level = getattr(E.ProductTypeLevelEnum, f"LEVEL{pf.get('level', 1)}")
    if d == "product_custom_attribute":
        dim.index = getattr(E.ProductCustomAttributeIndexEnum, f"INDEX{pf['index']}")
    if value is not None:
        if d == "product_condition":
            dim.condition = getattr(E.ProductConditionEnum, str(value).upper())
        else:
            dim.value = str(value)


def build_operations(client, cfg):
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    E = client.enums
    cid = str(cfg["customer_id"]).replace("-", "")
    name = cfg["campaign_name"]
    bid, ad, grp, pf = cfg["bidding"], cfg["ad"], cfg["ad_group"], cfg["product_filter"]
    budget_rn = f"customers/{cid}/campaignBudgets/-1"
    campaign_rn = f"customers/{cid}/campaigns/-2"
    ag_id = -3
    ag_rn = f"customers/{cid}/adGroups/{ag_id}"
    audience_rn = f"customers/{cid}/audiences/-4"
    cta_rn = f"customers/{cid}/assets/-5"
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
    c.advertising_channel_type = E.AdvertisingChannelTypeEnum.DEMAND_GEN
    c.campaign_budget = budget_rn
    if bid["strategy"] == "TARGET_CPA":  # П-038: не maximize_conversions.target_cpa_micros
        c.target_cpa.target_cpa_micros = int(round(float(bid["target_cpa"]) * 1_000_000))
    else:
        c.maximize_conversions.SetInParent()
    c.shopping_setting.merchant_id = int(cfg["merchant_id"])
    if not is_todo(cfg.get("feed_label")):
        c.shopping_setting.feed_label = str(cfg["feed_label"])
    c.demand_gen_campaign_settings.upgraded_targeting = bool(cfg.get("upgraded_targeting", False))
    c.geo_target_type_setting.positive_geo_target_type = getattr(E.PositiveGeoTargetTypeEnum, cfg.get("geo_mode", "PRESENCE"))
    c.geo_target_type_setting.negative_geo_target_type = E.NegativeGeoTargetTypeEnum.PRESENCE
    c.contains_eu_political_advertising = E.EuPoliticalAdvertisingStatusEnum.DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING
    c.tracking_url_template = cfg["tracking_url_template"]

    for geo, negative in [(g, False) for g in cfg["geo_ids"]] + [(g, True) for g in cfg.get("geo_exclude_ids") or []]:
        cc = new_op().campaign_criterion_operation.create
        cc.campaign = campaign_rn
        cc.negative = negative
        cc.location.geo_target_constant = f"geoTargetConstants/{geo}"
    for lang in cfg["languages"]:
        cc = new_op().campaign_criterion_operation.create
        cc.campaign = campaign_rn
        cc.language.language_constant = f"languageConstants/{lang}"
    for d, sh, sm, eh, em in schedule_rows(cfg):
        cc = new_op().campaign_criterion_operation.create
        cc.campaign = campaign_rn
        cc.ad_schedule.day_of_week = getattr(E.DayOfWeekEnum, d)
        cc.ad_schedule.start_hour = sh
        cc.ad_schedule.start_minute = getattr(E.MinuteOfHourEnum, sm)
        cc.ad_schedule.end_hour = eh
        cc.ad_schedule.end_minute = getattr(E.MinuteOfHourEnum, em)

    ag = new_op().ad_group_operation.create  # тип группы у Demand Gen не задаётся
    ag.resource_name = ag_rn
    ag.name = grp["name"]
    ag.campaign = campaign_rn
    ag.status = getattr(E.AdGroupStatusEnum, grp.get("status", "ENABLED"))
    ag.optimized_targeting_enabled = bool(grp.get("optimized_targeting", False))
    ch = ag.demand_gen_ad_group_settings.channel_controls.selected_channels
    for k in CHANNEL_KEYS:
        setattr(ch, k, bool(cfg["channels"].get(k, False)))

    # --- дерево товаров: корень SUBDIVISION, выбранные значения - включены, «всё остальное» - исключено
    def crit_rn(i):
        return f"customers/{cid}/adGroupCriteria/{ag_id}~{i}"

    def listing_node(i, node_type, parent=None, value=None, negative=False):
        n = new_op().ad_group_criterion_operation.create
        n.resource_name = crit_rn(i)
        n.ad_group = ag_rn
        n.status = E.AdGroupCriterionStatusEnum.ENABLED
        n.listing_group.type_ = node_type
        if negative:
            n.negative = True
        if parent is not None:
            n.listing_group.parent_ad_group_criterion = crit_rn(parent)
            set_dimension(client, n.listing_group.case_value, pf, value)

    root = -100
    listing_node(root, E.ListingGroupTypeEnum.SUBDIVISION)
    for i, value in enumerate(pf["values"], 1):
        listing_node(root - i, E.ListingGroupTypeEnum.UNIT, parent=root, value=value)
    listing_node(root - len(pf["values"]) - 1, E.ListingGroupTypeEnum.UNIT, parent=root, negative=True)

    # --- аудитория
    aud = cfg.get("audience") or {}
    inc, exc = aud.get("include") or {}, aud.get("exclude") or {}
    if any(inc.values()) or any(exc.values()):
        au = new_op().audience_operation.create
        au.resource_name = audience_rn
        au.name = f"{name} audience {ts}"
        au.description = aud.get("description") or f"{name}: включения и исключения из конфига"
        if any(inc.values()):
            dim = au.dimensions.add()
            for ul in inc.get("user_lists") or []:
                dim.audience_segments.segments.add().user_list.user_list = f"customers/{cid}/userLists/{ul}"
            for ca in inc.get("custom_audiences") or []:
                dim.audience_segments.segments.add().custom_audience.custom_audience = f"customers/{cid}/customAudiences/{ca}"
            for ui in inc.get("user_interests") or []:
                dim.audience_segments.segments.add().user_interest.user_interest_category = f"customers/{cid}/userInterests/{ui}"
        for ul in exc.get("user_lists") or []:
            au.exclusion_dimension.exclusions.add().user_list.user_list = f"customers/{cid}/userLists/{ul}"
        agc = new_op().ad_group_criterion_operation.create
        agc.ad_group = ag_rn
        agc.audience.audience = audience_rn

    # --- кнопка и товарное объявление
    cta = None
    if not is_todo(ad.get("call_to_action_asset_id")):
        cta = f"customers/{cid}/assets/{int(ad['call_to_action_asset_id'])}"
    elif not is_todo(ad.get("call_to_action")):
        a = new_op().asset_operation.create
        a.resource_name = cta_rn
        a.name = f"{name}_cta_{ts}"
        a.call_to_action_asset.call_to_action = getattr(E.CallToActionTypeEnum, ad["call_to_action"])
        cta = cta_rn

    aga = new_op().ad_group_ad_operation.create
    aga.ad_group = ag_rn
    aga.status = E.AdGroupAdStatusEnum.ENABLED
    aga.ad.name = ad.get("name") or f"{name} product ad"
    aga.ad.final_urls.append(ad["final_url"])
    p = aga.ad.demand_gen_product_ad
    p.headline.text = ad["headline"]
    p.description.text = ad["description"]
    p.business_name.text = ad["business_name"]
    p.logo_image.asset = f"customers/{cid}/assets/{int(ad['logo_asset_id'])}"
    if ad.get("path1"):
        p.breadcrumb1 = ad["path1"]
    if ad.get("path2"):
        p.breadcrumb2 = ad["path2"]
    if cta:
        p.call_to_action.asset = cta
    return ops


# ---------------------------------------------------------------- план и цели

def print_plan(cfg, cid):
    bid, ad, grp = cfg["bidding"], cfg["ad"], cfg["ad_group"]
    aud = cfg.get("audience") or {}
    inc, exc = aud.get("include") or {}, aud.get("exclude") or {}
    rows = schedule_rows(cfg)
    goals = cfg.get("goals") or {}
    print(f"=== План (аккаунт {cid}): было - кампании нет -> станет ===")
    print(f"кампания: {cfg['campaign_name']} | Demand Gen | ПАУЗА | бюджет в день {cfg['budget_per_day']} (валюта аккаунта)")
    print(f"стратегия: {bid['strategy']}" + (f" {bid['target_cpa']}" if bid["strategy"] == "TARGET_CPA" else ""))
    print(f"Merchant Center: {cfg['merchant_id']} | feed_label: {cfg.get('feed_label') or 'не задан (все фиды)'}")
    print(f"группа: {grp['name']} ({grp.get('status', 'ENABLED')}) | опт.таргетинг {'ВКЛ' if grp.get('optimized_targeting') else 'выкл'}")
    print(f"каналы вкл: {[k for k in CHANNEL_KEYS if cfg['channels'].get(k)]}; выкл: {[k for k in CHANNEL_KEYS if not cfg['channels'].get(k)]}; "
          "Maps через API не задаётся - проверить в интерфейсе")
    print(f"аудитория: включить {({k: v for k, v in inc.items() if v}) or '-'}; исключить {({k: v for k, v in exc.items() if v}) or '-'}")
    print(f"гео: {cfg['geo_ids']} ({cfg.get('geo_mode', 'PRESENCE')}); исключить {cfg.get('geo_exclude_ids') or []}; языки {cfg['languages']}")
    print("расписание:", "без расписания" if not rows else
          "; ".join(f"{d} {sh}:{MIN_NUM[sm]:02d}-{eh}:{MIN_NUM[em]:02d}" for d, sh, sm, eh, em in rows))
    for key, lim in LIMITS.items():
        if ad.get(key):
            print(f"объявление {key}: «{ad[key]}» ({len(str(ad[key]))}/{lim})")
    print(f"логотип: ассет {ad['logo_asset_id']} | URL: {ad['final_url']} | кнопка: "
          f"{ad.get('call_to_action_asset_id') or ad.get('call_to_action') or 'без кнопки'}")
    print(f"шаблон отслеживания: {cfg['tracking_url_template']}")
    print(f"цели (шаг 2, после создания): вкл {goals.get('on') or '-'}; выкл {goals.get('off') or '-'}")


def check_assets(ga, E, cid, cfg):
    """Читает логотип и существующие кнопки того же типа (П-055: Google может привязать старый ассет с чужим именем)."""
    ad = cfg["ad"]
    rows = list(ga.search(customer_id=cid, query=(
        "SELECT asset.id, asset.name, asset.type, asset.image_asset.full_size.width_pixels, "
        f"asset.image_asset.full_size.height_pixels FROM asset WHERE asset.id = {int(ad['logo_asset_id'])}")))
    if not rows or E.AssetTypeEnum.AssetType.Name(rows[0].asset.type_) != "IMAGE":
        raise SystemExit(f"логотип {ad['logo_asset_id']}: IMAGE-ассет не найден")
    s = rows[0].asset.image_asset.full_size
    print(f"логотип {ad['logo_asset_id']}: {s.width_pixels}x{s.height_pixels}")
    cta = ad.get("call_to_action")
    if cta and is_todo(ad.get("call_to_action_asset_id")):
        same = [(r.asset.id, r.asset.name) for r in ga.search(customer_id=cid, query=(
            "SELECT asset.id, asset.name, asset.call_to_action_asset.call_to_action FROM asset WHERE asset.type = CALL_TO_ACTION"))
            if E.CallToActionTypeEnum.CallToActionType.Name(r.asset.call_to_action_asset.call_to_action) == cta]
        print(f"существующих ассетов кнопки {cta}: {len(same)}" +
              (f" {same} - Google может привязать старый вместо нового (П-055)" if same else " - будет создан новый"))


def goals_command(cfg, cid, campaign_id, execute):
    goals = cfg.get("goals") or {}
    cmd = ["gads_set_campaign_goals.py", "--customer-id", cid, "--campaign-id", str(campaign_id)]
    if goals.get("off"):
        cmd += ["--off", *goals["off"]]
    if goals.get("on"):
        cmd += ["--on", *goals["on"]]
    if cfg.get("snapshot_dir"):
        d = Path(cfg["snapshot_dir"])
        d = d if d.is_absolute() else HERE.parent / d
        cmd += ["--snapshot-dir", str(d)]
    if execute:
        cmd.append("--execute")
    return cmd


# ---------------------------------------------------------------- чтение обратно

def node_dimension(E, case_value):
    """(ключ измерения как в read_feed, значение или '' для «всё остальное»)."""
    d = case_value.WhichOneof("dimension")
    if not d:
        return None, ""
    x = getattr(case_value, d)
    if d == "product_type":
        level = E.ProductTypeLevelEnum.ProductTypeLevel.Name(x.level).replace("LEVEL", "")
        return f"product_type:{level}", x.value
    if d == "product_custom_attribute":
        idx = E.ProductCustomAttributeIndexEnum.ProductCustomAttributeIndex.Name(x.index).replace("INDEX", "")
        return f"product_custom_attribute:{idx}", x.value
    if d == "product_condition":
        v = E.ProductConditionEnum.ProductCondition.Name(x.condition)
        return d, "" if v in ("UNSPECIFIED", "UNKNOWN") else v
    if d in ("product_item_id", "product_brand"):
        return d, x.value
    return f"?{d}", "?"


def tree_includes(nodes, product):
    """True/False - показывается ли товар по дереву; None - посчитать не умею."""
    roots = [n for n in nodes if not n["parent"]]
    if len(roots) != 1:
        return None
    node = roots[0]
    while node["type"] == "SUBDIVISION":
        kids = [n for n in nodes if n["parent"] == node["rn"]]
        keys = {n["key"] for n in kids if n["key"]}
        if any(k.startswith("?") for k in keys) or len(keys) > 1:
            return None
        key = next(iter(keys), None)
        match = [n for n in kids if n["value"] and key and str(product.get(key, "")).lower() == n["value"].lower()]
        rest = [n for n in kids if not n["value"]]
        if not match and not rest:
            return None
        node = (match or rest)[0]
    return not node["negative"]


def read_back(client, ga, cid, campaign_id, cfg):
    from gads_set_campaign_goals import read_goals, read_level
    E = client.enums
    print(f"\n=== Чтение из аккаунта: кампания {campaign_id} ===")
    rows = list(ga.search(customer_id=cid, query=(
        "SELECT campaign.id, campaign.name, campaign.status, campaign.primary_status, campaign.advertising_channel_type, "
        "campaign.bidding_strategy_type, campaign.target_cpa.target_cpa_micros, campaign.maximize_conversions.target_cpa_micros, "
        "campaign.shopping_setting.merchant_id, campaign.shopping_setting.feed_label, "
        "campaign.geo_target_type_setting.positive_geo_target_type, campaign.geo_target_type_setting.negative_geo_target_type, "
        "campaign.tracking_url_template, campaign.final_url_suffix, campaign_budget.amount_micros, "
        f"campaign_budget.explicitly_shared FROM campaign WHERE campaign.id = {campaign_id}")))
    if not rows:
        raise SystemExit(f"кампания {campaign_id} не найдена")
    r = rows[0]
    c = r.campaign
    merchant, feed_label = c.shopping_setting.merchant_id, c.shopping_setting.feed_label
    print(f"кампания: {c.name} | {E.CampaignStatusEnum.CampaignStatus.Name(c.status)} | primary "
          f"{E.CampaignPrimaryStatusEnum.CampaignPrimaryStatus.Name(c.primary_status)} | "
          f"{E.AdvertisingChannelTypeEnum.AdvertisingChannelType.Name(c.advertising_channel_type)}")
    print(f"бюджет в день: {r.campaign_budget.amount_micros / 1e6:g} (общий: {r.campaign_budget.explicitly_shared})")
    print(f"стратегия: {E.BiddingStrategyTypeEnum.BiddingStrategyType.Name(c.bidding_strategy_type)} | "
          f"tCPA {(c.target_cpa.target_cpa_micros or c.maximize_conversions.target_cpa_micros) / 1e6:g}")
    print(f"Merchant Center: {merchant or 'НЕТ'} | feed_label: {feed_label or 'не задан'}")
    print(f"гео-режим: {E.PositiveGeoTargetTypeEnum.PositiveGeoTargetType.Name(c.geo_target_type_setting.positive_geo_target_type)} / "
          f"исключения {E.NegativeGeoTargetTypeEnum.NegativeGeoTargetType.Name(c.geo_target_type_setting.negative_geo_target_type)}")
    print(f"шаблон отслеживания: {c.tracking_url_template or '-'}")
    print(f"суффикс URL: {c.final_url_suffix or '-'}")

    loc, lang, sched, other = [], [], [], Counter()
    for x in ga.search(customer_id=cid, query=(
            "SELECT campaign_criterion.type, campaign_criterion.negative, campaign_criterion.location.geo_target_constant, "
            "campaign_criterion.language.language_constant, campaign_criterion.ad_schedule.day_of_week, "
            "campaign_criterion.ad_schedule.start_hour, campaign_criterion.ad_schedule.start_minute, "
            "campaign_criterion.ad_schedule.end_hour, campaign_criterion.ad_schedule.end_minute FROM campaign_criterion "
            f"WHERE campaign.id = {campaign_id} AND campaign_criterion.status != 'REMOVED'")):
        k = x.campaign_criterion
        t = E.CriterionTypeEnum.CriterionType.Name(k.type_)
        if t == "LOCATION":
            loc.append(("-" if k.negative else "") + k.location.geo_target_constant.split("/")[-1])
        elif t == "LANGUAGE":
            lang.append(k.language.language_constant.split("/")[-1])
        elif t == "AD_SCHEDULE":
            s = k.ad_schedule
            sm = E.MinuteOfHourEnum.MinuteOfHour.Name(s.start_minute)
            em = E.MinuteOfHourEnum.MinuteOfHour.Name(s.end_minute)
            sched.append(f"{E.DayOfWeekEnum.DayOfWeek.Name(s.day_of_week)[:3]} {s.start_hour}:{MIN_NUM.get(sm, 0):02d}-"
                         f"{s.end_hour}:{MIN_NUM.get(em, 0):02d}")
        else:
            other[t] += 1
    print(f"гео: {loc} | языки: {lang}")
    print(f"расписание: {sched or 'без расписания'}" + (f" | прочие критерии кампании: {dict(other)}" if other else ""))

    groups = {}
    sc = "ad_group.demand_gen_ad_group_settings.channel_controls.selected_channels."
    for x in ga.search(customer_id=cid, query=(
            "SELECT ad_group.id, ad_group.name, ad_group.status, ad_group.optimized_targeting_enabled, "
            + ", ".join(sc + k for k in CHANNEL_KEYS) +
            f" FROM ad_group WHERE campaign.id = {campaign_id} AND ad_group.status != 'REMOVED'")):
        g = x.ad_group
        groups[g.id] = g.name
        s = g.demand_gen_ad_group_settings.channel_controls.selected_channels
        print(f"группа {g.id} | {g.name} | {E.AdGroupStatusEnum.AdGroupStatus.Name(g.status)} | "
              f"опт.таргетинг {g.optimized_targeting_enabled}")
        print(f"  каналы вкл: {[k for k in CHANNEL_KEYS if getattr(s, k)]}; выкл: {[k for k in CHANNEL_KEYS if not getattr(s, k)]}; "
              "Maps через API не читается")

    # --- дерево товаров
    trees = {gid: [] for gid in groups}
    lg = "ad_group_criterion.listing_group."
    cv = lg + "case_value."
    for x in ga.search(customer_id=cid, query=(
            "SELECT ad_group.id, ad_group_criterion.resource_name, ad_group_criterion.negative, "
            f"{lg}type, {lg}parent_ad_group_criterion, {cv}product_type.level, {cv}product_type.value, {cv}product_item_id.value, "
            f"{cv}product_brand.value, {cv}product_custom_attribute.index, {cv}product_custom_attribute.value, "
            f"{cv}product_condition.condition FROM ad_group_criterion WHERE campaign.id = {campaign_id} "
            "AND ad_group_criterion.type = LISTING_GROUP AND ad_group_criterion.status != 'REMOVED' AND ad_group.status != 'REMOVED'")):
        k = x.ad_group_criterion
        key, value = node_dimension(E, k.listing_group.case_value)
        trees.setdefault(x.ad_group.id, []).append({
            "rn": k.resource_name, "parent": k.listing_group.parent_ad_group_criterion, "negative": k.negative,
            "type": E.ListingGroupTypeEnum.ListingGroupType.Name(k.listing_group.type_), "key": key, "value": value})
    pf = dict((cfg or {}).get("product_filter") or {})
    if pf.get("select") is not None and merchant:
        pf["values"] = list(select_products(read_feed(ga, E, cid, merchant, feed_label or None), pf["select"]))
        print(f"правило отбора из конфига сейчас даёт товаров: {len(pf['values'])}")
    for gid, nodes in trees.items():
        print(f"дерево товаров группы {gid}: узлов {len(nodes)}")
        if not nodes:
            print("  ВНИМАНИЕ: ФИЛЬТРА НЕТ - в группе все товары фида" if merchant else "  фильтра нет (у кампании нет Merchant Center)")
            continue
        shown = sorted(nodes, key=lambda n: (bool(n["parent"]), n["negative"] or bool(n["value"]) is False, n["value"]))
        included = [n for n in shown if n["parent"] and n["value"] and not n["negative"]]
        if len(included) > 10:
            print(f"  включённых значений {len(included)} (первые 5: {[n['value'] for n in included[:5]]})")
            shown = [n for n in shown if n not in included]
        for n in shown:
            what = "корень" if not n["parent"] else f"{n['key'] or '?'} = {n['value'] or '(всё остальное)'}"
            state = "" if n["type"] == "SUBDIVISION" else (" | ИСКЛЮЧЕНО" if n["negative"] else " | включено")
            print(f"  {n['type']:11s} {what}{state}")
        if pf.get("values"):
            inc = sorted(n["value"].lower() for n in nodes if n["type"] == "UNIT" and not n["negative"] and n["value"])
            rest_excluded = any(n["parent"] and not n["value"] and n["negative"] for n in nodes)
            open_units = [n for n in nodes if n["type"] == "UNIT" and not n["negative"] and not n["value"]]
            keys = {n["key"] for n in nodes if n["parent"] and n["key"]}
            ok = (inc == sorted(str(v).strip().lower() for v in pf["values"]) and rest_excluded and not open_units
                  and keys <= {filter_key(pf)})
            print(f"  сверка с конфигом: {'СОВПАДАЕТ' if ok else 'НЕ СОВПАДАЕТ - проверить до включения'}")
            want = {str(v).strip().lower() for v in pf["values"]}
            if not ok and want != set(inc):
                print(f"    есть в конфиге, нет в дереве: {len(want - set(inc))} {sorted(want - set(inc))[:10]}; "
                      f"есть в дереве, нет в конфиге: {len(set(inc) - want)} {sorted(set(inc) - want)[:10]}")

    # --- объявления
    p = "ad_group_ad.ad.demand_gen_product_ad."
    n_ads = 0
    for x in ga.search(customer_id=cid, query=(
            "SELECT ad_group.id, ad_group_ad.ad.id, ad_group_ad.ad.name, ad_group_ad.ad.type, ad_group_ad.status, "
            "ad_group_ad.ad.final_urls, ad_group_ad.ad.tracking_url_template, ad_group_ad.policy_summary.approval_status, "
            f"ad_group_ad.policy_summary.review_status, {p}headline, {p}description, {p}business_name, {p}logo_image, "
            f"{p}breadcrumb1, {p}breadcrumb2, {p}call_to_action FROM ad_group_ad "
            f"WHERE campaign.id = {campaign_id} AND ad_group_ad.status != 'REMOVED'")):
        n_ads += 1
        a = x.ad_group_ad
        d = a.ad.demand_gen_product_ad
        print(f"объявление {a.ad.id} (группа {x.ad_group.id}) | {a.ad.name} | {E.AdTypeEnum.AdType.Name(a.ad.type_)} | "
              f"{E.AdGroupAdStatusEnum.AdGroupAdStatus.Name(a.status)} | "
              f"{E.PolicyApprovalStatusEnum.PolicyApprovalStatus.Name(a.policy_summary.approval_status)} / "
              f"{E.PolicyReviewStatusEnum.PolicyReviewStatus.Name(a.policy_summary.review_status)}")
        print(f"  URL {list(a.ad.final_urls)} | шаблон на объявлении: {a.ad.tracking_url_template or '-'}")
        if d.headline.text:
            print(f"  заголовок «{d.headline.text}» | описание «{d.description.text}» | бизнес «{d.business_name.text}» | "
                  f"путь {d.breadcrumb1}/{d.breadcrumb2}")
            print(f"  логотип {d.logo_image.asset.split('/')[-1]}")
            if d.call_to_action.asset:
                aid = d.call_to_action.asset.split("/")[-1]
                for y in ga.search(customer_id=cid, query=(
                        f"SELECT asset.name, asset.call_to_action_asset.call_to_action FROM asset WHERE asset.id = {aid}")):
                    print(f"  кнопка: ассет {aid} «{y.asset.name}» "
                          f"{E.CallToActionTypeEnum.CallToActionType.Name(y.asset.call_to_action_asset.call_to_action)}")
    print("объявлений:", n_ads)

    # --- аудитория
    n_aud = 0
    for x in ga.search(customer_id=cid, query=(
            "SELECT ad_group.id, ad_group_criterion.audience.audience FROM ad_group_criterion "
            f"WHERE campaign.id = {campaign_id} AND ad_group_criterion.type = AUDIENCE AND ad_group_criterion.status != 'REMOVED'")):
        rn = x.ad_group_criterion.audience.audience
        for y in ga.search(customer_id=cid, query=(
                "SELECT audience.id, audience.name, audience.dimensions, audience.exclusion_dimension FROM audience "
                f"WHERE audience.resource_name = '{rn}'")):
            n_aud += 1
            segs = [s for d in y.audience.dimensions for s in d.audience_segments.segments]
            inc = ([s.user_list.user_list.split("/")[-1] for s in segs if s.user_list.user_list]
                   + ["custom " + s.custom_audience.custom_audience.split("/")[-1] for s in segs if s.custom_audience.custom_audience]
                   + ["interest " + s.user_interest.user_interest_category.split("/")[-1] for s in segs
                      if s.user_interest.user_interest_category])
            exc = [e.user_list.user_list.split("/")[-1] for e in y.audience.exclusion_dimension.exclusions if e.user_list.user_list]
            print(f"Audience {y.audience.id} (группа {x.ad_group.id}) | {y.audience.name} | включено {inc} | исключено {exc}")
    if not n_aud:
        print("Audience: не подключена")

    # --- цели
    _, level = read_level(client, ga, cid, campaign_id)
    print(f"цели: уровень {level}")
    for g in read_goals(client, ga, cid, campaign_id):
        print(f"  {g['category']}:{g['origin']} biddable={g['biddable']}")
    goals = (cfg or {}).get("goals") or {}
    if goals:
        cur = {f"{g['category']}:{g['origin']}": g["biddable"] for g in read_goals(client, ga, cid, campaign_id)}
        bad = [k for k in goals.get("on") or [] if cur.get(k) is not True] + [k for k in goals.get("off") or [] if cur.get(k) is not False]
        print(f"  сверка с конфигом: {'СОВПАДАЕТ' if not bad and level == 'CAMPAIGN' else f'НЕ СОВПАДАЕТ: уровень {level}, цели {bad}'}")

    # --- товары под фильтром (расчёт по прочитанному дереву, а не по конфигу)
    if merchant:
        feed = read_feed(ga, E, cid, merchant, feed_label or None)
        for gid, nodes in trees.items():
            print(f"\nсчёт товаров по дереву группы {gid}:")
            print_coverage(feed, (lambda pr, ns=nodes: tree_includes(ns, pr)) if nodes else (lambda pr: True))
    else:
        print("\nсчёт товаров: у кампании нет Merchant Center")


# ---------------------------------------------------------------- main

def print_errors(ex):
    for err in ex.failure.errors[:20]:
        loc = " > ".join(e.field_name + (f"[{e.index}]" if e.HasField("index") else "") for e in err.location.field_path_elements)
        print(f"  - {err.message} [{loc}]")


def main():
    ap = argparse.ArgumentParser(description="Demand Gen «только товары из Merchant Center»: кампания на паузе, запись только с --execute")
    ap.add_argument("--config", required=True, help="YAML-конфиг (ключи в шапке скрипта)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true", help="Реально создать объекты. Без флага - validate_only")
    mode.add_argument("--read-back", metavar="CAMPAIGN_ID", type=int, help="только прочитать кампанию из аккаунта")
    args = ap.parse_args()

    config_path = Path(args.config).resolve()
    cfg = read_config(config_path)
    if is_todo(cfg.get("customer_id")):
        raise SystemExit("в конфиге нет customer_id")
    cid = str(cfg["customer_id"]).replace("-", "").strip()
    if not args.read_back:
        validate_config(cfg)

    from google.ads.googleads.client import GoogleAdsClient
    from google.ads.googleads.errors import GoogleAdsException
    from gads_stats import GOOGLE_ADS_YAML
    from gads_quota_ledger import record_mutate, wrap_ga

    client = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    ga = wrap_ga(client.get_service("GoogleAdsService"), SCRIPT)
    E = client.enums
    try:
        if args.read_back:
            read_back(client, ga, cid, args.read_back, cfg)
            return
        print_plan(cfg, cid)
        exist = find_campaign(client, cid, cfg["campaign_name"])
        if exist:
            print("\nБыло: кампания с таким именем уже есть:", exist)
            raise SystemExit("остановлено: дубль не создаю (для чтения - --read-back <id>)")
        print(f"\nБыло: кампании «{cfg['campaign_name']}» нет (проверено по аккаунту)")
        feed = read_feed(ga, E, cid, cfg["merchant_id"], cfg.get("feed_label"))
        if not feed:
            raise SystemExit(f"в shopping_product нет товаров merchant {cfg['merchant_id']} (feed_label {cfg.get('feed_label')}) - "
                             "проверить связь Merchant Center с аккаунтом; кампания не создаётся")
        resolve_filter(feed, cfg, config_path.parent)
        config_filter_check(feed, cfg["product_filter"])
        check_assets(ga, E, cid, cfg)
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
        print("ОШИБКА от Google Ads" + (" (запрос атомарный: ничего не создано)" if not args.read_back else "") + ":")
        print_errors(ex)
        raise SystemExit(1)

    if not args.execute:
        print("Проверка пройдена. НИЧЕГО не создано (validate_only).")
        print("Не проверяется в этом режиме: шаг 2 (цели) - кампании ещё нет; модерация; показ.")
        return

    campaign_id = None
    for r in response.mutate_operation_responses:
        kind = r.WhichOneof("response")
        rn = getattr(r, kind).resource_name
        print(" ", kind, rn)
        if kind == "campaign_result":
            campaign_id = rn.split("/")[-1]
    print(f"Создано на ПАУЗЕ: кампания {campaign_id}")

    goals = cfg.get("goals") or {}
    if goals.get("on") or goals.get("off"):
        cmd = goals_command(cfg, cid, campaign_id, execute=True)
        print("\n=== Шаг 2: цели кампании ===", flush=True)
        if subprocess.run([sys.executable, *cmd], cwd=HERE).returncode != 0:
            print("ШАГ 2 НЕ ВЫПОЛНЕН: кампания на паузе, цели не выставлены. Повтор:")
            print("  python " + subprocess.list2cmdline(cmd))
    read_back(client, ga, cid, int(campaign_id), cfg)


if __name__ == "__main__":
    main()
