#!/usr/bin/env python
# coding: utf-8
"""Офлайн-передача заявок с форм сайта в Google Ads по gclid: покрытие, отсев, отдельное ВТОРИЧНОЕ действие, отправка. 2026-12-03.

Зачем: формы из таблицы заявок Supabase несут gclid клика; их можно передать в Google Ads отдельным офлайн-действием (Data Manager
API), не трогая `form_submit_gtm`. Общие функции берутся из `gads_offline_unique_calls.py` (цепочка уникальности, реестр, отправка,
статус) и `offline_streams.py` (отсев строк таблицы заявок); эти файлы скрипт не меняет. Реестр форм тот же, что у потока forms
основного скрипта (`offline_unique_forms_uploaded.csv`, transactionId `form-<id>`), поэтому повторной отправки между ними нет.

Чем отличается от `gads_offline_unique_calls.py --streams forms`:
  - клик каждого gclid проверяется в `click_view` (принадлежность аккаунту, дата клика, кампания); клики старше окна не уходят;
  - повторы gclid отсеиваются, а не только считаются;
  - отдельный проект (кампании с префиксом --separate-prefix, по умолчанию yt_) считается и отправляется отдельно, не смешивается;
  - покрытие: Supabase против выгрузки Tilda, CRM, GA4 и действия-формы в Ads - разными таблицами, без сложения;
  - согласие: только то, что есть в данных (визиты Supabase по gclid); блок consent в события НЕ добавляется;
  - действие создаётся с явными параметрами (ценность, атрибуция, окно, счёт) и в категории, отличной от действия-формы сайта,
    чтобы не попасть с ним в одну цель.

Режимы (без --execute ничего не записывается ни в Google Ads, ни в реестр; в Supabase скрипт не пишет никогда):
  --upload          покрытие, отсев, список к отправке (без телефонов и имён). Если действие есть - validateOnly по нему.
                    --format-check-action-id ID - проверить формат событий validateOnly по ЛЮБОМУ существующему действию загрузки
                    кликов (всегда только validateOnly; по несуществующему действию Data Manager отвечает 404).
  --create-action   создать действие (UPLOAD_CLICKS, вторичное, ENABLED, одна на клик, окно 90 дн., ценность 0, последний клик).
                    Без --execute - validate_only. Признак «основное» не задаётся ничем.
  --status          только чтение: статус обработки отправленных пачек из реестра форм.
  --execute         запись; ровно с одним из --upload / --create-action (после создания действия Google просит ждать 4-6 часов).

Пересечение со звонками (--calls-overlap): sent (по умолчанию) - не слать форму, если звонок того же номера уже ОТПРАВЛЕН (реестры
звонков и статики) в пределах окна, и не слать gclid отправленного звонка; first - засчитывается первое обращение, звонок или форма
(как `--streams calls,forms` основного скрипта); ignore - уникальность только среди форм. Отчёт печатает числа всех трёх вариантов.
ВНИМАНИЕ: после первой записи в реестр форм ежедневный запуск звонков начнёт пропускать звонки тех же номеров в пределах окна
(это делает `gads_offline_unique_calls.py` по реестру форм); скрипт печатает, скольких уже имеющихся звонков это коснулось бы.

Ключи: Supabase и Ringostat - из конфига мониторинга (`Клиенты/<клиент>/guard_config.yaml` → monitoring_config), Google Ads -
secrets/google-ads.yaml, Data Manager - secrets/datamanager_token.json. Телефоны и имена не печатаются и не сохраняются.

Примеры (из папки Скрипты, PYTHONUTF8=1):
    python gads_offline_forms_gclid.py --customer-id 7552781705 --client-folder ProfiMet --upload --days 90 --format-check-action-id 7832373577
    python gads_offline_forms_gclid.py --customer-id 7552781705 --client-folder ProfiMet --create-action
    python gads_offline_forms_gclid.py --customer-id 7552781705 --client-folder ProfiMet --upload --days 90 --execute      # только после «да»
    python gads_offline_forms_gclid.py --customer-id 7552781705 --client-folder ProfiMet --status
"""
import argparse
import re
import shutil
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import yaml
from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException

import gads_offline_unique_calls as G
import leads_standard as L
import offline_streams as S
from _config import VAULT_ROOT, client_stats_dir
from gads_stats import GOOGLE_ADS_YAML

STREAM = G.STREAM_DEFAULTS["forms"]
DEFAULT_CATEGORY = "CONTACT"           # не SUBMIT_LEAD_FORM: там действие-форма сайта, вышла бы одна цель
CATEGORIES = ("CONTACT", "QUALIFIED_LEAD", "SUBMIT_LEAD_FORM")   # IMPORTED_LEAD Google Ads API при создании отклоняет (03.12)
MODES = ("sent", "first", "ignore")
MODE_TITLE = {"sent": "блок по отправленным звонкам", "first": "первое обращение (звонок или форма)", "ignore": "только формы"}
STAGE_TEST_PHONE = "известный тестовый номер (forms_funnel_reconcile)"


# ---------------------------------------------------------------- мелочи
def table(title, df, rows=60):
    print(f"\n{title}")
    if df is None or not len(df):
        print("  (пусто)")
        return
    print(df.head(rows).to_string())
    if len(df) > rows:
        print(f"  ... ещё строк: {len(df) - rows}")


def month(d):
    return f"{d.year}-{d.month:02d}"


def ename(wrapper, value):
    return value.name if hasattr(value, "name") else wrapper.Name(value)


def short_error(ex):
    return f"{type(ex).__name__}: {str(ex)[:160]}"


def compare_names(folder, cli):
    """Действия-формы сайта в Ads: --compare-action или analysis_config.yaml клиента (ads_actions.forms)."""
    if cli:
        return list(cli)
    p = VAULT_ROOT / "Клиенты" / folder / "analysis_config.yaml"
    cfg = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    return list(((cfg or {}).get("ads_actions") or {}).get("forms") or [])


# ---------------------------------------------------------------- действия Google Ads
def read_actions(ga, cid, where):
    q = ("SELECT conversion_action.resource_name, conversion_action.id, conversion_action.name, conversion_action.status, "
         "conversion_action.type, conversion_action.category, conversion_action.origin, conversion_action.primary_for_goal, "
         "conversion_action.include_in_conversions_metric, conversion_action.counting_type, "
         "conversion_action.click_through_lookback_window_days, conversion_action.value_settings.default_value, "
         "conversion_action.value_settings.always_use_default_value, conversion_action.attribution_model_settings.attribution_model "
         f"FROM conversion_action WHERE {where}")
    return [r.conversion_action for r in ga.search(customer_id=cid, query=q)]


def by_name(ga, cid, name, any_status=False):
    safe = name.replace("\\", "\\\\").replace("'", "\\'")
    return read_actions(ga, cid, f"conversion_action.name = '{safe}'" + ("" if any_status else " AND conversion_action.status != 'REMOVED'"))


