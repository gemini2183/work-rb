#!/usr/bin/env python
# coding: utf-8
"""Убирает параметры roistat* из всех URL-полей Google Ads. ЗАПИСЬ только с --execute (по умолчанию validate_only).

Зачем: Roistat не используется. final_url_suffix с roistat на нижнем уровне (объявление) ЗАМЕНЯЕТ суффикс кампании с UTM,
и звонки приходят в Ringostat с кампанией auto (П-067, ProfiMet 2026-11-30). Первая версия (2026-10-09) правила только final_urls.

Что читает: customer, campaign, ad_group, ad_group_ad (объявление), ad_group_criterion (ключи и прочие критерии), asset
(сайтлинки и остальные, плюс привязки customer/campaign/ad_group/asset_group и карточки Demand Gen), asset_group (PMax),
smart_campaign_setting. Поля: final_urls, final_mobile_urls, final_url_suffix, tracking_url_template, url_custom_parameters,
final_app_urls, url_collections, URL внутри ассетов. Отдельный контроль по факту показов: expanded_landing_page_view.
У привязок (customer_asset, campaign_asset, ad_group_asset, asset_group_asset) и campaign_criterion своих URL-полей отслеживания
в API нет. Ссылки фида Merchant Center через Google Ads API не читаются.

Отбор кампаний: не REMOVED и (показы с --since ИЛИ ENABLED ИЛИ дата начала >= --since ИЛИ создана по истории изменений, до 29
дней). --campaign (id или точное имя, повторяемый) сужает; тогда уровень аккаунта не меняется.

Правила: убираются только параметры, имя которых начинается с roistat; остальное и порядок сохраняются. Пустой суффикс
очищается. Шаблон, свёдшийся к {lpurl}, очищается (помечен отдельно). Редирект на Roistat, нестандартный шаблон, custom
parameter, url_collections, URL приложений, цены и прочие URL ассетов - «требует решения», не правятся.

Режимы:
  (без флага)          validate_only: Google проверяет операции, ничего не меняется; отчёт и план.
  --execute            снимок «до» -> запись -> чтение обратно «было -> стало». Операции, после которых рабочие UTM пропадут
                       (были в порядке, станут нет), НЕ пишутся без --allow-utm-loss.
  --restore <json>     откат по снимку (тоже validate_only; запись с --execute). Объект, изменённый после записи, пропускается
                       (перебить: --force-restore).
Для записи по частям: --levels ad campaign ..., --only-id <id объекта> (повторяемый).

ВНИМАНИЕ (документация Google, Upgraded URLs / Supported entities, на практике не проверено): изменение URL-полей у
объявления, ключа и ассета отправляет их на проверку с ОСТАНОВКОЙ показов до окончания; у аккаунта, кампании и группы показы
продолжаются. https://developers.google.com/google-ads/api/docs/ads/upgraded-urls/supported-entities

Примеры (запускать из папки Скрипты):
    python gads_strip_roistat.py --customer-id 7552781705 --client-folder ProfiMet --out-dir ../Работы/2026-11-30_roistat_суффиксы/файлы
    python gads_strip_roistat.py --customer-id 8826134558 --client-folder EkspertAgro --since 2026-09-01
    ... --execute --levels ad --only-id 123456789012
    ... --restore ../Клиенты/<Имя>/Статистика/snapshot_before_strip_roistat_<время>.json [--execute]

Пишет: Статистика/strip_roistat_plan_<время>.json (без записи) или snapshot_before_strip_roistat_<время>.json (перед записью);
в --out-dir (по умолчанию Статистика/): <метка>_объекты.csv, _отсечённые_кампании.csv, _UTM_после.csv,
_перекрытия_без_roistat.csv, _секция_плана.md. Создан 2026-10-09, переписан 2026-11-30.
"""
import argparse
import csv
import json
import re
import sys
from collections import OrderedDict, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote, urlsplit

from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException
from google.protobuf import field_mask_pb2

from _config import client_stats_dir
from gads_quota_ledger import record_mutate, wrap_ga
from gads_stats import GOOGLE_ADS_YAML

SCRIPT = "gads_strip_roistat"
NEEDLE = "roistat"
UTM3 = ("utm_source", "utm_medium", "utm_campaign")
# developers.google.com/google-ads/api/docs/ads/ad-types, колонка Mutable = нет (прочитано 2026-11-30)
IMMUTABLE_AD_TYPES = {"CALL_AD", "EXPANDED_DYNAMIC_SEARCH_AD", "EXPANDED_TEXT_AD", "HOTEL_AD", "IMAGE_AD",
                      "LEGACY_APP_INSTALL_AD", "LEGACY_RESPONSIVE_DISPLAY_AD", "SHOPPING_PRODUCT_AD", "SHOPPING_SMART_AD",
                      "TEXT_AD", "TRAVEL_AD", "VIDEO_AD"}
LEVELS = ["customer", "campaign", "ad_group", "asset", "criterion", "ad", "asset_group", "smart_campaign_setting"]
LEVEL_RU = {"customer": "аккаунт", "campaign": "кампания", "ad_group": "группа", "ad": "объявление",
            "criterion": "ключ/критерий", "asset": "ассет", "asset_group": "группа объектов PMax",
            "smart_campaign_setting": "настройка Smart"}
# уровень -> (сервис, метод, тип запроса, тип операции, есть ли partial_failure)
MUTATE = {
    "customer": ("CustomerService", "mutate_customer", "MutateCustomerRequest", "CustomerOperation", False),
    "campaign": ("CampaignService", "mutate_campaigns", "MutateCampaignsRequest", "CampaignOperation", True),
    "ad_group": ("AdGroupService", "mutate_ad_groups", "MutateAdGroupsRequest", "AdGroupOperation", True),
    "asset": ("AssetService", "mutate_assets", "MutateAssetsRequest", "AssetOperation", True),
    "criterion": ("AdGroupCriterionService", "mutate_ad_group_criteria", "MutateAdGroupCriteriaRequest",
                  "AdGroupCriterionOperation", True),
    "ad": ("AdService", "mutate_ads", "MutateAdsRequest", "AdOperation", True),
    "asset_group": ("AssetGroupService", "mutate_asset_groups", "MutateAssetGroupsRequest", "AssetGroupOperation", False),
}
STR_FIELDS = ("final_url_suffix", "tracking_url_template")
LIST_FIELDS = ("final_urls", "final_mobile_urls")


# ---------------------------------------------------------------- очистка значений

def has_needle(value):
    return NEEDLE in json.dumps(value, ensure_ascii=False).lower()


def split_top(text, sep):
    """Делит строку по sep только вне фигурных скобок (ValueTrack {ifmobile:a&b} не рвётся)."""
    parts, depth, cur = [], 0, ""
    for ch in text:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(depth - 1, 0)
        if ch == sep and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return parts


def is_roistat_param(segment):
    return unquote(segment.split("=", 1)[0]).strip().lstrip("?").lower().startswith(NEEDLE)


def clean_query(query):
    segs = split_top(query, "&")
    kept = [s for s in segs if not is_roistat_param(s)]
    return "&".join(kept) if any(s for s in kept) else ""


def host_of(url):
    try:
        return (urlsplit(url).netloc or "").lower()
    except ValueError:
        return ""


def clean_suffix(value):
    """-> (новое значение, причина «требует решения» или None, пометка)"""
    new = clean_query(value)
    if NEEDLE in new.lower():
        return value, "roistat остаётся вне параметров roistat* (внутри значения другого параметра или условия)", ""
    return new, None, "суффикс пуст - поле очищается" if not new else ""


def clean_url(url):
    if NEEDLE not in url.lower():
        return url, None, ""
    if NEEDLE in host_of(url):
        return url, "адрес на домене Roistat (редирект)", ""
    base, hsh, frag = url.partition("#")
    parts = split_top(base, "?")
    if len(parts) == 1:
        return url, "roistat не в параметрах запроса (путь или якорь)", ""
    path, query = parts[0], "?".join(parts[1:])
    query = clean_query(query)
    new = path + ("?" + query if query else "") + hsh + frag
    if NEEDLE in new.lower():
        return url, "roistat остаётся в пути, якоре или значении другого параметра", ""
    return new, None, ""


def clean_template(tpl):
    if NEEDLE in host_of(tpl):
        return tpl, "шаблон - редирект на домен Roistat", ""
    m = re.match(r"^(\{lpurl\})([?&])(.*)$", tpl, re.I | re.S)
    if not m:
        return tpl, "нестандартный шаблон (не вида {lpurl}?параметры)", ""
    prefix, sep, query = m.groups()
    query = clean_query(query)
    new = prefix + (sep + query if query else "")
    if NEEDLE in new.lower():
        return tpl, "после очистки roistat остаётся в шаблоне", ""
    if new.lower() == "{lpurl}":
        return "", None, "шаблон свёлся к {lpurl} - очистить"
    return new, None, ""


def clean_field(field, value):
    if field == "final_url_suffix":
        return clean_suffix(value)
    if field == "tracking_url_template":
        return clean_template(value)
    if field in LIST_FIELDS:
        out, notes = [], []
        for u in value:
            new, why, _ = clean_url(u)
            if why:
                return value, why, ""
            out.append(new)
        return out, None, ""
    why = {"url_custom_parameters": "custom parameter с roistat",
           "url_collections": "url_collections: дополнительные URL объявления",
           "final_app_urls": "URL приложения"}.get(field, "поле ассета, которое скрипт не правит автоматически")
    return value, why, ""


# ---------------------------------------------------------------- UTM и наследование

def utm_pairs(value):
    """utm_* из URL, суффикса или шаблона, без декодирования."""
    out = []
    if not value:
        return out
    s = value.split("#", 1)[0]
    parts = split_top(s, "?")
    if len(parts) > 1:
        s = "&".join(parts[1:])
    for seg in split_top(s, "&"):
        k, eq, v = seg.partition("=")
        if eq and k.lower().startswith("utm_"):
            out.append((k.lower(), v))
    return out


