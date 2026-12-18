#!/usr/bin/env python
# coding: utf-8
"""Офлайн-выгрузка уникальных звонков Ringostat в Google Ads по идентификатору клика через Data Manager API.

Зачем: оптимизировать автоставки по уникальным звонкам (без повторов) и не терять звонки без согласия на cookie
(через GA4 доходило ~64%). gclid звонка лежит в метке `utm_content` как `gclid_<значение>`. Решения пользователя
2026-10-09 (выгрузка) и 2026-12-03 (правило уникальности `window`).

Правило уникальности (--unique-rule):
  ringostat (по умолчанию, прежнее поведение)  звонки utm_source=google, utm_medium=cpc с признаком Ringostat `unique_call=1`.
  window    первый входящий звонок номера за --window-days дней ТОЛЬКО среди звонков Google Ads (звонки из других источников
            цепочку не прерывают). «Звонок Google Ads» - категория монитора `sources.ringostat.categorize_source` с теми же
            ключевыми словами и excluded_campaigns, что в `leads_standard.ringostat_google_calls`; статические пулы, «calls from ads»
            и YouTube (yt_) входят и в цепочку, и в выгрузку. Окно считает `sources.ringostat._mark_new_calls` (тот же алгоритм).
            Статус и длительность звонка не фильтруются. История берётся на --window-days раньше начала периода (или с --history-from).
            Отличия от leads_standard: в цепочке нет SEO/Facebook/«без источника»; звонки со скрытым номером не объединяются в один
            «номер»; история начинается не с ringostat.date_from. Одна конверсия на номер на окно (с учётом реестра).
  --repeat-fallback  если у первого звонка окна идентификатора клика нет (и не вернулся), отправить самый ранний более поздний
            звонок того же окна, у которого он есть. НЕ отправляется, если любой более ранний звонок этого окна был из объявления
            (пул «calls from ads» / utm_campaign=calls_from_ads): Google может сам засчитать его «Звонком по объявлениям», вышла бы
            вторая конверсия на того же человека (решение пользователя 2026-12-03). Выключить исключение: --fallback-after-ads-call.
  --recover visits,forms,landing  вернуть недостающий идентификатор клика (по умолчанию выключено):
            visits  Supabase `<клиент>_visits` по client_id звонка = rngst_client_id (визит не позже 5 мин после звонка, не старше 90 дней,
                    самый поздний; образец visit_call_join.py);
            forms   Supabase, таблица заявок из конфига мониторинга: тот же телефон (9 последних цифр), форма не позже 5 мин после звонка,
                    не старше 90 дней, самая поздняя с идентификатором;
            landing gbraid/wbraid из поля `landing` самого звонка.
            gbraid/wbraid отправляются только в действие со счётом НЕ «одна на клик» (Google: One-per-click conversion actions cannot be
            used with BRAIDs); для действия ONE_PER_CLICK они считаются, но не отправляются.

Режимы (все по умолчанию БЕЗ записи):
  --create-action   создать конверсию «Ringostat — уникальный звонок (офлайн, gclid)»: загрузка кликов, «телефонный лид», один на клик,
                    окно 90 дней, ВТОРИЧНАЯ (не основная).
  --upload          выгрузить звонки за период (--days или --date-from/--date-to). Без --execute - проверка Data Manager `validateOnly`
                    (проверяет только формат: принадлежность и возраст клика Google проверяет асинхронно).
  --diagnose        вместе с --upload в режиме window: разбивки (без gclid по пулам, что возвращает каждый источник, контроль источников
                    на звонках с известным gclid, варианты выгрузки, старые клиенты). Телефоны не печатаются.
  --status          только чтение: статус обработки отправленных ранее пачек (requestStatus:retrieve) по requestId из реестра.
  --reconcile       только чтение (2026-12-10, модуль offline_reconcile.py): отправлено − отклонено − повторы клика = ожидаемо против
                    all_conversions_by_conversion_date действия, остаток по часам и дням, проверка кликов в click_view.
                    Потоки --streams, период --date-from/--date-to (по умолчанию весь реестр), --recover, --fresh-hours, --no-click-check.

Потоки (--streams, добавлены 2026-12-03; по умолчанию calls - прежнее поведение; forms и static только с --unique-rule window):
  calls   звонки со своим (или восстановленным --recover) идентификатором клика -> действие --action-name.
  forms   формы из таблицы заявок Supabase конфига мониторинга: идентификатор из строки, eventSource WEB, transactionId «form-<id>».
          Отсев: пачки мусора (правило монитора), тестовые метки, служебные заходы, строки без номера. Источник и проект - теми же
          функциями монитора, что у звонков (categorize_source, _determine_client); форма с идентификатором клика без utm_source
          считается google/cpc. Действие --action-name-forms.
  static  звонки на статические пулы по паре с нажатием на номер (функции tel_click_call_join.py): ровно одно нажатие на тот же номер
          за 60 с, кампания нажатия совпала с пулом (--pair-campaign), посетитель не серийный (--serial-min), не тест, не звонок из
          объявления, в нажатии есть идентификатор клика. Действие --action-name-static.
  Цепочка и «одна конверсия на номер за окно» общие: засчитывается первое обращение (звонок или форма). Если первое обращение окна
  с идентификатором относится к невыбранному потоку, окно считается занятым. --chain-key config (проект + номер по unique_scheme
  конфига) | number (только номер). Звонки из объявлений при потоках forms/static дополнительно узнаются по call_view (--no-ad-call-view).
  Реестры свои на поток: offline_unique_calls_uploaded.csv, offline_unique_forms_uploaded.csv, offline_unique_static_uploaded.csv;
  защита от повтора читает все три. Без действия в аккаунте и без --execute всё считается, проверка Data Manager пропускается.

Реестр `Клиенты/<клиент>/Статистика/offline_unique_calls_uploaded.csv` (id звонка Ringostat = transactionId): отправленное не повторяется;
в режиме window не отправляется и второй звонок номера внутри окна. С 2026-12-03 колонки `click_source`, `click_type`, `unique_rule`
(у старых строк пустые; перед добавлением колонок реестр копируется рядом). Телефонов в реестре нет.

Ключи: Ringostat и Supabase - из конфига мониторинга, имя берётся из `Клиенты/<клиент>/guard_config.yaml` (monitoring_config) или
--monitoring-config; токен Data Manager - secrets/datamanager_token.json (datamanager_auth.py); Google Ads - secrets/google-ads.yaml.
Ежедневный запуск - обёртка run_offline_calls.ps1.

Использование (из папки Скрипты):
    python gads_offline_unique_calls.py --customer-id 7552781705 --client-folder ProfiMet --create-action [--execute]
    python gads_offline_unique_calls.py --customer-id 7552781705 --client-folder ProfiMet --upload [--days 90] [--execute]
    python gads_offline_unique_calls.py --customer-id 7552781705 --client-folder ProfiMet --upload --days 90 --unique-rule window --window-days 60 --diagnose
    python gads_offline_unique_calls.py --customer-id 7552781705 --client-folder ProfiMet --status
    python gads_offline_unique_calls.py --customer-id 8826134558 --client-folder EkspertAgro --upload --days 90 --unique-rule window --window-days 60 --streams calls,forms,static --repeat-fallback
    python gads_offline_unique_calls.py --customer-id 8826134558 --client-folder EkspertAgro --create-action --streams calls,forms,static
"""
import argparse
import csv
import json
import os
import re
import shutil
import time
from collections import defaultdict
from pathlib import Path
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import yaml
from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException

import leads_standard as L
from _config import VAULT_ROOT, client_stats_dir
from gads_spend_guard_cpa import load_monitoring
from gads_stats import GOOGLE_ADS_YAML

ACTION_NAME = "Ringostat — уникальный звонок (офлайн, gclid)"
TZ = ZoneInfo("Europe/Warsaw")   # меняется аргументом --tz
FIELDS = "calldate,caller,disposition,billsec,duration,call_type,uniqueid,utm_source,utm_medium,utm_campaign,utm_content,pool_name,unique_call,client_id,landing"
LEDGER_NAME = "offline_unique_calls_uploaded.csv"
LEDGER_BASE = ["uniqueid", "uploaded_at", "call_time", "utm_campaign", "pool_name", "gclid_prefix", "result"]
LEDGER_EXTRA = ["click_source", "click_type", "unique_rule"]
GCLID_RE = re.compile(r"gclid[_=]([A-Za-z0-9_\-]{20,})")
CLICK_RE = re.compile(r"^[A-Za-z0-9_\-]{20,}$")
CLICK_TYPES = ("gclid", "wbraid", "gbraid")   # порядок предпочтения, как у Google Ads
RECOVER_SOURCES = ("visits", "forms", "landing")
STREAMS = ("calls", "forms", "static")        # --streams; значения по умолчанию на поток (имя и категория переопределяются аргументами)
STREAM_DEFAULTS = {
    "calls": {"title": "звонки", "name": ACTION_NAME, "category": "PHONE_CALL_LEAD", "ledger": LEDGER_NAME, "event_source": "PHONE"},
    "forms": {"title": "формы", "name": "Форма — уникальная (офлайн, gclid)", "category": "SUBMIT_LEAD_FORM",
              "ledger": "offline_unique_forms_uploaded.csv", "event_source": "WEB"},
    "static": {"title": "статические звонки по нажатиям", "name": "Ringostat Static Matched", "category": "PHONE_CALL_LEAD",
               "ledger": "offline_unique_static_uploaded.csv", "event_source": "PHONE"},
}
CATEGORIES = ("PHONE_CALL_LEAD", "SUBMIT_LEAD_FORM", "CONTACT", "IMPORTED_LEAD", "QUALIFIED_LEAD")
CLICK_MAX_AGE = pd.Timedelta(days=90)         # дальше Google клик не принимает
CLICK_AFTER_CALL = pd.Timedelta(minutes=5)    # допуск «запись о визите/форме чуть позже звонка» (visit_call_join.py)