def describe(client, x):
    E = client.enums
    return {"id": x.id, "название": x.name,
            "статус": ename(E.ConversionActionStatusEnum.ConversionActionStatus, x.status),
            "тип": ename(E.ConversionActionTypeEnum.ConversionActionType, x.type_ if hasattr(x, "type_") else x.type),
            "категория": ename(E.ConversionActionCategoryEnum.ConversionActionCategory, x.category),
            "origin": ename(E.ConversionOriginEnum.ConversionOrigin, x.origin),
            "основное": bool(x.primary_for_goal), "в «Конверсиях»": bool(x.include_in_conversions_metric),
            "счёт": ename(E.ConversionActionCountingTypeEnum.ConversionActionCountingType, x.counting_type),
            "окно клика": x.click_through_lookback_window_days,
            "ценность": f"{x.value_settings.default_value} (всегда по умолчанию: {bool(x.value_settings.always_use_default_value)})",
            "атрибуция": ename(E.AttributionModelEnum.AttributionModel, x.attribution_model_settings.attribution_model)}


def custom_goals(ga, cid):
    q = ("SELECT custom_conversion_goal.name, custom_conversion_goal.conversion_actions, custom_conversion_goal.status "
         "FROM custom_conversion_goal")
    return [(r.custom_conversion_goal.name, list(r.custom_conversion_goal.conversion_actions)) for r in ga.search(customer_id=cid, query=q)]


def account_goals(client, ga, cid):
    E = client.enums
    q = ("SELECT customer_conversion_goal.category, customer_conversion_goal.origin, customer_conversion_goal.biddable "
         "FROM customer_conversion_goal")
    return {(ename(E.ConversionActionCategoryEnum.ConversionActionCategory, r.customer_conversion_goal.category),
             ename(E.ConversionOriginEnum.ConversionOrigin, r.customer_conversion_goal.origin)): bool(r.customer_conversion_goal.biddable)
            for r in ga.search(customer_id=cid, query=q)}


def compare_actions(client, ga, cid, names):
    out = {}
    for n in names:
        found = by_name(ga, cid, n)
        out[n] = describe(client, found[0]) if found else None
    return out


def print_compare(cmp):
    print("\nДЕЙСТВИЯ-ФОРМЫ САЙТА в Ads (с ними новое действие не должно делить цель):")
    if not cmp:
        print("  не заданы (--compare-action или analysis_config.yaml → ads_actions.forms): проверка общей цели невозможна")
    for n, d in cmp.items():
        print(f"  {n}: " + ("не найдено" if not d else f"id {d['id']}, {d['категория']} / {d['origin']}, основное: {d['основное']}, {d['тип']}"))


# ---------------------------------------------------------------- создание действия
def create_action(client, ga, cid, a):
    E = client.enums
    name = a.action_name
    cmp = compare_actions(client, ga, cid, compare_names(a.client_folder, a.compare_action))
    print_compare(cmp)
    taken = by_name(ga, cid, name, any_status=True)
    if taken:
        print(f"\nимя «{name}» занято (в любом статусе) - отказ, не создаю: {describe(client, taken[0])}")
        raise SystemExit(1)
    same = [n for n, d in cmp.items() if d and d["категория"] == a.category]
    if same and not a.allow_same_category:
        print(f"\nОТКАЗ: категория {a.category} - та же, что у {', '.join(same)}: оба действия попали бы в одну цель. "
              "Другая --category или осознанно --allow-same-category.")
        raise SystemExit(1)
    goals = account_goals(client, ga, cid)
    enabled = [describe(client, x) for x in read_actions(ga, cid, "conversion_action.status = 'ENABLED'")]
    mates = [d for d in enabled if d["категория"] == a.category]
    print(f"\nбыло: действия «{name}» в аккаунте {cid} нет ни в одном статусе")
    print(f"станет: «{name}» | UPLOAD_CLICKS | {a.category} | ENABLED | ВТОРИЧНОЕ (primary_for_goal=False) | {a.counting} | "
          f"окно клика {a.lookback_days} дн. | ценность {a.value} (всегда по умолчанию) | атрибуция {a.attribution}")
    print(f"других включённых действий в категории {a.category}: " + (", ".join(f"{d['название']} (основное: {d['основное']})" for d in mates) or "нет"))
    print("цели аккаунта этой категории сейчас: " + (", ".join(f"{k[0]}/{k[1]} для ставок: {v}" for k, v in goals.items() if k[0] == a.category) or "нет")
          + " | пользовательских целей в аккаунте: " + str(len(custom_goals(ga, cid))))
    op = client.get_type("ConversionActionOperation")
    x = op.create
    x.name = name
    x.type_ = E.ConversionActionTypeEnum.UPLOAD_CLICKS
    x.category = getattr(E.ConversionActionCategoryEnum, a.category)
    x.status = E.ConversionActionStatusEnum.ENABLED
    x.counting_type = getattr(E.ConversionActionCountingTypeEnum, a.counting)
    x.click_through_lookback_window_days = a.lookback_days
    x.primary_for_goal = False
    x.value_settings.default_value = a.value
    x.value_settings.always_use_default_value = True
    x.attribution_model_settings.attribution_model = getattr(E.AttributionModelEnum, a.attribution)
    req = client.get_type("MutateConversionActionsRequest")
    req.customer_id = cid
    req.operations.append(op)
    req.validate_only = not a.execute
    try:
        resp = client.get_service("ConversionActionService").mutate_conversion_actions(request=req)
    except GoogleAdsException as ex:
        print("ОШИБКА от Google Ads:")
        for err in ex.failure.errors[:5]:
            print("  -", err.message)
        raise SystemExit(1)
    if not a.execute:
        print("validate_only пройден. НИЧЕГО не создано.")
        return
    rn = resp.results[0].resource_name
    got = describe(client, read_actions(ga, cid, f"conversion_action.resource_name = '{rn}'")[0])
    print("\nСоздано. Прочитано обратно:")
    for k, v in got.items():
        print(f"  {k}: {v}")
    member = [g for g, acts in custom_goals(ga, cid) if rn in acts]
    print("  в пользовательских целях:", ", ".join(member) or "нет")
    goals = account_goals(client, ga, cid)
    print("  цель аккаунта:", got["категория"], "/", got["origin"], "для ставок:", goals.get((got["категория"], got["origin"]), "нет такой цели"))
    if got["основное"] or got["в «Конверсиях»"]:
        print("ТРЕВОГА: действие получилось основным / в «Конверсиях» - разобрать до первой отправки")
        raise SystemExit(1)
    print("До первой загрузки Google просит ждать 4-6 часов.")


