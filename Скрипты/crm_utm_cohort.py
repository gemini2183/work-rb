#!/usr/bin/env python
# coding: utf-8
"""Когорта обращений по префиксу utm_campaign -> заказы CRM по номерам телефона. ТОЛЬКО ЧТЕНИЕ (2026-11-30).

Зачем: посчитать для группы кампаний (например YouTube, `yt_`) все обращения за период, уникальные номера и что стало
с этими номерами в CRM: продажи, предзаказы, отменённые, без заказа. Способ: собрать все номера, которые звонили или
отправляли форму с меткой префикса, затем найти по этим номерам заказы по ВСЕЙ истории выгрузки CRM.
В кабинеты, таблицы и на сайт ничего не пишет; пишет только локальные CSV и (с `--md`) файл с таблицами.
Режима записи и ключа `--execute` нет.

Источники обращений: входящие звонки Ringostat (все, включая неотвеченные), формы и звонки выгрузки CRM, формы Supabase,
формы Tilda; GA4 `form_submit` (телефонов нет: контрольное число сеансов и привязка по минуте к форме без метки).
Одно обращение = записи разных источников с тем же номером (последние 9 цифр) и близким временем (звонки
`--tol-call-min`, формы `--tol-form-min`), сопоставление «один к одному». Обращение относится к когорте, если метка с
префиксом есть хотя бы в одном источнике (utm_campaign или `utm_campaign=<префикс>` в адресе).

Статус заказа считается по колонкам «Дата продажи» / «Дата отмены заказа», а не по статусу строки:
  продажа   - есть дата продажи и нет отмены в тот же день или позже;
  отменён   - есть дата отмены (без продажи, или отмена не раньше продажи);
  предзаказ - номер заказа есть, нет ни продажи, ни отмены.
Единица - заказ (штук товара в выгрузке нет).
Заказ «после обращения» - «Дата заказа» позже дня первого обращения с префиксом (в тот же день - если у заказа нет строки
раньше этого обращения). «Первое касание за N дней» - за `--window-days` до первого обращения с префиксом у номеров
заказа нет входящего звонка или формы без этого префикса.

Набранные номера (раздел 6а): для каждого номера, на который пришли звонки когорты, показано, сколько на него звонили без пула
до когорты и сколько из этих людей уже были знакомы. Это проверка на ложную метку при перезвоне.

Спорные обращения: звонки на номера из `foreign_dst` (на них приходят звонки другого проекта; ProfiMet - переадресация
EkspertAgro). Номер, у которого ВСЕ обращения когорты спорные, не входит в основной итог и показывается отдельной группой.
Листы из `exclude_sites` (другой проект) не дают ни обращений, ни заказов, ни прошлых касаний; по ним только помечается,
куда CRM записала звонок когорты.

Запуск (из папки Скрипты; без флага -I, иначе не импортируются соседние модули):
    PYTHONUTF8=1 python crm_utm_cohort.py --client ProfiMet --from 2026-11-01 --to 2026-11-30 --utm-prefix yt_ \
        --out-dir "../Клиенты/ProfiMet/Работы/2026-11-30_yt_продажи" --md 10_данные.md
Ключи берутся там же, где у образцов (profimet_sales_vs_ringostat, forms_funnel_reconcile, profimet_our_leads), не печатаются.
Проверен только на ProfiMet; другому клиенту нужна запись в CLIENTS (своя выгрузка CRM, свой Ringostat, Supabase, Tilda, GA4).
В консоли и в md номера замаскированы (последние 3 цифры); полные - только в локальных CSV (`cohort_*.csv`),
скрипт добавляет эту маску в `.gitignore` папки вывода.
"""
import argparse
import pickle
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import pandas as pd

from _config import client_stats_dir

W = "Europe/Warsaw"

CLIENTS = {
    "ProfiMet": dict(
        folder="ProfiMet",
        sheet_id=None,                      # None = SHEET_ID из profimet_sales_vs_ringostat
        sites=["mocnaszklarnia.pl", "szklarniaprofimet.pl"],
        exclude_sites=["Ekspertagro.pl"],   # другой проект
        funnel_key="ProfiMet",              # forms_funnel_reconcile.CLIENTS: Tilda и Supabase
        foreign_dst={"48579774289": "на этот номер переадресуются входящие EkspertAgro (Клиенты/EkspertAgro/Паспорт.md)"},
        watch_dst=["48739103340", "48739103479"],   # номера YouTube-пулов (Коллтрекинг/Пул_номеров.yaml): звонки на них без метки
        extra_test_phones=[],
    ),
}
PRIORITY = {"звонок": ["ringostat", "crm"], "форма": ["supabase", "tilda", "crm"]}
NO_TALK = {"NO ANSWER", "VOICEMAIL", "BUSY", "FAILED"}


def mask(p):
    return "…" + str(p)[-3:] if p else "(нет номера)"


def local(ts, fmt="%d.%m %H:%M"):
    return ts.tz_convert(W).strftime(fmt)


def md_table(df, index=False):
    if df is None or len(df) == 0:
        return "(пусто)"
    d = df.reset_index() if index else df
    cols = [str(c) for c in d.columns]
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in d.itertuples(index=False):
        out.append("| " + " | ".join(str(v).replace("|", "/") for v in row) + " |")
    return "\n".join(out)


# ------------------------------------------------------------------ источники
def load_sources(a, cfg):
    """Все источники по всей истории. Возвращает dict; ошибки необязательных источников не скрываются, а складываются в errors."""
    from profimet_sales_vs_ringostat import SHEET_ID, load_sheet
    from profimet_season_audit import fetch_ringostat_full
    errors = {}
    src = {"sheet": load_sheet(a.sheet_id or cfg["sheet_id"] or SHEET_ID), "ringo": fetch_ringostat_full(),
           "supabase": None, "tilda": None, "ga4_day": None, "ga4_min": None, "loaded_at": pd.Timestamp.now(tz=W)}
    if not a.no_supabase:
        try:
            import forms_funnel_reconcile as F
            from profimet_our_leads import _load_supabase
            base = F.load_supabase(F.CLIENTS[cfg["funnel_key"]], "2025-08-01", a.date_to)
            urls = _load_supabase()[["created_at", "phone", "gclid", "page_url"]]
            base["phone"] = base["phone"].fillna("")
            urls = urls.assign(phone=urls["phone"].fillna("")).drop_duplicates(["created_at", "phone"])
            src["supabase"] = base.merge(urls, on=["created_at", "phone"], how="left")
        except Exception as ex:
            errors["supabase"] = f"{type(ex).__name__}: {str(ex)[:150]}"
    if not a.no_tilda:
        try:
            import forms_funnel_reconcile as F
            src["tilda"] = F.load_tilda(F.CLIENTS[cfg["funnel_key"]])
        except Exception as ex:
            errors["tilda"] = f"{type(ex).__name__}: {str(ex)[:150]}"
    if not a.no_ga4:
        try:
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2.service_account import Credentials
            from profimet_forms_reconcile import ga4_report
            from profimet_sources_dashboard import GA4_KEY
            s = AuthorizedSession(Credentials.from_service_account_file(GA4_KEY, scopes=["https://www.googleapis.com/auth/analytics.readonly"]))
            src["ga4_day"] = ga4_report(s, ["sessionCampaignName", "sessionSourceMedium"], a.date_from, a.date_to)
            src["ga4_min"] = ga4_report(s, ["dateHourMinute", "sessionCampaignName", "sessionSourceMedium"], a.date_from, a.date_to)
        except Exception as ex:
            errors["ga4"] = f"{type(ex).__name__}: {str(ex)[:150]}"
    src["errors"] = errors
    return src