def resolve(chain, field):
    """chain: [(название уровня, поля)] снизу вверх. Нижний непустой побеждает (docs: serving-url-rules)."""
    for name, fields in chain:
        if fields and fields.get(field):
            return name, fields[field]
    return "нигде", ""


def utm_verdict(urls, suffix, template, camp, campaigns, expected):
    """-> (ok, текст, значения utm). Основа - то, что идёт в адрес страницы: final_url + действующий суффикс."""
    problems, shown = [], OrderedDict()
    for url in (urls or [""]):
        vals = defaultdict(list)
        for k, v in utm_pairs(url) + utm_pairs(suffix):
            vals[k].append(v)
        missing = [k for k in UTM3 if not any(vals.get(k, []))]
        if missing:
            problems.append("нет " + ", ".join(missing))
        for k in UTM3:
            uniq = list(OrderedDict.fromkeys(vals.get(k, [])))
            if len(uniq) > 1:
                problems.append(f"{k} задан дважды по-разному: {' / '.join(uniq)}")
            for v in uniq:
                shown.setdefault(k, OrderedDict())[v] = 1
        for v in OrderedDict.fromkeys(vals.get("utm_campaign", [])):
            dec = unquote(v).strip().lower()
            for num in re.findall(r"\d{8,}", dec):
                if camp and num != str(camp["id"]):
                    other = campaigns.get(int(num))
                    problems.append(f"utm_campaign={v}: id {'чужой кампании «' + other['name'] + '»' if other else 'не этой кампании'}")
            for other in campaigns.values():
                if camp and other["id"] != camp["id"] and dec == other["name"].strip().lower():
                    problems.append(f"utm_campaign={v}: имя чужой кампании")
            if expected and v not in expected:
                problems.append(f"utm_campaign={v} не как в суффиксе кампании ({' / '.join(expected)})")
    problems = list(OrderedDict.fromkeys(problems))
    values = " ".join(f"{k}={'/'.join(v)}" for k, v in shown.items())
    if problems:
        text = "; ".join(problems)
        if any(k == "utm_campaign" for k, _ in utm_pairs(template)):
            text += " (utm есть в действующем шаблоне; смотреть факт показов)"
            if any("#" in u for u in (urls or [])):
                text += " (в final_url есть якорь #: параметры шаблона могут оказаться после якоря)"
        return False, text, values
    return True, "в порядке", values


# ---------------------------------------------------------------- чтение

def ename(value):
    name = getattr(value, "name", None)
    if name is None:   # без proto-plus статусы приходят числами и отбор молча ломается
        raise SystemExit("перечисление пришло числом: нужен client.use_proto_plus = True")
    return name


def cparams(seq):
    return [[p.key, p.value] for p in seq]