def target_action(client, ga, cid, a, cmp):
    """Действие для отправки и список причин, по которым в него нельзя писать."""
    if a.action_id:
        found = read_actions(ga, cid, f"conversion_action.id = {int(a.action_id)}")
    else:
        found = by_name(ga, cid, a.action_name)
    if not found:
        return None, ["действия нет: сначала --create-action --execute"]
    x = found[0]
    d = describe(client, x)
    why = []
    if d["тип"] != "UPLOAD_CLICKS":
        why.append(f"тип {d['тип']}, нужен UPLOAD_CLICKS")
    if d["статус"] != "ENABLED":
        why.append(f"статус {d['статус']}")
    if d["основное"] or d["в «Конверсиях»"]:
        why.append("действие основное / участвует в «Конверсиях», разрешено только вторичное")
    if d["название"] in (G.ACTION_NAME, G.STREAM_DEFAULTS["static"]["name"]):
        why.append("это действие звонков")
    if d["название"] in cmp:
        why.append("это действие-форма сайта")
    same = [n for n, c in cmp.items() if c and c["категория"] == d["категория"]]
    if same and not a.allow_same_category:
        why.append(f"категория {d['категория']} общая с {', '.join(same)} (--allow-same-category - только осознанно)")
    member = [g for g, acts in custom_goals(ga, cid) if x.resource_name in acts]
    if member:
        why.append("действие лежит в пользовательской цели: " + ", ".join(member))
    if a.project == "separate" and d["название"] == STREAM["name"]:
        why.append("отдельный проект нельзя слать в действие основного: задайте своё --action-name")
    return x, why


# ---------------------------------------------------------------- клики
def click_lookup(ga, cid, gclids, d_from, today):
    """{gclid: {date, campaign_id, campaign, network}} из click_view: один запрос на день, от сегодня назад, до 90 дней."""
    left = set(gclids)
    found, errors, days = {}, [], 0
    day = today
    floor = max(d_from, today - timedelta(days=89))
    while left and day >= floor:
        pending = sorted(left)
        for i in range(0, len(pending), 400):
            ids = ", ".join(f"'{v}'" for v in pending[i:i + 400])
            q = ("SELECT click_view.gclid, segments.date, segments.ad_network_type, campaign.id, campaign.name FROM click_view "
                 f"WHERE segments.date = '{day.isoformat()}' AND click_view.gclid IN ({ids})")
            try:
                for r in ga.search(customer_id=cid, query=q):
                    found[r.click_view.gclid] = {"date": date.fromisoformat(r.segments.date), "campaign_id": str(r.campaign.id),
                                                 "campaign": r.campaign.name}
            except GoogleAdsException as ex:
                errors.append(f"{day}: {ex.failure.errors[0].message[:120]}")
        left -= set(found)
        day -= timedelta(days=1)
        days += 1
    return found, errors, days


# ---------------------------------------------------------------- данные
def load_forms(cfg, m_r, m_s, a, table_name, since):
    """-> (строки таблицы с флагом пачки и причиной отсева, DataFrame форм после отсева, Counter)."""
    raw = G.sb_rows(cfg["supabase"], table_name, since)
    marked = m_s.mark_bursts([dict(x) for x in raw])
    rows = []
    for x in marked:
        p9 = L._p9(x.get("phone"))
        why = S._form_reject(x, p9)
        if not why and a.test_phones and p9 in a.test_phones:
            why = STAGE_TEST_PHONE
        day = pd.to_datetime(x["created_at"], utc=True).tz_convert(a.tz).date()
        rows.append({"id": f"{S.FORM_PREFIX}{x['id']}", "day": day, "p9": p9, "why": why, "raw": x})
    forms, st = S.form_events(raw, m_s, a.tz)
    real = {r["id"] for r in rows if not r["why"]}
    st[STAGE_TEST_PHONE] = sum(r["why"] == STAGE_TEST_PHONE for r in rows)
    forms = forms[forms.uniqueid.isin(real)].copy().reset_index(drop=True)
    st["строк после отсева"] = len(forms)
    # gclid без единой заглавной буквы - след cookie TILDAUTM (пишет значения в нижнем регистре): такой клик не засчитается
    low = (forms.own_gclid != "") & (forms.own_gclid == forms.own_gclid.str.lower())
    st["gclid в нижнем регистре (отброшен как испорченный)"] = int(low.sum())
    forms.loc[low, "own_gclid"] = ""
    forms["category"] = G.classify(forms, cfg, m_r) if len(forms) else []
    by_id = {r["id"]: r["raw"] for r in rows}
    forms["mark_source"] = [str(by_id[u].get("mark_source") or "") for u in forms.uniqueid]
    return rows, forms, st


def visit_consent(cfg, visits_table, gclids):
    """{gclid: [(время визита, consent)]} из таблицы визитов - только по gclid самих форм."""
    sb = cfg["supabase"]
    hd = {"apikey": sb["secret_key"], "Authorization": "Bearer " + sb["secret_key"]}
    out = defaultdict(list)
    ids = sorted(gclids)
    for i in range(0, len(ids), 40):
        off = 0
        while True:
            r = requests.get(f"{sb['url']}/rest/v1/{visits_table}", headers={**hd, "Range": f"{off}-{off + 999}"}, timeout=120,
                             params={"select": "gclid,consent,created_at", "gclid": "in.(" + ",".join(ids[i:i + 40]) + ")",
                                     "order": "created_at.asc"})
            if r.status_code not in (200, 206):
                raise G.UploadError(f"Supabase, таблица {visits_table}: HTTP {r.status_code}")
            part = r.json()
            for x in part:
                out[x["gclid"]].append((pd.to_datetime(x["created_at"], utc=True), str(x.get("consent") or "(пусто)")))
            if len(part) < 1000:
                break
            off += 1000
    return out


# ---------------------------------------------------------------- независимые источники
def independent_config(a):
    import forms_funnel_reconcile as F
    for c in F.CLIENTS.values():
        if c["folder"] == a.client_folder:
            return F, c
    return F, None


def load_tilda(F, c, rows, tz):
    """Выгрузка Tilda с временем в поясе tz (пояс `sent` оценивается по парам с Supabase, как в forms_funnel_reconcile)."""
    t = F.load_tilda(c)
    first = {}
    for r in rows:
        if not r["why"]:
            first.setdefault(r["p9"], pd.to_datetime(r["raw"]["created_at"], utc=True).tz_localize(None))
    diffs = [(x.sent - first[x.p9]).total_seconds() / 3600 for x in t.itertuples() if not x.test and x.p9 in first]
    off = round(pd.Series(diffs).median()) if diffs else 0
    t["ts"] = (t["sent"] - pd.Timedelta(hours=off)).dt.tz_localize("UTC").dt.tz_convert(tz)
    t["day"] = t.ts.dt.date
    ref = t.referer.astype(str)
    t["gclid"] = [S.click_value(m.group(1)) if (m := re.search(r"[?&]gclid=([^&#]+)", u)) else "" for u in ref]
    t["camp"] = ref.str.extract(r"[?&]utm_campaign=([^&#]*)", expand=False).fillna("")
    t["test"] = t.test | ref.str.contains(r"utm_campaign=test(?:&|#|$)|[?&]gclid=test", case=False, regex=True)
    return t, off, len(diffs)


