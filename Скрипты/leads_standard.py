#!/usr/bin/env python
# coding: utf-8
"""Единый стандарт «заявка из Google Ads» (решение пользователя 2026-11-05). ТОЛЬКО ЧТЕНИЕ.

Заявка = уникальный звонок Ringostat (источник Google Ads, схема уникальности как в мониторе RedBird)
       + форма Supabase (без пачек-мусора, один телефон за день = одна форма; источник Google по `utm_source` или `gclid`).
Кампания:
  • звонок по UTM-метке Ringostat (динамический канал);
  • звонок из объявлений (статический канал, кампании в Ringostat нет) — по времени сопоставляется со строкой
    `call_view` Google Ads (время, длительность, кампания), допуск ±3 минуты;
  • форма — по `utm_campaign` (id кампании внутри метки), запасной вариант `utm_content`.
Что не входит в «Google»: формы Facebook, другие источники и формы без метки считаются отдельными строками («источник неизвестен»
не приписывается Google молча). Конверсии Google Ads в счёт заявок не входят, они выводятся только для сравнения.

Режим звонков из объявлений (решение пользователя 2026-11-16, только ProfiMet проверен):
  --calls-from-ads ringostat (по умолчанию, старое поведение)  звонок канала «Google CPC calls from ads» остаётся заявкой Ringostat,
        call_view лишь подставляет кампанию; строки call_view без пары в заявки не входят.
  --calls-from-ads call_view  звонки канала «calls from ads» (статический номер звонкового ассета; у ProfiMet +48579773187) из заявок
        Ringostat УБИРАЮТСЯ; заявкой становится каждая строка call_view за период (кампания известна Google Ads), кроме строк, уже
        посчитанных Ringostat по другим каналам (статика PMax, динамика, поиск) в пределах ±5 с (DUP_SEC): они не дублируются, есть счётчик «дубли».
        Динамика, статика PMax и формы Supabase не меняются. Те же фильтры, что у звонков Ringostat: в коде звонков нет фильтра по
        длительности и статусу (только call_type=in, источник Google, уникальность 60 дней по номеру, excluded_campaigns); у call_view
        номера звонящего нет, уникальность по номеру к нему не применима (повторные звонящие не отсекаются).

Сетевые кампании с одним статическим номером на сеть (2026-12-11): необязательный ключ `network_calls` в guard_config.yaml клиента
(since, click_action, networks: name / label / pool / campaigns = префиксы имён и меток / plan_row). Это ЕДИНСТВЕННЫЙ список сетей:
его читают сторож, этот стандарт и поток static офлайн-выгрузки (offline_streams.py). С `since` звонки сайта по сетевым кампаниям
кампании не приписываются (даже с покампанийной меткой) и идут строкой сети («Shop Network»), плановый проект - из plan_row.
Звонки пула «calls from ads» сетью не считаются. Нет ключа - поведение прежнее.

Запуск (из папки Скрипты):  PYTHONUTF8=1 python leads_standard.py --client ProfiMet [--from 2026-11-01] [--daily] [--calls-from-ads call_view]
Модуль: month_leads(folder, d0=None) → dict, его читает state_digest.py (раздел [4]).
"""
import argparse
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from gads_stats import GOOGLE_ADS_YAML  # noqa: E402

UNRESOLVED = "__unresolved_pmax__"   # как в gads_spend_guard_cpa.UNRESOLVED
MON_DIR = r"E:\PythonProjects\RedBird\monitoring scripts\monitoring"
WARSAW = "Europe/Warsaw"
MATCH_SEC = 180   # допуск сопоставления звонка Ringostat со строкой call_view
DUP_SEC = 5   # допуск «это один и тот же звонок» для поиска дублей call_view и Ringostat: у 209 пар за 01.08.2025–16.11.2026 сдвиг 0–4 с (замер 16.11.2026); ±180 с даёт случайные совпадения
ADS_POOL_MARK = "calls from ads"   # имя пула Ringostat «Google CPC calls from ads» = номер звонкового ассета (ProfiMet +48579773187, Коллтрекинг/Пул_номеров.yaml)


def _p9(phone):
    d = re.sub(r"\D", "", str(phone or ""))
    return d[-9:] if len(d) >= 9 else d