class Account:
    def __init__(self, client, cid, since, only_campaigns):
        self.client, self.cid, self.since = client, cid, since
        self.only = only_campaigns
        self.ga = wrap_ga(client.get_service("GoogleAdsService"), SCRIPT)
        self.queries = 0
        self.warnings = []
        self.read_counts = OrderedDict()
        self.objects = OrderedDict()   # resource -> объект
        self.read_at = datetime.now()

    def q(self, query):
        self.queries += 1
        return self.ga.search(customer_id=self.cid, query=query)

    def add(self, level, resource, oid, fields, **kw):
        obj = {"level": level, "resource": resource, "id": oid, "fields": fields, "campaign_id": None, "ad_group_id": None,
               "name": "", "type": "", "status": "", "enabled": False, "in_scope": True, "links": [], "notes": [],
               "immutable": ""}
        obj.update(kw)
        self.objects[resource] = obj
        return obj

    def load_campaigns(self):
        self.campaigns = OrderedDict()
        for r in self.q("SELECT campaign.id, campaign.name, campaign.status, campaign.resource_name, "
                        "campaign.advertising_channel_type, campaign.start_date_time, campaign.tracking_url_template, "
                        "campaign.final_url_suffix, campaign.url_custom_parameters FROM campaign ORDER BY campaign.id"):
            c = r.campaign
            self.campaigns[c.id] = {
                "id": c.id, "name": c.name, "status": ename(c.status), "type": ename(c.advertising_channel_type),
                "start": c.start_date_time[:10], "resource": c.resource_name, "reasons": [], "in_scope": False,
                "fields": {"tracking_url_template": c.tracking_url_template, "final_url_suffix": c.final_url_suffix,
                           "url_custom_parameters": cparams(c.url_custom_parameters)}}
        today = date.today().isoformat()
        impr = defaultdict(int)
        for r in self.q("SELECT campaign.id, metrics.impressions FROM campaign "
                        f"WHERE segments.date BETWEEN '{self.since}' AND '{today}' AND metrics.impressions > 0"):
            impr[r.campaign.id] += r.metrics.impressions
        created = set()
        hist_from = max(date.fromisoformat(self.since), date.today() - timedelta(days=29)).isoformat()
        try:
            for r in self.q("SELECT change_event.change_date_time, change_event.campaign FROM change_event "
                            f"WHERE change_event.change_date_time >= '{hist_from}' "
                            f"AND change_event.change_date_time <= '{(date.today() + timedelta(days=1)).isoformat()}' "
                            "AND change_event.change_resource_type = 'CAMPAIGN' "
                            "AND change_event.resource_change_operation = 'CREATE' LIMIT 10000"):
                created.add(int(r.change_event.campaign.rsplit("/", 1)[-1]))
        except GoogleAdsException as ex:
            self.warnings.append("история изменений (создание кампаний) не прочитана: " + ex.failure.errors[0].message)
        for c in self.campaigns.values():
            c["impressions"] = impr.get(c["id"], 0)
            if c["status"] == "REMOVED":
                continue
            if c["impressions"]:
                c["reasons"].append("показы")
            if c["status"] == "ENABLED":
                c["reasons"].append("ENABLED")
            if c["start"] and c["start"] >= self.since:
                c["reasons"].append("дата начала")
            if c["id"] in created:
                c["reasons"].append("создана (история изменений)")
            c["in_scope"] = bool(c["reasons"])
        if self.only:
            wanted = {str(x).strip().lower() for x in self.only}
            matched = set()
            for c in self.campaigns.values():
                hit = {w for w in wanted if w in (str(c["id"]), c["name"].strip().lower())}
                matched |= hit
                if c["in_scope"] and not hit:
                    c["in_scope"] = False
                    c["reasons"].append("отсечена --campaign")
            if wanted - matched:
                raise SystemExit(f"--campaign: не найдены {sorted(wanted - matched)}")
        self.scope = [c for c in self.campaigns.values() if c["in_scope"]]
        for c in self.scope:
            self.add("campaign", c["resource"], c["id"], c["fields"], campaign_id=c["id"], name=c["name"], type=c["type"],
                     status=c["status"], enabled=c["status"] == "ENABLED")

    def load(self):
        r = next(iter(self.q("SELECT customer.resource_name, customer.id, customer.descriptive_name, customer.currency_code, "
                             "customer.auto_tagging_enabled, customer.tracking_url_template, customer.final_url_suffix "
                             "FROM customer"))).customer
        self.customer = {"name": r.descriptive_name, "currency": r.currency_code, "autotag": r.auto_tagging_enabled,
                         "resource": r.resource_name,
                         "fields": {"tracking_url_template": r.tracking_url_template, "final_url_suffix": r.final_url_suffix}}
        self.load_campaigns()
        self.add("customer", r.resource_name, r.id, self.customer["fields"], name=r.descriptive_name, status="-",
                 enabled=any(c["status"] == "ENABLED" for c in self.campaigns.values()))
        self.groups, self.ads = {}, []
        self.ad_refs = defaultdict(list)   # asset resource -> [(campaign_id, ad_group_id, включено)]
        if self.scope:
            ids = ", ".join(str(c["id"]) for c in self.scope)
            self.load_children(ids)
        self.load_assets()
        self.load_landing_control()

    def load_children(self, ids):
        n = 0
        for r in self.q("SELECT campaign.id, ad_group.id, ad_group.name, ad_group.status, ad_group.resource_name, "
                        "ad_group.tracking_url_template, ad_group.final_url_suffix, ad_group.url_custom_parameters "
                        f"FROM ad_group WHERE campaign.id IN ({ids}) AND ad_group.status != 'REMOVED'"):
            g, c = r.ad_group, self.campaigns[r.campaign.id]
            st = ename(g.status)
            self.groups[g.id] = self.add(
                "ad_group", g.resource_name, g.id,
                {"tracking_url_template": g.tracking_url_template, "final_url_suffix": g.final_url_suffix,
                 "url_custom_parameters": cparams(g.url_custom_parameters)},
                campaign_id=c["id"], ad_group_id=g.id, name=g.name, status=st,
                enabled=st == "ENABLED" and c["status"] == "ENABLED")
            n += 1
        self.read_counts["ad_group"] = n
        n = 0
        for r in self.q("SELECT campaign.id, ad_group.id, ad_group.status, ad_group_ad.status, ad_group_ad.ad.id, "
                        "ad_group_ad.ad.resource_name, ad_group_ad.ad.name, ad_group_ad.ad.type, ad_group_ad.ad.final_urls, "
                        "ad_group_ad.ad.final_mobile_urls, ad_group_ad.ad.final_app_urls, ad_group_ad.ad.tracking_url_template, "
                        "ad_group_ad.ad.final_url_suffix, ad_group_ad.ad.url_custom_parameters, "
                        "ad_group_ad.ad.url_collections, ad_group_ad.ad.demand_gen_carousel_ad.carousel_cards "
                        f"FROM ad_group_ad WHERE campaign.id IN ({ids}) AND ad_group_ad.status != 'REMOVED' "
                        "AND ad_group.status != 'REMOVED'"):
            ad, c = r.ad_group_ad.ad, self.campaigns[r.campaign.id]
            st, atype = ename(r.ad_group_ad.status), ename(ad.type_)
            on = st == "ENABLED" and ename(r.ad_group.status) == "ENABLED" and c["status"] == "ENABLED"
            for card in ad.demand_gen_carousel_ad.carousel_cards:
                self.ad_refs[card.asset].append((c["id"], r.ad_group.id, on))
            fields = {"final_urls": list(ad.final_urls), "final_mobile_urls": list(ad.final_mobile_urls),
                      "final_app_urls": [a.url for a in ad.final_app_urls],
                      "tracking_url_template": ad.tracking_url_template, "final_url_suffix": ad.final_url_suffix,
                      "url_custom_parameters": cparams(ad.url_custom_parameters),
                      "url_collections": [[u.url_collection_id, list(u.final_urls), list(u.final_mobile_urls),
                                           u.tracking_url_template] for u in ad.url_collections]}
            self.ads.append((c["id"], r.ad_group.id, ad.resource_name, on))
            n += 1
            if ad.resource_name in self.objects:      # одно объявление в нескольких группах
                o = self.objects[ad.resource_name]
                o["notes"].append("объявление стоит в нескольких группах")
                o["enabled"] = o["enabled"] or on
                continue
            self.add("ad", ad.resource_name, ad.id, fields, campaign_id=c["id"], ad_group_id=r.ad_group.id, name=ad.name,
                     type=atype, status=st, enabled=on,
                     immutable=f"тип {atype} не изменяется через API (docs: Ad types, Mutable = нет)"
                     if atype in IMMUTABLE_AD_TYPES else "")
        self.read_counts["ad"] = n
        n = 0
        for r in self.q("SELECT campaign.id, ad_group.id, ad_group.status, ad_group_criterion.resource_name, "
                        "ad_group_criterion.criterion_id, ad_group_criterion.type, ad_group_criterion.status, "
                        "ad_group_criterion.negative, ad_group_criterion.keyword.text, ad_group_criterion.final_urls, "
                        "ad_group_criterion.final_mobile_urls, ad_group_criterion.tracking_url_template, "
                        "ad_group_criterion.final_url_suffix, ad_group_criterion.url_custom_parameters "
                        f"FROM ad_group_criterion WHERE campaign.id IN ({ids}) AND ad_group_criterion.status != 'REMOVED' "
                        "AND ad_group.status != 'REMOVED'"):
            k, c = r.ad_group_criterion, self.campaigns[r.campaign.id]
            st = ename(k.status)
            on = (st == "ENABLED" and ename(r.ad_group.status) == "ENABLED" and c["status"] == "ENABLED" and not k.negative)
            self.add("criterion", k.resource_name, k.criterion_id,
                     {"final_urls": list(k.final_urls), "final_mobile_urls": list(k.final_mobile_urls),
                      "tracking_url_template": k.tracking_url_template, "final_url_suffix": k.final_url_suffix,
                      "url_custom_parameters": cparams(k.url_custom_parameters)},
                     campaign_id=c["id"], ad_group_id=r.ad_group.id, name=k.keyword.text, type=ename(k.type_), status=st,
                     enabled=on)
            n += 1
        self.read_counts["criterion"] = n
        n = 0
        for r in self.q("SELECT campaign.id, asset_group.id, asset_group.name, asset_group.status, asset_group.resource_name, "
                        "asset_group.final_urls, asset_group.final_mobile_urls FROM asset_group "
                        f"WHERE campaign.id IN ({ids}) AND asset_group.status != 'REMOVED'"):
            g, c = r.asset_group, self.campaigns[r.campaign.id]
            st = ename(g.status)
            self.add("asset_group", g.resource_name, g.id,
                     {"final_urls": list(g.final_urls), "final_mobile_urls": list(g.final_mobile_urls)},
                     campaign_id=c["id"], name=g.name, status=st, enabled=st == "ENABLED" and c["status"] == "ENABLED")
            n += 1
        self.read_counts["asset_group"] = n
        smart = [c for c in self.scope if c["type"] == "SMART"]
        n = 0
        if smart:
            for r in self.q("SELECT campaign.id, smart_campaign_setting.resource_name, smart_campaign_setting.final_url "
                            f"FROM smart_campaign_setting WHERE campaign.id IN ({ids})"):
                s, c = r.smart_campaign_setting, self.campaigns[r.campaign.id]
                self.add("smart_campaign_setting", s.resource_name, c["id"], {"smart_final_url": s.final_url},
                         campaign_id=c["id"], name=c["name"], status=c["status"], enabled=c["status"] == "ENABLED")
                n += 1
        self.read_counts["smart_campaign_setting"] = n

    def load_assets(self):
        links = defaultdict(list)   # asset -> [(уровень, campaign_id, ad_group_id, включена ли привязка с учётом родителей)]
        for r in self.q("SELECT asset.resource_name, customer_asset.status FROM customer_asset "
                        "WHERE customer_asset.status != 'REMOVED'"):
            links[r.asset.resource_name].append(("customer", None, None, ename(r.customer_asset.status) == "ENABLED"))
        for r in self.q("SELECT campaign.id, campaign.status, asset.resource_name, campaign_asset.status FROM campaign_asset "
                        "WHERE campaign_asset.status != 'REMOVED' AND campaign.status != 'REMOVED'"):
            c = self.campaigns[r.campaign.id]
            links[r.asset.resource_name].append(
                ("campaign", c["id"], None, ename(r.campaign_asset.status) == "ENABLED" and c["status"] == "ENABLED"))
        for r in self.q("SELECT campaign.id, campaign.status, ad_group.id, ad_group.status, asset.resource_name, ad_group_asset.status "
                        "FROM ad_group_asset WHERE ad_group_asset.status != 'REMOVED' AND ad_group.status != 'REMOVED' "
                        "AND campaign.status != 'REMOVED'"):
            c = self.campaigns[r.campaign.id]
            links[r.asset.resource_name].append(
                ("ad_group", c["id"], r.ad_group.id, ename(r.ad_group_asset.status) == "ENABLED"
                 and ename(r.ad_group.status) == "ENABLED" and c["status"] == "ENABLED"))
        for r in self.q("SELECT campaign.id, campaign.status, asset_group.status, asset.resource_name, asset_group_asset.status "
                        "FROM asset_group_asset WHERE asset_group_asset.status != 'REMOVED' "
                        "AND asset_group.status != 'REMOVED' AND campaign.status != 'REMOVED'"):
            c = self.campaigns[r.campaign.id]
            links[r.asset.resource_name].append(
                ("asset_group", c["id"], None, ename(r.asset_group_asset.status) == "ENABLED"
                 and ename(r.asset_group.status) == "ENABLED" and c["status"] == "ENABLED"))
        for rn, refs in self.ad_refs.items():
            for cid_, gid, on in refs:
                links[rn].append(("ad", cid_, gid, on))
        n = 0
        for r in self.q("SELECT asset.resource_name, asset.id, asset.type, asset.name, asset.source, asset.final_urls, "
                        "asset.final_mobile_urls, asset.tracking_url_template, asset.final_url_suffix, "
                        "asset.url_custom_parameters, asset.sitelink_asset.link_text, asset.price_asset.price_offerings, "
                        "asset.page_feed_asset.page_url, asset.promotion_asset.terms_and_conditions_uri, "
                        "asset.lead_form_asset.privacy_policy_url, asset.lead_form_asset.delivery_methods, "
                        "asset.app_deep_link_asset.app_deep_link_uri FROM asset"):
            a = r.asset
            n += 1
            fields = {"final_urls": list(a.final_urls), "final_mobile_urls": list(a.final_mobile_urls),
                      "tracking_url_template": a.tracking_url_template, "final_url_suffix": a.final_url_suffix,
                      "url_custom_parameters": cparams(a.url_custom_parameters)}
            price = [u for p in a.price_asset.price_offerings for u in (p.final_url, p.final_mobile_url) if u]
            # вебхук может содержать секрет: значение не сохраняем, только домен
            hooks = [host_of(d.webhook.advertiser_webhook_url) for d in a.lead_form_asset.delivery_methods
                     if NEEDLE in d.webhook.advertiser_webhook_url.lower()]
            for key, val in (("price_offerings_urls", price), ("page_feed_url", a.page_feed_asset.page_url),
                             ("promotion_terms_url", a.promotion_asset.terms_and_conditions_uri),
                             ("lead_form_privacy_url", a.lead_form_asset.privacy_policy_url),
                             ("lead_form_webhook_host_only", ["roistat в адресе вебхука, домен: " + h for h in hooks]),
                             ("app_deep_link_uri", a.app_deep_link_asset.app_deep_link_uri)):
                if val:
                    fields[key] = val
            ls = links.get(a.resource_name, [])
            inside = [x for x in ls if x[0] == "customer" or (x[1] and self.campaigns[x[1]]["in_scope"])]
            outside = sorted({self.campaigns[x[1]]["name"] for x in ls if x[1] and not self.campaigns[x[1]]["in_scope"]})
            src = ename(a.source)
            o = self.add("asset", a.resource_name, a.id, fields, name=a.sitelink_asset.link_text or a.name,
                         type=ename(a.type_), status="-", enabled=any(x[3] for x in inside), links=ls,
                         in_scope=bool(inside),
                         immutable="ассет создан Google автоматически" if src == "AUTOMATICALLY_CREATED" else "")
            if inside and outside:
                o["notes"].append(f"общий: ещё в {len(outside)} кампаниях вне отбора: " + "; ".join(outside))
            if any(x[0] == "customer" for x in ls):
                o["notes"].append("привязан на уровне аккаунта - действует на все кампании")
            if not inside:
                o["notes"].append("только в кампаниях вне отбора: " + "; ".join(outside) if outside else "никуда не подключён")
            o["scope_campaigns"] = sorted({x[1] for x in inside if x[1]})
        self.read_counts["asset"] = n

    def load_landing_control(self):
        """Факт показов: адреса страниц из отчётов за период. Независимая проверка, что roistat не приходит из другого
        места, и видно ли UTM в реальном адресе. Клики считаются по строкам отчёта."""
        today = date.today().isoformat()
        self.landing = []
        for view, field in (("expanded_landing_page_view", "expanded_final_url"),
                            ("landing_page_view", "unexpanded_final_url")):
            try:
                by_camp = defaultdict(lambda: {"clicks": 0, "utm": 0, "roistat": 0, "both": 0, "utm_after_anchor": 0,
                                               "last_roistat": ""})
                for r in self.q(f"SELECT campaign.id, segments.date, {view}.{field}, metrics.clicks FROM {view} "
                                f"WHERE segments.date BETWEEN '{self.since}' AND '{today}'"):
                    url = getattr(getattr(r, view), field).lower()
                    k, day = r.metrics.clicks, r.segments.date
                    x = by_camp[r.campaign.id]
                    has_utm, has_roi = "utm_source=" in url, NEEDLE in url
                    x["clicks"] += k
                    x["utm"] += k * has_utm
                    x["roistat"] += k * has_roi
                    x["both"] += k * (has_utm and has_roi)
                    x["utm_after_anchor"] += k * (has_utm and "#" in url and url.index("#") < url.index("utm_source="))
                    if has_roi:
                        x["last_roistat"] = max(x["last_roistat"], day)
                self.landing.append({"view": f"{view}.{field}", "by_campaign": dict(by_camp)})
            except GoogleAdsException as ex:
                self.warnings.append(f"{view} не прочитан: " + ex.failure.errors[0].message)

    def shared_ads_check(self, resources):
        """Не стоит ли изменяемое объявление ещё и в кампании вне отбора."""
        ids = [str(self.objects[r]["id"]) for r in resources if self.objects[r]["level"] == "ad"]
        for i in range(0, len(ids), 500):
            for r in self.q("SELECT campaign.id, ad_group_ad.ad.resource_name FROM ad_group_ad WHERE ad_group_ad.ad.id IN "
                            f"({', '.join(ids[i:i + 500])}) AND ad_group_ad.status != 'REMOVED'"):
                c = self.campaigns[r.campaign.id]
                o = self.objects.get(r.ad_group_ad.ad.resource_name)
                if o and not c["in_scope"] and c["status"] != "REMOVED":
                    o["notes"].append(f"тот же объект объявления есть в кампании вне отбора: {c['name']} "
                                      f"[{c['status']}, начата {c['start']}]")