class UploadError(Exception):
    """Сбой отправки: в режиме --loop-min не роняет цикл, в разовом запуске даёт код выхода 1."""


class NoTable(UploadError):
    """Таблицы в Supabase нет."""


def find_action(client, ga, cid, name=ACTION_NAME, removed=False):
    """Действие с этим именем: по умолчанию среди не удалённых; removed=True - только среди удалённых."""
    safe = name.replace("\\", "\\\\").replace("'", "\\'")
    q = ("SELECT conversion_action.resource_name, conversion_action.id, conversion_action.status, conversion_action.primary_for_goal, "
         "conversion_action.counting_type, conversion_action.category, conversion_action.type, "
         "conversion_action.click_through_lookback_window_days "
         f"FROM conversion_action WHERE conversion_action.name = '{safe}' AND conversion_action.status {'=' if removed else '!='} 'REMOVED'")
    for r in ga.search(customer_id=cid, query=q):
        return r.conversion_action
    return None


def create_action(client, ga, cid, execute, name=ACTION_NAME, category="PHONE_CALL_LEAD"):
    """Создаёт вторичное действие загрузки кликов. → False, если имя занято (отказ), иначе True."""
    E = client.enums
    existing = find_action(client, ga, cid, name)
    if existing:
        print("Конверсия уже есть:", existing.resource_name, "| основная:", existing.primary_for_goal)
        if name != ACTION_NAME:
            print(f"  имя «{name}» занято - отказ, не создаю")
        return False
    gone = find_action(client, ga, cid, name, removed=True)
    if gone:
        print(f"Имя «{name}» занято удалённой конверсией {gone.resource_name} - отказ, не создаю")
        return False
    print(f"было: действия «{name}» в аккаунте {cid} нет")
    print(f"станет: «{name}» | UPLOAD_CLICKS | {category} | ENABLED | одна на клик | окно клика 90 дн. | ВТОРИЧНАЯ (не основная)")
    op = client.get_type("ConversionActionOperation")
    a = op.create
    a.name = name
    a.type_ = E.ConversionActionTypeEnum.UPLOAD_CLICKS
    a.category = getattr(E.ConversionActionCategoryEnum, category)
    a.status = E.ConversionActionStatusEnum.ENABLED
    a.counting_type = E.ConversionActionCountingTypeEnum.ONE_PER_CLICK
    a.click_through_lookback_window_days = 90
    a.primary_for_goal = False
    req = client.get_type("MutateConversionActionsRequest")
    req.customer_id = cid
    req.operations.append(op)
    req.validate_only = not execute
    try:
        resp = client.get_service("ConversionActionService").mutate_conversion_actions(request=req)
    except GoogleAdsException as ex:
        print("ОШИБКА от Google Ads:")
        for err in ex.failure.errors[:5]:
            print("  -", err.message)
        raise SystemExit(1)
    if not execute:
        print("Проверка создания конверсии пройдена. НИЧЕГО не создано (validate_only).")
        return True
    print("Создана:", resp.results[0].resource_name)
    got = find_action(client, ga, cid, name)
    print("Прочитано обратно:", got.resource_name, "| статус", E.ConversionActionStatusEnum.ConversionActionStatus.Name(got.status),
          "| основная:", got.primary_for_goal,
          "| категория", E.ConversionActionCategoryEnum.ConversionActionCategory.Name(got.category),
          "| счёт", E.ConversionActionCountingTypeEnum.ConversionActionCountingType.Name(got.counting_type),
          "| окно клика", got.click_through_lookback_window_days)
    return True


# ---------- конфиг клиента ----------
def client_context(folder, cid, monitoring_config=None):
    """Модули проекта мониторинга и конфиг клиента. Конфиг обязан принадлежать тому же аккаунту, что --customer-id."""
    guard = VAULT_ROOT / "Клиенты" / folder / "guard_config.yaml"
    gc = yaml.safe_load(guard.read_text(encoding="utf-8")) if guard.exists() else {}
    name = monitoring_config or gc.get("monitoring_config")
    if not name:
        raise SystemExit(f"нет monitoring_config: ни в {guard}, ни в --monitoring-config")
    m_r, m_s, _tg, cfg = load_monitoring(L.MON_DIR, str(Path(L.MON_DIR) / "config" / name))
    ids = {str(x).replace("-", "") for x in (gc.get("customer_id"), (cfg.get("google_ads") or {}).get("customer_id")) if x}
    if ids and cid not in ids:
        raise SystemExit(f"СТОП: --customer-id {cid} не совпадает с аккаунтом в конфигах клиента {folder} ({', '.join(sorted(ids))})")
    return m_r, m_s, cfg


# ---------- Ringostat ----------
def fetch_calls(auth_key, date_from, date_to):
    r = requests.get(
        "https://api.ringostat.net/calls/list",
        params={"export_type": "json", "from": f"{date_from} 00:00:00", "to": f"{date_to} 23:59:59", "fields": FIELDS},
        headers={"Content-Type": "application/json; charset=utf-8", "Auth-key": auth_key},
        timeout=600,
    )
    r.raise_for_status()
    try:
        data = r.json()
    except ValueError:
        raise UploadError("Ringostat вернул не список звонков: " + r.text[:200])
    df = pd.DataFrame(data)
    if df.empty:
        df = pd.DataFrame(columns=FIELDS.split(","))
    for c in df.columns:
        if c != "unique_call":
            df[c] = df[c].fillna("")
    df["unique_call"] = pd.to_numeric(df["unique_call"], errors="coerce").fillna(0).astype(int)
    df["uniqueid"] = df["uniqueid"].astype(str)
    df["start"] = pd.to_datetime(df["calldate"], utc=True, errors="coerce").dt.tz_convert(TZ)
    # день звонка и порядок в цепочке - по локальному времени Ringostat, как в leads_standard
    df["call_date"] = pd.to_datetime(df["calldate"].astype(str).str.slice(0, 19), errors="coerce")
    df = df[df.call_date.notna() & df.start.notna()].copy()
    df["date_only"] = df.call_date.dt.date
    df["own_gclid"] = df.utm_content.astype(str).str.extract(GCLID_RE.pattern, expand=False).fillna("")
    return df.reset_index(drop=True)


def classify(df, cfg, m):
    """Категория звонка - той же функцией монитора и с теми же настройками, что в leads_standard.ringostat_google_calls."""
    rs = cfg["ringostat"]
    kw = list(rs.get("source_filter", {}).get("include_keywords", ["google", "dspl", "kms"]))
    if "performance_max" not in kw:
        kw.append("performance_max")
    cat = pd.Series([m.categorize_source(str(a), str(b), kw) for a, b in zip(df.utm_source, df.utm_medium)], index=df.index, dtype=object)
    cat[df.utm_campaign.isin(set(rs.get("excluded_campaigns", [])))] = "No Source"
    return cat


def number_key(row):
    """Ключ номера; скрытый номер (нет цифр) - отдельный «номер» на каждый звонок."""
    caller = str(row.caller)
    return caller if len(re.sub(r"\D", "", caller)) >= 7 else "hidden:" + str(row.uniqueid)


def phone_key(row):
    """Ключ номера, общий для звонков и форм: последние 9 цифр (формат номера в таблице заявок и в Ringostat разный)."""
    key = number_key(row)
    return key if key.startswith("hidden:") else L._p9(key)


def build_chain(df, cfg, m, window_days, hist_from, key_mode="config", norm_phone=False):
    """Входящие звонки Google Ads с hist_from, помеченные unique/repeat по окну; group - окно номера (его первый звонок).
    df может содержать и формы (kind='form'); тогда norm_phone=True. key_mode: config - ключ по unique_scheme конфига
    (clients: проект + номер), number - только номер (проект всё равно определяется, звонки без проекта не входят)."""
    key_of = phone_key if norm_phone else number_key
    rs = cfg["ringostat"]
    ch = df[(df.call_type == "in") & (df.category == m.GOOGLE_ADS) & (df.date_only >= hist_from)
            & (df.utm_campaign.astype(str).str.strip().str.lower() != "test")].copy()
    if rs.get("unique_scheme", "channels") == "clients":
        ch["client"] = ch.apply(m._determine_client, axis=1)
        ch = ch[ch.client.notna()].copy()
        ch["chain_key"] = [f"{c}|{key_of(r)}" if key_mode == "config" else key_of(r) for c, r in zip(ch.client, ch.itertuples())]
    else:
        ch["chain_key"] = [key_of(r) for r in ch.itertuples()]
    if ch.empty:
        return ch.assign(call_type_unique=[], group=[])
    ch = m._mark_new_calls(ch, window_days)
    seq = (ch.call_type_unique == "unique").astype(int).groupby(ch.chain_key).cumsum()
    ch["group"] = ch.chain_key + "#" + seq.astype(str)
    return ch