def _gads_client():
    from google.ads.googleads.client import GoogleAdsClient
    p = Path(GOOGLE_ADS_YAML)
    return GoogleAdsClient.load_from_storage(str(p if p.is_absolute() else HERE / p))


# ---------- сетевые кампании: один статический номер на сеть (2026-12-11) ----------
def _norm_label(x):
    """'general_pmax / in_market' и метка 'general_pmax_in_market' -> один ключ."""
    return re.sub(r"[\s/+_\-]+", "_", str(x or "").strip().lower()).strip("_")


def parse_networks(guard_cfg):
    """Ключ `network_calls` из guard_config.yaml -> {since, click_action, list} или None, если ключа нет."""
    raw = (guard_cfg or {}).get("network_calls")
    if not raw:
        return None
    nets = []
    for n in raw.get("networks") or []:
        prefixes = [_norm_label(x) for x in (n.get("campaigns") or []) if _norm_label(x)]
        if not n.get("name") or not prefixes:
            raise ValueError("guard_config network_calls: у каждой сети нужны name и campaigns")
        nets.append({"name": str(n["name"]), "label": _norm_label(n.get("label")), "prefixes": prefixes,
                     "pool": str(n.get("pool") or "").strip().lower(), "plan_row": n.get("plan_row")})
    if not nets:
        raise ValueError("guard_config network_calls: список networks пуст")
    return {"since": date.fromisoformat(str(raw.get("since") or "2000-01-01")), "click_action": str(raw.get("click_action") or ""),
            "list": nets}


def load_networks(folder):
    """Сети клиента по имени папки; нет guard_config.yaml или ключа - None."""
    path = HERE.parent / "Клиенты" / folder / "guard_config.yaml"
    return parse_networks(yaml.safe_load(path.read_text(encoding="utf-8"))) if path.exists() else None


def network_of(nets, value):
    """Сеть по имени кампании или метке utm_campaign (метка сети или префикс кампаний сети) -> dict или None."""
    v = _norm_label(value)
    if not nets or not v:
        return None
    for n in nets["list"]:
        if (n["label"] and v == n["label"]) or any(v == p or v.startswith(p + "_") for p in n["prefixes"]):
            return n
    return None


def call_network(nets, utm_campaign, camp, pool, day):
    """Имя сети для звонка сайта Ringostat или ''. Звонковый пул объявлений сетью не считается; раньше `since` - тоже."""
    pool_l = str(pool or "").lower()
    if not nets or day < nets["since"] or ADS_POOL_MARK in pool_l:
        return ""
    for n in nets["list"]:
        if n["pool"] and n["pool"] in pool_l:
            return n["name"]
    n = network_of(nets, utm_campaign) or network_of(nets, camp)
    return n["name"] if n else ""


def static_network(nets, call_label, call_pool):
    """Звонок на статический номер сети: метка звонка = метка сети или имя пула содержит `pool` сети -> dict или None."""
    pool_l, v = str(call_pool or "").lower(), _norm_label(call_label)
    for n in (nets or {}).get("list", []):
        if (n["label"] and v == n["label"]) or (n["pool"] and n["pool"] in pool_l):
            return n
    return None


def network_clicks(ga, cid, nets, d0):
    """Клики по номеру на сайте (конверсия `click_action`) по сетевым кампаниям: {(день, кампания): штук}. Действие второстепенное,
    поэтому all_conversions по самому действию; день - как в отчётах Ads (по дате клика по объявлению)."""
    start = max(pd.Timestamp(d0).date(), nets["since"])
    out = {}
    if not nets["click_action"] or start > date.today():
        return out
    q = ("SELECT campaign.name, segments.date, segments.conversion_action, metrics.all_conversions FROM campaign "
         f"WHERE segments.date BETWEEN '{start.isoformat()}' AND '{date.today().isoformat()}' "
         f"AND segments.conversion_action = 'customers/{cid}/conversionActions/{nets['click_action']}'")
    for r in ga.search(customer_id=cid, query=q):
        if network_of(nets, r.campaign.name):
            k = (r.segments.date, r.campaign.name)
            out[k] = out.get(k, 0.0) + r.metrics.all_conversions
    return {k: int(round(v)) for k, v in out.items()}