# ---------------------------------------------------------------- план

def build_plan(acc, levels, only_ids, since_label):
    """Список пунктов (объект, поле). action: change | decision | immutable | out_of_scope | filtered."""
    items = []
    for o in acc.objects.values():
        for field, value in o["fields"].items():
            if not value or not has_needle(value):
                continue
            new, why, note = clean_field(field, value)
            action = "decision" if why else "change"
            if not why and field not in STR_FIELDS + LIST_FIELDS:
                action, why = "decision", "скрипт это поле не правит"
            if o["level"] == "smart_campaign_setting":
                action, why, new = "decision", "настройка Smart-кампании - скрипт не правит", value
            if not o["in_scope"]:
                action = "out_of_scope"
            elif action == "change" and o["immutable"]:
                action = "immutable"
            elif action == "change" and (
                    (levels and o["level"] not in levels) or (only_ids and str(o["id"]) not in only_ids)
                    or (acc.only and o["level"] == "customer")):
                action = "filtered"
            items.append({"obj": o, "field": field, "before": value, "after": new if action != "decision" else value,
                          "action": action, "reason": why or "", "note": note, "validate": "", "error": ""})
    return items


def states(acc, items):
    """Поля всех объектов до и после (после = применены только пункты change)."""
    before = {r: o["fields"] for r, o in acc.objects.items()}
    after = dict(before)
    for it in items:
        if it["action"] == "change":
            r = it["obj"]["resource"]
            after[r] = dict(after[r])
            after[r][it["field"]] = it["after"]
    return before, after


def serving_units(acc):
    """Что реально может показываться: объявление, ключ со своими URL-полями, привязка ассета со ссылкой, группа PMax.
    chain - ресурсы снизу вверх."""
    cust = acc.customer["resource"]
    res_group = {gid: g["resource"] for gid, g in acc.groups.items()}
    ads_by_group = defaultdict(list)
    for cid_, gid, rn, on in acc.ads:
        ads_by_group[gid].append(rn)
    units = []

    def unit(kind, camp_id, chain, own, url_res, on, group_id=None):
        units.append({"kind": kind, "campaign": acc.campaigns[camp_id],
                      "chain": chain + [("кампания", acc.campaigns[camp_id]["resource"]), ("аккаунт", cust)],
                      "own": own, "url_res": url_res, "enabled": on, "group_id": group_id})

    for cid_, gid, rn, on in acc.ads:
        unit("объявление", cid_, [("объявление", rn), ("группа", res_group[gid])], rn, rn, on, gid)
    for rn, o in acc.objects.items():
        if o["level"] == "criterion":
            if not any(o["fields"].get(f) for f in STR_FIELDS + LIST_FIELDS):
                continue
            gid = o["ad_group_id"]
            for ad_rn in ads_by_group.get(gid) or [None]:
                chain = [("ключ", rn)] + ([("объявление", ad_rn)] if ad_rn else []) + [("группа", res_group[gid])]
                url_res = rn if o["fields"].get("final_urls") else (ad_rn or rn)
                unit("ключ/критерий", o["campaign_id"], chain, rn, url_res, o["enabled"], gid)
        elif o["level"] == "asset" and o["in_scope"]:
            f = o["fields"]
            if not (f.get("final_urls") or f.get("final_url_suffix") or f.get("tracking_url_template")):
                continue
            for lvl, cid_, gid, on in o["links"]:
                targets = [c["id"] for c in acc.scope] if lvl == "customer" else [cid_]
                for t in targets:
                    if not acc.campaigns[t]["in_scope"]:
                        continue
                    chain = [("ассет", rn)]
                    if gid and gid in res_group:
                        chain.append(("группа", res_group[gid]))
                    unit(f"ассет (привязка: {LEVEL_RU.get(lvl, lvl)})", t, chain, rn, rn,
                         on and acc.campaigns[t]["status"] == "ENABLED", gid)
        elif o["level"] == "asset_group":
            unit("группа объектов PMax", o["campaign_id"], [("группа объектов PMax", rn)], rn, rn, o["enabled"])
    return units


def evaluate(acc, state, u):
    chain = [(name, state.get(rn)) for name, rn in u["chain"] if rn]
    s_lvl, suffix = resolve(chain, "final_url_suffix")
    t_lvl, template = resolve(chain, "tracking_url_template")
    urls = state.get(u["url_res"], {}).get("final_urls") or []
    camp = u["campaign"]
    _, base_suffix = resolve([("к", state.get(camp["resource"], camp["fields"])), ("а", state[acc.customer["resource"]])],
                             "final_url_suffix")
    expected = [v for k, v in utm_pairs(base_suffix) if k == "utm_campaign"]
    ok, text, values = utm_verdict(urls, suffix, template, camp, acc.campaigns, expected)
    return {"suffix_level": s_lvl, "suffix": suffix, "template_level": t_lvl, "template": template, "ok": ok,
            "utm": text, "values": values, "urls": urls}


def analyse_utm(acc, items):
    before, after = states(acc, items)
    changed = {it["obj"]["resource"] for it in items if it["action"] == "change"}
    regress = set()
    rows = []
    for u in serving_units(acc):
        touched = [rn for _, rn in u["chain"] if rn in changed]
        if u["url_res"] in changed:
            touched.append(u["url_res"])
        if not touched:
            continue
        b, a = evaluate(acc, before, u), evaluate(acc, after, u)
        if a["ok"]:
            risk = "UTM в порядке"
        elif b["ok"]:
            risk = "УХУДШЕНИЕ: UTM сейчас в порядке, после плана - нет"
            regress.update(touched)
        elif b["utm"] == a["utm"] and b["values"] == a["values"]:
            risk = "не в порядке и сейчас, и после (без изменений)"
        else:
            risk = "после очистки UTM всё ещё не в порядке"
        rows.append({"unit": u, "before": b, "after": a, "risk": risk})
    return rows, regress


def effective_for_item(acc, after, it):
    """Что будет действовать для самого объекта после всех изменений плана."""
    o = it["obj"]
    cust = ("аккаунт", after[acc.customer["resource"]])
    own = (LEVEL_RU[o["level"]], after[o["resource"]])
    chains = []
    if o["level"] == "customer":
        chains = [("", [own])]
    elif o["level"] == "campaign":
        chains = [("", [own, cust])]
    else:
        placements = [(o["campaign_id"], o["ad_group_id"])] if o["level"] != "asset" else sorted(
            {(x[1], x[2]) for x in o["links"] if x[1] and acc.campaigns[x[1]]["in_scope"]}, key=str)
        if o["level"] == "asset" and any(x[0] == "customer" for x in o["links"]):
            placements += [(c["id"], None) for c in acc.scope]
        for cid_, gid in placements:
            chain = [own]
            if gid and gid in acc.groups and o["level"] != "ad_group":
                chain.append(("группа", after[acc.groups[gid]["resource"]]))
            chain += [("кампания", after.get(acc.campaigns[cid_]["resource"], acc.campaigns[cid_]["fields"])), cust]
            chains.append((acc.campaigns[cid_]["name"], chain))
    out = {}
    for field in STR_FIELDS:
        variants = OrderedDict()
        for _, chain in chains:
            variants[resolve(chain, field)] = 1
        out[field] = list(variants) or [("нигде", "")]
    return out


def fmt_eff(variants):
    return " || ".join(f"{lvl}: {val}" if val else "пусто на всех уровнях" for lvl, val in variants)