# ---------- Supabase ----------
def sb_rows(sb, table, since=None, select="*"):
    hd = {"apikey": sb["secret_key"], "Authorization": "Bearer " + sb["secret_key"]}
    params = {"select": select, "order": "created_at.asc,id.asc"}
    if since:
        params["created_at"] = f"gte.{since}T00:00:00"
    rows, off = [], 0
    while True:
        r = requests.get(f"{sb['url']}/rest/v1/{table}", headers={**hd, "Range": f"{off}-{off + 999}"}, params=params, timeout=120)
        if r.status_code not in (200, 206):
            kind = NoTable if r.status_code == 404 or "PGRST205" in r.text[:300] else UploadError
            raise kind(f"Supabase, таблица {table}: HTTP {r.status_code} {r.text[:150]}")
        part = r.json()
        rows += part
        if len(part) < 1000:
            return rows
        off += 1000


def table_state(sb, table):
    """«есть, строк N» | «нет таблицы» | «ошибка чтения HTTP …» - одной строкой, без чтения данных."""
    r = requests.get(f"{sb['url']}/rest/v1/{table}", params={"select": "*"}, timeout=60,
                     headers={"apikey": sb["secret_key"], "Authorization": "Bearer " + sb["secret_key"], "Range": "0-0", "Prefer": "count=exact"})
    if r.status_code == 404 or "PGRST205" in r.text[:300]:
        return "нет таблицы"
    if r.status_code not in (200, 206):
        return f"ошибка чтения HTTP {r.status_code}"
    return "есть, строк " + r.headers.get("content-range", "/?").split("/")[-1]


def sibling_table(cfg, suffix):
    """Таблица рядом с таблицей заявок клиента: <префикс>_leads → <префикс>_<suffix>."""
    return re.sub(r"_leads$", "", cfg["supabase"]["table"]) + "_" + suffix


def click_record(x):
    """Запись визита/формы → {ts, campaign, gclid, wbraid, gbraid}; тестовые и обрезанные идентификаторы отброшены."""
    if str(x.get("utm_campaign") or "").strip().lower() == "test":
        return None
    rec = {"ts": pd.to_datetime(x.get("created_at"), utc=True), "campaign": str(x.get("utm_campaign") or "")}
    for t in CLICK_TYPES:
        v = str(x.get(t) or "").strip()
        rec[t] = v if CLICK_RE.match(v) and not v.lower().startswith("test") else ""
    return rec if any(rec[t] for t in CLICK_TYPES) else None


def index_records(rows, key_of):
    out = defaultdict(list)
    for x in rows:
        k, rec = key_of(x), click_record(x)
        if k and rec:
            out[k].append(rec)
    for v in out.values():
        v.sort(key=lambda r: r["ts"])
    return out


def latest_before(index, key, ts):
    for rec in reversed(index.get(key, [])):
        if ts - CLICK_MAX_AGE <= rec["ts"] <= ts + CLICK_AFTER_CALL:
            return rec
    return None


def load_sources(cfg, names, hist_from, visits_table, missing_ok=False):
    """{'visits': индекс по rngst_client_id, 'forms': индекс по 9 цифрам телефона} для запрошенных источников.
    missing_ok (диагностика): отсутствующая таблица не ошибка, а пустой источник и запись в out['missing']."""
    out = {"visits": {}, "forms": {}, "visits_start": None, "raw_counts": {}, "missing": {}}

    def read(source, table):
        try:
            return sb_rows(sb, table, since)
        except NoTable:
            if not missing_ok:
                raise
            out["missing"][source] = table
            return []
    since = (pd.Timestamp(hist_from) - CLICK_MAX_AGE).strftime("%Y-%m-%d")
    sb = cfg["supabase"]
    if "visits" in names:
        rows = read("visits", visits_table)
        out["visits"] = index_records(rows, lambda x: str(x.get("rngst_client_id") or ""))
        out["raw_counts"]["visits"] = len(rows)
        if rows:
            out["visits_start"] = min(pd.to_datetime(x["created_at"], utc=True) for x in rows)
    if "forms" in names:
        rows = read("forms", sb["table"])
        out["forms"] = index_records(rows, lambda x: L._p9(x.get("phone")) if len(L._p9(x.get("phone"))) == 9 else "")
        out["raw_counts"]["forms"] = len(rows)
    return out


def source_record(call, source, src):
    if source == "visits":
        return latest_before(src["visits"], str(call.client_id), call.start) if call.client_id else None
    if source == "forms":
        p = L._p9(call.caller)
        return latest_before(src["forms"], p, call.start) if len(p) == 9 else None
    found = dict(re.findall(r"[?&](gbraid|wbraid)=([A-Za-z0-9_\-]{20,})", str(call.landing)))   # source == "landing"
    return {"ts": call.start, "campaign": "", "gclid": "", "wbraid": found.get("wbraid", ""), "gbraid": found.get("gbraid", "")} if found else None


def resolve_click(call, recover, src, braid_ok):
    """→ (источник, тип, значение) или None. Свой gclid звонка всегда первым; дальше пара с нажатием (поток static), затем
    источники в порядке --recover. У формы идентификатор только из самой строки (источник «row»)."""
    if getattr(call, "kind", "call") == "form":
        if call.own_gclid:
            return ("row", "gclid", call.own_gclid)
        for t in ("wbraid", "gbraid") if braid_ok else ():
            if getattr(call, "own_" + t):
                return ("row", t, getattr(call, "own_" + t))
        return None
    if call.own_gclid:
        return ("call", "gclid", call.own_gclid)
    tap = src.get("tap", {}).get(call.uniqueid)
    if tap:
        for t in CLICK_TYPES if braid_ok else ("gclid",):
            if tap.get(t):
                return ("tap", t, tap[t])
    recs = [(s, source_record(call, s, src)) for s in recover]
    for types in (("gclid",), ("wbraid", "gbraid") if braid_ok else ()):
        for s, rec in recs:
            for t in types:
                if rec and rec[t]:
                    return (s, t, rec[t])
    return None


# ---------- реестр ----------
def read_ledger(path, resend_before=None):
    """resend_before «ГГГГ-ММ-ДД ЧЧ:ММ:СС» — записи реестра, отправленные РАНЬШЕ этого момента, считаются неотправленными
    (нужно, когда Google отклонил загрузку целиком, напр. TOO_RECENT_CONVERSION_ACTION 2026-10-09)."""
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if resend_before:
        rows = [r for r in rows if r.get("uploaded_at", "") >= resend_before]
    return rows


def prepare_ledger(path):
    """Создаёт реестр или добавляет новые колонки в конец, не меняя старые значения. Перед переписыванием - копия рядом."""
    header = LEDGER_BASE + LEDGER_EXTRA
    if not path.exists():
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            csv.writer(f).writerow(header)
        return header
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    old = rows[0]
    add = [c for c in LEDGER_EXTRA if c not in old]
    if not add:
        return old
    backup = path.with_name(f"{path.stem}_before_columns_{datetime.now(TZ):%Y%m%d_%H%M%S}.csv")
    shutil.copy2(path, backup)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(old + add)
        w.writerows(r + [""] * (len(old) + len(add) - len(r)) for r in rows[1:])
    os.replace(tmp, path)
    print("Реестр: добавлены колонки", ", ".join(add), "| копия до изменения:", backup)
    return old + add


def append_ledger(path, entries):
    header = prepare_ledger(path)
    with open(path, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=header, restval="", extrasaction="ignore")
        w.writerows(entries)


def sent_dates_by_number(ledger_rows, df, chain):
    """{ключ номера: [даты уже отправленных звонков]}. Номер берётся из Ringostat по uniqueid (в реестре телефонов нет)."""
    key_by_id = {r.uniqueid: number_key(r) for r in df.itertuples()}
    if len(chain):
        key_by_id.update(dict(zip(chain.uniqueid, chain.chain_key)))
    day_by_id = dict(zip(df.uniqueid, df.date_only))
    out = defaultdict(list)
    for row in ledger_rows:
        u = row.get("uniqueid", "")
        if str(row.get("result", "")).startswith("отправлено") and u in key_by_id:
            out[key_by_id[u]].append(day_by_id[u])
    return out


def add_foreign_form_sent(sent, form_rows, identity, chain, key_mode, by_project, hist_from):
    """Отправки из реестра форм, когда формы в цепочку не входят: номер (и проект) формы переносится на ключи цепочки звонков.
    → сколько отправленных форм (не старше начала истории) опознать не удалось."""
    keys = defaultdict(set)
    for r in chain.itertuples():
        keys[(r.client if by_project and key_mode == "config" else None, L._p9(r.caller))].add(r.chain_key)
    lost = 0
    for row in form_rows:
        if not str(row.get("result", "")).startswith("отправлено"):
            continue
        found = identity.get(row.get("uniqueid", ""))
        if not found or len(found[0]) < 9:
            lost += str(row.get("call_time", ""))[:10] >= hist_from.isoformat()
            continue
        p9, project, day = found
        for k in keys.get((project if by_project and key_mode == "config" else None, p9), ()):
            sent.setdefault(k, []).append(day)
    return lost


# ---------- отбор ----------
def stream_of(item):
    if getattr(item["call"], "kind", "call") == "form":
        return "forms"
    return "static" if item["source"] == "tap" else "calls"


def is_ad_call(call):
    """Звонок по номеру из объявления. Отдельной функции в мониторе и leads_standard нет: берётся тот же признак, что в leads_standard
    (константа ADS_POOL_MARK в имени пула), плюс метка-заглушка, которую Ringostat ставит таким звонкам (utm_campaign=calls_from_ads)."""
    return (L.ADS_POOL_MARK in str(call.pool_name).lower() or str(call.utm_campaign).strip().lower() == "calls_from_ads"
            or bool(getattr(call, "ad_view", False)))   # ad_view - звонок найден в call_view (колонка есть только при --ad-call-view)