def tilda_report(t, off, pairs, forms, clicks, a, d_from, d_to, today):
    t = t[(t.day >= d_from) & (t.day <= d_to)].copy()
    print(f"\n===== НЕЗАВИСИМЫЙ ИСТОЧНИК 1: выгрузка Tilda (пояс `sent` UTC{off:+d}, по {pairs} парам с Supabase) =====")
    t["месяц"] = t.day.map(month)
    sep = t.camp.str.lower().str.startswith(a.separate_prefix) if a.separate_prefix else pd.Series(False, index=t.index)
    g = pd.DataFrame({"месяц": t["месяц"], "строк": 1, "тестовых": t.test.astype(int), "реальных": (~t.test).astype(int),
                      "реальных с gclid в адресе": ((~t.test) & (t.gclid != "")).astype(int),
                      "реальных отдельного проекта (по адресу)": ((~t.test) & sep).astype(int)}).groupby("месяц").sum()
    table("Tilda по месяцам (все отправки форм):", g)
    real = t[~t.test]
    by_p9 = defaultdict(list)
    for r in forms.itertuples():
        by_p9[L._p9(r.caller)].append(r)
    cnt = Counter()
    missing = []
    for x in real[real.gclid != ""].itertuples():
        near = [r for r in by_p9.get(x.p9, []) if abs((r.date_only - x.day).days) <= 1] if len(x.p9) == 9 else []
        if any(r.own_gclid == x.gclid for r in near):
            k = "в Supabase та же заявка с тем же gclid"
        elif any(r.own_gclid for r in near):
            k = "в Supabase заявка с другим gclid"
        elif near:
            k = "в Supabase заявка есть, gclid пуст"
        else:
            k = "в Supabase заявки с этим номером (±1 день) нет"
        cnt[(x.day.strftime("%Y-%m"), k)] += 1
        if k.endswith(("пуст", "нет")):
            missing.append(x)
    if cnt:
        table("Реальные формы Tilda с gclid в адресе: есть ли этот gclid в Supabase",
              pd.Series(cnt).unstack(0).fillna(0).astype(int))
    ok = [x for x in missing if x.gclid in clicks and (today - clicks[x.gclid]["date"]).days <= a.click_max_age_days]
    sep_ok = sum(1 for x in ok if a.separate_prefix and (x.camp.lower().startswith(a.separate_prefix)
                                                         or clicks[x.gclid]["campaign"].lower().startswith(a.separate_prefix)))
    print(f"\nGclid, которых в Supabase нет, а в Tilda есть: форм {len(missing)}, разных номеров {len({x.p9 for x in missing})}; "
          f"из них клик найден в click_view и не старше {a.click_max_age_days} дн.: форм {len(ok)}, номеров {len({x.p9 for x in ok})} "
          f"(отдельного проекта {sep_ok}). Эти формы скрипт НЕ отправляет: его источник - Supabase.")
    return ok


def tilda_extra(ok, items, call_sent, clicks, a):
    """Оценка добавки из Tilda к списку основного проекта: те же правила номера (окно, отправленный звонок) и повтора gclid."""
    taken = defaultdict(list)
    for i in items:
        taken[L._p9(i["call"].caller)].append(i["call"].date_only)
    seen = {i["value"] for i in items}
    n = 0
    for x in sorted(ok, key=lambda r: r.ts):
        if a.separate_prefix and (x.camp.lower().startswith(a.separate_prefix)
                                  or clicks[x.gclid]["campaign"].lower().startswith(a.separate_prefix)):
            continue
        near = taken.get(x.p9, []) + (call_sent.get(x.p9, []) if a.calls_overlap != "ignore" else [])
        if len(x.p9) < 9 or x.gclid in seen or any(abs((x.day - d).days) <= a.window_days for d in near):
            continue
        taken[x.p9].append(x.day)
        seen.add(x.gclid)
        n += 1
    return n


def crm_report(c, a, d_from, d_to):
    from ea_sales_orders_check import SHEET_ID, load
    F, _ = independent_config(a)
    crm = load(SHEET_ID, c["crm_tab"])
    crm = crm[(crm["type"] == "форма") & crm.ts.notna()].copy()
    crm["day"] = crm.ts.dt.tz_convert(a.tz).dt.date
    crm = crm[(crm.day >= d_from) & (crm.day <= d_to)]
    test = crm.phone.map(lambda p: F.is_test(F.last9(p)))
    crm = crm[~test]
    print("\n===== НЕЗАВИСИМЫЙ ИСТОЧНИК 2: CRM клиента, строки-формы =====")
    print(f"реальных строк-форм: {len(crm)} (тестовых по номеру отброшено {int(test.sum())})")
    if len(crm):
        table("CRM по месяцам и источнику (как проставлено в CRM):",
              pd.crosstab(crm["src"].replace("", "(пусто)"), crm.day.map(month), margins=True, margins_name="всего"), 30)


def ga4_report(F, c, a, d_from, d_to):
    ev = F.ga4_minutes(c, d_from.isoformat(), d_to.isoformat())
    print("\n===== НЕЗАВИСИМЫЙ ИСТОЧНИК 3: GA4, событие form_submit (события, не заявки) =====")
    if not len(ev):
        print("  (пусто)")
        return
    m = ev.w.dt.strftime("%Y-%m")
    g = pd.DataFrame({"месяц": m, "событий": 1, "из них google / cpc": (ev.sm.str.lower() == "google / cpc").astype(int)}).groupby("месяц").sum()
    table(f"GA4 по месяцам (первое событие в выдаче {ev.w.min():%d.%m}):", g)


def ads_report(ga, cid, names, d_from, d_to):
    print("\n===== Google Ads: действие-форма сайта, all_conversions (отдельно от Supabase, не складывать) =====")
    for n in names:
        safe = n.replace("'", "\\'")
        q = ("SELECT campaign.id, campaign.name, segments.month, segments.conversion_action_name, metrics.all_conversions, "
             f"metrics.all_conversions_by_conversion_date, metrics.conversions FROM campaign WHERE segments.date BETWEEN '{d_from}' AND '{d_to}' "
             f"AND segments.conversion_action_name = '{safe}'")
        t = pd.DataFrame([{"кампания": f"{r.campaign.id} {r.campaign.name}", "месяц": r.segments.month[:7],
                           "all_conv по дате клика": r.metrics.all_conversions,
                           "all_conv по дате конверсии": r.metrics.all_conversions_by_conversion_date,
                           "conv по дате клика": r.metrics.conversions} for r in ga.search(customer_id=cid, query=q)])
        if not len(t):
            print(f"{n}: строк нет")
            continue
        cols = ["all_conv по дате клика", "all_conv по дате конверсии", "conv по дате клика"]
        table(f"{n} по месяцам:", t.groupby("месяц")[cols].sum().round(1))
        g = t.groupby("кампания")[cols].sum().round(1).sort_values(cols[0], ascending=False)
        table(f"{n} по кампаниям за период:", g[(g != 0).any(axis=1)])