def tilda_offset_hours(tilda, sup, lo, hi):
    """Часовой пояс `sent` в Tilda: медиана (sent - created_at Supabase) по парам с тем же номером в пределах суток, до часа."""
    if tilda is None or sup is None or not len(sup):
        return 0, 0
    sb = {p: list(g["ts"].dt.tz_localize(None)) for p, g in sup[sup["p9"] != ""].groupby("p9")}
    diffs = []
    for p, t in zip(tilda["p9"], tilda["sent"]):
        if p in sb and lo.tz_localize(None) <= t <= hi.tz_localize(None):
            d = min(((t - x).total_seconds() / 3600 for x in sb[p]), key=abs)
            if abs(d) <= 14:
                diffs.append(d)
    return (round(pd.Series(diffs).median()), len(diffs)) if diffs else (0, 0)


def build_records(src, cfg, prefix, lo, hi):
    """Единый список записей всех источников: source, kind, ts (UTC), p9, phone, camp, tagged, label, ..."""
    pre = prefix.lower()
    in_url = "utm_campaign=" + pre
    recs, info = [], {}
    base = dict(site="", dst="", disposition="", billsec=0, gclid="", order="", test_name=False, row=None)

    def add(**kw):
        recs.append({**base, **kw})

    sheet = src["sheet"]
    for r in sheet[sheet["site"].isin(cfg["sites"])].itertuples():
        camp = r.utm_campaign or ""
        add(source="crm", kind=r.type, ts=r.ts, p9=r.p9, phone=r.phone, camp=camp, tagged=camp.lower().startswith(pre),
            label=f"CRM «{r.src or 'Нет метки'}»" + (f" {camp}" if camp else ""), site=r.site, gclid=r.gclid, order=r.order, row=r.Index)

    rg = src["ringo"]
    # плечо переадресации: входящий на внутренний (короткий) номер, начавшийся пока идёт другой входящий того же клиента, - тот же звонок
    inc = rg[rg["call_type"] == "in"].sort_values(["p9", "ts"], kind="mergesort")
    legs, outer = set(), {}
    for i, p, t, dst, dur in zip(inc.index, inc["p9"], inc["ts"], inc["dst"].astype(str), pd.to_numeric(inc["duration"], errors="coerce").fillna(0)):
        if len(p) < 9:
            continue
        if len(re.sub(r"\D", "", dst)) < 9:
            if p in outer and t <= outer[p][0]:
                legs.add(i)
        else:
            outer[p] = (t + pd.Timedelta(seconds=float(dur)), i)
    info["transfer_legs"] = rg.loc[sorted(legs)]
    for r in rg[(rg["call_type"] == "in") & ~rg.index.isin(legs)].itertuples():
        camp = r.utm_campaign or ""
        utm = "/".join(x for x in (r.utm_source, r.utm_medium) if x)
        add(source="ringostat", kind="звонок", ts=r.ts, p9=r.p9, phone=r.caller, camp=camp, tagged=camp.lower().startswith(pre),
            label=f"Ringostat {utm or 'без метки'}" + (f" {camp}" if camp else ""), dst=str(r.dst), disposition=r.disposition,
            billsec=int(pd.to_numeric(r.billsec, errors="coerce") or 0) if str(r.billsec) not in ("", "nan", "None") else 0,
            uid=str(r.uniqueid))

    sup = src["supabase"]
    if sup is not None:
        info["supabase_burst"] = int(sup["burst"].sum())
        for r in sup[~sup["burst"]].itertuples():
            camp = str(r.utm_campaign or "")
            url = str(r.page_url) if isinstance(r.page_url, str) else ""
            gclid = str(r.gclid) if isinstance(r.gclid, str) else ""
            m = re.search(r"utm_campaign=([^&#]+)", url)
            camp_eff = camp or (m.group(1) if m else "")
            add(source="supabase", kind="форма", ts=r.ts, p9=r.p9, phone=r.phone, camp=camp_eff,
                tagged=camp.lower().startswith(pre) or in_url in url.lower(),
                label=f"Supabase {r.utm_source or 'без utm_source'}" + (f" {camp_eff}" if camp_eff else ""), gclid=gclid)

    til = src["tilda"]
    if til is not None:
        off, pairs = tilda_offset_hours(til, sup, lo, hi)
        info["tilda_offset"], info["tilda_pairs"] = off, pairs
        for r in til.itertuples():
            ts = (r.sent - pd.Timedelta(hours=off)).tz_localize("UTC")
            ref = str(r.referer or "")
            camp = str(r.t_camp or "")
            m = re.search(r"utm_campaign=([^&#]+)", ref)
            camp_eff = camp or (m.group(1) if m else "")
            add(source="tilda", kind="форма", ts=ts, p9=r.p9, phone=r.phone, camp=camp_eff,
                tagged=camp.lower().startswith(pre) or in_url in ref.lower(),
                label=f"Tilda {r.t_src or 'без utm_source'}" + (f" {camp_eff}" if camp_eff else ""), test_name=bool(r.test))
    return recs, info