def plan_window(chain, d_from, d_to, window_days, recover, src, braid_ok, fallback, done, sent, after_ad_call=False):
    """Кандидаты по окнам номеров. → (список dict к отправке, счётчики, список исключённых из-за звонка из объявления).
    Номер получает не больше одной конверсии за окно. Поздний звонок окна (fallback) не отправляется, если любой более ранний звонок
    того же окна был из объявления (Google может сам засчитать его «Звонком по объявлениям»), пока не задан after_ad_call."""
    st = defaultdict(int)
    found = []
    for _, g in chain.groupby("group", sort=False):
        calls = list(g.itertuples())
        anchor = calls[0]
        in_period = d_from <= anchor.date_only <= d_to
        st["anchors"] += in_period
        click, pick, blocked = resolve_click(anchor, recover, src, braid_ok), anchor, False
        if not click and fallback:
            for n, c in enumerate(calls[1:], 1):
                click = resolve_click(c, recover, src, braid_ok)
                if click:
                    pick = c
                    blocked = not after_ad_call and any(is_ad_call(p) for p in calls[:n])
                    break
        if not click:
            st["anchors_no_click"] += in_period
            continue
        if not d_from <= pick.date_only <= d_to:
            continue
        if any(c.uniqueid in done for c in calls):
            st["window_already_sent"] += 1
            continue
        found.append(({"call": pick, "source": click[0], "type": click[1], "value": click[2], "fallback": pick is not anchor, "anchor": anchor}, blocked))
    taken = {k: list(v) for k, v in sent.items()}
    out, excluded = [], []
    for item, blocked in sorted(found, key=lambda x: x[0]["call"].start):
        call = item["call"]
        if any(abs((call.date_only - d).days) <= window_days for d in taken.get(call.chain_key, [])):
            st["number_sent_within_window"] += 1
            continue
        if blocked:   # не отправляется и потому «номер окна» не занимает
            excluded.append(item)
            continue
        taken.setdefault(call.chain_key, []).append(call.date_only)
        out.append(item)
    return out, st, excluded


def sent_click_values(ledger_rows, df, src):
    """Полные идентификаторы клика уже отправленных звонков (в реестре только 12 знаков): свой gclid звонка или, для возвращённых,
    повторный поиск в источнике с проверкой префикса. → (множество, сколько отправленных строк восстановить не удалось)."""
    by_id = {r.uniqueid: r for r in df.itertuples()}
    values, lost, seen = set(), 0, set()
    for row in ledger_rows:
        u = row.get("uniqueid", "")
        if u in seen or not str(row.get("result", "")).startswith("отправлено"):
            continue
        seen.add(u)
        call, source, value = by_id.get(u), row.get("click_source") or "call", ""
        if call is not None:
            if source == "row":
                value = getattr(call, "own_" + (row.get("click_type") or "gclid"), "")
            elif source == "tap":
                value = src.get("tap", {}).get(u, {}).get(row.get("click_type") or "gclid", "")
            elif source == "call":
                value = call.own_gclid
            else:
                rec = source_record(call, source, src) if source == "landing" or src.get(source) else None
                value = (rec or {}).get(row.get("click_type") or "gclid", "")
        if value and value.startswith(row.get("gclid_prefix", "")):
            values.add(value)
        else:
            lost += 1
    return values, lost


def pool_pairs(title, items):
    """Разрез «пул первого звонка окна → пул отправляемого (позднего) звонка» и кампании позднего звонка."""
    print(f"\n{title}: {len(items)}")
    if not items:
        return
    pairs = pd.Series([f"{i['anchor'].pool_name} → {i['call'].pool_name}" for i in items])
    print("  пул первого звонка окна → пул позднего звонка:")
    for k, v in pairs.value_counts().items():
        print(f"    {k:60} {v}")
    print("  по utm_campaign позднего звонка:")
    for k, v in pd.Series([i["call"].utm_campaign or "(пусто)" for i in items]).value_counts().items():
        print(f"    {k:60} {v}")


def select_ringostat(df, d_from, d_to, done):
    """Прежнее правило (без изменений по смыслу): utm_source=google, utm_medium=cpc, unique_call=1, свой gclid."""
    g = df[(df.utm_source == "google") & (df.utm_medium == "cpc") & (df.unique_call == 1)
           & (df.date_only >= d_from) & (df.date_only <= d_to)]
    with_gclid = g[g.own_gclid != ""]
    print(f"уникальных Google CPC: {len(g)}; с gclid: {len(with_gclid)}; без gclid: {len(g) - len(with_gclid)}")
    todo = with_gclid[~with_gclid.uniqueid.isin(done)]
    print("уже выгружено ранее:", len(with_gclid) - len(todo), "| к выгрузке:", len(todo))
    return [{"call": r, "source": "call", "type": "gclid", "value": r.own_gclid, "fallback": False} for r in todo.itertuples()]


# ---------- отправка ----------
DM_URL = "https://datamanager.googleapis.com/v1/events:ingest"
DM_STATUS_URL = "https://datamanager.googleapis.com/v1/requestStatus:retrieve"
LOGIN_ACCOUNT = "3023486398"  # менеджерский аккаунт; запасное значение, если в secrets/google-ads.yaml нет login_customer_id
BATCH = 2000


def dm_headers():
    t = json.load(open(Path(__file__).resolve().parent / "secrets" / "datamanager_token.json", encoding="utf-8"))
    tok = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": t["client_id"], "client_secret": t["client_secret"],
        "refresh_token": t["refresh_token"], "grant_type": "refresh_token"}, timeout=60).json()
    if "access_token" not in tok:
        raise UploadError("не получен токен Data Manager: " + str(tok.get("error", "нет access_token")))
    return {"Authorization": "Bearer " + tok["access_token"], "Content-Type": "application/json"}


def send_batch(headers, cid, login, action_id, events, execute):
    """Отправляет пачку. Data Manager отвергает ВСЮ пачку при ошибке формата — плохие события выбрасываем и повторяем."""
    bad = {}
    work = list(enumerate(events))
    while work:
        body = {"destinations": [{"operatingAccount": {"accountType": "GOOGLE_ADS", "accountId": cid},
                                  "loginAccount": {"accountType": "GOOGLE_ADS", "accountId": login},
                                  "productDestinationId": str(action_id)}],
                "events": [e for _, e in work], "validateOnly": not execute}
        r = requests.post(DM_URL, headers=headers, json=body, timeout=120)
        if r.status_code == 200:
            return r.json().get("requestId", ""), bad, [i for i, _ in work]
        try:
            details = r.json()["error"].get("details", [])
            idx = [int(m) for d in details for v in d.get("fieldViolations", [])
                   for m in re.findall(r"events\[(\d+)\]", v.get("field", ""))]
            msg = r.json()["error"]["message"]
        except Exception:
            raise UploadError(f"ОШИБКА Data Manager API {r.status_code}: {r.text[:300]}")
        if not idx:
            raise UploadError(f"ОШИБКА Data Manager API {r.status_code}: {msg[:300]}")
        drop = {work[k][0] for k in set(idx) if k < len(work)}
        for orig in drop:
            bad[orig] = msg[:120]
        work = [(o, e) for o, e in work if o not in drop]
    return "", bad, []


def send(cid, login, action_id, items, ledger_path, rule, execute, event_source="PHONE"):
    events = [{"adIdentifiers": {it["type"]: it["value"]}, "eventTimestamp": it["call"].start.isoformat(),
               "transactionId": str(it["call"].uniqueid), "eventSource": event_source} for it in items]
    headers = dm_headers()
    n_sent, n_bad, request_ids, shown = 0, 0, [], 0
    for i in range(0, len(events), BATCH):
        chunk, chunk_ev = items[i:i + BATCH], events[i:i + BATCH]
        rid, bad, ok_idx = send_batch(headers, cid, login, action_id, chunk_ev, execute)
        request_ids.append(rid)
        n_sent += len(ok_idx)
        n_bad += len(bad)
        for k, msg in list(bad.items())[:max(0, 8 - shown)]:
            print("  отвергнуто:", chunk[k]["call"].uniqueid, chunk[k]["call"].utm_campaign, msg)
            shown += 1
        if execute:   # реестр пишется после каждой пачки: сбой следующей не теряет отправленное
            now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
            results = [(chunk[k], "отправлено " + rid) for k in ok_idx] + [(chunk[k], "отвергнуто: " + m) for k, m in bad.items()]
            append_ledger(ledger_path, [{
                "uniqueid": it["call"].uniqueid, "uploaded_at": now, "call_time": it["call"].start.isoformat(),
                "utm_campaign": it["call"].utm_campaign, "pool_name": it["call"].pool_name, "gclid_prefix": it["value"][:12],
                "result": res, "click_source": it["source"], "click_type": it["type"],
                "unique_rule": rule + ("+fallback" if it["fallback"] else "")} for it, res in results])
    print(f"{'отправлено' if execute else 'проверка пройдена'}: принято {n_sent}, отвергнуто при проверке формата {n_bad}")
    if not execute:
        print("НИЧЕГО не выгружено (validateOnly). Проверен только формат: клик Google проверяет асинхронно после настоящей отправки (--status).")
        return
    print("Реестр:", ledger_path, "| requestId:", request_ids[:3])
    print("Обработка событий в Google идёт асинхронно: конверсии появятся в отчётах через несколько часов.")