# ---------------------------------------------------------------- покрытие Supabase
def coverage_report(rows, st, forms, clicks, a, d_from, d_to, table_name):
    print(f"\n===== ПОКРЫТИЕ: Supabase {table_name}, {d_from} … {d_to} (пояс {a.tz}) =====")
    part = [r for r in rows if d_from <= r["day"] <= d_to]
    stages = ["пачка мусора (правило монитора)", "тестовая метка или тестовое имя", STAGE_TEST_PHONE, "служебный заход (рендер тегов Google)",
              "нет номера (меньше 9 цифр)", "номер-заглушка", ""]
    t = pd.DataFrame([{"месяц": month(r["day"]), "этап": r["why"] or "РЕАЛЬНАЯ ЗАЯВКА"} for r in part])
    if len(t):
        g = pd.crosstab(t["этап"], t["месяц"], margins=True, margins_name="всего")
        order = [s or "РЕАЛЬНАЯ ЗАЯВКА" for s in stages] + ["всего"]
        table("Строки таблицы по этапу отсева:", g.reindex([s for s in order if s in g.index]))
    no_phone = [r for r in part if r["why"] == "нет номера (меньше 9 цифр)"]
    ph_days = [r["day"] for r in part if not r["why"]]
    marked = sum(any(str(r["raw"].get(k) or "").strip() for k in ("utm_source", "utm_campaign", "gclid", "fbclid")) for r in no_phone)
    print(f"строки без номера (не пачки): {len(no_phone)}, из них с метками {marked}; первая строка с номером в периоде: "
          f"{min(ph_days) if ph_days else '-'} - строки без номера до этой даты могут быть настоящими заявками, по номеру их не проверить")
    print(f"отброшено gclid в нижнем регистре: {st['gclid в нижнем регистре (отброшен как испорченный)']}; "
          f"gclid взят из utm_content: {st['gclid взят из utm_content строки']}")
    f = forms[(forms.date_only >= d_from) & (forms.date_only <= d_to)]
    if not len(f):
        print("реальных заявок в периоде нет")
        return
    braid = (f.own_gclid == "") & ((f.own_wbraid != "") | (f.own_gbraid != ""))
    google = f.category == a.google_label
    t = pd.DataFrame({"месяц": f.date_only.map(month), "проект": f.sep.map({False: "основной", True: "отдельный (" + a.separate_prefix + ")"}),
                      "кампания": f.utm_campaign.replace("", "(без utm_campaign)"), "заявок": 1,
                      "источник Google Ads": google.astype(int), "с gclid": (f.own_gclid != "").astype(int),
                      "gclid найден в click_view": f.own_gclid.isin(clicks.keys()).astype(int), "только gbraid/wbraid": braid.astype(int),
                      "без идентификатора клика": ((f.own_gclid == "") & ~braid).astype(int), "p9": f.caller.map(L._p9)})
    num = ["заявок", "источник Google Ads", "с gclid", "gclid найден в click_view", "только gbraid/wbraid", "без идентификатора клика"]
    for key, title in (("месяц", "по месяцам"), ("проект", "по проектам"), ("кампания", "по utm_campaign")):
        g = t.groupby(key)[num].sum()
        g["разных номеров"] = t.groupby(key)["p9"].nunique()
        if key == "кампания":
            g = g.sort_values(["с gclid", "заявок"], ascending=False)
        table(f"Реальные заявки {title}:", g, 40)
    total = t[num].sum()
    print("\nИТОГО реальных заявок: " + "; ".join(f"{k} {int(v)}" for k, v in total.items()) + f"; разных номеров {t.p9.nunique()}")
    print(f"не Google Ads, но с gclid (не отправляются): {int(((~google) & (f.own_gclid != '')).sum())}")
    with_gclid = f[f.own_gclid != ""]
    if len(with_gclid):
        by_click = Counter()
        for r in with_gclid.itertuples():
            c = clicks.get(r.own_gclid)
            if not c:
                by_click["(клик не найден)"] += 1
                continue
            by_click[c["campaign"]] += 1
        table("Заявки с gclid по кампании КЛИКА (click_view):", pd.Series(by_click).sort_values(ascending=False).to_frame("заявок"))
        known = [(r, clicks[r.own_gclid]) for r in with_gclid.itertuples() if r.own_gclid in clicks]
        with_id = [(r, c, m.group(1)) for r, c in known if (m := re.search(r"_(\d{8,})_", r.utm_campaign))]
        print(f"id кампании в utm_campaign совпал с кампанией клика: {sum(i == c['campaign_id'] for _r, c, i in with_id)} из {len(with_id)}")
        lag = pd.Series([(r.date_only - c["date"]).days for r, c in known])
        if len(lag):
            print(f"дней от клика до заявки: медиана {lag.median():.0f}, максимум {lag.max()}, в тот же день {int((lag == 0).sum())} из {len(lag)}")
        src = with_gclid.mark_source.replace("", "(пусто: строка старше колонки или метка не из тега)")
        table("mark_source у заявок с gclid (откуда тег взял метку):", src.value_counts().to_frame("заявок"))


def consent_report(cfg, visits_table, forms, d_from, d_to):
    print("\n===== СОГЛАСИЕ: что есть в данных =====")
    cols = set()
    f = forms[(forms.date_only >= d_from) & (forms.date_only <= d_to) & (forms.own_gclid != "")]
    r = G.sb_rows(cfg["supabase"], cfg["supabase"]["table"], d_to.isoformat())
    if r:
        cols = set(r[-1])
    found = sorted(c for c in cols if re.search("consent|ad_storage|ad_user", c, re.I))
    print("колонки согласия в таблице заявок: " + (", ".join(found) if found else
          ("нет" if cols else "не проверено (нет строк в конце периода)")))
    try:
        v = visit_consent(cfg, visits_table, set(f.own_gclid))
    except G.UploadError as ex:
        print(f"таблица визитов не прочитана: {ex}")
        return {}
    by_form = {}
    for x in f.itertuples():
        before = [c for ts, c in v.get(x.own_gclid, []) if ts <= x.start + G.CLICK_AFTER_CALL]
        by_form[x.uniqueid] = before[-1] if before else "визита с этим gclid нет"
    print(f"заявки с gclid ({len(f)}) по полю consent последнего визита с тем же gclid ({visits_table}):")
    for k, n in Counter(by_form.values()).most_common():
        print(f"  {k}: {n}")
    print("consent визита - состояние ad_storage на момент визита, это не то же, что adUserData / adPersonalization; "
          "в события блок consent не добавляется.")
    return by_form