def cluster(recs, tol_call, tol_form):
    """Записи -> обращения. Сначала главный источник вида, остальные присоединяются «один к одному» к ближайшему по времени.
    Повторные строки одного источника по форме (двойная отправка, 2 минуты) склеиваются."""
    by_key = defaultdict(list)
    for i, r in enumerate(recs):
        key = (r["kind"], r["p9"]) if len(r["p9"]) >= 9 else (r["kind"], f"#{i}")
        by_key[key].append(r)
    events, doubles = [], Counter()
    for (kind, key), items in by_key.items():
        tol = pd.Timedelta(minutes=tol_call if kind == "звонок" else tol_form)
        order = PRIORITY.get(kind, ["crm"])
        ev = []
        for source in order:
            rows = sorted((x for x in items if x["source"] == source), key=lambda x: x["ts"])
            if kind == "форма":
                uniq = []
                for x in rows:
                    if uniq and x["ts"] - uniq[-1]["ts"] <= pd.Timedelta(minutes=2):
                        doubles[source] += 1
                        if x["tagged"] and not uniq[-1]["tagged"]:
                            uniq[-1] = x
                        continue
                    uniq.append(x)
                rows = uniq
            pairs = sorted(((abs(e["ts"] - x["ts"]), j, k) for j, x in enumerate(rows) for k, e in enumerate(ev)
                            if source not in e["recs"] and abs(e["ts"] - x["ts"]) <= tol), key=lambda t: t[0])
            used_x, used_e = set(), set()
            for _, j, k in pairs:
                if j not in used_x and k not in used_e:
                    ev[k]["recs"][source] = rows[j]
                    used_x.add(j)
                    used_e.add(k)
            for j, x in enumerate(rows):
                if j not in used_x:
                    ev.append({"kind": kind, "p9": x["p9"], "ts": x["ts"], "recs": {source: x}})
        events += ev
    for e in events:
        tagged = [x for s in PRIORITY.get(e["kind"], ["crm"]) if s in e["recs"] for x in [e["recs"][s]] if x["tagged"]]
        e["tagged"] = bool(tagged)
        e["camp"] = tagged[0]["camp"] if tagged else ""
        e["by_ga4"] = ""
    return sorted(events, key=lambda e: e["ts"]), doubles


def ga4_link(events, ga_min, prefix, tol_min, lo, hi):
    """GA4 form_submit с кампанией префикса -> формы по минуте. Телефонов в GA4 нет, поэтому: уже помеченная форма рядом -
    подтверждение; ровно одна форма рядом и без utm_campaign во всех источниках - «вероятно» (добавляется в когорту с пометкой)."""
    out = []
    if ga_min is None or not len(ga_min):
        return out
    g = ga_min[ga_min["sessionCampaignName"].str.lower().str.startswith(prefix.lower())]
    g = g[~g["sessionSourceMedium"].str.contains("test|tagassistant", case=False)]
    forms = [e for e in events if e["kind"] == "форма" and lo <= e["ts"] < hi]
    used = set()
    for r in g.sort_values("dateHourMinute").itertuples():
        t = pd.to_datetime(r.dateHourMinute, format="%Y%m%d%H%M").tz_localize(W).tz_convert("UTC")
        near = [e for e in forms if abs(e["ts"] - t) <= pd.Timedelta(minutes=tol_min)]
        tagged = [e for e in near if e["tagged"] and id(e) not in used]
        if tagged:
            e = min(tagged, key=lambda x: abs(x["ts"] - t))
            used.add(id(e))
            e["by_ga4"] = e["by_ga4"] or "подтверждено"
            verdict, who = "есть форма с меткой в другом источнике", e["p9"]
        elif any(e["tagged"] for e in near):
            verdict, who = "повторное событие GA4 к уже сопоставленной форме", ""
        elif len(near) == 1 and not any(x["camp"] for x in near[0]["recs"].values()):
            e = near[0]
            e["tagged"], e["camp"], e["by_ga4"] = True, r.sessionCampaignName, "только GA4 по минуте (вероятно)"
            used.add(id(e))
            verdict, who = "форма без метки, отнесена к когорте по минуте (вероятно)", e["p9"]
        elif near:
            verdict, who = f"рядом {len(near)} форм(ы) с другой меткой или неоднозначно: не отнесено", ""
        else:
            verdict, who = "формы с телефоном рядом нет ни в одном источнике", ""
        out.append({"минута (Варшава)": local(t), "кампания GA4": r.sessionCampaignName, "источник / канал": r.sessionSourceMedium,
                    "событий": r.events, "итог сопоставления": verdict, "номер": mask(who) if who else ""})
    return out


def order_info(rows):
    """Строки CRM одного заказа -> категория по датам продажи/отмены."""
    rows = rows.sort_values("ts", kind="mergesort")
    sales = sorted(x for x in rows["sale_date"] if x)
    cancels = sorted(x for x in rows["cancel_date"] if x)
    created = sorted(x[:10] for x in rows["order_date"] if x)
    sale = sales[0][:10] if sales else ""
    cancel = cancels[-1][:10] if cancels else ""
    if sale and not (cancel and cancel >= sale):
        cat = "продажа"
    elif cancel:
        cat = "отменён"
    else:
        cat = "предзаказ"
    note = []
    if cat == "отменён" and sale:
        note.append(f"была дата продажи {sale}, отмена {cancel}")
    if cat == "продажа" and cancel:
        note.append(f"отмена {cancel} раньше продажи")
    if cat == "предзаказ" and "отмен" in str(rows["status"].iloc[-1]).lower():
        note.append("статус последней строки «отменён», даты отмены нет")
    f = rows.iloc[0]
    return {"created": created[0] if created else "", "first_row_ts": f["ts"], "first_row_src": f["src"] or "Нет метки", "first_row_type": f["type"],
            "sale": sale, "cancel": cancel, "cat": cat, "note": "; ".join(note), "last_status": rows["status"].iloc[-1],
            "sites": ", ".join(sorted(set(rows["site"]))), "phones": set(rows["p9"]) - {""}, "row_ts": list(rows["ts"])}