def show_status(folder):
    files = [client_stats_dir(folder) / STREAM_DEFAULTS[s]["ledger"] for s in STREAMS]
    ledgers = [(p, read_ledger(p)) for p in files]
    extra = [x for x in ledgers[1:] if x[1]]                      # реестры форм и статики - только если в них что-то есть
    since = (datetime.now(TZ) - timedelta(days=49)).strftime("%Y-%m-%d")   # статус хранится около 50 дней
    headers = dm_headers()
    for path, rows in ledgers[:1] + extra:
        if extra:
            print(f"\nРеестр {path.name}:")
        show_ledger_status(rows, since, headers)


def show_ledger_status(rows, since, headers):
    req = defaultdict(list)
    for x in rows:
        parts = str(x.get("result", "")).split()
        if len(parts) == 2 and parts[0] == "отправлено":
            req[parts[1]].append(x)
    print(f"{'отправлено':19} {'событий':>7}  статус / ошибки обработки")
    for rid, xs in req.items():
        if xs[0]["uploaded_at"] < since:
            continue
        r = requests.get(DM_STATUS_URL, headers=headers, params={"requestId": rid}, timeout=60)
        if r.status_code != 200:
            print(f"{xs[0]['uploaded_at']:19} {len(xs):7}  HTTP {r.status_code} {r.text[:120]}")
            continue
        for d in r.json().get("requestStatusPerDestination", []):
            errs = {e.get("reason", "?").replace("PROCESSING_ERROR_REASON_", ""): int(e.get("recordCount", 0))
                    for e in d.get("errorInfo", {}).get("errorCounts", [])}
            warns = {e.get("reason", "?").replace("PROCESSING_WARNING_REASON_", ""): int(e.get("recordCount", 0))
                     for e in d.get("warningInfo", {}).get("warningCounts", [])}
            print(f"{xs[0]['uploaded_at']:19} {len(xs):7}  {d.get('requestStatus')} {errs or ''} {('предупреждения ' + str(warns)) if warns else ''}")


# ---------- диагностика (только чтение) ----------
def count_table(title, series, top=20):
    print(f"\n{title}")
    if not len(series):
        print("  (пусто)")
        return
    for k, v in series.value_counts().head(top).items():
        print(f"  {str(k) or '(пусто)':40} {v}")


def diagnose(a, cfg, m, df, chain, d_from, d_to, hist_from, src, braid_ok, done, sent, items):
    anchors = chain[(chain.call_type_unique == "unique") & (chain.date_only >= d_from) & (chain.date_only <= d_to)]
    period = (df.date_only >= d_from) & (df.date_only <= d_to)
    old = df[period & (df.utm_source == "google") & (df.utm_medium == "cpc") & (df.unique_call == 1)]
    old_ids = set(old.uniqueid)
    in_ga = chain[(chain.date_only >= d_from) & (chain.date_only <= d_to)]
    print(f"\n===== ДИАГНОСТИКА {a.client_folder}, звонки {d_from} … {d_to}, окно {a.window_days} дн., история цепочки с {hist_from} =====")
    print(f"входящих звонков Google Ads в периоде: {len(in_ga)}; из них не google/cpc: {int(((in_ga.utm_source != 'google') | (in_ga.utm_medium != 'cpc')).sum())}; "
          f"со скрытым номером: {int(in_ga.chain_key.str.contains('hidden:').sum())}")
    std = L.ringostat_google_calls(cfg, m, {})
    std = std[(std.day >= d_from) & (std.day <= d_to)]
    print(f"{'уникальных по новому правилу (window)':55} {len(anchors)}; с gclid {int((anchors.own_gclid != '').sum())}; без {int((anchors.own_gclid == '').sum())}")
    print(f"{'уникальных по unique_call (google/cpc, прежнее)':55} {len(old)}; с gclid {int((old.own_gclid != '').sum())}; без {int((old.own_gclid == '').sum())}")
    print(f"{'уникальных по leads_standard (цепочка с SEO/FB/без ист.)':55} {len(std)}")
    both = len(old_ids & set(anchors.uniqueid))
    print(f"пересечение window и unique_call: {both}; только window: {len(anchors) - both}; только unique_call: {len(old_ids) - both}")
    if len(df) and df.date_only.min() < hist_from:
        full = build_chain(df, cfg, m, a.window_days, df.date_only.min())
        fa = full[(full.call_type_unique == "unique") & (full.date_only >= d_from) & (full.date_only <= d_to)]
        diff = len(set(fa.uniqueid) ^ set(anchors.uniqueid))
        print(f"чувствительность к началу истории: при истории с {df.date_only.min()} уникальных {len(fa)}, расходящихся звонков {diff}")
    count_table("уникальные (window) без своего gclid по pool_name:", anchors[anchors.own_gclid == ""].pool_name)
    missing = src.get("missing", {})
    for s, table in missing.items():
        print(f"\n{s}: нет таблицы {table} - в разбивках ниже источник пуст (нули означают «нет таблицы», а не «не нашлось»)")

    # возврат: каждый источник сам по себе
    nog = [r for r in anchors.itertuples() if not r.own_gclid]
    by_group = {k: list(v.itertuples()) for k, v in chain.groupby("group", sort=False)}
    rows = []
    for r in nog:
        v, f, ld = (source_record(r, s, src) for s in RECOVER_SOURCES)
        later = by_group[r.group][1:]
        rows.append({"pool": r.pool_name, "всего": 1,
                     "визит:gclid": bool(v and v["gclid"]), "визит:только braid": bool(v and not v["gclid"]),
                     "форма:gclid": bool(f and f["gclid"]), "форма:только braid": bool(f and not f["gclid"]),
                     "landing:braid": bool(ld),
                     "поздний звонок:свой gclid": any(c.own_gclid for c in later),
                     "визит|форма:gclid": bool((v and v["gclid"]) or (f and f["gclid"])),
                     "есть braid, нет gclid": bool((v or f or ld) and not ((v and v["gclid"]) or (f and f["gclid"])))})
    print("\nвозврат идентификатора для уникальных без своего gclid (каждый источник независимо, строки = пулы):")
    if rows:
        t = pd.DataFrame(rows).groupby("pool").sum(numeric_only=True).astype(int)
        t.loc["ИТОГО"] = t.sum()
        print(t.T.to_string())
    n_fb = sum(1 for r in nog if any(c.own_gclid for c in by_group[r.group][1:]))
    both_c = sum(1 for r in nog if any(c.own_gclid for c in by_group[r.group][1:])
                 and any((x := source_record(r, s, src)) and x["gclid"] for s in ("visits", "forms")))
    print(f"(в) поздний звонок того же окна со своим gclid: {n_fb}; из них первый звонок возвращается и визитом/формой: {both_c}")
    print(f"gbraid/wbraid в действии: {'отправляются' if braid_ok else 'НЕ отправляются (счёт ONE_PER_CLICK)'}")
    for field in ("utm_content", "utm_campaign", "landing"):
        s = in_ga[field].astype(str)
        print(f"  звонки Google Ads периода, поле {field}: с gbraid/wbraid {int(s.str.contains('braid=|braid_', regex=True).sum())} из {len(s)}")

    # контроль на звонках, где gclid известен
    print("\nКОНТРОЛЬ источников на входящих звонках Google Ads с известным (своим) gclid:")
    print(f"  {'источник':8} {'срез':16} {'всего':>6} {'нашёл':>6} {'совпал':>7} {'другой':>7} {'только braid':>12} {'визит/форма позже звонка':>25}")
    known = in_ga[in_ga.own_gclid != ""]
    for s in ("visits", "forms"):
        if s in missing:
            print(f"  {s:8} нет таблицы {missing[s]}")
            continue
        base = known
        if s == "visits" and src["visits_start"] is not None:
            base = known[known.start >= src["visits_start"]]
        for label, part in (("все звонки", base), ("только уникальные", base[base.call_type_unique == "unique"])):
            n = ok = other = braid = late = 0
            for r in part.itertuples():
                x = source_record(r, s, src)
                if not x:
                    continue
                if not x["gclid"]:
                    braid += 1
                    continue
                n += 1
                late += x["ts"] > r.start
                ok += x["gclid"] == r.own_gclid
                other += x["gclid"] != r.own_gclid
            print(f"  {s:8} {label:16} {len(part):6} {n:6} {ok:7} {other:7} {braid:12} {late:25}" + (f"   совпало {ok / n:.0%}" if n else ""))
    for s in ("visits", "forms"):
        pools = defaultdict(lambda: [0, 0, 0])
        for r in nog:
            x = source_record(r, s, src)
            if x and x["gclid"] and r.utm_campaign and r.utm_campaign != "calls_from_ads" and x["campaign"]:
                p = pools[r.pool_name]
                p[0] += 1
                p[1] += x["campaign"] == r.utm_campaign
                p[2] += x["ts"] > r.start
        for pool, (n, same, late) in pools.items():
            print(f"  возвращённые без своего gclid, {s}, {pool}: сравнимо по utm_campaign {n}, кампания совпала {same}, запись позже звонка {late}")

    # варианты
    print("\nВАРИАНТЫ: сколько новых к отправке (с учётом реестра и «одна на номер за окно»):")
    print(f"  {'--recover':18} {'без fallback':>12} {'--repeat-fallback':>18}")
    for rec in ((), ("visits",), ("forms",), ("visits", "forms")):
        n = [len(plan_window(chain, d_from, d_to, a.window_days, rec, src, braid_ok, fb, done, sent, a.fallback_after_ads_call)[0]) for fb in (False, True)]
        print(f"  {','.join(rec) or '(выкл)':18} {n[0]:12} {n[1]:18}")

    # старое правило после нового
    oldnew = old[(old.own_gclid != "") & ~old.uniqueid.isin(done)]
    print(f"\nпрежнее правило сейчас отправило бы новых: {len(oldnew)}; из них не входят в текущий отбор window: {int((~oldnew.uniqueid.isin([i['call'].uniqueid for i in items])).sum())}")
    sent_old_repeat = chain[chain.uniqueid.isin(done) & (chain.call_type_unique != "unique") & (chain.date_only >= d_from) & (chain.date_only <= d_to)]
    print(f"уже отправлено раньше, а по новому правилу это повтор: {len(sent_old_repeat)}")

    # независимая сверка возвращённых визитом: gbraid визита против gbraid в landing самого звонка
    cross = defaultdict(int)
    for it in items:
        if it["source"] != "visits":
            continue
        v, ld = source_record(it["call"], "visits", src), source_record(it["call"], "landing", src)
        cross["в landing звонка нет gbraid" if not (ld and ld["gbraid"]) else "gbraid совпал" if v["gbraid"] == ld["gbraid"] else "gbraid другой"] += 1
    if cross:
        print("\nк отправке с gclid из визита, сверка gbraid визита с landing звонка:", dict(cross))
    # номера, звонившие раньше
    by_num = defaultdict(list)
    for r in df[df.call_type == "in"].itertuples():
        by_num[number_key(r)].append((r.start, r.date_only, r.category))
    print(f"\nК ОТПРАВКЕ: был ли номер у нас раньше (входящие с {df.date_only.min()}):")
    print(f"  {'группа':46} {'всего':>6} {'номер скрыт':>12} {'звонил раньше':>14} {'раньше окна':>12} {'другой источник в окне':>23}")
    for label, part in (("все к отправке", items), ("добавлены новым правилом (не unique_call=1)", [i for i in items if i["call"].uniqueid not in old_ids])):
        hidden = ever = long_ago = recent_other = 0
        for it in part:
            c = it["call"]
            hidden += number_key(c).startswith("hidden:")
            prev = [p for p in by_num[number_key(c)] if p[0] < c.start]
            ever += bool(prev)
            long_ago += any((c.date_only - p[1]).days > a.window_days for p in prev)
            recent_other += any(p[2] != m.GOOGLE_ADS and (c.date_only - p[1]).days <= a.window_days for p in prev)
        print(f"  {label:46} {len(part):6} {hidden:12} {ever:14} {long_ago:12} {recent_other:23}")