def override_report(acc, items):
    """Суффиксы и шаблоны нижних уровней без roistat, которые перекрывают то, что задано на кампании. Только отчёт."""
    before, after = states(acc, items)
    rows = []
    for u in serving_units(acc):
        lvl_names = [n for n, rn in u["chain"] if rn and n not in ("кампания", "аккаунт")]
        a = evaluate(acc, after, u)
        for field, key in (("final_url_suffix", "suffix"), ("tracking_url_template", "template")):
            level, value = a[key + "_level"], a[key]
            if level in lvl_names and value and not has_needle(value):
                src = next(rn for n, rn in u["chain"] if n == level)
                camp_has = after.get(u["campaign"]["resource"], {}).get(field) or after[acc.customer["resource"]].get(field)
                own_utm = dict(utm_pairs(value)).get("utm_campaign", "")
                foreign = next((c["name"] for c in acc.campaigns.values() if c["id"] != u["campaign"]["id"]
                                and unquote(own_utm).strip().lower() == c["name"].strip().lower()), "")
                if not camp_has:
                    relation = "выше в этом поле пусто"
                elif camp_has == value:
                    relation = "то же значение, что выше"
                else:
                    relation = "ПЕРЕКРЫВАЕТ другое значение выше"
                rows.append({"campaign_id": u["campaign"]["id"], "relation": relation,
                             "foreign": f"utm_campaign={own_utm} - имя другой кампании" if foreign else "",
                             "campaign": u["campaign"]["name"], "level": level, "field": field, "value": value,
                             "source": src, "unit": u["kind"], "enabled": u["enabled"],
                             "overrides": camp_has or "", "utm": a["utm"], "ok": a["ok"]})
    return rows


# ---------------------------------------------------------------- запись

def make_op(client, level, resource, values):
    op = client.get_type(MUTATE[level][3])
    obj = op.update
    obj.resource_name = resource
    for field, value in values.items():
        if field in LIST_FIELDS:
            getattr(obj, field).extend(value)
        else:
            setattr(obj, field, value)
    client.copy_from(op.update_mask, field_mask_pb2.FieldMask(paths=sorted(values)))
    return op


def error_text(err):
    code = " ".join(str(err.error_code).split())
    return f"{code}: {err.message}"


def error_index(err):
    for el in err.location.field_path_elements:
        if el.field_name in ("operations", "operation"):
            return el.index or 0
    return None


def send(client, cid, level, ops, validate_only):
    """-> список по числу операций: '' = прошла, иначе текст ошибки. Ни одна операция не теряется молча."""
    service, method, request_name, _, partial = MUTATE[level]
    call = getattr(client.get_service(service), method)
    if not partial:
        if len(ops) > 1:
            return [send(client, cid, level, [op], validate_only)[0] for op in ops]
    elif len(ops) > 500:
        return send(client, cid, level, ops[:500], validate_only) + send(client, cid, level, ops[500:], validate_only)
    req = client.get_type(request_name)
    req.customer_id = cid
    if level == "customer":
        client.copy_from(req.operation, ops[0])
    else:
        req.operations.extend(ops)
    if partial:
        req.partial_failure = True
    req.validate_only = validate_only
    record_mutate(SCRIPT, len(ops), validate_only=validate_only)
    try:
        resp = call(request=req)
    except GoogleAdsException as ex:
        by_idx, loose = defaultdict(list), []
        for err in ex.failure.errors:
            i = error_index(err)
            (loose if i is None else by_idx[i]).append(error_text(err))
        if len(ops) == 1:
            return ["; ".join(by_idx.get(0, []) + loose) or "запрос отклонён без текста ошибки"]
        rest = [i for i in range(len(ops)) if i not in by_idx]
        out = [""] * len(ops)
        for i, msgs in by_idx.items():
            out[i] = "; ".join(msgs)
        if loose or not by_idx:     # непонятно, какая операция виновата: проверяем по одной
            for i in rest:
                out[i] = send(client, cid, level, [ops[i]], validate_only)[0]
        elif rest:                  # запрос отклонён целиком: остальные отправляем заново
            for i, res in zip(rest, send(client, cid, level, [ops[i] for i in rest], validate_only)):
                out[i] = res
        return out
    except Exception as ex:   # сеть и прочее: фиксируем и идём дальше
        return [f"сбой запроса ({type(ex).__name__}): {ex} - состояние проверить чтением"] * len(ops)
    out = [""] * len(ops)
    if partial and resp.partial_failure_error.code:
        failure_cls = type(client.get_type("GoogleAdsFailure"))
        unplaced = []
        for detail in resp.partial_failure_error.details:
            for err in failure_cls.deserialize(detail.value).errors:
                i = error_index(err)
                if i is None or i >= len(ops):
                    unplaced.append(error_text(err))
                else:
                    out[i] = (out[i] + "; " if out[i] else "") + error_text(err)
        if unplaced or not any(out):
            msg = "; ".join(unplaced) or resp.partial_failure_error.message
            out = [x or "ошибка без номера операции: " + msg for x in out]
    return out


def group_ops(items):
    """Пункты одного объекта -> одна операция с несколькими полями."""
    grouped = OrderedDict()
    for it in items:
        grouped.setdefault((it["obj"]["level"], it["obj"]["resource"]), []).append(it)
    return grouped


def run_ops(client, cid, selected, validate_only):
    grouped = group_ops(selected)
    for level in LEVELS:
        keys = [k for k in grouped if k[0] == level]
        if not keys or level not in MUTATE:
            continue
        ops = [make_op(client, level, k[1], {it["field"]: it["after"] for it in grouped[k]}) for k in keys]
        for k, res in zip(keys, send(client, cid, level, ops, validate_only)):
            for it in grouped[k]:
                it["validate" if validate_only else "write"] = "ошибка" if res else "прошла"
                it["error"] = res


def snapshot_dict(acc, args, selected, kind):
    out = []
    for (level, resource), its in group_ops(selected).items():
        o = its[0]["obj"]
        camp = acc.campaigns.get(o["campaign_id"])
        out.append({"level": level, "resource": resource, "id": o["id"], "name": o["name"], "type": o["type"],
                    "campaign": camp["name"] if camp else "",
                    "fields": {it["field"]: {"before": it["before"], "after": it["after"]} for it in its},
                    "all_url_fields_before": o["fields"], "result": None})
    return {"script": SCRIPT, "kind": kind, "created": datetime.now().isoformat(timespec="seconds"),
            "customer_id": acc.cid, "client_folder": args.client_folder, "since": acc.since, "items": out}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- откат

CURRENT_QUERY = {
    "customer": ("customer", "customer", ("tracking_url_template", "final_url_suffix")),
    "campaign": ("campaign", "campaign", ("tracking_url_template", "final_url_suffix")),
    "ad_group": ("ad_group", "ad_group", ("tracking_url_template", "final_url_suffix")),
    "criterion": ("ad_group_criterion", "ad_group_criterion", STR_FIELDS + LIST_FIELDS),
    "ad": ("ad_group_ad", "ad_group_ad.ad", STR_FIELDS + LIST_FIELDS),
    "asset": ("asset", "asset", STR_FIELDS + LIST_FIELDS),
    "asset_group": ("asset_group", "asset_group", LIST_FIELDS),
}


def read_current(ga, cid, level, resources):
    view, prefix, fields = CURRENT_QUERY[level]
    cols = ", ".join([f"{prefix}.resource_name"] + [f"{prefix}.{f}" for f in fields])
    out = {}
    for i in range(0, len(resources), 500):
        quoted = ", ".join(f"'{r}'" for r in resources[i:i + 500])
        for r in ga.search(customer_id=cid, query=f"SELECT {cols} FROM {view} WHERE {prefix}.resource_name IN ({quoted})"):
            obj = r
            for part in prefix.split("."):
                obj = getattr(obj, part)
            out[obj.resource_name] = {f: list(getattr(obj, f)) if f in LIST_FIELDS else getattr(obj, f) for f in fields}
    return out


def restore(client, cid, args):
    path = Path(args.restore)
    snap = json.loads(path.read_text(encoding="utf-8"))
    if snap.get("script") != SCRIPT or snap.get("customer_id") != cid:
        raise SystemExit("снимок не этого скрипта или другого аккаунта - откат отменён")
    ga = wrap_ga(client.get_service("GoogleAdsService"), SCRIPT)
    print(f"ОТКАТ по снимку {path.resolve()} (вид: {snap['kind']}, создан {snap['created']})")
    by_level = defaultdict(list)
    for s in snap["items"]:
        by_level[s["level"]].append(s["resource"])
    current = {}
    for level, resources in by_level.items():
        current.update(read_current(ga, cid, level, resources))
    todo, stats = [], defaultdict(int)
    for s in snap["items"]:
        cur = current.get(s["resource"])
        if cur is None:
            stats["объект не прочитан (удалён?)"] += 1
            print("  не прочитан:", s["level"], s["resource"])
            continue
        for field, v in s["fields"].items():
            if cur[field] == v["before"]:
                state = "уже как в снимке"
            elif cur[field] == v["after"]:
                state = "вернуть"
            else:
                state = "изменён после записи" + (" - перебиваю (--force-restore)" if args.force_restore else " - пропускаю")
                print(f"  {state}: {s['level']} {s['id']} {field}: сейчас {cur[field]!r}, снимок «до» {v['before']!r}")
            stats[state] += 1
            if state.endswith("пропускаю"):
                continue
            if args.execute and state == "уже как в снимке":
                continue
            todo.append({"obj": {"level": s["level"], "resource": s["resource"], "id": s["id"], "name": s["name"]},
                         "field": field, "before": cur[field], "after": v["before"], "error": ""})
    print("Состояние полей:", dict(stats))
    if not todo:
        print("Отправлять нечего.")
        return 0
    run_ops(client, cid, todo, validate_only=not args.execute)
    key = "write" if args.execute else "validate"
    bad = [it for it in todo if it[key] != "прошла"]
    print(f"{'Запись отката' if args.execute else 'validate_only отката'}: операций по полям {len(todo)}, "
          f"прошло {len(todo) - len(bad)}, ошибок {len(bad)}")
    for it in bad:
        print(f"  ОШИБКА {it['obj']['level']} {it['obj']['id']} {it['field']}: {it['error']}")
    if not args.execute:
        print("НИЧЕГО не изменено (validate_only). Для записи отката: тот же вызов с --execute")
        return 2 if bad else 0
    current = {}
    for level in {it["obj"]["level"] for it in todo}:
        current.update(read_current(ga, cid, level, list({it["obj"]["resource"] for it in todo if it["obj"]["level"] == level})))
    mismatch = 0
    for it in todo:
        now = current.get(it["obj"]["resource"], {}).get(it["field"])
        mismatch += now != it["after"]
        print(f"  {it['obj']['level']} {it['obj']['id']} {it['field']}: {it['before']!r} -> {now!r}"
              + ("" if now == it["after"] else "  !!! НЕ СОВПАЛО СО СНИМКОМ"))
    print(f"Прочитано обратно: не совпало со снимком {mismatch}")
    return 2 if bad or mismatch else 0