# ---------------------------------------------------------------- отбор
def select(env, separate, mode, fallback):
    """Кандидаты на отправку для проекта. -> (items, Counter причин)."""
    a, cfg, m_r = env["a"], env["cfg"], env["m_r"]
    d_from, d_to, today = env["d_from"], env["d_to"], env["today"]
    forms = env["forms"][env["forms"].sep == separate]
    calls = env["calls"][env["calls"].sep == separate]
    st = Counter()
    only_forms = forms.assign(ad_view=False)
    own = G.build_chain(only_forms, cfg, m_r, a.window_days, env["hist_from"], "config", True)
    in_period = own[(own.date_only >= d_from) & (own.date_only <= d_to)]
    anchors = in_period[in_period.call_type_unique == "unique"]
    st["заявок Google Ads в периоде"] = len(in_period)
    st["повторы того же номера в окне"] = len(in_period) - len(anchors)
    st["первых в окне"] = len(anchors)
    st["первых в окне без gclid"] = int((anchors.own_gclid == "").sum())
    later = own.groupby("group").own_gclid.apply(lambda s: (s != "").any())
    st["  из них у более поздней заявки окна gclid есть"] = int(anchors[anchors.own_gclid == ""].group.map(later).fillna(False).sum())
    if mode == "first":
        universe = pd.concat([calls.assign(kind="call", own_wbraid="", own_gbraid="", ad_view=False), only_forms], ignore_index=True)
        chain = G.build_chain(universe, cfg, m_r, a.window_days, env["hist_from"], "config", True)
        ledger = [r for s in G.STREAMS for r in env["ledgers"][s]]
    else:
        universe, chain = only_forms, own
        ledger = env["ledgers"]["forms"]
    sent = G.sent_dates_by_number(ledger, universe, chain) if len(chain) else {}
    items, w, excluded = G.plan_window(chain, d_from, d_to, a.window_days, (), {}, False, fallback, env["done"], sent, False)
    items = [i for i in items if getattr(i["call"], "kind", "call") == "form"]
    st["пропущено: окно номера уже в реестре"] = w["window_already_sent"]
    st["пропущено: по номеру уже отправлено в пределах окна"] = w["number_sent_within_window"]
    st["пропущено: раньше в окне звонок из объявления"] = sum(getattr(i["call"], "kind", "call") == "form" for i in excluded)
    ready = datetime.now(ZoneInfo(a.tz)) - timedelta(minutes=10)
    out, seen = [], set()
    for i in sorted(items, key=lambda x: x["call"].start):
        r, v = i["call"], i["value"]
        c = env["clicks"].get(v)
        if mode == "sent" and any(abs((r.date_only - d).days) <= a.window_days for d in env["call_sent_numbers"].get(L._p9(r.caller), [])):
            why = "пропущено: звонок этого номера уже отправлен (в пределах окна)"
        elif v in env["form_values"]:
            why = "пропущено: gclid уже отправлен формой"
        elif mode != "ignore" and v in env["call_values"]:
            why = "пропущено: gclid уже у отправленного звонка"
        elif v in seen:
            why = "пропущено: повтор gclid"
        elif (today - r.date_only).days > a.click_max_age_days:
            why = "пропущено: заявка старше окна клика"
        elif c and max((today - c["date"]).days, (r.date_only - c["date"]).days) > a.click_max_age_days:
            why = "пропущено: клик старше окна"
        elif c and c["date"] > r.date_only:
            why = "пропущено: клик позже заявки"
        elif not c and a.unverified_click == "skip":
            why = "пропущено: клик не найден в click_view"
        elif r.start >= ready:
            why = "пропущено: заявка моложе 10 минут"
        elif a.since and r.date_only < date.fromisoformat(a.since):
            why = "пропущено: раньше --since"
        else:
            why = ""
        if why:
            st[why] += 1
            continue
        seen.add(v)
        st["клик не найден, но отправляется (--unverified-click send)"] += not c
        out.append(i)
    st["К ОТПРАВКЕ"] = len(out)
    return out, st


def items_report(title, items, clicks):
    print(f"\n----- {title}: {len(items)} -----")
    if not items:
        return
    t = pd.DataFrame([{"месяц": month(i["call"].date_only), "кампания utm": i["call"].utm_campaign or "(пусто)",
                       "кампания клика": clicks.get(i["value"], {}).get("campaign", "(клик не найден)"),
                       "поздняя заявка окна": int(i["fallback"])} for i in items])
    table("по месяцам:", t.groupby("месяц").size().to_frame("событий"))
    table("по кампании клика:", t.groupby("кампания клика").size().sort_values(ascending=False).to_frame("событий"))
    table("по utm_campaign:", t.groupby("кампания utm").size().sort_values(ascending=False).to_frame("событий"))
    if t["поздняя заявка окна"].sum():
        print("из них поздних заявок окна (--repeat-fallback):", int(t["поздняя заявка окна"].sum()))