def summarize(items, split_date):
    if not items:
        return
    t = pd.DataFrame([{"camp": i["call"].utm_campaign or "(пусто)", "pool": i["call"].pool_name, "day": pd.Timestamp(i["call"].date_only),
                       "source": i["source"] + ":" + i["type"] + (" (поздний звонок окна)" if i["fallback"] else "")} for i in items])
    count_table("по кампаниям (utm_campaign):", t.camp, 40)
    count_table("по пулам:", t.pool)
    count_table("по источнику идентификатора клика:", t.source)
    print("\nпо месяцам даты звонка:")
    for k, v in t.day.dt.strftime("%Y-%m").value_counts().sort_index().items():
        print(f"  {k}: {v}")
    print("по неделям (понедельник):")
    for k, v in (t.day - pd.to_timedelta(t.day.dt.weekday, unit="D")).dt.strftime("%Y-%m-%d").value_counts().sort_index().items():
        print(f"  {k}: {v}")
    if split_date:
        n = int((t.day < pd.Timestamp(split_date)).sum())
        print(f"с датой звонка до {split_date}: {n}; с {split_date}: {len(t) - n}")


def check_actions(client, ga, cid, a):
    """Действия выбранных потоков. С --execute отсутствие любого - стоп до всякой отправки."""
    actions = {s: find_action(client, ga, cid, a.action_names[s]) for s in a.streams}
    missing = [s for s in a.streams if not actions[s]]
    if missing and a.execute:
        extra = "" if a.streams == ("calls",) else " (нет: " + ", ".join(f"«{a.action_names[s]}»" for s in missing) + ")"
        raise SystemExit("конверсия не создана: сначала --create-action --execute" + extra)
    for s in missing:
        print(f"действия «{a.action_names[s]}» (поток {s}) в аккаунте нет: подсчёт идёт полностью, проверка Data Manager будет пропущена")
    # gbraid/wbraid - только если ВСЕ действия есть и считают не «одна на клик» (недостающее создаётся как «одна на клик»)
    braid_ok = all(x is not None and client.enums.ConversionActionCountingTypeEnum.ConversionActionCountingType.Name(x.counting_type)
                   != "ONE_PER_CLICK" for x in actions.values())
    return actions, braid_ok


def finalize(items, excluded, now, since, quiet=False):
    """Поток каждого кандидата, отсев звонков моложе 10 минут и --since."""
    for i in items + excluded:
        i["stream"] = stream_of(i)
    ready = now - timedelta(minutes=10)
    items = [i for i in items if i["call"].start < ready]
    excluded = [i for i in excluded if i["call"].start < ready]
    if since:
        n = len(items)
        items = [i for i in items if i["call"].date_only >= date.fromisoformat(since)]
        excluded = [i for i in excluded if i["call"].date_only >= date.fromisoformat(since)]
        if not quiet:
            print(f"--since {since}: отсечено звонков раньше этой даты {n - len(items)}")
    return items, excluded