# ---------- Ringostat ----------
def ringostat_google_calls(cfg, m, id_to_name, nets=None):
    """Уникальные звонки Google Ads: DataFrame [ts (Варшава), day, camp, pool, net]. Логика `calls_by_day` сторожа, но по звонкам.
    nets (parse_networks): у звонка сайта по сети camp и net = имя сети; без nets net пустой."""
    rs = cfg["ringostat"]
    today = date.today()
    google_keywords = list(rs.get("source_filter", {}).get("include_keywords", ["google", "dspl", "kms"]))
    if "performance_max" not in google_keywords:
        google_keywords.append("performance_max")
    excluded = set(rs.get("excluded_campaigns", []))
    regex = rs.get("campaign_id_regex", r"s_(\d+)_")
    kw = rs.get("pmax_keywords", ["pmax", "performance max"])
    resp = requests.get(
        "https://api.ringostat.net/calls/list",
        params={"export_type": "json", "from": rs["date_from"], "to": today.strftime("%Y-%m-%d 23:59:59"),
                "fields": "calldate,caller,call_type,utm_source,utm_medium,utm_campaign,pool_name"},
        headers={"Content-Type": "application/json; charset=utf-8", "Auth-key": rs["auth_key"]}, timeout=180)
    resp.raise_for_status()
    df = pd.DataFrame(resp.json())
    if df.empty:
        return pd.DataFrame(columns=["ts", "day", "camp", "pool", "net"])
    for c in ("utm_source", "utm_medium", "utm_campaign", "pool_name"):
        df[c] = df[c].fillna("")
    # векторный разбор вместо построчного `m._parse_local_date` (12 с на 52 тыс. звонков ProfiMet; результат идентичен, проверено 05.11)
    df["call_date"] = pd.to_datetime(df["calldate"].astype(str).str.slice(0, 19), errors="coerce")
    bad = df["call_date"].isna()
    if bad.any():
        df.loc[bad, "call_date"] = df.loc[bad, "calldate"].apply(m._parse_local_date)
    df = df[df["call_date"].notna()].copy()
    df["date_only"] = df["call_date"].dt.date
    df["category"] = df.apply(lambda r: m.categorize_source(str(r["utm_source"]), str(r["utm_medium"]), google_keywords), axis=1)
    df.loc[df["utm_campaign"].isin(excluded), "category"] = "No Source"
    df = df[df["call_type"] == "in"].copy()
    if rs.get("unique_scheme", "channels") == "clients":
        df["client"] = df.apply(m._determine_client, axis=1)
        chain = df[df["client"].notna()].copy()
        chain["chain_key"] = chain["client"] + "|" + chain["caller"].astype(str)
    else:
        chain = df
        if not rs.get("count_other_channels", False):
            chain = df[df["category"].isin(m.TRACKED_CATEGORIES)].copy()
        chain["chain_key"] = chain["caller"].astype(str)
    cl = m._mark_new_calls(chain, int(rs.get("unique_window_days", 60)))
    cl = cl[(cl["category"] == m.GOOGLE_ADS) & (cl["call_type_unique"] == "unique")].copy()
    if cl.empty:
        return pd.DataFrame(columns=["ts", "day", "camp", "pool", "net"])
    static = rs.get("pmax_static_name", "")
    cl["camp"] = cl.apply(lambda r: m._resolve_campaign_name(r, id_to_name, UNRESOLVED, regex, kw, static), axis=1)
    cl["net"] = [call_network(nets, u, c, p, d) for u, c, p, d in zip(cl["utm_campaign"], cl["camp"], cl["pool_name"], cl["date_only"])]
    cl.loc[cl["net"] != "", "camp"] = cl.loc[cl["net"] != "", "net"]
    cl["ts"] = pd.to_datetime(cl["calldate"], utc=True).dt.tz_convert(WARSAW).dt.tz_localize(None)
    return pd.DataFrame({"ts": cl["ts"].values, "day": cl["date_only"].values, "camp": cl["camp"].values,
                         "pool": cl["pool_name"].values, "net": cl["net"].values}).reset_index(drop=True)


def call_view_rows(ga, cid, d0):
    q = ("SELECT call_view.start_call_date_time, call_view.call_duration_seconds, campaign.id, campaign.name FROM call_view "
         f"WHERE call_view.start_call_date_time >= '{d0} 00:00:00' ORDER BY call_view.start_call_date_time")
    rows = [(pd.Timestamp(r.call_view.start_call_date_time), int(r.call_view.call_duration_seconds), str(r.campaign.id), r.campaign.name)
            for r in ga.search(customer_id=cid, query=q)]
    return pd.DataFrame(rows, columns=["t", "dur", "cid", "camp"])