# ---------------------------------------------------------------- отчёты

def md(value):
    if isinstance(value, list):
        value = " ; ".join(map(str, value))
    return str(value).replace("|", "\\|").replace("\n", " ")


def code(value):
    text = md(value)
    return f"`{text}`" if text else "(пусто)"


def obj_campaign_label(acc, o):
    if o["level"] == "customer":
        return "[аккаунт]"
    if o["level"] == "asset":
        names = [acc.campaigns[i]["name"] for i in o.get("scope_campaigns", [])]
        if any(x[0] == "customer" for x in o["links"]):
            names.insert(0, "[аккаунт]")
        return "; ".join(names) if names else "(вне отбора / не подключён)"
    return acc.campaigns[o["campaign_id"]]["name"]


def with_status(acc, label):
    st = next((c["status"] for c in acc.scope if c["name"] == label), "")
    return f"{label} [{st}]" if st else label


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


ACTION_RU = {"change": "очистить roistat", "decision": "требует решения", "immutable": "Google не даёт править",
             "out_of_scope": "вне отбора - не трогаем", "filtered": "не выбрано фильтром запуска"}


def action_text(it, regress):
    if it["action"] != "change":
        return ACTION_RU[it["action"]]
    if it["note"].startswith("шаблон"):
        text = "ОЧИСТИТЬ ШАБЛОН (остаётся только {lpurl}) - предложение"
    elif it["after"] == "":
        text = "очистить поле целиком"
    else:
        text = "убрать параметры roistat*"
    if it["obj"]["resource"] in regress:
        text += "; РИСК UTM - без --allow-utm-loss не пишется"
    return text


def removed_params(before, after):
    """Что именно вырезано из списка URL - для группировки одинаковых правок."""
    cut = OrderedDict()
    for b, a in zip(before, after):
        old = split_top(b.split("#")[0].partition("?")[2], "&")
        new = split_top(a.split("#")[0].partition("?")[2], "&")
        cut["&".join(s for s in old if s not in new)] = 1
    return " ; ".join(cut)