def relation(info, t_first, tol_min):
    """Заказ создан до или после первого обращения когорты."""
    day = t_first.tz_convert(W).strftime("%Y-%m-%d")
    earlier_row = info["first_row_ts"] < t_first - pd.Timedelta(minutes=tol_min)
    created = info["created"] or info["first_row_ts"].tz_convert(W).strftime("%Y-%m-%d")
    if created < day:
        return "до"
    if created == day:
        return "до (тот же день, есть более ранняя строка заказа)" if earlier_row else "после (тот же день)"
    return "после"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Обращения с utm_campaign по префиксу и заказы CRM этих номеров. Только чтение.")
    ap.add_argument("--client", default="ProfiMet", choices=list(CLIENTS))
    ap.add_argument("--from", dest="date_from", required=True, help="начало периода ГГГГ-ММ-ДД (Варшава)")
    ap.add_argument("--to", dest="date_to", required=True, help="конец периода ГГГГ-ММ-ДД включительно")
    ap.add_argument("--utm-prefix", required=True, help="префикс utm_campaign, например yt_")
    ap.add_argument("--sheet-id", default=None, help="id выгрузки CRM (по умолчанию из настроек клиента)")
    ap.add_argument("--sites", nargs="*", help="листы выгрузки CRM этого проекта")
    ap.add_argument("--exclude-sites", nargs="*", help="листы другого проекта: только пометка, куда CRM записала звонок")
    ap.add_argument("--foreign-dst", nargs="*", help="набранные номера, звонки на которые спорные (пустой список: спорных нет)")
    ap.add_argument("--exclude-phones", nargs="*", default=[], help="дополнительные тестовые/служебные номера")
    ap.add_argument("--window-days", type=int, default=60, help="окно правила «первое касание»")
    ap.add_argument("--tol-call-min", type=float, default=10)
    ap.add_argument("--tol-form-min", type=float, default=30)
    ap.add_argument("--tol-ga-min", type=float, default=6)
    ap.add_argument("--no-supabase", action="store_true")
    ap.add_argument("--no-tilda", action="store_true")
    ap.add_argument("--no-ga4", action="store_true")
    ap.add_argument("--out-dir", default=None, help="папка для CSV и md (по умолчанию Клиенты/<Имя>/Статистика)")
    ap.add_argument("--md", default=None, help="имя md-файла с таблицами в --out-dir (перезаписывается); без ключа не пишется")
    ap.add_argument("--cache", default=None, help="pickle выгрузок для повторных прогонов (содержит телефоны, держать вне вики)")
    a = ap.parse_args()

    cfg = dict(CLIENTS[a.client])
    if a.sites:
        cfg["sites"] = a.sites
    if a.exclude_sites is not None:
        cfg["exclude_sites"] = a.exclude_sites
    if a.foreign_dst is not None:
        cfg["foreign_dst"] = {x: "задано параметром --foreign-dst" for x in a.foreign_dst}
    prefix = a.utm_prefix
    lo = pd.Timestamp(a.date_from, tz=W).tz_convert("UTC")
    hi = (pd.Timestamp(a.date_to, tz=W) + pd.Timedelta(days=1)).tz_convert("UTC")
    out_dir = Path(a.out_dir) if a.out_dir else client_stats_dir(cfg["folder"])
    out_dir.mkdir(parents=True, exist_ok=True)

    if a.cache and Path(a.cache).exists():
        with open(a.cache, "rb") as fh:
            src = pickle.load(fh)
    else:
        src = load_sources(a, cfg)
        if a.cache:
            with open(a.cache, "wb") as fh:
                pickle.dump(src, fh)
    sheet, ringo = src["sheet"], src["ringo"]
    from forms_funnel_reconcile import is_test, last9

    recs, info = build_records(src, cfg, prefix, lo, hi)
    events, doubles = cluster(recs, a.tol_call_min, a.tol_form_min)
    ga_rows = ga4_link(events, src["ga4_min"], prefix, a.tol_ga_min, lo, hi)

    # ---------- обращения когорты за период, тестовые/служебные, спорные
    own_numbers = {last9(x) for x in ringo[ringo["call_type"] == "in"]["dst"].astype(str) if len(re.sub(r"\D", "", x)) >= 9}
    extra = {last9(x) for x in cfg["extra_test_phones"] + a.exclude_phones}
    excl_sheet = sheet[sheet["site"].isin(cfg["exclude_sites"])]
    excl_idx = defaultdict(list)
    for r in excl_sheet.itertuples():
        excl_idx[(r.p9, r.type)].append((r.ts, r.site))

    def excluded_reason(e):
        p = e["p9"]
        if len(p) < 9:
            return "нет полного номера (скрытый или внутренний)"
        if p in extra:
            return "тестовый/служебный (задан списком)"
        if is_test(p) or any(x.get("test_name") for x in e["recs"].values()):
            return "тестовый (список тестовых номеров, одинаковые цифры или test в имени)"
        if p in own_numbers:
            return "служебный: номер совпадает с номером колл-трекинга компании"
        return ""

    cohort = [e for e in events if e["tagged"] and lo <= e["ts"] < hi]
    for e in cohort:
        e["excluded"] = excluded_reason(e)
        rr = e["recs"].get("ringostat")
        e["disputed"] = bool(rr and rr["dst"] in cfg["foreign_dst"])
        tol = pd.Timedelta(minutes=a.tol_call_min if e["kind"] == "звонок" else a.tol_form_min)
        e["crm_other_project"] = ", ".join(sorted({s for t, s in excl_idx.get((e["p9"], e["kind"]), []) if abs(t - e["ts"]) <= tol}))
        e["talk"] = "" if e["kind"] != "звонок" or not rr else ("без разговора" if rr["disposition"] in NO_TALK or rr["billsec"] == 0 else "разговор")

    valid = [e for e in cohort if not e["excluded"]]
    phones = defaultdict(list)
    for e in valid:
        phones[e["p9"]].append(e)
    group = {p: ("спорная" if all(e["disputed"] for e in ev) else "основная") for p, ev in phones.items()}

    all_by_phone = defaultdict(list)
    for e in events:
        if e["p9"] in phones:
            all_by_phone[e["p9"]].append(e)
    def disputed_ev(e):
        rr = e["recs"].get("ringostat")
        return bool(rr and rr["dst"] in cfg["foreign_dst"])

    def first_event(p, with_disputed=False):
        """Первое обращение когорты. У номера основной группы спорные звонки не задают точку отсчёта."""
        ev = [e for e in all_by_phone[p] if e["tagged"]]
        if not with_disputed and group[p] == "основная":
            ev = [e for e in ev if not disputed_ev(e)]
        return min(ev, key=lambda e: e["ts"])

    t_first = {p: first_event(p)["ts"] for p in phones}
    t_all = {p: first_event(p, True)["ts"] for p in phones}

    def prior_touches(p, t):
        """Входящие обращения номера без префикса раньше первого обращения когорты."""
        out = []
        for e in all_by_phone[p]:
            if e["tagged"] or e["ts"] >= t - pd.Timedelta(minutes=a.tol_call_min):
                continue
            rr = e["recs"].get("ringostat")
            labels = "; ".join(e["recs"][s]["label"] for s in PRIORITY.get(e["kind"], ["crm"]) if s in e["recs"])
            out.append({"ts": e["ts"], "kind": e["kind"], "label": labels, "foreign": bool(rr and rr["dst"] in cfg["foreign_dst"])})
        return sorted(out, key=lambda x: x["ts"])

    outgoing = ringo[(ringo["call_type"] == "out") & ringo["p9"].isin(set(phones))]
    out_by = {p: g for p, g in outgoing.groupby("p9")}

    # ---------- заказы по номерам, вся история листов проекта
    crm = sheet[sheet["site"].isin(cfg["sites"])]
    with_order = crm[crm["order"] != ""]
    phone_orders = with_order[with_order["p9"].isin(set(phones))].groupby("p9")["order"].agg(lambda s: sorted(set(s))).to_dict()
    wanted = {o for lst in phone_orders.values() for o in lst}
    orders = {o: order_info(g) for o, g in with_order[with_order["order"].isin(wanted)].groupby("order")}

    window = pd.Timedelta(days=a.window_days)
    for o, inf in orders.items():
        mine = [p for p in phones if o in phone_orders.get(p, [])]
        p0 = min(mine, key=lambda p: t_first[p])
        t = t_first[p0]
        inf["cohort_phones"], inf["p0"], inf["t_first"] = mine, p0, t
        inf["group"] = "основная" if any(group[p] == "основная" for p in mine) else "спорная"
        inf["camp"] = first_event(p0)["camp"]
        # вариант «спорные звонки настоящие»: отсчёт от самого раннего обращения когорты, включая спорные
        pa = min(mine, key=lambda p: t_all[p])
        inf["alt_after"] = relation(inf, t_all[pa], a.tol_call_min).startswith("после")
        inf["alt_camp"] = first_event(pa, True)["camp"]
        alt_pri = [x for p in mine for x in prior_touches(p, t_all[pa])]
        inf["alt_first_in_window"] = not any(x["ts"] >= t_all[pa] - pd.Timedelta(days=a.window_days) and not x["foreign"] for x in alt_pri)
        inf["alt_older_prior"] = any(x["ts"] < t_all[pa] - pd.Timedelta(days=a.window_days) for x in alt_pri)
        inf["alt_sale_after"] = bool(inf["sale"]) and inf["sale"] >= t_all[pa].tz_convert(W).strftime("%Y-%m-%d")
        inf["relation"] = relation(inf, t, a.tol_call_min)
        inf["after"] = inf["relation"].startswith("после")
        day = t.tz_convert(W).strftime("%Y-%m-%d")
        inf["sale_vs"] = "" if not inf["sale"] else ("продан после обращения" if inf["sale"] >= day else "продан ДО обращения")
        pri = sorted([x for p in mine for x in prior_touches(p, t)], key=lambda x: x["ts"])
        inf["prior"] = pri
        inf["first_in_window"] = not any(x["ts"] >= t - window and not x["foreign"] for x in pri)
        inf["older_prior"] = any(x["ts"] < t - window for x in pri)

    def prior_text(pri, n=4):
        if not pri:
            return ""
        shown = pri if len(pri) <= n else [pri[0]] + pri[-(n - 1):]
        return f"всего {len(pri)}: " + " || ".join(f"{local(x['ts'], '%d.%m.%Y %H:%M')} {x['kind']} {x['label']}"
                                                   + (" [звонок на номер другого проекта]" if x["foreign"] else "") for x in shown)

    # ---------- CSV по номерам (строка на пару номер-заказ) и по обращениям
    rows = []
    for p, ev in sorted(phones.items(), key=lambda kv: t_first[kv[0]]):
        t = t_first[p]
        og = out_by.get(p)
        before = og[og["ts"] < t] if og is not None else []
        after = og[og["ts"] > t] if og is not None else []
        first_ev = first_event(p)
        pri = prior_touches(p, t)
        phone_raw = next((x["phone"] for e in ev for x in e["recs"].values() if x["phone"]), p)
        base = {
            "телефон": phone_raw, "группа": group[p], "первое обращение когорты": local(t, "%Y-%m-%d %H:%M"),
            "первое с учётом спорных звонков": local(t_all[p], "%Y-%m-%d %H:%M") if t_all[p] != t else "",
            "спорных звонков в периоде": sum(e["disputed"] for e in ev),
            "набранный номер первого обращения": first_ev["recs"].get("ringostat", {}).get("dst", ""),
            "тип первого": first_ev["kind"], "кампания первого": first_ev["camp"], "кампании": ", ".join(sorted({e["camp"] for e in ev})),
            "звонков в периоде": sum(e["kind"] == "звонок" for e in ev),
            "из них без разговора": sum(e["talk"] == "без разговора" for e in ev),
            "форм в периоде": sum(e["kind"] == "форма" for e in ev),
            "источники данных": ", ".join(sorted({s + ("(метка)" if x["tagged"] else "(без метки)") for e in ev for s, x in e["recs"].items()}
                                                  | {"ga4-по-минуте" for e in ev if e["by_ga4"].startswith("только")})),
            "CRM записала звонок на лист другого проекта": ", ".join(sorted({e["crm_other_project"] for e in ev if e["crm_other_project"]})),
            "строк в CRM проекта (вся история)": int((crm["p9"] == p).sum()),
            "исходящих до обращения": len(before), "исходящих после обращения": len(after),
            "касания без префикса раньше": prior_text(pri),
            f"первое касание за {a.window_days} дн": "да" if not any(x["ts"] >= t - window and not x["foreign"] for x in pri) else "нет",
        }
        own = phone_orders.get(p, [])
        if not own:
            rows.append({**base, "заказ": "", "категория": "без заказа"})
        for o in own:
            i = orders[o]
            rows.append({**base, "заказ": o, "категория": i["cat"], "заказ относительно обращения": i["relation"], "дата заказа": i["created"],
                         "первая строка заказа": local(i["first_row_ts"], "%Y-%m-%d %H:%M"), "источник первой строки": i["first_row_src"],
                         "дата продажи": i["sale"], "продажа относительно": i["sale_vs"], "дата отмены": i["cancel"],
                         "статус последней строки": i["last_status"], "сайт заказа": i["sites"], "пометка": i["note"],
                         "после обращения, если спорные звонки настоящие": "да" if i["alt_after"] else "нет",
                         f"первое касание заказа за {a.window_days} дн": "да" if i["first_in_window"] else "нет"})
    num_df = pd.DataFrame(rows)
    ignore = out_dir / ".gitignore"          # CSV с полными телефонами не должны уйти в удалённый репозиторий вики
    have = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    if "cohort_*.csv" not in have:
        ignore.write_text("".join(line + chr(10) for line in have + ["cohort_*.csv"]), encoding="utf-8")
    stem = f"cohort_{prefix.strip('_') or 'utm'}_{a.date_from}_{a.date_to}"
    num_csv = out_dir / f"{stem}_номера.csv"
    num_df.to_csv(num_csv, index=False, encoding="utf-8-sig", sep=";")

    def src_mark(e, s):
        x = e["recs"].get(s)
        return "" if x is None else ("метка" if x["tagged"] else x["label"])

    ev_df = pd.DataFrame([{
        "время (Варшава)": local(e["ts"], "%Y-%m-%d %H:%M:%S"), "тип": e["kind"],
        "телефон": next((x["phone"] for x in e["recs"].values() if x["phone"]), ""), "кампания": e["camp"],
        "ringostat": src_mark(e, "ringostat"), "crm": src_mark(e, "crm"), "supabase": src_mark(e, "supabase"), "tilda": src_mark(e, "tilda"),
        "ga4": e["by_ga4"], "набранный номер": e["recs"].get("ringostat", {}).get("dst", ""),
        "статус звонка": e["recs"].get("ringostat", {}).get("disposition", ""), "секунд разговора": e["recs"].get("ringostat", {}).get("billsec", ""),
        "разговор": e["talk"], "спорное": "да" if e["disputed"] else "", "CRM лист другого проекта": e["crm_other_project"],
        "исключено": e["excluded"]} for e in cohort])
    ev_csv = out_dir / f"{stem}_обращения.csv"
    ev_df.to_csv(ev_csv, index=False, encoding="utf-8-sig", sep=";")

    # ---------- сводки
    L = []
    say = L.append
    now = src["loaded_at"]
    partial = pd.Timestamp(a.date_to).date() >= now.date()
    say(f"# Когорта utm_campaign `{prefix}*`, {a.client}, {a.date_from} - {a.date_to}")
    say("")
    say(f"Скрипт `D:\\GitHub\\work-rb\\Скрипты\\crm_utm_cohort.py`, данные выгружены {now:%d.%m.%Y %H:%M} (Варшава). Только чтение."
        + (f" День {a.date_to} неполный." if partial else ""))
    say("")
    say("## 0. Источники и свежесть")
    fresh = []
    for site in cfg["sites"]:
        s = sheet[sheet["site"] == site]
        fresh.append({"источник": f"CRM, лист {site}", "строк всего": len(s), "последняя запись": local(s["ts"].max(), "%d.%m.%Y %H:%M") if len(s) else "-"})
    fresh.append({"источник": "Ringostat (звонки всех направлений)", "строк всего": len(ringo), "последняя запись": local(ringo["ts"].max(), "%d.%m.%Y %H:%M")})
    for key, title in (("supabase", "Supabase, формы"), ("tilda", "Tilda, формы")):
        x = [r for r in recs if r["source"] == key]
        fresh.append({"источник": title, "строк всего": len(x) if x else "нет данных",
                      "последняя запись": local(max(r["ts"] for r in x), "%d.%m.%Y %H:%M") if x else "-"})
    say(md_table(pd.DataFrame(fresh)))
    for k, v in src["errors"].items():
        say(f"- НЕ ПРОЧИТАН источник {k}: {v}")
    say(f"- Tilda `sent` принят как UTC{info.get('tilda_offset', 0):+d} (пар с Supabase: {info.get('tilda_pairs', 0)}). "
        f"Склеено двойных отправок форм (вся история): {dict(doubles)}. Пачек-мусора Supabase отброшено: {info.get('supabase_burst', '-')}.")

    say("")
    say("## 1. Сколько обращений когорты дал каждый источник (за период, с тестовыми и спорными)")
    tab = []
    for kind, sources in PRIORITY.items():
        evs = [e for e in cohort if e["kind"] == kind]
        for s in sources:
            tab.append({"тип": kind, "источник": s, "обращений когорты всего": len(evs),
                        "есть с меткой в источнике": sum(s in e["recs"] and e["recs"][s]["tagged"] for e in evs),
                        "есть без метки / с другой меткой": sum(s in e["recs"] and not e["recs"][s]["tagged"] for e in evs),
                        "нет в источнике": sum(s not in e["recs"] for e in evs)})
    say(md_table(pd.DataFrame(tab)))
    lg = info["transfer_legs"]
    lg = lg[lg["utm_campaign"].str.lower().str.startswith(prefix.lower()) & (lg["ts"] >= lo) & (lg["ts"] < hi)]
    say("")
    say(f"Плеч переадресации на внутренний номер с меткой когорты за период склеено с основным звонком (не отдельные обращения): {len(lg)}"
        + (" (" + ", ".join(f"{local(r.ts)} {mask(r.p9)} на {r.dst}" for r in lg.itertuples()) + ")" if len(lg) else "") + ".")
    miss = [e for e in cohort if "crm" not in e["recs"]]
    say("")
    say(f"Обращений когорты без строки в CRM проекта: {len(miss)}.")
    if miss:
        say(md_table(pd.DataFrame([{
            "время": local(e["ts"]), "тип": e["kind"], "номер": mask(e["p9"]), "кампания": e["camp"],
            "статус звонка": e["recs"].get("ringostat", {}).get("disposition", ""),
            "набранный": e["recs"].get("ringostat", {}).get("dst", ""),
            "CRM записала на лист другого проекта": e["crm_other_project"] or "нет",
            "спорное": "да" if e["disputed"] else "нет",
            "после последней строки CRM проекта": "да" if e["ts"] > crm["ts"].max() else "нет"} for e in miss])))
    only_crm = [e for e in cohort if e["kind"] == "звонок" and "ringostat" not in e["recs"]]
    say("")
    say(f"Звонков с меткой в CRM, которых нет среди входящих Ringostat: {len(only_crm)}. "
        f"Исходящих звонков Ringostat с меткой за период (не обращения): "
        f"{int(((ringo['call_type'] != 'in') & ringo['utm_campaign'].str.lower().str.startswith(prefix.lower()) & (ringo['ts'] >= lo) & (ringo['ts'] < hi)).sum())}. "
        f"Строк с меткой на листах другого проекта за период: "
        f"{int((excl_sheet['utm_campaign'].str.lower().str.startswith(prefix.lower()) & (excl_sheet['ts'] >= lo) & (excl_sheet['ts'] < hi)).sum())}.")

    say("")
    say("## 2. Обращения и уникальные номера")
    excl = [e for e in cohort if e["excluded"]]
    say(f"Всего обращений когорты: {len(cohort)}; исключено тестовых/служебных/без номера: {len(excl)} "
        f"{dict(Counter(e['excluded'] for e in excl))}; в расчёте {len(valid)}.")
    cnt = []
    for g, evs in (("основная (бесспорные)", [e for e in valid if not e["disputed"]]), ("спорные звонки", [e for e in valid if e["disputed"]]),
                   ("всё вместе", valid)):
        if not evs:
            continue
        for camp in sorted({e["camp"] for e in evs}) + ["ИТОГО"]:
            sub = evs if camp == "ИТОГО" else [e for e in evs if e["camp"] == camp]
            cnt.append({"группа": g, "кампания": camp, "обращений": len(sub),
                        "звонков": sum(e["kind"] == "звонок" for e in sub), "из них без разговора": sum(e["talk"] == "без разговора" for e in sub),
                        "форм": sum(e["kind"] == "форма" for e in sub), "уникальных номеров": len({e["p9"] for e in sub}),
                        "номеров со звонком": len({e["p9"] for e in sub if e["kind"] == "звонок"}),
                        "номеров с формой": len({e["p9"] for e in sub if e["kind"] == "форма"})})
    say(md_table(pd.DataFrame(cnt)))
    say("")
    both = sum(1 for p in phones if group[p] == "основная" and any(e["disputed"] for e in phones[p]))
    say("Номер с двумя кампаниями входит в обе строки; в ИТОГО считается один раз. "
        f"Номеров, у которых есть и бесспорные, и спорные обращения (входят в обе группы): {both}. Дальше (разделы 3-6) такой номер - только в основной группе.")

    def number_status(p):
        own = [orders[o] for o in phone_orders.get(p, [])]
        after = [i for i in own if i["after"]]
        for c in ("продажа", "предзаказ", "отменён"):
            if any(i["cat"] == c for i in after):
                return f"заказ после обращения: {c}"
        if own:
            return "только заказы, созданные ДО обращения"
        return "без заказа"

    say("")
    say("## 3. Номера по итогу (каждый номер один раз, по лучшему заказу после обращения)")
    st_order = ["заказ после обращения: продажа", "заказ после обращения: предзаказ", "заказ после обращения: отменён",
                "только заказы, созданные ДО обращения", "без заказа"]
    st = {p: number_status(p) for p in phones}
    camp_first = {p: first_event(p)["camp"] for p in phones}
    t3 = []
    for g in ("основная", "спорная"):
        ps = [p for p in phones if group[p] == g]
        for camp in sorted({camp_first[p] for p in ps}) + ["ИТОГО"]:
            sub = [p for p in ps if camp in ("ИТОГО", camp_first[p])]
            row = {"группа": g, "кампания первого обращения": camp, "номеров": len(sub)}
            row.update({s: sum(st[p] == s for p in sub) for s in st_order})
            row["без заказа: разговора и формы не было"] = sum(
                st[p] == "без заказа" and all(e["talk"] == "без разговора" for e in phones[p]) for p in sub)
            t3.append(row)
    say(md_table(pd.DataFrame(t3)))

    say("")
    say("## 4. Заказы (единица - заказ; кампания - первого обращения номера)")
    t4 = []
    for g in ("основная", "спорная"):
        oo = [i for i in orders.values() if i["group"] == g]
        slices = [("(а) все заказы после обращения", [i for i in oo if i["after"]]),
                  (f"(б) из них когорта - первое касание за {a.window_days} дн", [i for i in oo if i["after"] and i["first_in_window"]]),
                  ("    из (б): были касания старше окна", [i for i in oo if i["after"] and i["first_in_window"] and i["older_prior"]]),
                  ("созданы ДО обращения, проданы после (не заслуга когорты)", [i for i in oo if not i["after"] and i["sale_vs"] == "продан после обращения"]),
                  ("созданы ДО обращения, все", [i for i in oo if not i["after"]])]
        for title, sub in slices:
            for camp in sorted({i["camp"] for i in oo}) + ["ИТОГО"]:
                s2 = [i for i in sub if camp in ("ИТОГО", i["camp"])]
                t4.append({"группа": g, "срез": title, "кампания": camp, "продажи": sum(i["cat"] == "продажа" for i in s2),
                           "предзаказы": sum(i["cat"] == "предзаказ" for i in s2), "отменённые": sum(i["cat"] == "отменён" for i in s2), "всего": len(s2)})
        if not oo:
            t4.append({"группа": g, "срез": "заказов не найдено", "кампания": "-", "продажи": 0, "предзаказы": 0, "отменённые": 0, "всего": 0})
    if any(e["disputed"] for e in valid):
        oo = list(orders.values())
        for title, sub in (("(а) все заказы после обращения", [i for i in oo if i["alt_after"]]),
                           (f"(б) из них когорта - первое касание за {a.window_days} дн", [i for i in oo if i["alt_after"] and i["alt_first_in_window"]]),
                           ("созданы ДО обращения, проданы после (не заслуга когорты)", [i for i in oo if not i["alt_after"] and i["alt_sale_after"]]),
                           ("созданы ДО обращения, все", [i for i in oo if not i["alt_after"]])):
            for camp in sorted({i["alt_camp"] for i in oo}) + ["ИТОГО"]:
                s2 = [i for i in sub if camp in ("ИТОГО", i["alt_camp"])]
                t4.append({"группа": "всё вместе (спорные звонки считаем настоящими)", "срез": title, "кампания": camp,
                           "продажи": sum(i["cat"] == "продажа" for i in s2), "предзаказы": sum(i["cat"] == "предзаказ" for i in s2),
                           "отменённые": sum(i["cat"] == "отменён" for i in s2), "всего": len(s2)})
    say(md_table(pd.DataFrame(t4)))

    say("")
    say("## 5. Заказы построчно")
    def first_dst(p):
        e = first_event(p)
        return e["recs"].get("ringostat", {}).get("dst", "") or e["kind"]

    def called_before(p):
        return int((out_by[p]["ts"] < t_first[p]).sum()) if p in out_by else 0

    det = [{"группа": i["group"], "номер": mask(i["p0"]), "набранный номер / форма": first_dst(i["p0"]),
            "исходящих компании до обращения": called_before(i["p0"]), "заказ": str(o)[:8], "категория": i["cat"], "создан": i["created"],
            "первое обращение когорты": local(i["t_first"]), "относительно": i["relation"], "продажа": i["sale"], "отмена": i["cancel"],
            "источник первой строки заказа": f"{i['first_row_src']} ({i['first_row_type']}, {local(i['first_row_ts'], '%d.%m.%Y %H:%M')})",
            f"первое касание за {a.window_days} дн": "да" if i["first_in_window"] else "нет", "касаний без префикса раньше": len(i["prior"]),
            "последнее из них": f"{local(i['prior'][-1]['ts'], '%d.%m.%Y')} {i['prior'][-1]['label']}" if i["prior"] else "",
            "пометка": "; ".join(x for x in (i["note"], "со спорным звонком было бы «после»" if i["alt_after"] and not i["after"] else "") if x)}
           for o, i in sorted(orders.items(), key=lambda kv: (kv[1]["group"], not kv[1]["after"], kv[1]["t_first"]))]
    say(md_table(pd.DataFrame(det)))

    say("")
    say("## 6. Номера с касаниями без префикса раньше первого обращения когорты")
    hist = []
    for g in ("основная", "спорная"):
        ps = [p for p in phones if group[p] == g]
        within = [p for p in ps if any(x["ts"] >= t_first[p] - window and not x["foreign"] for x in prior_touches(p, t_first[p]))]
        anyp = [p for p in ps if prior_touches(p, t_first[p])]
        outb = [p for p in ps if p in out_by and (out_by[p]["ts"] < t_first[p]).any()]
        hist.append({"группа": g, "номеров": len(ps), f"было касание за {a.window_days} дн": len(within), "было касание когда-либо": len(anyp),
                     "компания звонила номеру раньше (исходящий)": len(outb),
                     "первое обращение когорты раньше периода": sum(t_first[p] < lo for p in ps)})
    say(md_table(pd.DataFrame(hist)))

    say("")
    say("## 6а. Набранные номера звонков когорты: чем номер был до неё")
    say(f"«До» - {a.window_days} дней перед первым в истории звонком когорты. Номер, на который и раньше много звонили без пула колл-трекинга "
        "уже знакомые компании люди, может получать метку когорты при обычном перезвоне (динамический пул вешает на звонок метку визита, "
        "которому номер в тот момент показан). Это признак риска, а не доказательство по конкретному звонку.")
    inc = ringo[ringo["call_type"] == "in"].assign(dst_s=lambda d: d["dst"].astype(str))
    seen_first = ringo[ringo["p9"].str.len() >= 9].groupby("p9")["ts"].min().to_dict()
    tagged_rg = inc[inc["utm_campaign"].str.lower().str.startswith(prefix.lower())]
    dsts = sorted({e["recs"]["ringostat"]["dst"] for e in valid if "ringostat" in e["recs"]})
    dtab = []
    if len(tagged_rg):
        start = tagged_rg["ts"].min()
        for d in dsts:
            base = inc[(inc["dst_s"] == d) & (inc["ts"] >= start - window) & (inc["ts"] < start)]
            known = sum(seen_first.get(p, t) < t - pd.Timedelta(minutes=10) for p, t in zip(base["p9"], base["ts"]))
            dtab.append({"набранный номер": d, "звонков когорты за период": sum(e["recs"].get("ringostat", {}).get("dst") == d for e in valid),
                         "входящих до когорты": len(base), "из них без пула": int((base["pool_name"] == "").sum()),
                         "из них от уже знакомых номеров": known, "спорный (другой проект)": "да" if d in cfg["foreign_dst"] else ""})
        say(f"Первый звонок когорты в Ringostat: {local(start, '%d.%m.%Y %H:%M')}.")
        say("")
        say(md_table(pd.DataFrame(dtab)))
    say("")
    say("Номера по набранному номеру ПЕРВОГО обращения когорты (каждый номер клиента один раз):")
    say("")
    btab = []
    for g in ("основная", "спорная"):
        ps = [p for p in phones if group[p] == g]
        for d in sorted({first_dst(p) for p in ps}):
            sub = [p for p in ps if first_dst(p) == d]
            row = {"группа": g, "набранный номер / форма": d, "номеров": len(sub), "компания звонила им раньше": sum(called_before(p) > 0 for p in sub)}
            row.update({k: sum(st[p] == k for p in sub) for k in st_order})
            btab.append(row)
    say(md_table(pd.DataFrame(btab)))
    after_main = [i for i in orders.values() if i["group"] == "основная" and i["after"]]
    never = [i for i in after_main if not any(called_before(p) for p in i["cohort_phones"])]
    say("")
    say(f"Из {len(after_main)} заказов основной группы после обращения: компания не звонила номеру до обращения - {len(never)} "
        f"(продажи {sum(i['cat'] == 'продажа' for i in never)}, предзаказы {sum(i['cat'] == 'предзаказ' for i in never)}, "
        f"отменённые {sum(i['cat'] == 'отменён' for i in never)}).")

    say("")
    say("## 7. GA4: контроль (телефонов нет)")
    if src["ga4_day"] is None:
        say("GA4 не читался.")
    else:
        g = src["ga4_day"]
        g = g[g["sessionCampaignName"].str.lower().str.startswith(prefix.lower())]
        say(f"Сеансов с form_submit и кампанией `{prefix}*`: {int(g['sessions'].sum())}, событий: {int(g['events'].sum())} "
            "(события form_submit могут дублироваться).")
        if len(g):
            say("")
            say(md_table(g))
        if ga_rows:
            say("")
            say(md_table(pd.DataFrame(ga_rows)))

    say("")
    say("## 8. Что может теряться (измеренное)")
    per_c = crm[(crm["ts"] >= lo) & (crm["ts"] < hi)]
    say(f"- Строк CRM проекта за период с gclid и без utm_campaign: {int(((per_c['gclid'] != '') & (per_c['utm_campaign'] == '')).sum())} "
        "(кампания по ним этим скриптом не определяется).")
    per_r = ringo[(ringo["call_type"] == "in") & (ringo["ts"] >= lo) & (ringo["ts"] < hi)]
    for d in cfg["watch_dst"]:
        x = per_r[(per_r["dst"].astype(str) == d)]
        say(f"- Входящих на номер пула когорты {d}: {len(x)}, из них без метки префикса: {int((~x['utm_campaign'].str.lower().str.startswith(prefix.lower())).sum())}.")
    for d, why in cfg["foreign_dst"].items():
        x = ringo[(ringo["call_type"] == "in") & (ringo["dst"].astype(str) == d) & (ringo["ts"] >= lo) & (ringo["ts"] < hi)]
        tagged = x[x["utm_campaign"].str.lower().str.startswith(prefix.lower())]
        say(f"- Спорный номер {d} ({why}): входящих за период {len(x)}, с меткой префикса {len(tagged)}; с каким-либо пулом {int((x['pool_name'] != '').sum())}"
            + (f", первый звонок с пулом за период {local(x[x['pool_name'] != '']['ts'].min())}" if (x["pool_name"] != "").any() else "") + ".")
    say("- Выгрузка CRM содержит только обращения (звонки и формы). Заказ, к которому не привязана ни одна строка номера "
        "(правило привязки - лист «О таблице»: звонок получает заказ, созданный не позже 3 часов после него и не раньше 60 дней до), здесь не виден: "
        "«без заказа» означает «в выгрузке заказа нет».")
    say("- Не виден зритель, позвонивший или отправивший форму без метки (набрал номер по памяти, зашёл позже из поиска, другое устройство или телефон).")
    say("")
    say(f"Построчно (полные номера, наружу не отправлять): `{num_csv.resolve()}`, `{ev_csv.resolve()}`.")

    text = "\n".join(L) + "\n"
    print(text)
    if a.md:
        md_path = out_dir / a.md
        md_path.write_text("---\nstatus: данные (формируется скриптом crm_utm_cohort.py, при повторном запуске перезаписывается)\n"
                           f"updated: {datetime.now():%Y-%m-%d}\n---\n\n" + text, encoding="utf-8")
        print("MD:", md_path.resolve())


if __name__ == "__main__":
    main()