def attach_call_view(calls, cv):
    """Сопоставляет звонки Ringostat (кроме динамического пула) со строками call_view по времени.
    Кампанию из call_view подставляем только там, где Ringostat её не знает (статический канал «из объявлений»);
    где знает обоих, проверяем согласие. → (calls, строки call_view без пары, число расхождений кампании)."""
    calls = calls.copy()
    calls["via_call_view"] = False
    used, mismatch = set(), 0
    for i, r in calls.iterrows():
        if cv.empty or "_dyn" in str(r["pool"]).lower() or r.get("net"):   # звонок на номер сети со строками объявлений не связывается
            continue
        d = (cv["t"] - r["ts"]).abs().dt.total_seconds()
        cand = d[(d <= MATCH_SEC) & ~d.index.isin(used)]
        if not len(cand):
            continue
        j = cand.idxmin()
        used.add(j)
        if r["camp"] in (UNRESOLVED, "(без кампании)") or "calls from ads" in str(r["pool"]).lower():
            calls.at[i, "camp"] = cv.at[j, "camp"]
            calls.at[i, "via_call_view"] = True
        elif r["camp"] != cv.at[j, "camp"]:
            mismatch += 1
    return calls, cv[~cv.index.isin(used)], mismatch


def attach_call_view_as_leads(calls, cv):
    """Режим `--calls-from-ads call_view`. Звонки пула «calls from ads» убираем из заявок Ringostat. Остальные звонки получают
    кампанию из call_view там, где Ringostat её не знает, ровно как в старом режиме (attach_call_view, ±MATCH_SEC).
    Каждая строка call_view становится заявкой, КРОМЕ дублей: строка, у которой есть звонок любого другого канала Ringostat
    (статика, динамика, поиск) со временем ±DUP_SEC, уже посчитан Ringostat. Один звонок Ringostat гасит не более одной строки.
    → (calls, статистика)."""
    ads = calls["pool"].astype(str).str.lower().str.contains(ADS_POOL_MARK)
    other, n_ads = calls[~ads].reset_index(drop=True), int(ads.sum())
    other, _orph, mismatch = attach_call_view(other, cv)
    used, dup_dyn, dup_other, dup_wide = set(), 0, 0, 0
    keep = []
    for i, c in cv.iterrows():
        d = (other["ts"] - c["t"]).abs().dt.total_seconds()
        if len(d) and (d <= MATCH_SEC).any():
            dup_wide += 1                                # справочно: сколько строк было бы потеряно при допуске ±MATCH_SEC
        cand = d[(d <= DUP_SEC) & ~d.index.isin(used)]
        if len(cand):
            j = cand.idxmin()
            used.add(j)
            if "_dyn" in str(other.at[j, "pool"]).lower():
                dup_dyn += 1
            else:
                dup_other += 1
        else:
            keep.append(i)
    add = cv.loc[keep]
    new = pd.DataFrame({"ts": add["t"].values, "day": add["t"].dt.date.values, "camp": add["camp"].values,
                        "pool": "call_view", "net": "", "via_call_view": True})
    out = pd.concat([other, new], ignore_index=True).sort_values("ts").reset_index(drop=True)
    return out, {"ads_removed": n_ads, "cv_total": len(cv), "cv_added": len(add), "dup_other": dup_other, "dup_dyn": dup_dyn,
                 "dup_wide180": dup_wide, "cv_added_dur0": int((add["dur"] == 0).sum()), "mismatch": mismatch}