def reports(acc, args, items, utm_rows, regress, overrides, out_dir):
    label = args.client_folder
    _, after = states(acc, items)
    ts = acc.read_at.strftime("%d.%m %H:%M")
    # 1. построчный CSV
    rows = []
    for it in items:
        o = it["obj"]
        camp = acc.campaigns.get(o["campaign_id"])
        eff = effective_for_item(acc, after, it) if o["in_scope"] else None
        units = [r for r in utm_rows if r["unit"]["own"] == o["resource"]]
        rows.append([obj_campaign_label(acc, o), camp["id"] if camp else "", camp["status"] if camp else "",
                     o["ad_group_id"] or "", acc.groups[o["ad_group_id"]]["name"] if o["ad_group_id"] in acc.groups else "",
                     LEVEL_RU[o["level"]], o["id"], o["name"], o["type"], o["resource"], o["status"],
                     "да" if o["enabled"] else "нет", it["field"],
                     json.dumps(it["before"], ensure_ascii=False) if isinstance(it["before"], list) else it["before"],
                     json.dumps(it["after"], ensure_ascii=False) if isinstance(it["after"], list) else it["after"],
                     action_text(it, regress), it["reason"] or it["note"], "; ".join(o["notes"]),
                     fmt_eff(eff["final_url_suffix"]) if eff else "", fmt_eff(eff["tracking_url_template"]) if eff else "",
                     " || ".join(OrderedDict.fromkeys(r["after"]["utm"] for r in units)),
                     it["validate"], it["error"]])
    write_csv(out_dir / f"{label}_объекты.csv",
              ["кампания", "id_кампании", "статус_кампании", "id_группы", "группа", "уровень", "id_объекта", "имя", "тип",
               "resource_name", "статус_объекта", "реально_включён", "поле", "было", "станет", "действие", "причина",
               "пометки", "после_действует_суффикс", "после_действует_шаблон", "utm_после", "validate_only", "ошибка"], rows)
    # 2. отсечённые кампании
    cut = [c for c in acc.campaigns.values() if not c["in_scope"]]
    write_csv(out_dir / f"{label}_отсечённые_кампании.csv",
              ["id", "кампания", "статус", "тип", "дата_начала", "показы_с_since", "почему"],
              [[c["id"], c["name"], c["status"], c["type"], c["start"], c["impressions"],
                "REMOVED" if c["status"] == "REMOVED" else
                ("сужение --campaign" if c["reasons"] else "нет показов с " + acc.since + ", не ENABLED, начата раньше")]
               for c in cut])
    # 3. UTM после плана
    write_csv(out_dir / f"{label}_UTM_после.csv",
              ["кампания", "что_показывается", "группа", "resource_name", "реально_включён", "оценка", "utm_до", "utm_после",
               "значения_после", "суффикс_до_уровень", "суффикс_до", "суффикс_после_уровень", "суффикс_после",
               "шаблон_после_уровень", "шаблон_после", "final_urls_после"],
              [[r["unit"]["campaign"]["name"], r["unit"]["kind"],
                acc.groups[r["unit"]["group_id"]]["name"] if r["unit"]["group_id"] in acc.groups else "",
                r["unit"]["own"], "да" if r["unit"]["enabled"] else "нет", r["risk"], r["before"]["utm"], r["after"]["utm"],
                r["after"]["values"], r["before"]["suffix_level"], r["before"]["suffix"], r["after"]["suffix_level"],
                r["after"]["suffix"], r["after"]["template_level"], r["after"]["template"], " ; ".join(r["after"]["urls"])]
               for r in utm_rows])
    # 4. перекрытия без roistat
    write_csv(out_dir / f"{label}_перекрытия_без_roistat.csv",
              ["кампания", "уровень", "поле", "значение", "resource_name", "что_показывается", "реально_включён",
               "отношение_к_верхнему", "значение_выше", "utm_адреса", "чужой_utm_campaign"],
              [[x["campaign"], x["level"], x["field"], x["value"], x["source"], x["unit"], "да" if x["enabled"] else "нет",
                x["relation"], x["overrides"], x["utm"], x["foreign"]] for x in overrides])

    L = []
    p = L.append
    cu = acc.customer
    p(f"## Аккаунт {label} ({acc.cid}, {cu['name']}, {cu['currency']})")
    p("")
    p(f"Чтение: {ts}, Google Ads API, запросов GAQL: {acc.queries}. Отбор: с {acc.since}. Автотегирование (gclid): "
      f"{'включено' if cu['autotag'] else 'ВЫКЛЮЧЕНО'}.")
    for w in acc.warnings:
        p(f"- Внимание: {md(w)}")
    removed = sum(c["status"] == "REMOVED" for c in cut)
    p(f"Кампаний всего {len(acc.campaigns)}: взято {len(acc.scope)}, отсечено {len(cut)} (из них REMOVED {removed}). "
      f"Список отсечённых: `{out_dir / (label + '_отсечённые_кампании.csv')}`.")
    fresh = [c for c in cut if c["status"] == "PAUSED" and c["start"] >= (date.today() - timedelta(days=180)).isoformat()]
    if fresh:
        p("Отсечённые кампании на паузе без показов с датой начала за последние 180 дней: "
          + "; ".join(f"{md(c['name'])} ({c['start']})" for c in fresh) + ".")
    p("")
    p("### Что прочитано и где найден Roistat")
    p("")
    p("| Уровень | Прочитано объектов | С Roistat в отборе | из них реально включены | вне отбора с Roistat |")
    p("|---|---|---|---|---|")
    counts = []
    read = OrderedDict([("customer", 1), ("campaign", len(acc.scope))])
    read.update(acc.read_counts)
    for level in LEVELS:
        found = {it["obj"]["resource"]: it["obj"] for it in items if it["obj"]["level"] == level and it["action"] != "out_of_scope"}
        outside = {it["obj"]["resource"] for it in items if it["obj"]["level"] == level and it["action"] == "out_of_scope"}
        on = sum(o["enabled"] for o in found.values())
        counts.append((level, len(found), on, len(outside)))
        old = len(outside) if level == "asset" else ("-" if level == "customer" else "не читались")
        p(f"| {LEVEL_RU[level]} | {read.get(level, 0)} | {len(found)} | {on} | {old} |")
    p("")
    p("Поля: аккаунт - tracking_url_template, final_url_suffix; кампания и группа - те же и url_custom_parameters; "
      "объявление - те же, final_urls, final_mobile_urls, final_app_urls, url_collections; ключ/критерий - final_urls, "
      "final_mobile_urls, суффикс, шаблон, custom parameters; ассет - те же и URL внутри цен, фида страниц, акций, лид-форм, "
      "диплинков; PMax - только final_urls, final_mobile_urls (суффикса и шаблона у asset_group в API нет); привязки ассетов "
      "своих URL-полей не имеют.")
    p("")
    watch = {r["unit"]["campaign"]["id"] for r in utm_rows} | {x["campaign_id"] for x in overrides if x["enabled"]}
    for x in acc.landing:
        total = {k: sum(v[k] for v in x["by_campaign"].values()) for k in ("clicks", "utm", "roistat")}
        p(f"Контроль по факту показов, {x['view']} с {acc.since} (клики по строкам отчёта): всего {total['clicks']}, "
          f"с utm_source в адресе {total['utm']}, с roistat {total['roistat']}.")
        shown = {k: v for k, v in x["by_campaign"].items()
                 if v["roistat"] or (k in watch and x["view"].startswith("expanded"))}
        if shown:
            p("")
            p("| Кампания | Клики | с utm_source | с roistat | с обоими | utm после якоря # | последний день с roistat |")
            p("|---|---|---|---|---|---|---|")
            for k, v in sorted(shown.items(), key=lambda kv: -kv[1]["roistat"]):
                c = acc.campaigns[k]
                p(f"| {md(c['name'])} [{c['status']}] | {v['clicks']} | {v['utm']} | {v['roistat']} | {v['both']} | "
                  f"{v['utm_after_anchor']} | {v['last_roistat'] or '-'} |")
        p("")
    p("### Было -> станет")
    p("")
    groups = OrderedDict()
    for it in sorted((i for i in items if i["action"] != "out_of_scope"),
                     key=lambda i: (obj_campaign_label(acc, i["obj"]), LEVELS.index(i["obj"]["level"]), i["field"])):
        o = it["obj"]
        if it["field"] in LIST_FIELDS and it["action"] == "change":
            change = ("url", removed_params(it["before"], it["after"]))
        else:
            change = (json.dumps(it["before"], ensure_ascii=False), json.dumps(it["after"], ensure_ascii=False))
        key = (obj_campaign_label(acc, o), o["level"], it["field"], action_text(it, regress), it["reason"], change)
        groups.setdefault(key, []).append(it)
    if not groups:
        p("Объектов с Roistat в отборе не найдено - менять нечего.")
    else:
        p("| Объект | Действие | Было -> Станет | Откуда факт |")
        p("|---|---|---|---|")
        for (camp, level, field, act, reason, change), its in groups.items():
            objs = {i["obj"]["resource"]: i["obj"] for i in its}
            on = sum(o["enabled"] for o in objs.values())
            if change[0] == "url":
                n_urls = len({json.dumps(i["before"]) for i in its})
                diff = (f"вырезается `{md(change[1])}`; разных адресов {n_urls}; пример: {code(its[0]['before'])} -> "
                        f"{code(its[0]['after'])}")
            elif its[0]["action"] == "change":
                diff = f"{code(its[0]['before'])} -> {code(its[0]['after'])}"
            else:
                diff = f"{code(its[0]['before'])} -> не меняется"
            notes = list(OrderedDict.fromkeys(n for o in objs.values() for n in o["notes"]))
            extra = (f". {md(reason)}" if reason else "") + (f". {md('; '.join(notes))}" if notes else "")
            ver = [i["validate"] for i in its if i["validate"]]
            if ver:
                extra += f". validate_only: прошло {ver.count('прошла')}, ошибок {ver.count('ошибка')}"
            p(f"| {md(with_status(acc, camp))}: {LEVEL_RU[level]}, объектов {len(objs)}, включены {on} | {md(act)}{extra} | {field}: {diff} "
              f"| GAQL {level}.{field}, {ts} |")
    p("")
    p("### Что будет действовать после (для очищаемых и меняемых суффиксов, шаблонов, адресов)")
    p("")
    eff_groups = OrderedDict()
    for it in items:
        if it["action"] != "change":
            continue
        o = it["obj"]
        eff = effective_for_item(acc, after, it)
        units = [r for r in utm_rows if o["resource"] in [rn for _, rn in r["unit"]["chain"]] + [r["unit"]["url_res"]]]
        utm = " || ".join(sorted(OrderedDict.fromkeys(
            f"{r['after']['utm']} [{r['after']['values'] or 'меток нет'}]" for r in units))) or "под объектом ничего не показывается"
        key = (obj_campaign_label(acc, o), o["level"], fmt_eff(eff["final_url_suffix"]),
               fmt_eff(eff["tracking_url_template"]), utm)
        eff_groups.setdefault(key, {})[o["resource"]] = o
    if eff_groups:
        p("| Объект | Суффикс после (уровень: значение) | Шаблон после (уровень: значение) | UTM в адресе после (URL + суффикс) |")
        p("|---|---|---|---|")
        for (camp, level, suf, tpl, utm), objs in eff_groups.items():
            on = sum(o["enabled"] for o in objs.values())
            p(f"| {md(with_status(acc, camp))}: {LEVEL_RU[level]}, объектов {len(objs)}, включены {on} | {md(suf)} | {md(tpl)} | {md(utm)} |")
    else:
        p("Изменений нет.")
    p("")
    review_changes = [it for it in items if it["action"] == "change" and it["obj"]["level"] in ("ad", "criterion", "asset")]
    if review_changes:
        p("### ПОКАЗЫ ПРИ ЗАПИСИ: что уйдёт на проверку")
        p("")
        p("По документации Google (Supported entities) правка URL-полей объявления, ключа и ассета отправляет объект на "
          "проверку, и он не показывается до её конца; у аккаунта, кампании и группы показы продолжаются. "
          "Сколько длится проверка и так ли это на практике - не проверено. "
          "https://developers.google.com/google-ads/api/docs/ads/upgraded-urls/supported-entities")
        changed_ads = {it["obj"]["resource"] for it in review_changes if it["obj"]["level"] == "ad"}
        stat = OrderedDict()
        for cid_, gid, rn, on in acc.ads:
            if on:
                stat.setdefault(cid_, OrderedDict()).setdefault(gid, []).append(rn in changed_ads)
        if changed_ads:
            p("")
            p("| Кампания | Включённых объявлений | из них меняется | Включённых групп | групп, где меняются ВСЕ включённые |")
            p("|---|---|---|---|---|")
            for cid_, grp in stat.items():
                total, hit = sum(map(len, grp.values())), sum(map(sum, grp.values()))
                if hit:
                    p(f"| {md(acc.campaigns[cid_]['name'])} | {total} | {hit} | {len(grp)} | "
                      f"{sum(all(v) for v in grp.values())} |")
            if not any(any(map(any, grp.values())) for grp in stat.values()):
                p("| (среди включённых объявлений изменений нет) | | | | |")
        p("")
    p("### ГЛАВНЫЙ РИСК: после очистки UTM не останется или utm_campaign неверный")
    p("")
    bad = [r for r in utm_rows if r["risk"] != "UTM в порядке"]
    if not utm_rows:
        p("Изменений нет - нечего оценивать.")
    elif not bad:
        p(f"Не найдено. Проверено показываемых единиц, затронутых планом: {len(utm_rows)} "
          f"(включённых {sum(r['unit']['enabled'] for r in utm_rows)}); у всех есть utm_source, utm_medium, utm_campaign "
          "и utm_campaign не расходится с суффиксом кампании.")
    else:
        p(f"Затронутых планом показываемых единиц {len(utm_rows)}, из них не в порядке после {len(bad)} "
          f"(ухудшений {sum(r['risk'].startswith('УХУДШЕНИЕ') for r in bad)}).")
        p("")
        p("| Оценка | Кампания, что показывается | Всего / включено | UTM до | UTM после | Суффикс после |")
        p("|---|---|---|---|---|---|")
        g = OrderedDict()
        for r in bad:
            key = (r["risk"], r["unit"]["campaign"]["name"], r["unit"]["kind"], r["before"]["utm"], r["after"]["utm"],
                   f"{r['after']['suffix_level']}: {r['after']['suffix']}" if r["after"]["suffix"] else "пусто")
            g.setdefault(key, []).append(r)
        for (risk, camp, kind, ub, ua, suf), rs in sorted(g.items(), key=lambda kv: not kv[0][0].startswith("УХУД")):
            p(f"| {md(risk)} | {md(with_status(acc, camp))}, {kind} | {len(rs)} / {sum(r['unit']['enabled'] for r in rs)} | {md(ub)} | "
              f"{md(ua)} | {md(suf)} |")
        samples = OrderedDict()
        for c in acc.scope:
            s = after[c["resource"]].get("final_url_suffix") or ""
            if all(k in dict(utm_pairs(s)) for k in UTM3):
                samples.setdefault(s, []).append(c["name"])
        p("")
        p("Вариант (новые метки не придуманы, решает пользователь): задать суффикс на уровне кампании по образцу уже "
          "действующих в этом аккаунте или поправить его там, где он неверный. Образцы:")
        for s, names in list(samples.items())[:8]:
            p(f"- {code(s)} - кампаний {len(names)}: {md('; '.join(names[:4]))}")
        if not samples:
            p("- в аккаунте нет ни одного суффикса кампании с тремя utm.")
    p("")
    p("### Суффиксы и шаблоны нижних уровней БЕЗ roistat, действующие вместо верхних (только отчёт, не меняем)")
    p("")
    if not overrides:
        p("Не найдено: у групп, объявлений, ключей, ассетов и групп PMax в отборе нет действующих (после плана) нижних "
          "суффиксов и шаблонов без roistat.")
    else:
        p("«UTM адреса» - это final_url + действующий суффикс; UTM из шаблонов сюда не входят.")
        p("")
        p("| Кампания | Уровень, поле | Значение | Единиц / включено | Что выше в этом поле | UTM адреса |")
        p("|---|---|---|---|---|---|")
        g = OrderedDict()
        for x in overrides:
            g.setdefault((x["campaign"], x["level"], x["field"], x["value"], x["relation"], x["foreign"], x["utm"]),
                         []).append(x)
        shown = sorted(g.items(), key=lambda kv: (not kv[0][4].startswith("ПЕРЕ"), not kv[0][5],
                                                  all(x["ok"] for x in kv[1]), -sum(x["enabled"] for x in kv[1])))
        for (camp, level, field, value, relation, foreign, utm), xs in shown[:60]:
            over = relation + (f": {code(xs[0]['overrides'])}" if relation.startswith("ПЕРЕ") else "")
            if foreign:
                over += f". ЧУЖАЯ МЕТКА: {md(foreign)}"
            p(f"| {md(with_status(acc, camp))} | {level}, {field} | {code(value)} | "
              f"{len(xs)} / {sum(x['enabled'] for x in xs)} | {over} | {md(utm)} |")
        if len(shown) > 60:
            p(f"| ... ещё {len(shown) - 60} строк в CSV | | | | | |")
    p("")
    p("### Требует решения / не правится")
    p("")
    other = [it for it in items if it["action"] in ("decision", "immutable", "filtered")]
    if not other:
        p("Таких объектов нет (редиректов на Roistat, нестандартных шаблонов, custom parameters, неизменяемых объявлений с "
          "roistat в отборе не найдено).")
    else:
        g = OrderedDict()
        for it in other:
            g.setdefault((ACTION_RU[it["action"]], it["reason"] or it["obj"]["immutable"], it["field"],
                          LEVEL_RU[it["obj"]["level"]]), []).append(it)
        for (act, reason, field, level), its in g.items():
            probe = list(OrderedDict.fromkeys(f"{i['validate']}: {i['error']}" if i["error"] else i["validate"]
                                              for i in its if i["validate"]))
            p(f"- {act}: {level}, {field}, полей {len(its)}, включены {sum(i['obj']['enabled'] for i in its)}. {md(reason)}"
              + (f". Пробная проверка validate_only: {md(' | '.join(probe))}" if probe else "")
              + f". Пример: {code(its[0]['before'])}")
    outside = [it for it in items if it["action"] == "out_of_scope"]
    if outside:
        p(f"- Вне отбора с roistat (не трогаем): объектов {len({i['obj']['resource'] for i in outside})}, все в CSV.")
    p("")
    p("### Результат validate_only (Google проверил, ничего не изменено)")
    p("")
    p("| Уровень | Операций (объектов) | Прошли | С ошибкой |")
    p("|---|---|---|---|")
    errors = defaultdict(list)
    vstats = []
    for level in LEVELS:
        grouped = group_ops([it for it in items if it["obj"]["level"] == level and it["action"] == "change" and it["validate"]])
        if not grouped:
            continue
        failed = [its for its in grouped.values() if any(i["validate"] != "прошла" for i in its)]
        vstats.append((level, len(grouped), len(grouped) - len(failed), len(failed)))
        p(f"| {LEVEL_RU[level]} | {len(grouped)} | {len(grouped) - len(failed)} | {len(failed)} |")
        for its in failed:
            errors[its[0]["error"]].append(f"{level} {its[0]['obj']['id']}")
    if not vstats:
        p("| - | 0 | 0 | 0 |")
    p("")
    if errors:
        p("Ошибки дословно:")
        for msg, objs in errors.items():
            p(f"- `{md(msg)}` - объектов {len(objs)}: {', '.join(objs[:10])}{' ...' if len(objs) > 10 else ''}")
    else:
        p("Ошибок validate_only по операциям плана нет.")
    p("")
    p(f"Файлы: `{out_dir / (label + '_объекты.csv')}`, `{out_dir / (label + '_UTM_после.csv')}`, "
      f"`{out_dir / (label + '_перекрытия_без_roistat.csv')}`.")
    section = out_dir / f"{label}_секция_плана.md"
    section.write_text("\n".join(L) + "\n", encoding="utf-8")
    return counts, vstats, errors, section