# ---------------------------------------------------------------- основной проход
def upload(client, ga, cid, a):
    m_r, m_s, cfg = G.client_context(a.client_folder, cid, a.monitoring_config)
    a.google_label = m_r.GOOGLE_ADS
    table_name = a.table or cfg["supabase"]["table"]
    if a.execute and table_name != cfg["supabase"]["table"]:
        raise SystemExit("СТОП: запись только из таблицы заявок конфига мониторинга - по ней ежедневный запуск звонков опознаёт "
                         "отправленные формы реестра")
    now = datetime.now(ZoneInfo(a.tz))
    today = now.date()
    d_to = date.fromisoformat(a.date_to) if a.date_to else today
    d_from = date.fromisoformat(a.date_from) if a.date_from else d_to - timedelta(days=a.days)
    hist_from = date.fromisoformat(a.history_from) if a.history_from else d_from - timedelta(days=a.window_days)
    names = compare_names(a.client_folder, a.compare_action)
    cmp = compare_actions(client, ga, cid, names)
    action, blockers = target_action(client, ga, cid, a, cmp)
    print(f"клиент {a.client_folder}, аккаунт {cid}; заявки {table_name}; период {d_from} … {d_to}; окно по номеру {a.window_days} дн. "
          f"(история с {hist_from}); проект к отправке: {a.project}; пересечение со звонками: {a.calls_overlap}")
    print_compare(cmp)
    print("ЦЕЛЕВОЕ ДЕЙСТВИЕ: " + (str(describe(client, action)) if action else f"«{a.action_name}» - в аккаунте нет"))
    for b in blockers:
        print("  писать нельзя:", b)

    a.test_phones = set()
    F = conf = None
    try:
        F, conf = independent_config(a)
        a.test_phones = set(F.TEST_P9)
    except Exception as ex:
        print("forms_funnel_reconcile не загружен (тестовые номера и независимые источники):", short_error(ex))
    if a.test_phone:
        a.test_phones |= {L._p9(p) for p in a.test_phone}
    rows, forms, st = load_forms(cfg, m_r, m_s, a, table_name, (hist_from - timedelta(days=1)).isoformat())
    calls = G.fetch_calls(cfg["ringostat"]["auth_key"], hist_from.isoformat(), today.isoformat())
    calls["category"] = G.classify(calls, cfg, m_r)

    tilda = None
    if conf and not a.no_independent:
        try:
            tilda = load_tilda(F, conf, rows, a.tz)
        except Exception as ex:
            print("Tilda не прочитана:", short_error(ex))

    gclids = {v for v in forms.own_gclid if v}
    if tilda:
        t = tilda[0]
        gclids |= set(t[(t.day >= d_from) & (t.day <= d_to) & (~t.test) & (t.gclid != "")].gclid)
    clicks, click_errors, click_days = click_lookup(ga, cid, gclids, hist_from - timedelta(days=a.click_max_age_days), today)
    print(f"\nclick_view: искали gclid {len(gclids)}, найдено {sum(v in clicks for v in gclids)}; просмотрено дней {click_days}; "
          f"ошибок запросов {len(click_errors)}" + (f" ({click_errors[0]})" if click_errors else ""))

    prefix = a.separate_prefix
    forms["sep"] = [bool(prefix) and (str(r.utm_campaign).lower().startswith(prefix)
                                      or clicks.get(r.own_gclid, {}).get("campaign", "").lower().startswith(prefix))
                    for r in forms.itertuples()]
    forms["sep"] = forms["sep"].astype(bool)
    calls["sep"] = calls.utm_campaign.astype(str).str.lower().str.startswith(prefix) if prefix else False

    coverage_report(rows, st, forms, clicks, a, d_from, d_to, table_name)
    tilda_missing = None
    if not a.no_independent:
        if tilda:
            tilda_missing = tilda_report(*tilda, forms, clicks, a, d_from, d_to, today)
        for label, fn in (("CRM", lambda: crm_report(conf, a, d_from, d_to)), ("GA4", lambda: ga4_report(F, conf, a, d_from, d_to))):
            if not conf:
                print(f"\n{label}: клиента нет в forms_funnel_reconcile.CLIENTS - источник не читался")
                continue
            try:
                fn()
            except Exception as ex:
                print(f"\n{label} не прочитан: {short_error(ex)}")
    try:
        ads_report(ga, cid, names, d_from, d_to)
    except GoogleAdsException as ex:
        print("Ads: действие-форма не прочитано:", ex.failure.errors[0].message[:200])
    visits_table = a.visits_table or G.sibling_table(cfg, "visits")
    consent = consent_report(cfg, visits_table, forms, d_from, d_to)

    # реестры и то, что уже отправлено
    stats_dir = client_stats_dir(a.client_folder)
    paths = {s: stats_dir / G.STREAM_DEFAULTS[s]["ledger"] for s in G.STREAMS}
    ledgers = {s: G.read_ledger(p) for s, p in paths.items()}
    done = {r["uniqueid"] for v in ledgers.values() for r in v}
    call_ledger = ledgers["calls"] + ledgers["static"]
    by_uid = {r.uniqueid: r for r in calls.itertuples()}
    call_sent = defaultdict(list)
    lost_calls = 0
    for row in call_ledger:
        if not str(row.get("result", "")).startswith("отправлено"):
            continue
        c = by_uid.get(row.get("uniqueid", ""))
        if c is None:
            lost_calls += str(row.get("call_time", ""))[:10] >= hist_from.isoformat()
            continue
        if len(L._p9(c.caller)) == 9:
            call_sent[L._p9(c.caller)].append(c.date_only)
    need_visits = any(r.get("click_source") == "visits" for r in call_ledger)
    src = G.load_sources(cfg, ("visits",), hist_from, visits_table, missing_ok=True) if need_visits else {"visits": {}, "forms": {}}
    call_values, lost_values = G.sent_click_values(call_ledger, calls, src)
    form_by_id = {r.uniqueid: r.own_gclid for r in forms.itertuples()}
    form_values = {form_by_id[r["uniqueid"]] for r in ledgers["forms"]
                   if str(r.get("result", "")).startswith("отправлено") and form_by_id.get(r["uniqueid"])}
    print(f"\nРЕЕСТРЫ (строк): " + ", ".join(f"{G.STREAM_DEFAULTS[s]['title']} {len(ledgers[s])}" for s in G.STREAMS)
          + f"; отправленных звонков не опознано по Ringostat {lost_calls}, gclid не восстановлен у {lost_values}")

    env = {"a": a, "cfg": cfg, "m_r": m_r, "forms": forms, "calls": calls, "ledgers": ledgers, "done": done, "clicks": clicks,
           "call_sent_numbers": call_sent, "call_values": call_values, "form_values": form_values, "hist_from": hist_from,
           "d_from": d_from, "d_to": d_to, "today": today}
    projects = [(False, "основной")] + ([(True, f"отдельный ({prefix})")] if prefix else [])
    print("\n===== ОТБОР: варианты пересечения со звонками (К ОТПРАВКЕ) =====")
    grid = {}
    for sep, label in projects:
        for mode in MODES:
            for fb in (False, True):
                grid.setdefault(f"{MODE_TITLE[mode]}{' + поздняя заявка окна' if fb else ''}", {})[label] = len(select(env, sep, mode, fb)[0])
    print(pd.DataFrame(grid).T.to_string())

    chosen = {}
    for sep, label in projects:
        items, why = select(env, sep, a.calls_overlap, a.repeat_fallback)
        chosen[sep] = items
        print(f"\nВОРОНКА, проект {label}; режим: {MODE_TITLE[a.calls_overlap]}; поздняя заявка окна: {'да' if a.repeat_fallback else 'нет'}")
        for k, v in why.items():
            if v or k == "К ОТПРАВКЕ":
                print(f"  {k}: {v}")
    sep = a.project == "separate"
    items = chosen.get(sep, [])
    items_report(f"К ОТПРАВКЕ в «{a.action_name}», проект {'отдельный' if sep else 'основной'}", items, clicks)
    if items:
        print("consent последнего визита у заявок к отправке:", dict(Counter(consent.get(i["call"].uniqueid, "нет данных") for i in items)))
    if tilda_missing is not None and not sep:
        print(f"оценка: добавка из Tilda (gclid, которых нет в Supabase) после тех же правил номера и gclid - ещё "
              f"{tilda_extra(tilda_missing, items, call_sent, clicks, a)}; скрипт их не отправляет")
    other = chosen.get(not sep, [])
    items_report(f"другой проект ({'основной' if sep else 'отдельный'}) - в это действие НЕ входит", other, clicks)

    # влияние на ежедневную выгрузку звонков
    numbers = defaultdict(list)
    for i in items:
        numbers[L._p9(i["call"].caller)].append(i["call"].date_only)
    hit = calls[(calls.call_type == "in") & (calls.category == m_r.GOOGLE_ADS) & (calls.own_gclid != "") & ~calls.uniqueid.isin(done)]
    n_hit = sum(any(abs((r.date_only - d).days) <= a.window_days for d in numbers.get(L._p9(r.caller), [])) for r in hit.itertuples())
    print(f"\nПОСЛЕ ЗАПИСИ форм: уже имеющихся неотправленных звонков Google Ads с gclid с тех же номеров в пределах окна - {n_hit} "
          "(ежедневный запуск звонков будет считать их номера занятыми); будущие звонки этих номеров - тоже.")

    login = str(client.login_customer_id or G.LOGIN_ACCOUNT)
    ledger_path = paths["forms"]
    before = len(ledgers["forms"])
    print(f"\nБЫЛО → СТАНЕТ: реестр форм {before} строк → {before + len(items)}; событий в действие «{a.action_name}»: +{len(items)} "
          f"({'ЗАПИСЬ' if a.execute else 'без записи'})")
    if a.execute:
        if blockers:
            raise SystemExit("СТОП: " + "; ".join(blockers))
        if click_errors:
            raise SystemExit("СТОП: click_view прочитан с ошибками - возраст кликов не проверен")
        if lost_calls and a.calls_overlap != "ignore":
            raise SystemExit("СТОП: часть отправленных звонков не опознана - пересечение по номеру проверить нельзя")
    if not items:
        print("отправлять нечего")
        return
    if a.format_check_action_id:
        events = [{"adIdentifiers": {i["type"]: i["value"]}, "eventTimestamp": i["call"].start.isoformat(),
                   "transactionId": str(i["call"].uniqueid), "eventSource": STREAM["event_source"]} for i in items]
        print(f"\nПРОВЕРКА ФОРМАТА (validateOnly, всегда без записи) по действию {a.format_check_action_id}:")
        _rid, bad, ok = G.send_batch(G.dm_headers(), cid, login, a.format_check_action_id, events[:G.BATCH], False)
        print(f"  событий {len(events[:G.BATCH])}: принято {len(ok)}, отвергнуто {len(bad)}"
              + (f"; первая причина: {next(iter(bad.values()))}" if bad else ""))
    if not action:
        print(f"\nvalidateOnly по целевому действию невозможен: действия нет (по несуществующему id Data Manager отвечает 404 "
              "INVALID_CONVERSION_ACTION_ID).")
        return
    if a.execute and ledger_path.exists():
        backup = ledger_path.with_name(f"{ledger_path.stem}_before_{datetime.now(ZoneInfo(a.tz)):%Y%m%d_%H%M%S}.csv")
        shutil.copy2(ledger_path, backup)
        print("копия реестра до записи:", backup)
    print()
    G.send(cid, login, action.id, items, ledger_path, "window", a.execute, STREAM["event_source"])
    if a.execute:
        print(f"прочитано обратно: реестр форм {len(G.read_ledger(ledger_path))} строк (было {before}). Статус обработки: --status.")