def upload(client, ga, cid, a):
    m_r, m_s, cfg = client_context(a.client_folder, cid, a.monitoring_config)
    streams = a.streams
    extended = streams != ("calls",)
    actions, braid_ok = check_actions(client, ga, cid, a)
    now = datetime.now(TZ)
    d_to = date.fromisoformat(a.date_to) if a.date_to else now.date()
    d_from = date.fromisoformat(a.date_from) if a.date_from else d_to - timedelta(days=a.days)
    stats_dir = client_stats_dir(a.client_folder)
    ledger_paths = {s: stats_dir / STREAM_DEFAULTS[s]["ledger"] for s in STREAMS}
    # защита от повтора читает реестры всех потоков; --resend-before действует только на реестры выбранных
    ledgers = {s: read_ledger(p, a.resend_before if s in streams else None) for s, p in ledger_paths.items()}
    ledger = [r for s in STREAMS for r in ledgers[s]]
    done = {r["uniqueid"] for r in ledger}
    window_rows = any(str(r.get("unique_rule", "")).startswith("window") for r in ledger)
    hist_from = date.fromisoformat(a.history_from) if a.history_from else d_from - timedelta(days=a.window_days)
    fetch_from = d_from
    if a.unique_rule == "window" or window_rows:
        fetch_from = hist_from
    if a.diagnose:
        full = str(cfg["ringostat"].get("date_from", hist_from))[:10]
        fetch_from = min(date.fromisoformat(full), hist_from)
    # до сегодня: уже отправленный более поздний звонок номера тоже должен быть виден при заданном --date-to
    df = fetch_calls(cfg["ringostat"]["auth_key"], fetch_from.isoformat(), now.date().isoformat())
    df["category"] = classify(df, cfg, m_r)
    print(f"звонков Ringostat за {fetch_from} … {now.date()}: {len(df)}; период выгрузки {d_from} … {d_to}; правило: {a.unique_rule}"
          + (f"; потоки: {','.join(streams)}; ключ цепочки: {a.chain_key}" if extended or a.chain_key != "config" else ""))

    streams_mod = None
    form_foreign = bool(ledgers["forms"]) and "forms" not in streams
    use_call_view = a.ad_call_view if a.ad_call_view is not None else extended
    if extended or form_foreign or use_call_view:
        import offline_streams as streams_mod
    ad_ids, ad_stats = set(), None
    if use_call_view:
        ad_ids, ad_stats = streams_mod.ad_call_view_ids(df, client, cid, hist_from, now.date(), TZ)
        df["ad_view"] = df.uniqueid.isin(ad_ids)
        pool = df[(df.call_type == "in") & (df.date_only >= hist_from)]
        ad_stats["входящих с признаком «из объявления» по пулу или метке Ringostat"] = int(
            sum(L.ADS_POOL_MARK in str(p).lower() or str(c).strip().lower() == "calls_from_ads"
                for p, c in zip(pool.pool_name, pool.utm_campaign)))

    # формы: в цепочке (поток forms) или только как защита по реестру форм
    form_rows, form_stats, form_sources, universe = None, None, {}, df
    forms_since = (hist_from - timedelta(days=1)).isoformat()
    if "forms" in streams or form_foreign:
        form_rows = sb_rows(cfg["supabase"], cfg["supabase"]["table"], forms_since)
    if "forms" in streams:
        forms, form_stats = streams_mod.form_events(form_rows, m_s, TZ)
        forms["category"] = classify(forms, cfg, m_r)
        in_period = forms[(forms.date_only >= d_from) & (forms.date_only <= d_to)]
        google = in_period[in_period.category == m_r.GOOGLE_ADS]
        form_sources = {"форм после отсева в периоде": len(in_period), "из них источник Google Ads": len(google),
                        "  с gclid": int((google.own_gclid != "").sum()),
                        "  без gclid, но с gbraid/wbraid": int(((google.own_gclid == "") & ((google.own_wbraid != "") | (google.own_gbraid != ""))).sum()),
                        "не Google Ads, но с gclid (в цепочку не входят)": int(((in_period.category != m_r.GOOGLE_ADS) & (in_period.own_gclid != "")).sum())}
        calls = df.assign(kind="call", own_wbraid="", own_gbraid="")
        if "ad_view" not in calls.columns:
            calls["ad_view"] = False
        universe = pd.concat([calls, forms.assign(ad_view=False, own_wbraid=forms.own_wbraid, own_gbraid=forms.own_gbraid)],
                             ignore_index=True)

    src = {"visits": {}, "forms": {}, "visits_start": None}
    if a.unique_rule == "window":
        need = ("visits", "forms") if a.diagnose else a.recover
        if {"visits", "forms"} & set(need):
            src = load_sources(cfg, need, hist_from, a.visits_table or sibling_table(cfg, "visits"), missing_ok=a.diagnose)

    # статика: пары «нажатие - звонок»
    static_info = None
    taps_table = (a.tel_clicks_table or sibling_table(cfg, "tel_clicks")) if (extended or a.diagnose) else None
    if "static" in streams:
        try:
            raw = pd.DataFrame(sb_rows(cfg["supabase"], taps_table))
        except NoTable:
            if a.execute:
                raise SystemExit(f"СТОП: поток static, а таблицы нажатий {taps_table} нет")
            print(f"{taps_table}: нет таблицы - поток static пуст")
            raw = pd.DataFrame()
        if len(raw):
            google_ids = set(df.uniqueid[(df.call_type == "in") & (df.category == m_r.GOOGLE_ADS)])
            try:
                static_info = streams_mod.static_pairs(raw, cfg["ringostat"]["auth_key"], hist_from.isoformat(), now.date().isoformat(), a.tz,
                                                       google_ids, ad_ids, d_from, d_to, a.serial_min, a.pair_campaign, a.static_numbers,
                                                       networks=L.load_networks(a.client_folder))   # сети клиента из guard_config.yaml
            except SystemExit as ex:   # функции tel_click_call_join.py на сбой отвечают SystemExit
                raise UploadError(str(ex))
            src["tap"] = static_info["clicks"]

    def planned(key_mode):
        """Цепочка и уже отправленные даты номеров для варианта ключа."""
        ch = (build_chain(universe, cfg, m_r, a.window_days, hist_from, key_mode, "forms" in streams)
              if (a.unique_rule == "window" or window_rows) else df.iloc[0:0])
        done_dates = sent_dates_by_number(ledger, universe, ch) if len(ch) else {}
        if form_foreign and len(ch):
            identity = streams_mod.form_identity(form_rows, m_r, TZ)
            lost = add_foreign_form_sent(done_dates, ledgers["forms"], identity, ch, key_mode,
                                         cfg["ringostat"].get("unique_scheme", "channels") == "clients", hist_from)
            if lost:
                print(f"реестр форм: не опознано отправленных форм {lost} (нет строки или номера в таблице заявок)")
                if a.execute:
                    raise SystemExit("СТОП: защиту от повтора по номеру нельзя проверить для части отправленных форм")
        return ch, done_dates

    chain, sent = planned(a.chain_key)
    excluded = []

    if a.unique_rule == "ringostat":
        items = select_ringostat(df, d_from, d_to, done)
        if window_rows and items:   # в реестре есть отправки по правилу window: не слать второй звонок тех же номеров в окне
            key = {r.uniqueid: r.chain_key for r in chain.itertuples()}
            keep = [i for i in items if not any(abs((i["call"].date_only - d).days) <= a.window_days
                                                for d in sent.get(key.get(i["call"].uniqueid, number_key(i["call"])), []))]
            print(f"в реестре есть отправки по правилу window: пропущено звонков уже отправленных номеров {len(items) - len(keep)}")
            items = keep
    else:
        items, st, excluded = plan_window(chain, d_from, d_to, a.window_days, a.recover, src, braid_ok, a.repeat_fallback, done, sent,
                                          a.fallback_after_ads_call)
        print(f"уникальных по окну в периоде: {st['anchors']}; без идентификатора клика (при текущих --recover/--repeat-fallback): {st['anchors_no_click']}")
        rule = ""
        if a.repeat_fallback:
            rule = " (и после звонка из объявления)" if a.fallback_after_ads_call else " (кроме окон, где раньше был звонок из объявления)"
        print(f"пропущено: окно номера уже в реестре {st['window_already_sent']}; по номеру уже отправлен другой звонок в пределах {a.window_days} дн. "
              f"{st['number_sent_within_window']} | --recover: {','.join(a.recover) or 'выкл'}; --repeat-fallback: {'да' + rule if a.repeat_fallback else 'нет'}")

    items, excluded = finalize(items, excluded, now, a.since)
    all_items = items
    items = [i for i in all_items if i["stream"] in streams]
    excluded = [i for i in excluded if i["stream"] in streams]
    if len(all_items) != len(items):
        print(f"окон, где первое обращение с идентификатором относится к невыбранному потоку (не отправляется): {len(all_items) - len(items)}")
    if a.repeat_fallback:
        pool_pairs("ИСКЛЮЧЕНО из поздних звонков: раньше в окне был звонок из объявления", excluded)
        late = [i for i in items if i["fallback"]]
        pool_pairs("поздних звонков окна к отправке", late)
        print(f"  из них сам отправляемый звонок - из объявления: {sum(is_ad_call(i['call']) for i in late)}")

    if extended:
        sb = cfg["supabase"]
        tables = {f"заявки {sb['table']}": table_state(sb, sb["table"]),
                  f"визиты {a.visits_table or sibling_table(cfg, 'visits')}": table_state(sb, a.visits_table or sibling_table(cfg, "visits")),
                  f"нажатия {taps_table}": table_state(sb, taps_table)}
        by_project = cfg["ringostat"].get("unique_scheme", "channels") == "clients"
        variants = {}
        for mode in ([a.chain_key] + [x for x in ("config", "number") if x != a.chain_key and by_project]):
            ch, done_dates = (chain, sent) if mode == a.chain_key else planned(mode)
            plan, _st, _ex = plan_window(ch, d_from, d_to, a.window_days, a.recover, src, braid_ok, a.repeat_fallback, done, done_dates,
                                         a.fallback_after_ads_call)
            plan, _ex = finalize(plan, [], now, a.since, quiet=True)
            label = ("проект+номер" if mode == "config" else "только номер") if by_project else "номер"
            variants[label] = {"items": plan, "chain": ch,
                               "anchors": int(((ch.call_type_unique == "unique") & (ch.date_only >= d_from) & (ch.date_only <= d_to)).sum())}
        streams_mod.report({"streams": streams, "d_from": d_from, "d_to": d_to, "hist_from": hist_from, "window_days": a.window_days,
                            "chain_key": a.chain_key, "tables": tables, "form_stats": form_stats, "form_sources": form_sources,
                            "forms_since": forms_since, "ad_stats": ad_stats, "static": static_info, "chain": chain, "variants": variants,
                            "resolve": lambda e: resolve_click(e, a.recover, src, braid_ok), "number_of": phone_key})
    elif ad_stats is not None:
        print("звонки из объявлений (--ad-call-view):", ad_stats)

    if a.diagnose and a.unique_rule == "window":
        d_chain, d_sent, d_src, d_items = chain, sent, src, items
        if extended:   # диагностика - только про звонки: прежняя цепочка без форм и без пар нажатий
            print("\n(диагностика ниже - только звонки: цепочка без форм, ключ по конфигу, без пар нажатий)")
            d_chain = build_chain(df, cfg, m_r, a.window_days, hist_from)
            d_sent = sent_dates_by_number(ledger, df, d_chain)
            d_src = {k: v for k, v in src.items() if k != "tap"}
            d_items = [i for i in items if i["stream"] == "calls"]
        diagnose(a, cfg, m_r, df, d_chain, d_from, d_to, hist_from, d_src, braid_ok, done, d_sent, d_items)
        try:
            print(f"(г) {taps_table}: строк {len(sb_rows(cfg['supabase'], taps_table, select='id,created_at'))} (в возврате не используется)")
        except NoTable:
            print(f"(г) {taps_table}: нет таблицы")
        except UploadError as ex:
            print("(г)", ex)

    if extended:
        for s in streams:
            part = [i for i in items if i["stream"] == s]
            print(f"\n----- поток {s} ({STREAM_DEFAULTS[s]['title']}) → действие «{a.action_names[s]}» -----")
            print(f"{'К ОТПРАВКЕ' if a.execute else 'К ОТПРАВКЕ НОВОГО (сухой прогон)'}: {len(part)}")
            summarize(part, a.split_date)
        print(f"\nВСЕГО по выбранным потокам: {len(items)}")
    else:
        print(f"\n{'К ОТПРАВКЕ' if a.execute else 'К ОТПРАВКЕ НОВОГО (сухой прогон)'}: {len(items)}")
    if not items:
        return
    if not extended:
        summarize(items, a.split_date)
    if a.unique_rule == "window":
        known, lost = sent_click_values(ledger, universe, src)
        values = [i["value"] for i in items]
        print(f"идентификатор клика уже был у отправленного звонка: {sum(v in known for v in values)}; повторы внутри пачки: {len(values) - len(set(values))} "
              f"(при счёте «одна на клик» Google засчитает один); у отправленных строк реестра идентификатор не восстановлен: {lost}")
        if extended:
            where = defaultdict(set)
            for i in items:
                where[i["value"]].add(i["stream"])
            print(f"один идентификатор клика в РАЗНЫХ потоках (разные действия - Google засчитает в каждом): {sum(len(v) > 1 for v in where.values())}")
    login = str(client.login_customer_id or LOGIN_ACCOUNT)
    for s in streams:
        part = [i for i in items if i["stream"] == s]
        if not part:
            continue
        print()
        if extended:
            print(f"поток {s}:")
        if not actions[s]:
            print(f"действия «{a.action_names[s]}» в аккаунте нет: проверка Data Manager (validateOnly) пропущена, событий {len(part)}")
            continue
        send(cid, login, actions[s].id, part, ledger_paths[s], a.unique_rule, a.execute, STREAM_DEFAULTS[s]["event_source"])