# ---------- Supabase ----------
def supabase_forms(cfg, m_ringostat, m_supabase, id_to_name, d0):
    """Настоящие формы: [day, p9, src (google/facebook/other/none), camp]. Мусорные пачки и повторы телефона за день убраны."""
    sb = cfg["supabase"]
    h = {"apikey": sb["secret_key"], "Authorization": f"Bearer {sb['secret_key']}"}
    since = (pd.Timestamp(d0) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    rows, off = [], 0
    while True:
        r = requests.get(f"{sb['url']}/rest/v1/{sb['table']}", headers={**h, "Range": f"{off}-{off + 999}"}, timeout=60,
                         params={"select": "phone,utm_source,utm_medium,utm_campaign,utm_content,gclid,created_at",
                                 "created_at": f"gte.{since}T00:00:00", "order": "created_at.asc"})
        r.raise_for_status()
        part = r.json()
        rows += part
        if len(part) < 1000:
            break
        off += 1000
    rows = m_supabase.mark_bursts(rows)
    rs = cfg.get("ringostat", {})
    regex = rs.get("campaign_id_regex", r"s_(\d+)_")
    kw = rs.get("pmax_keywords", ["pmax", "performance max"])
    out, seen = [], set()
    for x in rows:
        if x.get("_burst"):
            continue
        ts = pd.to_datetime(x["created_at"], utc=True).tz_convert(WARSAW)
        if ts.date() < pd.Timestamp(d0).date():
            continue
        p9 = _p9(x.get("phone"))
        key = (ts.date(), p9) if p9 else (ts.isoformat(), "")
        if key in seen:
            continue
        seen.add(key)
        s = str(x.get("utm_source") or "").lower()
        if "google" in s or (x.get("gclid") or "").strip():
            src = "google"
        elif any(t in s for t in ("facebook", "fb", "instagram", "ig")):
            src = "facebook"
        elif s or str(x.get("utm_medium") or "").strip() or str(x.get("utm_campaign") or "").strip():
            src = "other"
        else:
            src = "none"
        camp = ""
        if src == "google":
            for field in ("utm_campaign", "utm_content"):
                row = {"utm_source": x.get("utm_source") or "", "utm_campaign": x.get(field) or "", "pool_name": ""}
                camp = m_ringostat._resolve_campaign_name(row, id_to_name, UNRESOLVED, regex, kw, "")
                if camp not in ("(без кампании)", UNRESOLVED):
                    break
            else:
                camp = ""
        out.append({"day": ts.date(), "p9": p9, "src": src, "camp": camp, "has_phone": bool(p9)})
    return pd.DataFrame(out, columns=["day", "p9", "src", "camp", "has_phone"])


# ---------- Google Ads (расход и сравнение) ----------
def ads_month(ga, cid, d0, d1, form_action, ad_call_actions):
    cost, prim, forms, adcalls = {}, {}, {}, {}
    for r in ga.search(customer_id=cid, query=(
            "SELECT campaign.id, campaign.name, metrics.cost_micros, metrics.conversions FROM campaign "
            f"WHERE segments.date BETWEEN '{d0}' AND '{d1}'")):
        k = str(r.campaign.id)
        cost[k] = cost.get(k, 0.0) + r.metrics.cost_micros / 1e6
        prim[k] = prim.get(k, 0.0) + r.metrics.conversions
    for r in ga.search(customer_id=cid, query=(
            "SELECT campaign.id, segments.conversion_action_name, metrics.all_conversions FROM campaign "
            f"WHERE segments.date BETWEEN '{d0}' AND '{d1}' AND metrics.all_conversions > 0")):
        k, name = str(r.campaign.id), r.segments.conversion_action_name
        if name == form_action:
            forms[k] = forms.get(k, 0.0) + r.metrics.all_conversions
        elif name in ad_call_actions:
            adcalls[k] = adcalls.get(k, 0.0) + r.metrics.all_conversions
    return cost, prim, forms, adcalls


# ---------- живые карты для сторожа ----------
def live_maps(cfg, m_r, m_s, ga, cid, id_to_name, days=12, nets=None):
    """Для такта сторожа: счёт заявок по единому стандарту за последние `days` дней.
    → {'calls': {(день, кампания): звонки по метке Ringostat}, 'adcalls': {(день, кампания): звонки из объявлений по call_view},
       'forms': {(день, кампания): формы Google}, 'unattributed_today': формы Google без кампании сегодня,
       'ok': {'ringostat': bool, 'supabase': bool, 'call_view': bool}}. Источник, который не прочитался, даёт None в своём ключе.
    С nets (сетевые кампании) ещё 'network': {(день, сеть): звонки сайта, кампаниям не приписаны}, 'clicks': {(день, кампания):
    клики по номеру из Google Ads} и ok['ads_clicks']."""
    d0 = (date.today() - timedelta(days=days)).isoformat()
    out = {"calls": None, "adcalls": None, "forms": None, "unattributed_today": 0,
           "ok": {"ringostat": True, "supabase": True, "call_view": True}}
    calls = cv = None
    if nets:
        out.update({"network": None, "clicks": None})
        out["ok"]["ads_clicks"] = True
        try:
            out["clicks"] = network_clicks(ga, cid, nets, d0)
        except Exception as ex:   # noqa: BLE001
            out["ok"]["ads_clicks"] = False
            print(f"  клики по номеру (Google Ads): ошибка {type(ex).__name__}: {str(ex)[:100]}")
    try:
        calls = ringostat_google_calls(cfg, m_r, id_to_name, nets)
        calls = calls[calls["day"] >= pd.Timestamp(d0).date()].reset_index(drop=True)
    except Exception as ex:   # noqa: BLE001
        out["ok"]["ringostat"] = False
        print(f"  Ringostat: ошибка {type(ex).__name__}: {str(ex)[:100]}")
    try:
        cv = call_view_rows(ga, cid, d0)
    except Exception as ex:   # noqa: BLE001
        out["ok"]["call_view"] = False
        print(f"  call_view (звонки из объявлений): ошибка {type(ex).__name__}: {str(ex)[:100]}")
    if calls is not None:
        if cv is not None:
            calls, _orph, _mm = attach_call_view(calls, cv)
        else:
            calls["via_call_view"] = False
        cm, am, netm = {}, {}, {}
        for _, r in calls.iterrows():
            if r.get("net"):
                k = (r["day"].isoformat(), r["net"])
                netm[k] = netm.get(k, 0) + 1
                continue
            if r["camp"] in (UNRESOLVED, "(без кампании)"):
                continue
            k = (r["day"].isoformat(), r["camp"])
            (am if r["via_call_view"] else cm)[k] = (am if r["via_call_view"] else cm).get(k, 0) + 1
        out["calls"], out["adcalls"] = cm, (am if cv is not None else None)
        if nets:
            out["network"] = netm
    try:
        forms = supabase_forms(cfg, m_r, m_s, id_to_name, d0)
        g = forms[forms["src"] == "google"]
        fm = {}
        for _, r in g.iterrows():
            if r["camp"]:
                k = (r["day"].isoformat(), r["camp"])
                fm[k] = fm.get(k, 0) + 1
        out["forms"] = fm
        out["unattributed_today"] = int(((g["camp"] == "") & (g["day"] == date.today())).sum())
    except Exception as ex:   # noqa: BLE001
        out["ok"]["supabase"] = False
        print(f"  Supabase: ошибка {type(ex).__name__}: {str(ex)[:100]}")
    return out


# ---------- сборка ----------
def month_leads(folder, d0=None, d1=None, calls_from_ads="ringostat"):
    today = date.today()
    d0 = d0 or today.replace(day=1).isoformat()
    d1 = d1 or today.isoformat()
    import gads_spend_guard_cpa as G   # здесь, а не наверху: сторож сам импортирует этот модуль
    cdir = HERE.parent / "Клиенты" / folder
    gc = yaml.safe_load((cdir / "guard_config.yaml").read_text(encoding="utf-8"))
    cid = str(gc["customer_id"])
    m_r, m_s, _tg, cfg = G.load_monitoring(MON_DIR, str(Path(MON_DIR) / "config" / gc["monitoring_config"]))
    ga = _gads_client().get_service("GoogleAdsService")
    id_to_name = G.all_campaign_names(ga, cid)
    name_to_id = {v: k for k, v in id_to_name.items()}
    nets = parse_networks(gc)
    calls = ringostat_google_calls(cfg, m_r, id_to_name, nets)
    calls = calls[(calls["day"] >= pd.Timestamp(d0).date()) & (calls["day"] <= pd.Timestamp(d1).date())].reset_index(drop=True)
    cv = call_view_rows(ga, cid, d0)
    cv_stats = None
    if calls_from_ads == "call_view":
        cv = cv[cv["t"].dt.date <= pd.Timestamp(d1).date()].reset_index(drop=True)
        calls, cv_stats = attach_call_view_as_leads(calls, cv)
        cv_orphans, cv_mismatch = cv.iloc[0:0], cv_stats["mismatch"]
    else:
        calls, cv_orphans, cv_mismatch = attach_call_view(calls, cv)
    forms = supabase_forms(cfg, m_r, m_s, id_to_name, d0)
    forms = forms[forms["day"] <= pd.Timestamp(d1).date()]
    cost, prim, f_ads, c_ads = ads_month(ga, cid, d0, d1, gc.get("form_action", ""), list(gc.get("ad_call_actions") or []))
    plan_row_of = {str(c["id"]): c.get("plan_row") for c in gc.get("campaigns", [])}
    default_row = gc.get("default_plan_row")
    return {"folder": folder, "d0": d0, "d1": d1, "calls": calls, "forms": forms, "cv_orphans": cv_orphans, "cv_mismatch": cv_mismatch, "cv_total": len(cv), "cv_stats": cv_stats, "calls_from_ads": calls_from_ads, "cost": cost,
            "ads_primary": prim, "ads_forms": f_ads, "ads_adcalls": c_ads, "id_to_name": id_to_name, "name_to_id": name_to_id,
            "plan_row_of": plan_row_of, "default_row": default_row, "guard_cfg": gc,
            "net_rows": {n["name"]: n["plan_row"] for n in (nets or {}).get("list", [])}}


def by_plan_row(res):
    """{строка плана: {'attributed': заявки с кампанией или сетью, 'cost': расход}} + '__unassigned__' — заявки Google без кампании."""
    out, n2i = {}, res["name_to_id"]
    def row_of(cid_):
        return res["plan_row_of"].get(cid_) or res["default_row"] or "__single__"
    for cid_, c in res["cost"].items():
        out.setdefault(row_of(cid_), {"attributed": 0, "cost": 0.0})["cost"] += c
    un = 0
    for camp in list(res["calls"]["camp"]) + list(res["forms"].loc[res["forms"]["src"] == "google", "camp"]):
        cid_ = n2i.get(camp)
        if cid_:
            out.setdefault(row_of(cid_), {"attributed": 0, "cost": 0.0})["attributed"] += 1
        elif camp in res.get("net_rows", {}):   # звонок на номер сети: кампания неизвестна, проект известен
            out.setdefault(res["net_rows"][camp] or res["default_row"] or "__single__", {"attributed": 0, "cost": 0.0})["attributed"] += 1
        else:
            un += 1
    out["__unassigned__"] = un
    return out


def report(res, daily=False):
    calls, forms, n2i, i2n = res["calls"], res["forms"], res["name_to_id"], res["id_to_name"]
    print(f"=== Единый стандарт заявок Google Ads: {res['folder']}, {res['d0']} … {res['d1']} (только чтение) ===")
    print("Заявка = уникальный звонок Ringostat (Google Ads) + форма Supabase (без мусора, телефон за день один раз).")
    rows = {}
    def row(k):
        return rows.setdefault(k, {"dyn": 0, "adc": 0, "forms": 0})
    for _, r in calls.iterrows():
        k = n2i.get(r["camp"]) or (r["camp"] if r["camp"] in res.get("net_rows", {}) else None)
        (row(k) if k else row("__none__"))["adc" if r["via_call_view"] else "dyn"] += 1
    g = forms[forms["src"] == "google"]
    for _, r in g.iterrows():
        k = n2i.get(r["camp"])
        row(k if k else "__none__")["forms"] += 1
    ids = sorted(set(rows) | {k for k, v in res["cost"].items() if v > 0}, key=lambda x: (x == "__none__", i2n.get(x, x)))
    print(f"\n{'кампания':38} {'расход':>8} {'звонки':>7} {'из объявл.':>10} {'формы':>6} {'ИТОГО':>6} {'цена':>7} | {'Ads основн.':>11} {'Ads ф+зв':>8}")
    tot = {"cost": 0.0, "dyn": 0, "adc": 0, "forms": 0, "prim": 0.0, "fa": 0.0}
    for k in ids:
        rr = rows.get(k, {"dyn": 0, "adc": 0, "forms": 0})
        name = "(Google без кампании)" if k == "__none__" else i2n.get(k, k)
        cost = res["cost"].get(k, 0.0) if k != "__none__" else 0.0
        n = rr["dyn"] + rr["adc"] + rr["forms"]
        prim, fa = res["ads_primary"].get(k, 0.0), res["ads_forms"].get(k, 0.0) + res["ads_adcalls"].get(k, 0.0)
        print(f"{name[:38]:38} {cost:8.1f} {rr['dyn']:7d} {rr['adc']:10d} {rr['forms']:6d} {n:6d} {(cost / n if n else 0):7.1f} | {prim:11.1f} {fa:8.1f}")
        tot["cost"] += cost; tot["dyn"] += rr["dyn"]; tot["adc"] += rr["adc"]; tot["forms"] += rr["forms"]; tot["prim"] += prim; tot["fa"] += fa
    total = tot["dyn"] + tot["adc"] + tot["forms"]
    print(f"{'ВСЕГО Google Ads':38} {tot['cost']:8.1f} {tot['dyn']:7d} {tot['adc']:10d} {tot['forms']:6d} {total:6d} {(tot['cost'] / total if total else 0):7.1f} | {tot['prim']:11.1f} {tot['fa']:8.1f}")
    other = forms[forms["src"] != "google"].groupby("src").size().to_dict()
    nophone = int((~forms["has_phone"]).sum())
    print(f"\nФормы Supabase не из Google (не входят в счёт): Facebook {other.get('facebook', 0)}, другие источники {other.get('other', 0)}, "
          f"без метки (источник неизвестен) {other.get('none', 0)}. Форм без телефона {nophone}.")
    print(f"Если все формы без метки окажутся Google: заявок до {total + other.get('none', 0)}, цена от {(tot['cost'] / (total + other.get('none', 0)) if total + other.get('none', 0) else 0):.1f}.")
    orph = res["cv_orphans"]
    if res.get("cv_stats"):
        st = res["cv_stats"]
        print(f"РЕЖИМ call_view: убрано звонков Ringostat канала «calls from ads»: {st['ads_removed']}; строк call_view за период: {st['cv_total']}; "
              f"добавлено заявками: {st['cv_added']} (из них длительность 0 с: {st['cv_added_dur0']}); не добавлено как дубли звонков других каналов Ringostat: "
              f"{st['dup_other']} (не-динамические) + {st['dup_dyn']} (динамика), допуск ±{DUP_SEC} с; при допуске ±{MATCH_SEC} с было бы {st['dup_wide180']} (случайные совпадения); кампания у Ringostat и call_view расходится: {st['mismatch']}")
    else:
        print(f"Звонки Google Ads (call_view) за период: {res['cv_total']}; без пары среди уникальных звонков Ringostat: {len(orph)}"
            + (" (" + ", ".join(f"{t:%d.%m %H:%M}" for t in orph['t']) + "; это повторные звонящие или звонки вне учёта клиента, в заявки не входят)" if len(orph) else "")
            + f"; кампания у Ringostat и call_view расходится: {res['cv_mismatch']}")
    print("Колонки «Ads»: основные конверсии (то, что считала сводка раньше) и формы+звонки из объявлений по названиям действий. Не стандарт, только сравнение.")
    pr = by_plan_row(res)
    un = pr.pop("__unassigned__", 0)
    if len(pr) > 1 or "__single__" not in pr:
        print("\nПо плановым проектам (заявки только с известной кампанией):")
        for k, v in pr.items():
            print(f"  {k}: расход {v['cost']:.1f}, заявок {v['attributed']}")
        print(f"  не распределено по проектам (Google без кампании): {un}")
    if daily:
        print("\nПо дням (Google Ads): звонки / из объявлений / формы")
        d = {}
        for _, r in calls.iterrows():
            d.setdefault(r["day"], [0, 0, 0])[1 if r["via_call_view"] else 0] += 1
        for _, r in g.iterrows():
            d.setdefault(r["day"], [0, 0, 0])[2] += 1
        for k in sorted(d):
            print(f"  {k}: {d[k][0]} / {d[k][1]} / {d[k][2]}")


def main():
    ap = argparse.ArgumentParser(description="Единый стандарт заявки Google Ads (Ringostat + Supabase), только чтение")
    ap.add_argument("--client", required=True)
    ap.add_argument("--from", dest="d0")
    ap.add_argument("--to", dest="d1")
    ap.add_argument("--daily", action="store_true")
    ap.add_argument("--calls-from-ads", dest="cfa", choices=["ringostat", "call_view"], default="ringostat",
                    help="ringostat (по умолчанию) — как раньше; call_view — заявки по звонкам из объявлений берутся из call_view, канал «calls from ads» Ringostat не считается")
    a = ap.parse_args()
    report(month_leads(a.client, a.d0, a.d1, a.cfa), daily=a.daily)


if __name__ == "__main__":
    main()