def status(a):
    path = client_stats_dir(a.client_folder) / STREAM["ledger"]
    rows = G.read_ledger(path)
    print(f"Реестр форм {path}: строк {len(rows)}")
    if not rows:
        return
    since = (datetime.now(ZoneInfo(a.tz)) - timedelta(days=49)).strftime("%Y-%m-%d")
    G.show_ledger_status(rows, since, G.dm_headers())


def main():
    ap = argparse.ArgumentParser(description="Формы из таблицы заявок Supabase → офлайн-конверсия Google Ads по gclid. Без --execute ничего не пишет.")
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--client-folder", required=True, help="папка в Клиенты/ (guard_config.yaml, analysis_config.yaml, реестры в Статистика/)")
    ap.add_argument("--upload", action="store_true", help="покрытие, отсев, список к отправке (с --execute - отправка)")
    ap.add_argument("--create-action", action="store_true", help="создать вторичное действие (без --execute - validate_only)")
    ap.add_argument("--status", action="store_true", help="только чтение: статус обработки пачек реестра форм")
    ap.add_argument("--execute", action="store_true", help="реальная запись; только с одним из --upload / --create-action")
    ap.add_argument("--days", type=int, default=90, help="период: столько дней до конца периода (90)")
    ap.add_argument("--date-from", help="начало периода ГГГГ-ММ-ДД (вместо --days)")
    ap.add_argument("--date-to", help="конец периода ГГГГ-ММ-ДД (по умолчанию сегодня)")
    ap.add_argument("--since", help="не отправлять заявки раньше даты (цепочка уникальности не меняется)")
    ap.add_argument("--window-days", type=int, default=60, help="окно уникальности по номеру, дней (60)")
    ap.add_argument("--history-from", help="начало истории цепочки (по умолчанию начало периода минус окно)")
    ap.add_argument("--repeat-fallback", action="store_true", help="у первой заявки окна нет gclid - отправить более позднюю с gclid")
    ap.add_argument("--calls-overlap", choices=MODES, default="sent", help="пересечение со звонками: sent (по умолчанию) | first | ignore")
    ap.add_argument("--separate-prefix", default="yt_", help="префикс кампаний отдельного проекта (yt_); пустая строка - не разделять")
    ap.add_argument("--project", choices=["main", "separate"], default="main", help="какой проект отправлять в действие")
    ap.add_argument("--click-max-age-days", type=int, default=90, help="клик старше - не отправлять (предел Google 90)")
    ap.add_argument("--unverified-click", choices=["skip", "send"], default="skip",
                    help="gclid не найден в click_view: skip (по умолчанию, уйдёт в следующий прогон, если найдётся) | send")
    ap.add_argument("--table", help="таблица заявок Supabase (по умолчанию из конфига мониторинга; другая - только без --execute)")
    ap.add_argument("--visits-table", help="таблица визитов (по умолчанию <префикс>_visits)")
    ap.add_argument("--test-phone", action="append", help="дополнительный тестовый номер (можно несколько раз)")
    ap.add_argument("--compare-action", action="append", help="действие-форма сайта в Ads (по умолчанию analysis_config.yaml → ads_actions.forms)")
    ap.add_argument("--no-independent", action="store_true", help="не читать Tilda, CRM, GA4")
    ap.add_argument("--action-name", default=STREAM["name"], help=f"имя офлайн-действия (по умолчанию «{STREAM['name']}»)")
    ap.add_argument("--action-id", help="id действия вместо поиска по имени (для --upload)")
    ap.add_argument("--format-check-action-id", help="validateOnly формата по существующему действию загрузки кликов (никогда не пишет)")
    ap.add_argument("--category", choices=CATEGORIES, default=DEFAULT_CATEGORY, help=f"категория при --create-action ({DEFAULT_CATEGORY})")
    ap.add_argument("--allow-same-category", action="store_true", help="разрешить категорию действия-формы сайта (общая цель)")
    ap.add_argument("--counting", choices=["ONE_PER_CLICK", "MANY_PER_CLICK"], default="ONE_PER_CLICK")
    ap.add_argument("--lookback-days", type=int, default=90, help="окно клика действия при создании (90)")
    ap.add_argument("--value", type=float, default=0.0, help="ценность «всегда по умолчанию» (0)")
    ap.add_argument("--attribution", choices=["GOOGLE_ADS_LAST_CLICK", "GOOGLE_SEARCH_ATTRIBUTION_DATA_DRIVEN"], default="GOOGLE_ADS_LAST_CLICK")
    ap.add_argument("--monitoring-config", help="файл конфига мониторинга, если нет в guard_config.yaml клиента")
    ap.add_argument("--tz", default="Europe/Warsaw")
    a = ap.parse_args()
    if not (a.upload or a.create_action or a.status):
        ap.error("нужен режим: --upload, --create-action или --status")
    if a.execute and (a.upload == a.create_action):
        ap.error("--execute - ровно с одним из --upload / --create-action")
    if a.execute and a.format_check_action_id:
        ap.error("--format-check-action-id только без --execute")
    if a.window_days < 1 or not 1 <= a.click_max_age_days <= 90:
        ap.error("--window-days не меньше 1; --click-max-age-days от 1 до 90")
    if a.project == "separate" and not a.separate_prefix:
        ap.error("--project separate требует --separate-prefix")
    a.separate_prefix = a.separate_prefix.lower()
    G.TZ = ZoneInfo(a.tz)
    cid = a.customer_id.replace("-", "").strip()
    if a.status:
        status(a)
    if not (a.upload or a.create_action):
        return
    client = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    ga = client.get_service("GoogleAdsService")
    print(datetime.now(ZoneInfo(a.tz)).strftime("[%Y-%m-%d %H:%M:%S]"), "ЗАПИСЬ" if a.execute else "без записи")
    try:
        if a.create_action:
            G.client_context(a.client_folder, cid, a.monitoring_config)   # СТОП, если аккаунт не этого клиента
            create_action(client, ga, cid, a)
        if a.upload:
            upload(client, ga, cid, a)
    except G.UploadError as ex:
        raise SystemExit(str(ex))


if __name__ == "__main__":
    main()