def parse_recover(value):
    names = [x.strip() for x in value.split(",") if x.strip()]
    bad = [x for x in names if x not in RECOVER_SOURCES]
    if bad:
        raise argparse.ArgumentTypeError(f"неизвестный источник {', '.join(bad)}; есть: {', '.join(RECOVER_SOURCES)}")
    return tuple(names)


def parse_streams(value):
    names = [x.strip() for x in value.split(",") if x.strip()]
    bad = [x for x in names if x not in STREAMS]
    if bad or not names:
        raise argparse.ArgumentTypeError(f"неизвестный поток {', '.join(bad) or '(пусто)'}; есть: {', '.join(STREAMS)}")
    return tuple(s for s in STREAMS if s in names)


def main():
    global TZ
    ap = argparse.ArgumentParser(description="Офлайн-выгрузка уникальных звонков Ringostat в Google Ads (Data Manager API). Без --execute ничего не пишет.")
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--client-folder", required=True, help="папка в Клиенты/ (guard_config.yaml, реестр в Статистика/)")
    ap.add_argument("--create-action", action="store_true")
    ap.add_argument("--upload", action="store_true")
    ap.add_argument("--status", action="store_true", help="только чтение: статус обработки отправленных пачек")
    ap.add_argument("--reconcile", action="store_true", help="только чтение: сверка отправленного (реестры потоков --streams) с конверсиями "
                    "в кабинете; период --date-from/--date-to, по умолчанию весь реестр (offline_reconcile.py)")
    ap.add_argument("--fresh-hours", type=int, default=24, help="--reconcile: отправки моложе стольких часов считать отдельно (по умолчанию 24)")
    ap.add_argument("--no-click-check", action="store_true", help="--reconcile: не искать клики в click_view (быстрее)")
    ap.add_argument("--days", type=int, help="период: столько дней до конца периода (по умолчанию 90)")
    ap.add_argument("--date-from", help="начало периода ГГГГ-ММ-ДД (вместо --days)")
    ap.add_argument("--date-to", help="конец периода ГГГГ-ММ-ДД (по умолчанию сегодня)")
    ap.add_argument("--since", help="не отправлять звонки с датой раньше ГГГГ-ММ-ДД (цепочка уникальности не меняется)")
    ap.add_argument("--unique-rule", choices=["ringostat", "window"], default="ringostat")
    ap.add_argument("--window-days", type=int, default=60)
    ap.add_argument("--history-from", help="начало истории цепочки ГГГГ-ММ-ДД (по умолчанию начало периода минус --window-days)")
    ap.add_argument("--repeat-fallback", action="store_true", help="у первого звонка окна нет клика - отправить более поздний звонок окна с кликом; "
                    "не отправляется, если раньше в этом окне был звонок из объявления")
    ap.add_argument("--fallback-after-ads-call", action="store_true", help="с --repeat-fallback: выключить это исключение (слать поздний звонок и после звонка из объявления)")
    ap.add_argument("--recover", type=parse_recover, default=(), help="visits,forms,landing - откуда вернуть идентификатор клика (по умолчанию выкл)")
    ap.add_argument("--visits-table", help="таблица визитов Supabase (по умолчанию <префикс таблицы заявок>_visits)")
    ap.add_argument("--tel-clicks-table", help="таблица нажатий на номер (поток static и счётчик в --diagnose; по умолчанию <префикс>_tel_clicks)")
    ap.add_argument("--streams", type=parse_streams, default=("calls",), help="calls,forms,static (по умолчанию calls - прежнее поведение); "
                    "для --upload и --create-action")
    for stream, suffix in (("calls", ""), ("forms", "-forms"), ("static", "-static")):
        ap.add_argument(f"--action-name{suffix}", dest=f"name_{stream}", default=STREAM_DEFAULTS[stream]["name"],
                        help=f"имя действия потока {stream} (по умолчанию «{STREAM_DEFAULTS[stream]['name']}»)")
        ap.add_argument(f"--category{suffix}", dest=f"category_{stream}", choices=CATEGORIES, default=STREAM_DEFAULTS[stream]["category"],
                        help=f"категория при --create-action, поток {stream} (по умолчанию {STREAM_DEFAULTS[stream]['category']})")
    ap.add_argument("--chain-key", choices=["config", "number"], default="config",
                    help="ключ цепочки: config - по unique_scheme конфига (clients: проект + номер), number - только номер")
    ap.add_argument("--ad-call-view", action=argparse.BooleanOptionalAction, default=None,
                    help="звонки из объявлений узнавать ещё и по call_view Google Ads (по умолчанию да с потоками forms/static, иначе нет)")
    ap.add_argument("--serial-min", type=int, default=5, help="поток static: посетитель с таким числом нажатий и больше - серийный, пара не берётся")
    ap.add_argument("--pair-campaign", choices=["norm", "exact"], default="norm",
                    help="поток static: сравнение кампании нажатия и пула (norm - без учёта регистра и «-»/«_»)")
    ap.add_argument("--static-numbers", help="поток static: номера статических пулов через запятую (по умолчанию по «.*» в метках звонков)")
    ap.add_argument("--monitoring-config", help="файл конфига мониторинга, если нет в guard_config.yaml клиента")
    ap.add_argument("--diagnose", action="store_true", help="разбивки и контроль источников (только чтение, режим window)")
    ap.add_argument("--split-date", help="в сводке посчитать отдельно звонки до этой даты ГГГГ-ММ-ДД")
    ap.add_argument("--tz", default="Europe/Warsaw", help="пояс eventTimestamp")
    ap.add_argument("--resend-before", help="«ГГГГ-ММ-ДД ЧЧ:ММ:СС»: повторно отправить звонки, записанные в реестр раньше этого момента")
    ap.add_argument("--execute", action="store_true", help="Реально записать. Без флага — только проверка")
    ap.add_argument("--loop-min", type=int, default=0, help="повторять --upload каждые N минут, пока процесс открыт (0 = один раз)")
    args = ap.parse_args()
    if args.reconcile and (args.upload or args.create_action or args.execute or args.diagnose or args.status or args.resend_before
                           or args.days is not None):
        ap.error("--reconcile - отдельный режим чтения: без --upload, --create-action, --execute, --diagnose, --status, --resend-before "
                 "и --days (период - --date-from/--date-to)")
    if args.days is None:
        args.days = 90
    if args.unique_rule != "window" and not args.reconcile and (args.recover or args.repeat_fallback or args.diagnose or args.history_from):
        ap.error("--recover, --repeat-fallback, --diagnose и --history-from работают только с --unique-rule window")
    if args.unique_rule != "window" and (args.streams != ("calls",) or args.chain_key != "config" or args.ad_call_view):
        if args.upload:
            ap.error("--streams forms/static, --chain-key и --ad-call-view в --upload работают только с --unique-rule window")
    args.action_names = {s: getattr(args, f"name_{s}") for s in STREAMS}
    if len({args.action_names[s] for s in args.streams}) != len(args.streams):
        ap.error("у выбранных потоков должны быть разные имена действий")
    if args.serial_min < 2:
        ap.error("--serial-min должен быть не меньше 2")
    if args.fallback_after_ads_call and not args.repeat_fallback:
        ap.error("--fallback-after-ads-call имеет смысл только с --repeat-fallback")
    if args.diagnose and args.execute:
        ap.error("--diagnose только без --execute")
    if args.window_days < 1:
        ap.error("--window-days должен быть не меньше 1")
    TZ = ZoneInfo(args.tz)
    cid = args.customer_id.replace("-", "").strip()
    if args.status:
        show_status(args.client_folder)
    if not (args.create_action or args.upload or args.reconcile):
        return
    client = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    ga = client.get_service("GoogleAdsService")
    if args.reconcile:
        import offline_reconcile   # только чтение
        offline_reconcile.run(client, ga, cid, args)
        return
    if args.create_action:
        refused = []
        for s in args.streams:
            if args.streams != ("calls",):
                print(f"\nпоток {s}:")
            if not create_action(client, ga, cid, args.execute, args.action_names[s], getattr(args, f"category_{s}")):
                refused.append(s)
        if refused and args.streams != ("calls",):
            print(f"\nотказано (имя занято): {', '.join(refused)}")
            if not args.upload:
                raise SystemExit(1)
    if args.upload:
        while True:
            print(datetime.now(TZ).strftime("[%Y-%m-%d %H:%M:%S]"), "запуск выгрузки", "(ЗАПИСЬ)" if args.execute else "(без записи)", flush=True)
            try:
                upload(client, ga, cid, args)
            except Exception as ex:  # в режиме цикла сбой сети/API не должен ронять выгрузку: пробуем в следующий раз
                if not args.loop_min:
                    if isinstance(ex, UploadError):
                        raise SystemExit(str(ex))
                    raise
                print(f"ОШИБКА выгрузки, повтор через {args.loop_min} мин: {type(ex).__name__}: {str(ex)[:160]}", flush=True)
            if not args.loop_min:
                break
            time.sleep(args.loop_min * 60)


if __name__ == "__main__":
    main()