# ---------------------------------------------------------------- запуск

def main():
    ap = argparse.ArgumentParser(description="Убрать roistat* из URL-полей Google Ads. Без --execute только проверка (validate_only).")
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--client-folder", required=True, help="папка клиента в Клиенты/ (снимки и отчёты)")
    ap.add_argument("--since", default=(date.today() - timedelta(days=90)).isoformat(),
                    help="с какой даты кампания считается использовавшейся, ГГГГ-ММ-ДД (по умолчанию 90 дней назад)")
    ap.add_argument("--campaign", action="append", default=[], help="сузить: id или точное имя кампании, повторяемый")
    ap.add_argument("--levels", nargs="+", choices=[x for x in LEVELS if x in MUTATE], help="менять только эти уровни")
    ap.add_argument("--only-id", action="append", default=[], help="менять только объекты с этими id, повторяемый")
    ap.add_argument("--out-dir", help="куда писать отчёты (по умолчанию Статистика/ клиента)")
    ap.add_argument("--allow-utm-loss", action="store_true",
                    help="писать и те правки, после которых рабочие UTM пропадут или станут неверными")
    ap.add_argument("--restore", help="откат по JSON-снимку")
    ap.add_argument("--force-restore", action="store_true", help="откатывать и объекты, изменённые после записи")
    ap.add_argument("--execute", action="store_true", help="реально записать. Без флага - validate_only")
    args = ap.parse_args()
    try:
        date.fromisoformat(args.since)
    except ValueError:
        ap.error("--since: нужен формат ГГГГ-ММ-ДД")

    cid = args.customer_id.replace("-", "").strip()
    client = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    client.use_proto_plus = True    # в google-ads.yaml выключено, а скрипту нужны имена статусов и типов
    if args.restore:
        sys.exit(restore(client, cid, args))

    acc = Account(client, cid, args.since, args.campaign)
    acc.load()
    items = build_plan(acc, args.levels, set(args.only_id), args.since)
    acc.shared_ads_check([i["obj"]["resource"] for i in items if i["action"] == "change"])
    utm_rows, regress = analyse_utm(acc, items)
    overrides = override_report(acc, items)
    selected = [i for i in items if i["action"] == "change"]
    probes = [i for i in items if i["action"] == "immutable"]
    stats_dir = client_stats_dir(args.client_folder)
    out_dir = Path(args.out_dir).resolve() if args.out_dir else stats_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"

    print(f"Аккаунт {cid} ({acc.customer['name']}); отбор с {acc.since}: взято кампаний {len(acc.scope)} "
          f"из {len(acc.campaigns)}")

    if not args.execute:
        run_ops(client, cid, selected + probes, validate_only=True)
        snap_path = stats_dir / f"strip_roistat_plan_{stamp}.json"
        write_json(snap_path, snapshot_dict(acc, args, selected, "plan"))
    else:
        blocked = [i for i in selected if i["obj"]["resource"] in regress] if not args.allow_utm_loss else []
        selected = [i for i in selected if i not in blocked]
        if blocked:
            print(f"НЕ пишутся из-за риска потери UTM (нужен --allow-utm-loss): полей {len(blocked)}")
        snap_path = stats_dir / f"snapshot_before_strip_roistat_{stamp}.json"
        snap = snapshot_dict(acc, args, selected, "before_execute")
        write_json(snap_path, snap)
        print("Снимок «до» (записан до первой правки):", snap_path)
        run_ops(client, cid, selected, validate_only=False)
        results = {i["obj"]["resource"]: i for i in selected}
        for s in snap["items"]:
            it = results[s["resource"]]
            s["result"] = it.get("write", "") + (": " + it["error"] if it["error"] else "")
        write_json(snap_path, snap)

    acts = defaultdict(int)
    for i in items:
        acts[ACTION_RU[i["action"]]] += 1
    print("Полей по действиям:", dict(acts))
    bad = [r for r in utm_rows if r["risk"] != "UTM в порядке"]
    print(f"UTM: затронуто показываемых единиц {len(utm_rows)}, не в порядке после {len(bad)}, объектов с ухудшением "
          f"{len(regress)}; перекрытий без roistat (единиц) {len(overrides)}")
    if not args.execute:   # отчёты плана пишет только запуск без записи, чтобы запись их не затирала
        counts, vstats, errors, section = reports(acc, args, items, utm_rows, regress, overrides, out_dir)
        print("С Roistat по уровням (всего в отборе / реально включены / вне отбора):")
        for level, total, on, outside in counts:
            if total or outside:
                print(f"  {LEVEL_RU[level]}: {total} / {on} / {outside}")
        if not any(t for _, t, _, _ in counts):
            print("  в отборе не найдено; прочитано:", dict(acc.read_counts))
        for level, n, ok, fail in vstats:
            print(f"  validate_only {LEVEL_RU[level]}: операций {n}, прошли {ok}, ошибок {fail}")
        for msg, objs in errors.items():
            print(f"  ОШИБКА ({len(objs)}): {msg}")
        for i in probes:
            print(f"  пробная проверка неизменяемого {i['obj']['id']} {i['field']}: {i['validate']} {i['error']}")
        print("НИЧЕГО не изменено (validate_only). План-снимок:", snap_path)
        print("Отчёт:", section)
        return
    failed = [i for i in selected if i.get("write") != "прошла"]
    print(f"Запись: полей {len(selected)}, прошло {len(selected) - len(failed)}, ошибок {len(failed)}")
    for i in failed:
        print(f"  ОШИБКА {i['obj']['level']} {i['obj']['id']} {i['field']}: {i['error']}")
    ga = wrap_ga(client.get_service("GoogleAdsService"), SCRIPT)
    current = {}
    for level in {i["obj"]["level"] for i in selected}:
        current.update(read_current(ga, cid, level, [i["obj"]["resource"] for i in selected if i["obj"]["level"] == level]))
    mismatch = 0
    print("Прочитано обратно (было -> стало):")
    for i in selected:
        now = current.get(i["obj"]["resource"], {}).get(i["field"])
        ok = now == i["after"]
        mismatch += not ok
        print(f"  {i['obj']['level']} {i['obj']['id']} {i['field']}: {i['before']!r} -> {now!r}"
              + ("" if ok else "  !!! НЕ КАК В ПЛАНЕ"))
    again = Account(client, cid, args.since, args.campaign)
    again.load()
    left = [i for i in build_plan(again, None, set(), args.since) if i["action"] != "out_of_scope"]
    left_by = defaultdict(int)
    for i in left:
        left_by[LEVEL_RU[i["obj"]["level"]]] += 1
    print(f"Не как в плане: {mismatch}. Осталось полей с roistat в отборе:", dict(left_by) or 0)
    print("Откат: тот же --customer-id и --client-folder, --restore", snap_path, "(потом с --execute)")
    if failed or mismatch:
        sys.exit(2)


if __name__ == "__main__":
    main()
