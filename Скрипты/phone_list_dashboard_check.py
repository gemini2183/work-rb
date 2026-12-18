#!/usr/bin/env python
# coding: utf-8
"""Список номеров против листа дашборда: есть ли номер, что у него в CRM и Ringostat и почему его нет. ТОЛЬКО ЧТЕНИЕ (2026-11-30).

Зачем: по готовому списку телефонов (лист Google-таблицы или файл) объяснить по каждому: есть ли он на листе дашборда
клиента; заказы и продажи из выгрузки CRM и теги; обращение с меткой префикса (`--utm-prefix`) и связанный заказ;
самое первое обращение; что получается по старому учёту (вся история, первый звонок номера) и по новому (окно N дней) -
оба правила считаются ФУНКЦИЯМИ дашборда (`profimet_sources_dashboard`, `profimet_our_leads`), не копией; наш исходящий
до входящего с меткой (время, длительность, интервал) и все звонки того дня. Отдельно: доля входящих на те же набранные
номера с нашим исходящим на этот номер за N минут и в тот же день по меткам, поля API Ringostat у таких пар,
повтор одного `client_id` у разных звонящих, проверка, нет ли в CRM строк от исходящих.
Наш исходящий НЕ считается обращением клиента ни в одном правиле (решение пользователя 2026-11-30).

Режим один - чтение. В таблицы и кабинеты не пишет, ключа `--execute` нет. Запись готовых комментариев в таблицу -
отдельный общий скрипт `gsheet_fill_empty_cells.py`.
Пишет локально в `--out-dir` файлы `numlist_<имя>_*` (в них телефоны и комментарии CRM; маска `numlist_*` добавляется
в `.gitignore` папки): `_карточки.md`, `_номера.csv`, `_звонки.csv`, `_пары_поля.csv`, `_комментарии.tsv` (черновик
текстов для таблицы), `_тексты.md` (те же тексты для чтения).
Стиль текстов `--comment-style`: `short` (по умолчанию, 2026-11-30) - один абзац без длительностей и статусов звонков; тег CRM
только если он есть; без ссылок на правила расчёта; `full` - прежний подробный. `--redo-ids` - готовить текст и для строк
с непустым комментарием (чтобы заменить свои прошлые тексты).
`--attribution` (2026-11-30) добавляет три колонки: «Продажа после обращения <канал>» (Да, ДД.ММ / Предзаказ / Отменён / Нет;
со дня первого обращения с меткой по дату чтения выгрузки CRM; продажа в день звонка разбирается по статусу заказа на момент
звонка), «Относим к <канал>» (Да / Под вопросом / Нет / —) и «Почему». Порядок: обращение клиента за окно до звонка -> Нет;
продажа до звонка -> Нет; нечего относить -> —; сомнения в метке или данных -> Под вопросом; иначе Да.

Режим `--history` (2026-12-11, тоже только чтение; код в `phone_history.py`): по списку телефонов одна полная хронология каждого
номера - Ringostat обоих проектов (ProfiMet и Ekspertagro), все листы CRM, Tilda и Supabase обоих проектов; переадресованные
звонки EA связаны с ногой ProfiMet. Не требует --utm-prefix / --from / --to / --db-*; колонка телефона по умолчанию «Телефон»,
история с 2024-01-01. Выход `numlist_<name>_хронология.{md,csv}`.
    PYTHONUTF8=1 python phone_list_dashboard_check.py --client ProfiMet --history --phones-file <список.csv> \
        --out-dir "../Клиенты/<Имя>/Работы/<папка>" --name спорные [--cache путь_вне_вики.pkl]

Переиспользует: `crm_utm_cohort` (load_sources, build_records, cluster, order_info, CLIENTS),
`profimet_ringostat_full_export.fetch` (расширенные поля API). Вердикты учёта есть только для клиентов, у которых есть
дашборд в этом коде (проверен ProfiMet).

Пример (из папки Скрипты; без -I, иначе не импортируются соседние модули):
    PYTHONUTF8=1 python phone_list_dashboard_check.py --client ProfiMet --phones-sheet-id <ID> --phones-tab Лист3 \
        --db-tab db --utm-prefix yt_ --from 2026-11-01 --to 2026-11-30 --out-dir "../Клиенты/<Имя>/Работы/<папка>" \
        --name sverka [--cache путь_вне_вики.pkl] [--skip-ids 1,2,3]
"""
import argparse
import csv
import inspect
import json
import pickle
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import gspread
import pandas as pd
from google.oauth2.service_account import Credentials

from _config import SERVICE_ACCOUNT_FILE, client_stats_dir
from crm_utm_cohort import CLIENTS, W, build_records, cluster, load_sources, md_table, order_info

# поля API calls/list, принятые API 2026-11-30 (без recording: в ссылке на запись есть токен)
API_FIELDS = ("calldate,caller,dst,call_type,disposition,billsec,duration,waittime,uniqueid,has_recording,pool_name,n_alias,"
              "utm_source,utm_medium,utm_campaign,utm_content,utm_term,unique_call,proper_flag,call_counter,employee_fio,"
              "employee_number,connected_with,call_card,client_id,cid,landing,referrer,refferrer,region,scheme_name,"
              "department,additional_number,caller_number,last_page,hold_time")
PAIR_SHOW = ["calldate", "call_type", "disposition", "billsec", "duration", "waittime", "caller", "dst", "caller_number", "connected_with",
             "employee_fio", "scheme_name", "pool_name", "n_alias", "utm_source", "utm_campaign", "client_id", "referrer", "landing",
             "last_page", "region", "call_counter", "unique_call", "proper_flag", "hold_time", "has_recording", "department", "additional_number"]
SAME_CALL = pd.Timedelta(minutes=2)   # строки того же звонка в разных источниках
GENERIC_TAGS = {"не размечено"}
# площадки, звонки на номера которых выгрузка CRM не включает (лист «О таблице» выгрузки ProfiMet)
MARKETPLACE = re.compile(r"allegro|olx|erli|ceneo|маркетплейс", re.I)


def l9(x):
    d = re.sub(r"\D", "", str(x or ""))
    return d[-9:] if len(d) >= 9 else ""


def mask(x):
    return "…" + str(x)[-4:] if x else "(нет)"


def dm(ts, fmt="%d.%m"):
    return ts.tz_convert(W).strftime(fmt)


def dmy(ts):
    """Дата без года для текущего года, иначе с годом."""
    t = ts.tz_convert(W)
    return t.strftime("%d.%m" if t.year == pd.Timestamp.now(tz=W).year else "%d.%m.%Y")


def iso_dm(s):
    """'2026-11-19' -> '19.11' (прошлые годы - с годом)."""
    if not s:
        return ""
    y, m, d = s[:10].split("-")
    return f"{d}.{m}" + ("" if int(y) == pd.Timestamp.now(tz=W).year else f".{y}")


def local_day(ts):
    return ts.tz_convert(W).date()


def num(x):
    v = pd.to_numeric(x, errors="coerce")
    return 0 if pd.isna(v) else int(v)


def dur_text(sec):
    sec = int(sec)
    if sec < 60:
        return f"{sec} с"
    if sec < 3600:
        return f"{sec // 60} мин" + (f" {sec % 60} с" if sec % 60 else "")
    return f"{sec // 3600} ч {sec % 3600 // 60} мин"


# ------------------------------------------------------------------ вход: список номеров и лист дашборда
def read_tab(sheet_id, tab):
    creds = Credentials.from_service_account_file(str(SERVICE_ACCOUNT_FILE), scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    return gspread.authorize(creds).open_by_key(sheet_id).worksheet(tab).get_all_values()


def read_file(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    first = text.splitlines()[0] if text else ""
    delim = "\t" if "\t" in first else (";" if ";" in first else ",")
    return list(csv.reader(text.splitlines(), delimiter=delim))


def find_table(values, header):
    """Строка заголовка - первая, где есть ячейка `header`. Возвращает [{колонка: значение, '_row': номер строки листа}]."""
    for i, row in enumerate(values):
        cells = [str(x).strip() for x in row]
        if header in cells:
            out = []
            for j in range(i + 1, len(values)):
                d = {h: (values[j][k] if k < len(values[j]) else "") for k, h in enumerate(cells) if h}
                d["_row"] = j + 1
                out.append(d)
            return out
    raise SystemExit(f"Не найдена строка заголовка с колонкой «{header}»")


def read_phones(a):
    if a.phones_file:
        values = read_file(a.phones_file)
        if values and not any(a.phone_header == c.strip() for c in values[0]):
            values = [[a.id_header, a.phone_header]] + [[str(i + 1), r[0]] for i, r in enumerate(values) if r and l9(r[0])]
    else:
        values = read_tab(a.phones_sheet_id, a.phones_tab)
    out = []
    for r in find_table(values, a.phone_header):
        if len(re.sub(r"\D", "", r.get(a.phone_header, ""))) >= 9:
            out.append({"id": str(r.get(a.id_header, "")).strip() or str(len(out) + 1), "phone": re.sub(r"\D", "", r[a.phone_header]),
                        "comment": r.get(a.comment_header, ""), "row": r["_row"], "raw": r})
    if not out:
        raise SystemExit("Номеров в списке не найдено")
    return out


def read_dashboard(a):
    values = read_file(a.db_file) if a.db_file else read_tab(a.db_sheet_id or a.phones_sheet_id, a.db_tab)
    rows = find_table(values, a.db_phone_header)
    by = {}
    for r in rows:
        p = l9(r.get(a.db_phone_header, ""))
        if p:
            by.setdefault(p, []).append(r)
    return by, sum(len(v) for v in by.values())


# ------------------------------------------------------------------ описания
def call_status(disp, billsec):
    if disp in ("NO ANSWER", "BUSY", "FAILED"):
        return f"не отвечен, статус {disp}"
    if disp == "VOICEMAIL":
        return f"голосовая почта, статус {disp}"
    return f"разговор {dur_text(billsec)}, статус {disp}"


def contact_label(c):
    """c - dict {ts, kind, src, where}: текст «12.11 10:36, звонок, «Нет метки»»."""
    return f"{dm(c['ts'], '%d.%m %H:%M') if c['ts'].tz_convert(W).year == pd.Timestamp.now(tz=W).year else dm(c['ts'], '%d.%m.%Y')}, {c['kind']}, {c['where']}"


def ringo_where(r, cfg):
    camp = r.utm_campaign or ""
    utm = r.utm_source or ""
    src = f"метка {utm}" + (f" {camp}" if camp and camp != utm else "") if utm else "без метки"
    foreign = " (номер другого проекта)" if str(r.dst) in cfg["foreign_dst"] else ""
    return f"Ringostat, номер {r.dst}, {src}{foreign}"


def crm_where(r, main_site):
    site = "" if r.site == main_site else f", сайт {r.site}"
    camp = f" {r.utm_campaign}" if r.utm_campaign else ""
    return f"CRM «{r.src or 'Нет метки'}»{camp}{site}"


def contacts_short(c, main_site):
    r = c["row"]
    num_txt = f" на номер {c['dst']}" if c["dst"] else ""
    if c["origin"] in ("crm", "other"):
        site = "" if r.site == main_site else (" (SEO-сайт)" if "szklarnia" in r.site else f" (лист другого проекта {r.site})")
        return f"{c['kind']}{num_txt}{site}, в CRM «{r.src or 'Нет метки'}»"
    if c["origin"] == "ringostat":
        return f"{c['kind']}{num_txt}" + (f" (метка {c['rg_utm']})" if c["rg_utm"] else " (без метки)") + ", в CRM проекта его нет"
    return f"{c['kind']} ({c['where']})"


def order_text(o, main_site, tol):
    inf, rows = o["info"], o["rows"]
    parts = [f"заказ {iso_dm(inf['created']) or '(даты заказа в CRM нет)'}"]
    if inf["cat"] == "продажа":
        parts.append(f"продан {iso_dm(inf['sale'])}")
    elif inf["cat"] == "отменён":
        if inf["sale"]:
            parts.append(f"дата продажи {iso_dm(inf['sale'])}, отменён {iso_dm(inf['cancel'])}")
        else:
            parts.append(f"отменён {iso_dm(inf['cancel'])}")
    else:
        parts.append("предзаказ (даты продажи и отмены нет)")
    srcs = []
    for r in rows.itertuples():
        site = "" if r.site == main_site else (" на SEO-сайте" if "szklarnia" in r.site else f" на сайте {r.site}")
        s = f"«{r.src or 'Нет метки'}» ({r.type}{site} {dmy(r.ts)})"
        if not srcs or srcs[-1][0] != (r.src, r.type, r.site, local_day(r.ts)):
            srcs.append(((r.src, r.type, r.site, local_day(r.ts)), s))
    shown = [s for _, s in srcs]
    if len(shown) > 4:
        shown = shown[:2] + [f"ещё {len(shown) - 4}"] + shown[-2:]
    parts.append(("источник " if len(shown) == 1 else "обращения по заказу и их «Источник»: ") + ", ".join(shown))
    return ", ".join(parts)


# ------------------------------------------------------------------ расчёт
def analyse(a, cfg, src, extra, phones, db):
    import profimet_our_leads as OL
    import profimet_sources_dashboard as D
    D.WINDOW = OL.WINDOW = a.window_days
    D.CLIENT_HISTORY_FROM = pd.Timestamp(a.history_from, tz="UTC")
    OL.HISTORY_FROM = pd.Timestamp(a.history_from).date()
    sheet, rg = src["sheet"], src["ringo"]
    lo = pd.Timestamp(a.date_from, tz=W).tz_convert("UTC")
    hi = (pd.Timestamp(a.date_to, tz=W) + pd.Timedelta(days=1)).tz_convert("UTC")
    recs, info = build_records(src, cfg, a.utm_prefix, lo, hi)
    events, _ = cluster(recs, a.tol_call_min, a.tol_form_min)
    legs = set(info["transfer_legs"].index)
    r_in = rg[(rg["call_type"] == "in") & ~rg.index.isin(legs)]
    r_out = rg[rg["call_type"] == "out"]
    main_site = D.SITE

    # --- вердикты кодом дашборда
    t_ringo, t_sheet = D.tag_youtube(rg, sheet)[:2]
    sales = D.sales_with_source(t_sheet).set_index("order")
    ladder = OL.our_leads(t_ringo, t_sheet, a.date_to, None, None, resolve=False).contacts
    D.client_like_daily(t_ringo, pd.DataFrame(columns=["day", "src2", "forms_c"]))
    old_first_uids = set(D.CLIENT_CALLS["uniqueid"].astype(str))
    tracked_cats = list(D.AD_SRC) + ["Google SEO", "No Source"]      # тот же отбор, что в client_like_daily
    hist_from = D.CLIENT_HISTORY_FROM
    window = a.window_days

    res = []
    for ph in phones:
        p = l9(ph["phone"])
        item = {"ph": ph, "p9": p, "db": db.get(p, [])}
        res.append(item)
        crm_all = sheet[sheet["p9"] == p].sort_values("ts", kind="mergesort")
        crm = crm_all[crm_all["site"].isin(cfg["sites"])]
        item["crm"], item["crm_other"] = crm, crm_all[crm_all["site"].isin(cfg["exclude_sites"])]
        orders = []
        for o in sorted({x for x in crm["order"] if x}):
            rows = sheet[(sheet["order"] == o) & sheet["site"].isin(cfg["sites"])].sort_values("ts", kind="mergesort")
            orders.append({"order": o, "info": order_info(rows), "rows": rows})
        item["orders"] = sorted(orders, key=lambda o: (o["info"]["created"] or "9999", o["info"]["first_row_ts"]))
        tagged = sorted((e for e in events if e["p9"] == p and e["tagged"] and lo <= e["ts"] < hi), key=lambda e: e["ts"])
        # звонок на номер другого проекта (`foreign_dst`) точкой отсчёта не берётся, если есть другое обращение с меткой
        own = [e for e in tagged if not ("ringostat" in e["recs"] and e["recs"]["ringostat"]["dst"] in cfg["foreign_dst"])]
        yt = own or tagged
        item["foreign_tagged"] = [e for e in tagged if own and e not in own]
        item["yt"] = yt[0] if yt else None
        item["day_calls"] = rg.iloc[0:0]
        item["all_calls"] = rg[(rg["p9"] == p)].sort_values("ts", kind="mergesort")
        if not yt:
            continue
        e = yt[0]
        t = e["ts"]
        rr = e["recs"].get("ringostat")
        crm_rec = e["recs"].get("crm")
        uid = rr["uid"] if rr else ""
        item["t"], item["uid"] = t, uid
        item["call"] = rg[rg["uniqueid"].astype(str) == uid].iloc[0] if uid else None
        item["camp"] = e["camp"]
        item["crm_row_idx"] = crm_rec["row"] if crm_rec else None
        linked = sheet.at[crm_rec["row"], "order"] if crm_rec else ""
        item["linked"] = next((o for o in orders if o["order"] == linked), None)

        # --- более ранние обращения КЛИЕНТА (входящие и формы; наши исходящие не входят ни в одно правило)
        before = []
        for r in pd.concat([crm, item["crm_other"]]).sort_values("ts", kind="mergesort").itertuples():
            if r.ts < t - SAME_CALL and r.Index != item["crm_row_idx"]:
                origin = "crm" if r.site in cfg["sites"] else "other"
                before.append({"ts": r.ts, "kind": r.type, "where": crm_where(r, main_site), "origin": origin, "row": r,
                               "dst": "", "tracked": False, "rg_utm": ""})
        for r in r_in[(r_in["p9"] == p) & (r_in["ts"] < t - SAME_CALL) & (r_in["uniqueid"].astype(str) != uid)].itertuples():
            tr = t_ringo.at[r.Index, "category"] in tracked_cats
            twin = [x for x in before if x["origin"] in ("crm", "other") and x["kind"] == "звонок" and not x["dst"] and abs(x["ts"] - r.ts) <= SAME_CALL]
            if twin:      # тот же звонок уже есть строкой CRM: дополняем номером и меткой
                x = min(twin, key=lambda v: abs(v["ts"] - r.ts))
                x["dst"], x["tracked"], x["rg_utm"] = str(r.dst), tr, r.utm_source
                continue
            before.append({"ts": r.ts, "kind": "звонок", "where": ringo_where(r, cfg), "origin": "ringostat", "row": r,
                           "dst": str(r.dst), "tracked": tr, "rg_utm": r.utm_source})
        for ev in events:
            if ev["p9"] == p and ev["kind"] == "форма" and ev["ts"] < t - SAME_CALL and "crm" not in ev["recs"]:
                s_name = next(iter(ev["recs"]))
                if any(x["kind"] == "форма" and abs(x["ts"] - ev["ts"]) <= pd.Timedelta(minutes=a.tol_form_min) for x in before):
                    continue
                before.append({"ts": ev["ts"], "kind": "форма", "where": ev["recs"][s_name]["label"] + " (в CRM нет)", "origin": s_name,
                               "row": None, "dst": "", "tracked": False, "rg_utm": ""})
        before.sort(key=lambda x: x["ts"])
        item["before"] = before
        days_ago = lambda x: (local_day(t) - local_day(x["ts"])).days
        # «учётные» обращения проекта: строки CRM проекта и звонки на отслеживаемые номера (кроме номеров другого проекта)
        counted = [x for x in before if x["ts"] >= hist_from and (x["origin"] == "crm" or (x["origin"] == "ringostat" and x["tracked"]
                   and x["dst"] not in cfg["foreign_dst"]))]
        item["counted_before"] = counted
        item["inside"] = [x for x in counted if days_ago(x) <= window]
        item["other_project_before"] = [x for x in before if x["origin"] == "other"]
        item["extra_inside"] = [x for x in before if x not in counted and days_ago(x) <= window]
        item["tracked_before"] = [x for x in counted if x["tracked"]]
        item["form_before"] = [x for x in counted if x["kind"] == "форма"]
        item["crm_before"] = [x for x in counted if x["origin"] == "crm"]
        item["old_code_first"] = uid in old_first_uids

        item["first_any"] = before[0] if before else None      # самое первое обращение во всех данных до обращения с меткой

        # --- новое правило: лестница заявок и источник продаж
        lad = ladder[(ladder["id"] == uid)] if uid else ladder.iloc[0:0]
        item["ladder"] = lad.iloc[0] if len(lad) else None
        sale_rows = []
        for o in item["orders"]:
            if o["order"] in sales.index:
                s = sales.loc[o["order"]]
                first_row = t_sheet[(t_sheet["ts"] == s["first_ts"]) & (t_sheet["p9"] == s["first_p9"])]
                sale_rows.append({"order": o["order"], "sale_date": s["sale_date"], "src2": s["src2"], "first_ts": s["first_ts"],
                                  "first_type": s["first_type"], "first_src": (first_row.iloc[0]["src"] or "Нет метки") if len(first_row) else "",
                                  "first_site": first_row.iloc[0]["site"] if len(first_row) else "",
                                  "od_before_touch": bool(s["od_before_touch"]), "cancelled_later": bool(s["cancelled_later"]),
                                  "created": o["info"]["created"]})
        item["sales_rule"] = sale_rows

        # --- исходящие
        og = r_out[(r_out["p9"] == p) & (r_out["ts"] < t)].sort_values("ts", kind="mergesort")
        item["out_before"] = og
        item["last_out"] = og.iloc[-1] if len(og) else None
        item["same_day_out"] = og[[local_day(x) == local_day(t) for x in og["ts"]]] if len(og) else og
        if item["last_out"] is not None:
            o = item["last_out"]
            item["gap_start"] = (t - o["ts"]).total_seconds()
            item["gap_end"] = item["gap_start"] - num(o["duration"])
        item["day_calls"] = item["all_calls"][[local_day(x) == local_day(t) for x in item["all_calls"]["ts"]]]
        item["legs"] = legs

    # категории причины
    for it in res:
        it["reason"], it["reason_code"] = reason_of(it, a)
    return {"items": res, "events": events, "legs": legs, "r_in": r_in, "r_out": r_out, "lo": lo, "hi": hi, "main_site": main_site,
            "old_first_uids": old_first_uids, "D": D, "OL": OL, "tracked_cats": tracked_cats}


def other_in_window(it, a):
    return any((local_day(it["t"]) - local_day(x["ts"])).days <= a.window_days for x in it["other_project_before"])


def reason_of(it, a):
    n = a.window_days
    if it["db"]:
        return f"Есть в {a.db_label}", "есть"
    if it["yt"] is None:
        return f"Обращения с меткой {a.utm_prefix} за период в данных нет", "нет метки"
    if it["inside"]:
        note = " (в нашем подсчёте заявок этот контакт не учтён)" if it["ladder"] is not None and it["ladder"]["new"] else ""
        return f"И по {n} дням повтор: контакт {dmy(it['inside'][0]['ts'])} внутри окна{note}", "повтор в окне"
    if it["counted_before"]:
        note = ""
        if it["extra_inside"]:
            note = f" (внутри окна есть только контакт вне учёта проекта {dmy(it['extra_inside'][0]['ts'])})"
        return f"Из-за окна: по старому учёту повтор, по {n} дням должен быть{note}", "окно"
    if it["other_project_before"]:
        x = it["other_project_before"][0]
        what = "заказ начат" if it["linked"] is not None and x["row"].order == it["linked"]["order"] else "раньше был контакт"
        if other_in_window(it, a):
            return f"Не из-за окна: {what} на листе другого проекта {x['row'].site} {dmy(x['ts'])} (внутри окна)", "другой проект, в окне"
        return (f"Причина не установлена: {what} на листе другого проекта {x['row'].site} {dmy(x['ts'])} (раньше окна {n} дней)",
                "другой проект, старше окна")
    return f"Не из-за окна: более ранних обращений проекта с {iso_dm(a.history_from)} в данных нет", "не окно"


def rule_fit(items):
    """Какое простое правило лучше всего совпадает с тем, кто есть на листе дашборда. Предсказание: номер есть, если более раннего обращения по правилу нет."""
    rules = {
        "А. код client_like_daily: раньше нет звонка на отслеживаемый номер (с начала истории)": lambda it: not it["tracked_before"],
        "Б. А + раньше нет формы": lambda it: not it["tracked_before"] and not it["form_before"],
        "В. раньше нет ни одной строки в CRM (звонок или форма, с начала истории)": lambda it: not it["crm_before"],
        "Г. за окно N дней нет ни одной строки в CRM": lambda it: not it["inside"],
        "Д. В + нет строки и на листе другого проекта": lambda it: not it["crm_before"] and not it["other_project_before"],
    }
    out = []
    for name, f in rules.items():
        have = [it for it in items if it["yt"] is not None]
        bad = [it["ph"]["id"] for it in have if f(it) != bool(it["db"])]
        out.append({"правило": name, "совпало номеров": f"{len(have) - len(bad)} из {len(have)}", "не совпали №": ", ".join(bad) or "-"})
    return out


# ------------------------------------------------------------------ тексты
def out_text(it, a, cfg):
    """Предложение про Ringostat и наш исходящий."""
    t = it["t"]
    c = it["call"]
    if c is None:
        return f"Ringostat: обращение с меткой - форма {dm(t, '%d.%m %H:%M')}, звонка с меткой нет."
    inc = f"входящий с меткой {it['camp']} на номер {c['dst']}"
    tail = f"{call_status(c['disposition'], num(c['billsec']))}, всего {dur_text(num(c['duration']))}"
    same = it["same_day_out"]
    if len(same):
        o = it["last_out"]
        gap = it["gap_end"]
        gap_txt = (f"Через {dur_text(gap)} после конца нашего звонка" if gap >= 0 else "Пока наш звонок ещё шёл")
        extra = f" Всего наших звонков ему в этот день до входящего: {len(same)}." if len(same) > 1 else ""
        return (f"Ringostat {dm(t)}: наш исходящий в {dm(o['ts'], '%H:%M:%S')}, всего {dur_text(num(o['duration']))}, из них разговор "
                f"{dur_text(num(o['billsec']))} (статус {o['disposition']}). {gap_txt} (через {dur_text(it['gap_start'])} от его начала) - "
                f"{inc} в {dm(t, '%H:%M:%S')}: {tail}.{extra} В CRM нашего исходящего нет: туда попадают только входящие и формы.")
    last = it["last_out"]
    prev = f"Последний наш исходящий раньше: {dm(last['ts'], '%d.%m.%Y %H:%M')}." if last is not None else "Наших исходящих на этот номер раньше в данных нет."
    return f"Ringostat {dm(t)}: {inc} в {dm(t, '%H:%M:%S')}: {tail}. В этот день до него нашего исходящего не было. {prev}"


def db_text(it, a):
    if not it["db"]:
        return "В дашборде нет."
    r = it["db"][0]
    status = (r.get("Заказы", "") or "").split("·")[0].split("\n")[0].strip() or "-"
    tag = " ".join((r.get("Тег / комментарий", "") or "").split())
    return (f"В дашборде есть: {r.get('Кампания', '')}, первое касание {r.get('Первое касание', '')}, {r.get('Канал', '')}, статус «{status}»"
            + (f", комментарий «{tag}»" if tag and tag != "—" else "") + ".")


def tag_text(it):
    tags = []
    for r in it["crm"].itertuples():
        v = " ".join(str(r.reason or "").split())
        if v:
            tags.append((v, r.type, r.ts, r.site))
    good = [x for x in tags if x[0].lower() not in GENERIC_TAGS]
    if good:
        seen, out = set(), []
        for v, kind, ts, _ in good:
            if v.lower() not in seen:
                seen.add(v.lower())
                out.append(f"«{v if len(v) <= 160 else v[:157] + '...'}» (строка: {kind} {dmy(ts)})")
        return "Тег / комментарий в CRM: " + "; ".join(out) + "."
    if tags:
        return "Тег звонка в CRM: «Не размечено»."
    return "Тега и комментария в CRM нет."


def period_name(a):
    months = ["январе", "феврале", "марте", "апреле", "мае", "июне", "июле", "августе", "сентябре", "октябре", "ноябре", "декабре"]
    f, t = pd.Timestamp(a.date_from), pd.Timestamp(a.date_to)
    return f"в {months[f.month - 1]}" if (f.year, f.month) == (t.year, t.month) else f"с {iso_dm(a.date_from)} по {iso_dm(a.date_to)}"


def period_sales(it, a):
    sold, cancelled = [], []
    for o in it["orders"]:
        inf = o["info"]
        if inf["sale"] and a.date_from <= inf["sale"] <= a.date_to:
            (sold if inf["cat"] == "продажа" else cancelled).append(inf)
    return sold, cancelled


def sale_text(it, a):
    sold, cancelled = period_sales(it, a)
    pn = period_name(a)
    if sold:
        days = Counter(i["sale"] for i in sold)
        listed = ", ".join(iso_dm(d) + (f" (заказов: {k})" if k > 1 else "") for d, k in sorted(days.items()))
        earlier = [d for d in sorted(days) if it["yt"] is not None and d < str(local_day(it["t"]))]
        note = f" Продажа {', '.join(iso_dm(d) for d in earlier)} раньше звонка с YouTube ({dm(it['t'])})." if earlier else ""
        return f"Продажа {pn}: есть, {listed}.{note}"
    if cancelled:
        return (f"Действующей продажи {pn} нет: " + "; ".join(f"дата продажи {iso_dm(i['sale'])} есть, но заказ отменён {iso_dm(i['cancel'])}" for i in cancelled) + ".")
    return f"Продажи {pn} не было."


def first_text(it, main_site):
    fa = it["first_any"]
    if fa is None:
        return "Первое обращение номера: сам этот звонок с YouTube, раньше обращений в данных нет."
    txt = f"Первое обращение номера: {dm(fa['ts'], '%d.%m.%Y')}, {contacts_short(fa, main_site)}."
    if fa["origin"] != "crm" and it["crm_before"]:
        x = it["crm_before"][0]
        txt += f" Первое в CRM сайтов ProfiMet: {dm(x['ts'], '%d.%m.%Y')}, {contacts_short(x, main_site)}."
    return txt


def contact_one(x, main_site):
    return f"{dmy(x['ts'])} {dm(x['ts'], '%H:%M')} ({contacts_short(x, main_site)})"


def old_text(it, a, cfg, main_site):
    start = pd.Timestamp(a.history_from).strftime("%d.%m.%Y")
    if it["db"]:
        if not it["before"]:
            return "Почему есть: раньше обращений от этого номера в данных нет."
        shown = it["before"]
        lst = "; ".join(contact_one(x, main_site) for x in shown[:3]) + (f"; и ещё {len(shown) - 3}" if len(shown) > 3 else "")
        txt = f"До звонка с YouTube клиент уже обращался: {lst}."
        if not it["tracked_before"] and not it["form_before"]:
            if any(x["origin"] == "ringostat" and MARKETPLACE.search(str(x["rg_utm"])) for x in shown):
                txt += " Звонки на номера маркетплейсов в выгрузку CRM не попадают."
            txt += (" Рекламной метки ни у одного из этих звонков нет (без метки, «Телефон», номер сайта или маркетплейс). Наш расчёт конверсий "
                    "«как у клиента» такие звонки не берёт, и по нему звонок с YouTube первый. Это возможное объяснение: правил самого дашборда клиента "
                    "мы не видим.")
        else:
            txt += " Почему дашборд всё равно показывает номер, в данных этого нет."
        return txt
    older = it["counted_before"]
    if older:
        x = older[0]
        return (f"Старый учёт (вся история с {start}): звонок с YouTube повторный. Впервые клиент обращался {dm(x['ts'], '%d.%m.%Y')} "
                f"({contacts_short(x, main_site)}).")
    if it["other_project_before"]:
        x = it["other_project_before"][0]
        same = it["linked"] is not None and x["row"].order == it["linked"]["order"]
        return (f"Раньше обращений на сайтах ProfiMet в CRM нет. Но {dm(x['ts'], '%d.%m.%Y')} был {contacts_short(x, main_site)}"
                + (", и это тот же заказ" if same else "") + ". Значит, клиент и заказ начались не с YouTube. "
                "Как дашборд клиента делит такие общие заказы, мы не видим.")
    return (f"Старый учёт (вся история с {start}): более ранних обращений проекта в данных нет. Повтором отсутствие не объяснить, "
            "причины в данных нет.")


def new_text(it, a, main_site):
    n = a.window_days
    t = it["t"]
    lad = it["ladder"]
    code = it["reason_code"]
    inside = it["inside"]
    ladder_note = (f" Но наш подсчёт заявок этот контакт не берёт, и в нём звонок {dm(t)} считается новым."
                   if lad is not None and lad["new"] else "")
    extra = ""
    if not inside and it["extra_inside"]:
        extra = (f" Но за эти {n} дней был контакт, которого нет в учёте сайта: "
                 + "; ".join(contact_one(x, main_site) for x in it["extra_inside"][:2])
                 + (f"; и ещё {len(it['extra_inside']) - 2}" if len(it["extra_inside"]) > 2 else "") + ".")
    if it["db"]:
        if inside:
            txt = (f"По новому учёту ({n} дней), если считать все обращения из CRM, это повтор: внутри окна есть более раннее обращение "
                   f"{contact_one(inside[0], main_site)}. Но в дашборде номер есть." + ladder_note.replace(" Но наш", " При этом наш"))
        else:
            txt = f"По новому учёту ({n} дней): за {n} дней до {dm(t)} других обращений в CRM сайта не было." + extra
    elif code == "окно":
        prev = it["counted_before"][-1]
        txt = (f"НЕ ЗАСЧИТАН ИЗ-ЗА ОКНА УЧЁТА. По старому учёту это повтор, а по новому ({n} дней) номер должен быть в дашборде: "
               f"за {n} дней до {dm(t)} обращений не было, предыдущее - {dm(prev['ts'], '%d.%m.%Y')}." + extra)
    elif code == "повтор в окне":
        txt = (f"ПО НОВОМУ УЧЁТУ ({n} ДНЕЙ) ТОЖЕ ПОВТОР: внутри окна есть более раннее обращение клиента {contact_one(inside[0], main_site)}. "
               "Значит, дело не только в старом учёте." + ladder_note)
    elif code == "другой проект, в окне":
        x = it["other_project_before"][0]
        far = (local_day(t) - local_day(x["ts"])).days
        txt = (f"ДЕЛО НЕ В ОКНЕ. По новому учёту ({n} дней) на сайтах ProfiMet за окно обращений нет, но на {x['row'].site} контакт был за {far} дн. "
               "до звонка с YouTube, то есть тоже внутри окна.")
    elif code == "другой проект, старше окна":
        x = it["other_project_before"][0]
        far = (local_day(t) - local_day(x["ts"])).days
        txt = (f"ОКНО ИЛИ НЕТ - В ДАННЫХ ЭТОГО НЕТ. По новому учёту ({n} дней) на сайтах ProfiMet за окно обращений нет, а контакт на {x['row'].site} "
               f"был за {far} дн., то есть раньше окна. Если номер не показан из-за старой истории с этим контактом, то по {n} дням он должен быть. "
               "Если из-за того, что заказ общий с другим проектом, окно ни при чём.")
    elif code == "не окно":
        txt = f"По новому учёту ({n} дней) обращение тоже новое. Дело не в окне." + extra
    else:
        txt = ""
    sale_lines = []
    for s_ in it["sales_rule"]:
        if not (pd.Timestamp(a.date_from).date() <= s_["sale_date"] <= pd.Timestamp(a.date_to).date()):
            continue
        site = "" if s_["first_site"] == main_site else (" на SEO-сайте" if "szklarnia" in s_["first_site"] else f" на сайте {s_['first_site']}")
        first = f"{s_['first_type']}{site} {dmy(s_['first_ts'])} {dm(s_['first_ts'], '%H:%M')} «{s_['first_src']}»"
        cancel = " (заказ потом отменён, но наш режим такую продажу считает)" if s_["cancelled_later"] else ""
        if s_["src2"] == "YouTube":
            line = (f"В нашем режиме «Наш» продажа {s_['sale_date']:%d.%m} идёт в YouTube{cancel}: режим берёт первую строку этого заказа в CRM "
                    f"({first}) и смотрит {n} дней до неё.")
            if s_["sale_date"] < local_day(s_["first_ts"]):
                line += " При этом сама продажа раньше этой строки."
        else:
            line = (f"В нашем режиме «Наш» продажа {s_['sale_date']:%d.%m} не идёт в YouTube{cancel}: самое раннее обращение за {n} дней "
                    f"до заказа - {first}.")
        if line not in sale_lines:
            sale_lines.append(line)
    return "\n".join([txt.strip()] + sale_lines)


def comment_text(it, a, cfg, main_site):
    lines = [db_text(it, a)]
    if not it["orders"]:
        lines.append("Заказов в CRM по этому номеру нет.")
    elif len(it["orders"]) == 1:
        lines.append("В CRM 1 заказ: " + order_text(it["orders"][0], main_site, a.tol_call_min) + ".")
    else:
        lines.append(f"В CRM заказов: {len(it['orders'])}.")
        lines += [f"{k}) " + order_text(o, main_site, a.tol_call_min) + "." for k, o in enumerate(it["orders"], 1)]
    if it["yt"] is None:
        lines.append(f"Обращения с меткой {a.utm_prefix} за период в данных нет.")
        return "\n".join(lines)
    t = it["t"]
    kind = "Звонок" if it["call"] is not None else "Форма"
    yline = f"Обращение с YouTube: {kind.lower()} {dm(t, '%d.%m %H:%M')}."
    lk = it["linked"]
    if lk:
        created = lk["info"]["created"]
        yline += f" В CRM к нему привязан заказ от {iso_dm(created) or '(даты нет)'}"
        if created and created < str(local_day(t)):
            yline += (", он создан раньше этого дня: выгрузка CRM привязывает звонок к свежему заказу того же номера "
                      "(не старше 60 дней).")
        else:
            yline += "."
    elif it["crm_row_idx"] is not None:
        yline += " В CRM это обращение без заказа."
    else:
        yline += " В выгрузке CRM проекта этого звонка нет."
    for ev in it["foreign_tagged"]:
        yline += (f" Ещё один звонок с меткой был {dm(ev['ts'], '%d.%m %H:%M')} на номер {ev['recs']['ringostat']['dst']} "
                  "(на него переадресуются звонки другого проекта), он спорный.")
    lines.append(yline)
    lines.append(sale_text(it, a) + " " + tag_text(it))
    lines.append(first_text(it, main_site))
    lines.append(old_text(it, a, cfg, main_site))
    lines.append(new_text(it, a, main_site))
    lines.append(out_text(it, a, cfg))
    return "\n".join(x for x in lines if x)


def col_first(it, main_site):
    if it["yt"] is None:
        return "в данных нет"
    x = it["first_any"]
    if x is None:
        return f"{dm(it['t'], '%d.%m.%Y')}, само обращение с YouTube"
    return f"{dm(x['ts'], '%d.%m.%Y')}, {contacts_short(x, main_site)}"


def col_out(it):
    if it["yt"] is None:
        return "в данных нет"
    if not len(it["same_day_out"]):
        return "в тот же день до входящего не было"
    o = it["last_out"]
    gap = f"за {dur_text(it['gap_end'])} до входящего" if it["gap_end"] >= 0 else "входящий начался во время исходящего"
    return f"{dm(o['ts'], '%d.%m %H:%M:%S')}, {dur_text(num(o['duration']))} (разговор {dur_text(num(o['billsec']))}), {gap}"


# ------------------------------------------------------------------ короткий стиль (по умолчанию)
# Без длительностей и статусов звонков, без фраз об отсутствии тега и без ссылок на правила расчёта (решение пользователя 2026-11-30).
def hm(ts):
    return ts.tz_convert(W).strftime("%H:%M")


def src_label(src):
    """Подписи на русском («Нет метки», «Телефон») - в кавычках, названия каналов - без них."""
    s = src or "Нет метки"
    return f"«{s}»" if re.search("[а-яё]", s, re.I) else s


def site_tag(site, main_site):
    return "" if site == main_site else ("SEO-сайт" if "szklarnia" in site else f"лист {site}")


def site_in(site, main_site):
    return "" if site == main_site else (" на SEO-сайте" if "szklarnia" in site else f" на сайте {site}")


def rg_mark(x):
    return f"с меткой {x['rg_utm']}" if x["rg_utm"] else "без метки"


def short_db(it, a):
    if not it["db"]:
        return "В дашборде нет."
    r = it["db"][0]
    status = (r.get("Заказы", "") or "").split("·")[0].split("\n")[0].strip() or "-"
    touch = str(r.get("Первое касание", "")).strip()
    m = re.match(r"(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?,?\s+(\d{1,2}):(\d{2})", touch)
    if m:
        d, mo, y, h, mi = m.groups()
        year = "" if not y or int(y) % 100 == pd.Timestamp.now(tz=W).year % 100 else f".{y}"
        touch = f"{int(d):02d}.{int(mo):02d}{year} в {int(h):02d}:{mi}"
    return f"В дашборде есть: {r.get('Кампания', '')}, первое касание {touch}, статус «{status}»."


def short_orders(it, a, main_site):
    """Текст про заказы + индексы строк CRM: `listed` - показаны с видом и источником, `summed` - свёрнуты в «источник X»."""
    listed, summed, parts = set(), set(), []
    if not it["orders"]:
        return "Заказов в CRM по этому номеру нет.", listed, summed
    many = len(it["orders"]) > 1
    for o in it["orders"]:
        inf = o["info"]
        created = iso_dm(inf["created"]) or "(даты создания нет)"
        same = bool(inf["sale"]) and inf["sale"] == inf["created"]
        if inf["cat"] == "продажа":
            head = f"создан и продан {created}" if same else f"создан {created}, продан {iso_dm(inf['sale'])}"
        elif inf["cat"] == "отменён":
            head = f"создан {created}" + (f", дата продажи {iso_dm(inf['sale'])}" if inf["sale"] else "") + f", отменён {iso_dm(inf['cancel'])}"
        else:
            head = f"от {created}, предзаказ"
        groups = []
        for r in o["rows"].itertuples():
            key = (r.src, r.type, r.site, local_day(r.ts))
            if not groups or groups[-1]["key"] != key:
                groups.append({"key": key, "row": r, "idx": []})
            groups[-1]["idx"].append(r.Index)
        if len(groups) == 1 and str(local_day(groups[0]["row"].ts)) == str(inf["created"])[:10]:
            head += f", источник {src_label(groups[0]['row'].src)}."
            summed.update(groups[0]["idx"])
        else:
            shown = groups if len(groups) <= 4 else groups[:2] + [None] + groups[-2:]
            items = []
            for g in shown:
                if g is None:
                    items.append(f"ещё обращений: {len(groups) - 4}")
                    continue
                r = g["row"]
                at = f" в {hm(r.ts)}" if it["db"] and it["yt"] is not None and r.ts < it["t"] - SAME_CALL else ""
                items.append(f"{dmy(r.ts)}{at} {r.type}{site_in(r.site, main_site)} ({src_label(r.src)})")
                listed.update(g["idx"])
            head += ". Обращения по заказу: " + ", ".join(items) + "."
        parts.append(head)
    if many:
        return f"В CRM заказов: {len(parts)}. " + " ".join(f"{k}) {p}" for k, p in enumerate(parts, 1)), listed, summed
    return "В CRM 1 заказ" + (" " if parts[0].startswith("от ") else ": ") + parts[0], listed, summed


def short_sale(it, a):
    """Отдельная фраза нужна, только когда у всех заказов продажа вне периода: иначе всё видно из дат заказа."""
    inside = lambda d: a.date_from <= d <= a.date_to
    if it["orders"] and all(o["info"]["cat"] == "продажа" and not inside(o["info"]["sale"]) for o in it["orders"]):
        return f"Продажи {period_name(a)} не было."
    return ""


def short_tag(it):
    """Тег / комментарий CRM - только если он есть; «Не размечено» тегом не считается."""
    seen, out = set(), []
    for r in it["crm"].itertuples():
        v = " ".join(str(r.reason or "").split())
        if v and v.lower() not in GENERIC_TAGS and v.lower() not in seen:
            seen.add(v.lower())
            out.append(f"«{v if len(v) <= 160 else v[:157] + '...'}» ({r.type} {dmy(r.ts)})")
    if not out:
        return ""
    return ("Стоит тег " if len(out) == 1 else "Стоят теги: ") + ", ".join(out) + "."


def short_first(it, a, main_site, listed, summed):
    fa = it["first_any"]
    if fa is None:
        return f"Первое обращение - сам звонок с {a.channel_name} {dm(it['t'])}."
    in_crm = fa["origin"] in ("crm", "other")
    idx = fa["row"].Index if in_crm else None
    day = dmy(fa["ts"])
    if fa["origin"] == "crm" and idx in listed:
        return "" if it["db"] else f"Первое обращение {day}."      # у номеров из дашборда это говорит вывод по учёту
    if fa["origin"] == "crm" and idx in summed:
        site = fa["row"].site
        frm = "" if site == main_site else (" с SEO-сайта" if "szklarnia" in site else f" с сайта {site}")
        return f"Первое обращение {day}, {fa['kind']}{frm}."
    if fa["origin"] == "crm":
        desc = f"{fa['kind']}{site_in(fa['row'].site, main_site)} ({src_label(fa['row'].src)})"
    elif fa["origin"] == "other":
        desc = f"{fa['kind']} на листе {fa['row'].site} ({src_label(fa['row'].src)})"
    elif fa["origin"] == "ringostat":
        desc = f"{fa['kind']} на {fa['dst']} {rg_mark(fa)}, в CRM проекта его нет"
    else:
        desc = f"{fa['kind']} ({fa['where']})"
    return f"Первое обращение {day}, {desc}."


def short_contact(it, x, main_site):
    """«клиент сам звонил 12.11, это звонок без метки»."""
    call = x["kind"] == "звонок"
    day = dmy(x["ts"]) + (f" в {hm(x['ts'])}" if local_day(x["ts"]) == local_day(it["t"]) else "")
    if x["origin"] == "crm":
        src = x["row"].src or "Нет метки"
        what = ("без метки" if src == "Нет метки" else f"с источником {src_label(src)}") + site_in(x["row"].site, main_site)
    else:
        what = rg_mark(x) + ", в CRM проекта его нет"
    return f"клиент сам {'звонил' if call else 'оставил заявку'} {day}, это {x['kind']} {what}"


def short_sale_verdict(it, a):
    by_day = {}
    for s in it["sales_rule"]:
        if pd.Timestamp(a.date_from).date() <= s["sale_date"] <= pd.Timestamp(a.date_to).date():
            by_day.setdefault(s["sale_date"], []).append(s["src2"] == a.channel_name)
    out = []
    for day, hits in sorted(by_day.items()):
        if not any(hits):
            out.append(f"Продажа {day:%d.%m} в {a.channel_name} не идёт.")
        elif all(hits):
            out.append(f"Продажа {day:%d.%m} по расчёту идёт в {a.channel_name}.")
        else:
            out.append(f"Из заказов с продажей {day:%d.%m} в {a.channel_name} по расчёту идут {sum(hits)} из {len(hits)}.")
    return " ".join(out)


def other_start(it):
    """Самый ранний контакт на листе другого проекта: (запись, «заказ начат» или «раньше был контакт»)."""
    x = it["other_project_before"][0]
    same = it["linked"] is not None and x["row"].order == it["linked"]["order"]
    return x, ("заказ начат" if same else "раньше был контакт")


def short_verdict(it, a, main_site, listed):
    n, t, code = a.window_days, it["t"], it["reason_code"]
    extra = ""
    if not it["inside"] and it["extra_inside"]:
        extra = f" При этом за {n} дней был контакт {dmy(it['extra_inside'][0]['ts'])}, которого нет в CRM сайта."
    if it["db"]:
        if not it["crm_before"]:
            return f"По CRM более ранних обращений до звонка с {a.channel_name} нет."
        x = it["crm_before"][0]
        did = "звонил" if x["kind"] == "звонок" else "оставлял заявку"
        when = "" if x["row"].Index in listed else f" ({dmy(x['ts'])} в {hm(x['ts'])})"
        return f"То есть по CRM клиент {did} ещё до звонка с {a.channel_name}{when}. Почему номер при этом есть в дашборде, по данным не видно."
    if code == "окно":
        return (f"НЕ ЗАСЧИТАН ИЗ-ЗА ОКНА УЧЁТА: по старому учёту звонок {dm(t)} повторный, по новому ({n} дней) номер должен быть в дашборде."
                + extra)
    if code == "повтор в окне":
        txt = (f"По старому учёту звонок с {a.channel_name} повторный. ПО НОВОМУ УЧЁТУ ({n} дней) ТОЖЕ ПОВТОР: "
               f"{short_contact(it, it['inside'][0], main_site)}.")
        return " ".join(v for v in (txt, short_sale_verdict(it, a)) if v)
    if code == "другой проект, в окне":
        x, what = other_start(it)
        return f"НЕ ИЗ-ЗА ОКНА: {what} на листе {x['row'].site} {dmy(x['ts'])}."
    if code == "другой проект, старше окна":
        x, what = other_start(it)
        return (f"ПРИЧИНА НЕ УСТАНОВЛЕНА: {what} на листе {x['row'].site} {dmy(x['ts'])}, это раньше окна {n} дней. "
                f"На сайтах {a.client} за {n} дней обращений нет." + extra)
    return "НЕ ИЗ-ЗА ОКНА: более ранних обращений в данных нет, причина по данным не видна." + extra


def short_ringo(it, a):
    t, c = it["t"], it["call"]
    if c is None:
        return f"Обращение с меткой {it['camp']} - форма {dm(t, '%d.%m %H:%M')}, звонка с меткой нет."
    inc = f"Входящий с меткой {it['camp']} в {hm(t)} на {c['dst']}."
    if len(it["same_day_out"]):
        return f"В Ringostat {dm(t)} перед звонком из {a.channel_name} был наш исходящий в {hm(it['last_out']['ts'])}. {inc}"
    return f"В Ringostat {dm(t)} в тот же день до звонка из {a.channel_name} нашего исходящего не было. {inc}"


def short_comment(it, a, main_site):
    orders, listed, summed = short_orders(it, a, main_site)
    parts = [short_db(it, a), orders, short_sale(it, a), short_tag(it)]
    if it["yt"] is None:
        parts.append(f"Обращения с меткой {a.utm_prefix} за период в данных нет.")
    else:
        parts += [short_first(it, a, main_site, listed, summed), short_verdict(it, a, main_site, listed), short_ringo(it, a)]
    return " ".join(x for x in parts if x)


def short_col_first(it, main_site):
    if it["yt"] is None:
        return "в данных нет"
    x = it["first_any"]
    if x is None:
        return f"{dm(it['t'], '%d.%m.%Y')}, само обращение с меткой"
    parts = [dm(x["ts"], "%d.%m.%Y") + (f" {hm(x['ts'])}" if it["db"] else ""), x["kind"]]
    if x["origin"] in ("crm", "other"):
        parts += [site_tag(x["row"].site, main_site), src_label(x["row"].src)]
    elif x["origin"] == "ringostat":
        parts += [f"метка {x['rg_utm']}" if x["rg_utm"] else "без метки", "в CRM проекта нет"]
    else:
        parts.append(x["where"])
    return ", ".join(p for p in parts if p)


def short_col_out(it, a):
    if it["yt"] is None:
        return "в данных нет"
    if not len(it["same_day_out"]):
        return "в тот же день исходящего не было"
    return f"{dm(it['t'])}: исходящий {hm(it['last_out']['ts'])}, входящий {a.channel_label} {hm(it['t'])}"


def short_reason(it, a):
    code = it["reason_code"]
    if code == "есть":
        if not it.get("crm_before"):
            return it["reason"]
        x = it["crm_before"][0]
        was = "Был более ранний звонок" if x["kind"] == "звонок" else "Была более ранняя заявка"
        return f"{it['reason']}. {was} {dmy(x['ts'])} ({src_label(x['row'].src)})"
    if code == "окно":
        return f"Из-за окна: по старому учёту повтор, по {a.window_days} дням должен быть"
    if code == "повтор в окне":
        x = it["inside"][0]
        return f"Повтор и по {a.window_days} дням: {'звонок' if x['kind'] == 'звонок' else 'заявка'} клиента {dmy(x['ts'])}"
    if code in ("другой проект, в окне", "другой проект, старше окна"):
        x, what = other_start(it)
        lead = "Не из-за окна" if code == "другой проект, в окне" else "Причина не установлена"
        tail = "" if code == "другой проект, в окне" else f" (раньше окна {a.window_days} дней)"
        return f"{lead}: {what} на листе {x['row'].site} {dmy(x['ts'])}{tail}"
    return it["reason"]


# ------------------------------------------------------------------ три колонки «относим ли к каналу» (--attribution)
# Правила пользователя 2026-11-30. Период продаж - со дня первого обращения номера с меткой до даты чтения выгрузки CRM.
# Порядок «Относим»: 1) клиент обращался за --window-days до звонка -> «Нет» (наш исходящий не обращение); 2) продажа прошла
# до звонка -> «Нет»; 3) после звонка нет ни продажи, ни предзаказа -> «—»; 4) сомнения в метке или данных -> «Под вопросом»;
# 5) иначе «Да».
SOLD_STATUS, CANCEL_STATUS = "Продажа", "заказ отменён"     # «Статус заказа на момент обращения» в выгрузке CRM
NONE_MARK = "—"


def day_str(ts):
    return str(local_day(ts))


def plural(n, one, few, many):
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def crm_contact(r, cfg):
    return {"ts": r.ts, "kind": r.type, "origin": "crm" if r.site in cfg["sites"] else "other", "row": r, "dst": "", "rg_utm": "", "where": ""}


def contact_desc(x, a, main_site):
    """«звонок, «Нет метки»» / «звонок, Google Ads, лист другого проекта <лист>» / «звонок на <номер> с меткой X, в CRM проекта его нет»."""
    if x["origin"] in ("crm", "other"):
        r = x["row"]
        if x["origin"] == "other":
            return f"{x['kind']}, {src_label(r.src)}, лист другого проекта {r.site}"
        return f"{x['kind']}{site_in(r.site, main_site)}, {src_label(r.src)}"
    if x["origin"] == "ringostat":
        return f"{x['kind']} на номер {x['dst']} {rg_mark(x)}, в CRM {a.client} его нет"
    return f"{x['kind']} ({x['where']})"


def sale_vs_call(it, o, sheet):
    """Продажа в день звонка: дата без времени, порядок берётся из статуса заказа на момент самого обращения. -> (до/после, чем определено)."""
    t = it["t"]
    rows = sheet[sheet["order"] == o["order"]].sort_values("ts", kind="mergesort")
    at = rows[(rows["ts"] - t).abs() <= SAME_CALL]
    if len(at):
        return ("до" if SOLD_STATUS in set(at["status"]) else "после"), "статус в момент звонка"
    same = rows[[local_day(x) == local_day(t) for x in rows["ts"]]]
    if (same[same["ts"] < t]["status"] == SOLD_STATUS).any():
        return "до", "статус на более раннем обращении того же дня"
    if len(same) and (same[same["ts"] > t]["status"] == "предзаказ").any():
        return "после", "статус на более позднем обращении того же дня"
    return "после", "порядок по данным не установлен"


def previous_contact(it, o, sale, a, cfg, sheet):
    """Обращение, раньше (по дате) продажи `sale` и до звонка: сначала строки самого заказа, потом история номера за окно."""
    t = it["t"]
    rows = sheet[(sheet["order"] == o["order"]) & (sheet["ts"] < t - SAME_CALL)].sort_values("ts", kind="mergesort")
    own = [crm_contact(r, cfg) for r in rows.itertuples() if day_str(r.ts) <= sale]
    if own:
        return own[0], "строка самого заказа"
    near = [x for x in it["before"] if day_str(x["ts"]) <= sale and (pd.Timestamp(sale).date() - local_day(x["ts"])).days <= a.window_days]
    if not near:
        return None, "в данных нет"
    created = [x for x in near if day_str(x["ts"]) == o["info"]["created"]]
    if created:
        return created[0], "история номера: первое обращение в день создания заказа (своих строк до продажи у заказа нет)"
    return near[-1], "история номера: последнее обращение до продажи (своих строк до продажи у заказа нет)"


def attribution(it, a, cfg, src, main_site, export_day):
    """-> {sale: значение колонки продажи, attr: значение «Относим», why: текст, rule: номер сработавшего правила, flags: [...]}"""
    ch, n = a.channel_name, a.window_days
    if it["yt"] is None:
        return {"sale": NONE_MARK, "attr": NONE_MARK, "why": f"Обращения с меткой {a.utm_prefix} за период в данных нет.", "rule": "нет обращения",
                "flags": []}
    sheet, t = src["sheet"], it["t"]
    call_day, yday = day_str(t), dmy(t)
    flags = []

    sold_after, sold_before, pre, cancelled_after, cancelled_before = [], [], [], [], []
    for o in it["orders"]:
        inf = o["info"]
        if inf["cat"] == "продажа":
            if inf["sale"] > export_day:
                continue
            side = "до" if inf["sale"] < call_day else "после"
            if inf["sale"] == call_day:
                side, how = sale_vs_call(it, o, sheet)
                flags.append(("продажа в день звонка", f"продажа {iso_dm(inf['sale'])}, звонок {yday} {hm(t)}: {side} звонка ({how}); "
                              f"заказ создан {iso_dm(inf['created'])}"))
                o = {**o, "same_day": (side, how)}
            (sold_after if side == "после" else sold_before).append(o)
        elif inf["cat"] == "отменён":
            (cancelled_after if inf["cancel"] >= call_day else cancelled_before).append(o)
        else:
            pre.append(o)
            first_row = src["sheet"][src["sheet"]["order"] == o["order"]]["ts"].min()      # все листы, включая другой проект
            if (inf["created"] and inf["created"] < call_day) or first_row < t - SAME_CALL:
                flags.append(("предзаказ начат до звонка", f"дата заказа {iso_dm(inf['created'])}, первая строка заказа {dmy(first_row)} {hm(first_row)}, "
                              f"звонок {yday} {hm(t)}"))

    if sold_after:
        sale_col = "Да, " + ", ".join(iso_dm(d) for d in sorted({o["info"]["sale"] for o in sold_after}))
    elif pre:
        sale_col = "Предзаказ"
    elif cancelled_after:
        sale_col = "Отменён"
    else:
        sale_col = "Нет"

    # --- продажи до звонка: по какому предыдущему обращению каждая прошла
    groups = {}      # (дата продажи, текст обращения) -> [контакт, число заказов]
    for o in sorted(sold_before, key=lambda v: v["info"]["sale"]):
        sale = o["info"]["sale"]
        x, how = previous_contact(it, o, sale, a, cfg, sheet)
        if x is None:
            text = ""
            flags.append(("предыдущее обращение", f"продажа {iso_dm(sale)}: раньше неё обращений в данных нет"))
        else:
            text = f"от {dmy(x['ts'])} ({contact_desc(x, a, main_site)})"
            note = how
            if day_str(x["ts"]) == sale:
                status = getattr(x["row"], "status", "") if x["origin"] in ("crm", "other") else ""
                note += f"; в один день с продажей, у продажи нет времени; статус заказа на момент этого обращения: «{status or 'нет'}»"
            flags.append(("предыдущее обращение", f"продажа {iso_dm(sale)} <- {text}; {note}"))
        g = groups.setdefault((sale, text), [x, 0])
        g[1] += 1

    def old_sales():
        if not groups:
            return ""
        items = list(groups.items())
        skipped = max(0, len(items) - 3)
        out = []
        for (sale, text), (_, k) in items[skipped:]:
            head = f"продажа {iso_dm(sale)}" if k == 1 else f"{k} {plural(k, 'продажа', 'продажи', 'продаж')} {iso_dm(sale)}"
            went = "прошла" if k == 1 else "прошли"
            out.append(f"{head} {went} по предыдущему обращению {text}" if text
                       else f"{head} {went} до звонка из {ch}, обращения перед ней в данных не видно")
        txt = "; ".join(out)
        if skipped:
            txt = f"раньше было ещё продаж: {sum(v[1] for _, v in items[:skipped])}; " + txt
        return txt

    def after_call_phrase():
        many = len(sold_before) > 1
        return f"Звонок из {ch} {yday} был уже после " + ("этих продаж" if many else "продажи")

    def cap(s):
        return s[:1].upper() + s[1:]

    inside = [x for x in it["before"] if (local_day(t) - local_day(x["ts"])).days <= n]
    named_inside = any(g[0] is not None and (local_day(t) - local_day(g[0]["ts"])).days <= n for g in groups.values())
    first_in = inside[0] if inside else None
    contact_txt = ""
    if first_in is not None:
        when = dmy(first_in["ts"]) + (f" в {hm(first_in['ts'])}" if day_str(first_in["ts"]) == call_day else "")
        did = "звонил" if first_in["kind"] == "звонок" else "оставил заявку"
        contact_txt = f"клиент сам {did} {when} ({contact_desc(first_in, a, main_site)}). Это в пределах {n} дней до звонка из {ch} {yday}"
        if first_in["origin"] != "crm":
            own = [x for x in inside if x["origin"] == "crm"]
            flags.append(("обращение вне CRM проекта", f"первое обращение в окне: {dmy(first_in['ts'])}, {contact_desc(first_in, a, main_site)}; "
                          f"обращений в CRM проекта в окне: {len(own)}" + (f" (первое {dmy(own[0]['ts'])})" if own else "")))
    extra = []
    for o in sold_after:
        if o.get("same_day"):
            side, how = o["same_day"]
            if how == "статус в момент звонка":
                extra.append(f"Продажа {iso_dm(o['info']['sale'])} в день звонка: по CRM в момент звонка заказ ещё был предзаказом.")
            else:
                extra.append(f"Продажа {iso_dm(o['info']['sale'])} в день звонка, времени продажи в данных нет.")
    for ev in it["foreign_tagged"]:
        if ev["ts"] < t:
            dst = ev["recs"]["ringostat"]["dst"]
            extra.append(f"Звонок {dmy(ev['ts'])} в Ringostat тоже с меткой {ev['camp']}, но на номер {dst}, "
                         "куда переадресуются звонки другого проекта.")
            flags.append(("раннее обращение с меткой на спорном номере", f"{dmy(ev['ts'])} {hm(ev['ts'])} на {dst}, метка {ev['camp']}; "
                          f"точкой отсчёта взят звонок {yday}"))
    extra = list(dict.fromkeys(extra))

    def join(*parts):
        return " ".join(p if p.endswith(".") else p + "." for p in parts if p)

    # правила 1 и 2
    if first_in is not None or sold_before:
        rule = "1: обращался в окне" if first_in is not None else "2: продажа до звонка"
        if sold_before and sale_col in ("Нет", "Отменён"):
            tail = f"Также {contact_txt}" if first_in is not None and not named_inside else ""
            why = join("Нет: " + old_sales(), after_call_phrase(), tail, *extra)
        elif first_in is not None:
            old = cap(old_sales()) if sold_before else ""
            why = join("Нет: " + contact_txt, *extra, old)
        else:       # продажа до звонка, а после него есть новая продажа или предзаказ, и обращений в окне нет
            now = ("открытый предзаказ" if sale_col == "Предзаказ" else f"продажа ({sale_col[4:]})")
            why = join("Нет: " + old_sales(), after_call_phrase(), f"После звонка в CRM также {now}", *extra)
        return {"sale": sale_col, "attr": "Нет", "why": why, "rule": rule, "flags": flags}

    # правило 3
    relevant = sold_after + pre
    if not relevant:
        parts = [f"После звонка из {ch} {yday} нет ни продажи, ни предзаказа"]
        for o in cancelled_before + cancelled_after:
            parts.append(f"Заказ от {iso_dm(o['info']['created'])} отменён {iso_dm(o['info']['cancel'])}")
        return {"sale": sale_col, "attr": NONE_MARK, "why": join(*parts, *extra), "rule": "3: нечего относить", "flags": flags}

    # правило 4: сомнения - только фактами
    doubts = []
    if len(it["same_day_out"]):
        doubts.append(f"{yday} перед звонком из {ch} в тот же день был наш исходящий в {hm(it['last_out']['ts'])}")
    for o in relevant:
        inf, first = o["info"], o["rows"].iloc[0]
        all_rows = sheet[sheet["order"] == o["order"]].sort_values("ts", kind="mergesort")
        first = all_rows.iloc[0]
        what = "открытый предзаказ" if inf["cat"] == "предзаказ" else "заказ"
        if inf["created"] and inf["created"] < call_day:
            old = (local_day(t) - pd.Timestamp(inf["created"]).date()).days > n
            doubts.append(f"{what} создан {iso_dm(inf['created'])}. Это раньше звонка из {ch} {yday}" + (f" и раньше окна {n} дней" if old else ""))
            if first["ts"] < t - SAME_CALL:
                x = crm_contact(next(all_rows.itertuples()), cfg)
                doubts.append(f"Первое обращение по этому заказу: {dmy(x['ts'])}, {contact_desc(x, a, main_site)}")
        if inf["cat"] == "предзаказ" and "отмен" in str(o["rows"]["status"].iloc[-1]).lower():
            doubts.append("у последней строки заказа статус «отменён», а даты отмены нет")
        if o.get("same_day") and o["same_day"][1] == "порядок по данным не установлен":
            doubts.append(f"продажа {iso_dm(inf['sale'])} в день звонка, что было раньше, по данным не видно")
    if it["linked"] is None or it["linked"]["order"] not in {o["order"] for o in relevant}:
        doubts.append(f"в CRM звонок из {ch} к этому заказу не привязан")
    call = it.get("call")
    if call is not None and str(call["dst"]) in cfg["foreign_dst"]:
        doubts.append(f"звонок пришёл на номер {call['dst']}, куда переадресуются звонки другого проекта")
    other_orders = sorted({r.order for r in it["crm_other"].itertuples() if r.order} - {o["order"] for o in it["orders"]})
    for oid in other_orders:
        rows = sheet[sheet["order"] == oid]
        inf = order_info(rows)
        if inf["cat"] == "предзаказ" or (inf["cat"] == "продажа" and inf["sale"] >= call_day):
            doubts.append(f"у номера есть ещё заказ только на листе другого проекта {inf['sites']} от {iso_dm(inf['created'])}")
    if doubts:
        doubts = list(dict.fromkeys(doubts))
        tail = f"За {n} дней до звонка обращений клиента в данных нет"
        doubts[0] = "Под вопросом: " + doubts[0]
        return {"sale": sale_col, "attr": "Под вопросом", "why": join(*[cap(d) if i else d for i, d in enumerate(doubts)], tail, *extra),
                "rule": "4: сомнения", "flags": flags}

    # правило 5
    what = f"продажа {sale_col[4:]}" if sold_after else "открытый предзаказ"
    why = join(f"Да: за {n} дней до звонка из {ch} {yday} обращений клиента в данных нет", f"После звонка в CRM {what}", *extra)
    return {"sale": sale_col, "attr": "Да", "why": why, "rule": "5: сомнений нет", "flags": flags}


def attribution_headers(a):
    return [f"Продажа после обращения {a.channel_name}", f"Относим к {a.channel_name}", "Почему"]


def attribution_report(a, items, export_day, last_crm):
    """Раздел отчёта (телефоны замаскированы)."""
    head = attribution_headers(a)
    L = [f"\n## 7а. Относим ли к {a.channel_name}",
         f"\nПродажи считаются со дня первого обращения номера с меткой по дату чтения выгрузки CRM {iso_dm(export_day)} "
         f"(последняя строка выгрузки {last_crm}). Окно прошлых обращений: {a.window_days} дней.\n",
         md_table(pd.DataFrame([{"№": it["ph"]["id"], "номер": mask(it["ph"]["phone"]), head[0]: it["attr"]["sale"], head[1]: it["attr"]["attr"],
                                 "правило": it["attr"]["rule"], head[2]: it["attr"]["why"]} for it in items]))]
    for col, key in ((head[0], "sale"), (head[1], "attr")):
        c = Counter(re.sub(r"^Да, .*", "Да", it["attr"][key]) for it in items)
        L.append(f"\n«{col}»: " + ", ".join(f"{k} - {v}" for k, v in c.most_common()) + f" (всего {len(items)}).")
    kinds = defaultdict(list)
    for it in items:
        for kind, text in it["attr"]["flags"]:
            kinds[kind].append(f"- №{it['ph']['id']} ({mask(it['ph']['phone'])}): {text}")
    for kind, lines in kinds.items():
        L.append(f"\nРазобрать: {kind}.\n")
        L += lines
    return L


# ------------------------------------------------------------------ статистика по набранным номерам
def share_table(base, keys, minutes):
    rows = []
    groups = base.groupby(keys, sort=True) if keys else [((), base)]
    for k, g in groups:
        k = k if isinstance(k, tuple) else (k,)
        row = dict(zip(keys, k))
        row["входящих"] = len(g)
        row["разных номеров"] = g["p9"].nunique()
        for m in minutes:
            x = int((g["gap_min"] <= m).sum())
            row[f"исходящий за {m} мин"] = f"{x} ({100 * x / len(g):.0f}%)"
        x = int(g["same_day"].sum())
        row["исходящий в тот же день раньше"] = f"{x} ({100 * x / len(g):.0f}%)"
        rows.append(row)
    return pd.DataFrame(rows)


def dst_stats(a, cfg, R, src, extra):
    lo, hi = R["lo"], R["hi"]
    dsts = sorted({str(it["call"]["dst"]) for it in R["items"] if it.get("call") is not None} | set(a.stat_dst))
    base = R["r_in"][(R["r_in"]["ts"] >= lo) & (R["r_in"]["ts"] < hi) & R["r_in"]["dst"].astype(str).isin(dsts)].copy()
    base["dst_s"] = base["dst"].astype(str)
    outs = {p: g["ts"].sort_values().reset_index(drop=True) for p, g in R["r_out"][R["r_out"]["p9"] != ""].groupby("p9")}
    gaps, same = [], []
    for p, t in zip(base["p9"], base["ts"]):
        s = outs.get(p)
        k = int(s.searchsorted(t)) if s is not None else 0
        if k:
            prev = s.iloc[k - 1]
            gaps.append((t - prev).total_seconds() / 60)
            same.append(local_day(prev) == local_day(t))
        else:
            gaps.append(float("inf"))
            same.append(False)
    base["gap_min"], base["same_day"] = gaps, same
    pre = a.utm_prefix.lower()
    base["метка"] = [f"{a.utm_prefix}*" if str(c).lower().startswith(pre) else ("другая метка" if (c or s) else "без метки")
                     for c, s in zip(base["utm_campaign"], base["utm_source"])]
    base["пул"] = ["с пулом" if x else "без пула" for x in base["pool_name"]]
    base["набранный номер"] = base["dst_s"]
    out_ex = extra[extra["call_type"] == "out"]
    cli = out_ex["caller_number"].astype(str).value_counts().to_dict()
    base["номер, с которого мы звоним"] = ["да" if d in cli else "нет" for d in base["dst_s"]]
    first_pool = {}
    for d in dsts:
        x = R["r_in"][(R["r_in"]["dst"].astype(str) == d) & (R["r_in"]["pool_name"] != "") & (R["r_in"]["ts"] >= lo)]
        first_pool[d] = dm(x["ts"].min(), "%d.%m %H:%M") if len(x) else "-"
    # client_id у разных звонящих
    ex_in = extra[(extra["call_type"] == "in") & extra["dst"].astype(str).isin(dsts) & (extra["client_id"].astype(str) != "")].copy()
    ex_in["p9c"] = ex_in["caller"].map(l9)
    n_by = ex_in.groupby("client_id")["p9c"].nunique()
    ex_all = extra[(extra["call_type"] == "in") & (extra["client_id"].astype(str) != "")].copy()
    ex_all["p9c"] = ex_all["caller"].map(l9)
    cid_callers = ex_all.groupby("client_id")["p9c"].nunique().to_dict()
    ex_in["общий"] = ex_in["client_id"].map(n_by) > 1
    ex_in["метка"] = [f"{a.utm_prefix}*" if str(c).lower().startswith(pre) else "не " + f"{a.utm_prefix}*" for c in ex_in["utm_campaign"].fillna("")]
    ex_in["набранный номер"] = ex_in["dst"].astype(str)
    cid_tab = []
    for (d, lab), g in ex_in.groupby(["набранный номер", "метка"]):
        cid_tab.append({"набранный номер": d, "метка": lab, "входящих с client_id": len(g), "разных client_id": g["client_id"].nunique(),
                        "client_id, которые есть у 2+ разных телефонов": g[g["общий"]]["client_id"].nunique(),
                        "звонков под такими client_id": int(g["общий"].sum())})
    worst = []
    for cid in n_by[n_by > 1].sort_values(ascending=False).index[:3]:
        g = ex_in[ex_in["client_id"] == cid].sort_values("calldate")
        worst.append((cid, [f"{str(r.calldate)[8:10]}.{str(r.calldate)[5:7]} {str(r.calldate)[11:19]} {mask(r.p9c)} на {r.dst}, {r.utm_campaign or '-'}, пул {r.pool_name or '-'}"
                            for r in g.itertuples()]))
    return {"base": base, "dsts": dsts, "cli": cli, "first_pool": first_pool, "cid_tab": pd.DataFrame(cid_tab), "cid_callers": cid_callers,
            "cid_worst": worst, "offsets": Counter(f"{t}: {str(d)[19:]}" for t, d in zip(extra["call_type"], extra["calldate"]))}


def crm_origin_check(cfg, R, src, a, phones):
    """Есть ли в CRM строки-звонки, которые соответствуют только нашему исходящему (тогда исходящий мог бы стать «первым обращением»)."""
    sheet = src["sheet"]
    rows = sheet[(sheet["type"] == "звонок") & sheet["site"].isin(cfg["sites"]) & (sheet["p9"] != "")]
    inc = {p: g["ts"] for p, g in src["ringo"][src["ringo"]["call_type"] == "in"].groupby("p9")}
    outs = {p: g["ts"] for p, g in R["r_out"].groupby("p9")}

    def kind(p, t):
        if p in inc and ((inc[p] - t).abs() <= SAME_CALL).any():
            return "есть входящий в Ringostat (±2 мин)"
        if p in outs and ((outs[p] - t).abs() <= SAME_CALL).any():
            return "рядом только наш исходящий"
        return "звонка рядом в Ringostat нет"
    mine = {l9(x["phone"]) for x in phones}
    out = []
    for title, sub in ((f"строки номеров списка, вся история", rows[rows["p9"].isin(mine)]),
                       (f"все номера, {a.date_from} - {a.date_to}", rows[(rows["ts"] >= R["lo"]) & (rows["ts"] < R["hi"])])):
        c = Counter(kind(p, t) for p, t in zip(sub["p9"], sub["ts"]))
        out.append({"срез": title, "строк-звонков CRM": len(sub), **{k: c.get(k, 0) for k in
                    ("есть входящий в Ringostat (±2 мин)", "рядом только наш исходящий", "звонка рядом в Ringostat нет")}})
    odd = rows[(rows["ts"] >= R["lo"]) & (rows["ts"] < R["hi"])]
    odd = [f"{dm(r.ts, '%d.%m %H:%M:%S')} {mask(r.phone)} лист {r.site} «{r.src}»" for r in odd.itertuples()
           if kind(r.p9, r.ts) == "рядом только наш исходящий"]
    return pd.DataFrame(out), odd


def src_line(fn):
    f = Path(inspect.getsourcefile(fn))
    lines, start = inspect.getsourcelines(fn)
    return f"D:\\GitHub\\work-rb\\Скрипты\\{f.name}:{start}-{start + len(lines) - 1}"


# ------------------------------------------------------------------ вывод
def write_outputs(a, cfg, R, S, origin, src, extra, out_dir, db_count):
    items, main_site, D, OL = R["items"], R["main_site"], R["D"], R["OL"]
    stem = out_dir / f"numlist_{a.name}"
    short = a.comment_style == "short"
    texts = {it["ph"]["id"]: short_comment(it, a, main_site) if short else comment_text(it, a, cfg, main_site) for it in items}
    skip = {x.strip() for x in a.skip_ids.split(",") if x.strip()}
    redo = {x.strip() for x in a.redo_ids.split(",") if x.strip()}
    if "all" in redo:
        redo = {it["ph"]["id"] for it in items}
    todo = [it for it in items if it["ph"]["id"] not in skip and (it["ph"]["id"] in redo or not str(it["ph"]["comment"]).strip())]
    export_day = str(local_day(src["loaded_at"]))
    if a.attribution:
        for it in items:
            it["attr"] = attribution(it, a, cfg, src, main_site, export_day)
    out_header = (f"Исходящий и входящий {a.channel_label} (время)" if short
                  else f"Исходящий до {a.channel_label} (время, длительность, интервал)")
    extra_cols = {it["ph"]["id"]: (short_col_first(it, main_site), short_col_out(it, a), short_reason(it, a)) if short
                  else (col_first(it, main_site), col_out(it), it["reason"]) for it in todo}
    cols = [a.id_header, a.phone_header, a.comment_header, f"Есть в {a.db_label}", "Первое обращение", out_header, "Причина"]
    if a.attribution:
        cols += attribution_headers(a)
    attr_values = lambda it: [it["attr"]["sale"], it["attr"]["attr"], it["attr"]["why"]] if a.attribution else []
    with open(f"{stem}_комментарии.tsv", "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter="\t")
        w.writerow(cols)
        for it in todo:
            w.writerow([it["ph"]["id"], it["ph"]["phone"], texts[it["ph"]["id"]], "да" if it["db"] else "нет", *extra_cols[it["ph"]["id"]],
                        *attr_values(it)])
    now = src["loaded_at"]
    T = [f"# Тексты комментариев (черновик скрипта, данные {now:%d.%m.%Y %H:%M} Варшава)", ""]
    for it in todo:
        first_c, out_c, reason_c = extra_cols[it["ph"]["id"]]
        T += [f"## №{it['ph']['id']} ({mask(it['ph']['phone'])})", "", texts[it["ph"]["id"]].replace("\n", "  \n"), "",
              f"- Есть в {a.db_label}: {'да' if it['db'] else 'нет'}", f"- Первое обращение: {first_c}",
              f"- {out_header}: {out_c}", f"- Причина: {reason_c}", ""]
    Path(f"{stem}_тексты.md").write_text("\n".join(T), encoding="utf-8")

    # --- CSV по номерам
    num_rows = []
    for it in items:
        c, lo_ = it.get("call"), it.get("last_out")
        lad = it.get("ladder")
        row = {"№": it["ph"]["id"], "телефон": it["ph"]["phone"], f"есть в {a.db_label}": "да" if it["db"] else "нет",
               "заказов": len(it["orders"]), "заказы": " | ".join(order_text(o, main_site, a.tol_call_min) for o in it["orders"]),
               "обращение с меткой": dm(it["t"], "%Y-%m-%d %H:%M:%S") if it["yt"] else "", "кампания": it.get("camp", ""),
               "связанный заказ (дата)": it["linked"]["info"]["created"] if it.get("linked") else "",
               "продажи периода": ", ".join(i["sale"] for i in period_sales(it, a)[0]),
               "первое обращение": col_first(it, main_site) if it["yt"] else "",
               "старое правило (код client_like_daily): звонок первый": ("да" if it.get("old_code_first") else "нет") if it["yt"] else "",
               "лестница заявок (код our_leads)": ("новое" if lad["new"] else lad["reason"]) if lad is not None else "в лестнице нет",
               "продажи, источник по коду sales_with_source": " | ".join(f"{s['sale_date']}: {s['src2']} (первая строка {dm(s['first_ts'], '%d.%m.%Y %H:%M')} {s['first_src']})" for s in it.get("sales_rule", [])),
               "обращений CRM внутри окна до метки": len(it.get("inside", [])), "причина": it["reason"],
               "набранный номер (dst)": c["dst"] if c is not None else "", "статус входящего": c["disposition"] if c is not None else "",
               "billsec входящего": num(c["billsec"]) if c is not None else "", "duration входящего": num(c["duration"]) if c is not None else "",
               "uniqueid входящего": it.get("uid", ""),
               "последний исходящий до": dm(lo_["ts"], "%Y-%m-%d %H:%M:%S") if lo_ is not None else "",
               "исходящий billsec": num(lo_["billsec"]) if lo_ is not None else "", "исходящий duration": num(lo_["duration"]) if lo_ is not None else "",
               "исходящий статус": lo_["disposition"] if lo_ is not None else "", "кто звонил": lo_["caller"] if lo_ is not None else "",
               "uniqueid исходящего": lo_["uniqueid"] if lo_ is not None else "",
               "интервал от начала исходящего, с": round(it["gap_start"]) if lo_ is not None else "",
               "интервал от конца исходящего, с": round(it["gap_end"]) if lo_ is not None else "",
               "исходящий в тот же день": ("да" if len(it.get("same_day_out", [])) else "нет") if it["yt"] else "",
               "client_id входящего: у скольких телефонов за период": ""}
        if a.attribution:
            row.update(dict(zip(attribution_headers(a), attr_values(it))))
            row["правило колонки «Относим»"] = it["attr"]["rule"]
        ex = extra[extra["uniqueid"].astype(str) == it.get("uid", "-")]
        if len(ex) and str(ex.iloc[0]["client_id"]) not in ("", "nan", "None"):
            row["client_id входящего: у скольких телефонов за период"] = S["cid_callers"].get(ex.iloc[0]["client_id"], "")
        it["cid_n"] = row["client_id входящего: у скольких телефонов за период"]
        num_rows.append(row)
    pd.DataFrame(num_rows).to_csv(f"{stem}_номера.csv", index=False, encoding="utf-8-sig", sep=";")

    # --- все звонки и строки CRM
    log = []
    for it in items:
        for r in it["all_calls"].itertuples():
            log.append({"№": it["ph"]["id"], "источник": "Ringostat", "время (Варшава)": dm(r.ts, "%Y-%m-%d %H:%M:%S"),
                        "тип": {"in": "входящий", "out": "исходящий наш"}.get(r.call_type, r.call_type) + (" (плечо переадресации)" if r.Index in R["legs"] else ""),
                        "caller": r.caller, "dst": r.dst, "статус": r.disposition, "billsec": r.billsec, "duration": r.duration,
                        "метка": f"{r.utm_source} {r.utm_campaign}".strip(), "пул": r.pool_name, "заказ": "", "причина/тег": "", "uniqueid": r.uniqueid})
        for r in pd.concat([it["crm"], it["crm_other"]]).itertuples():
            log.append({"№": it["ph"]["id"], "источник": f"CRM {r.site}", "время (Варшава)": dm(r.ts, "%Y-%m-%d %H:%M:%S"), "тип": r.type, "caller": "",
                        "dst": "", "статус": r.status, "billsec": "", "duration": "", "метка": f"{r.src} {r.utm_campaign}".strip(), "пул": "",
                        "заказ": r.order, "причина/тег": r.reason, "uniqueid": "", "дата заказа": r.order_date, "дата продажи": r.sale_date,
                        "дата отмены": r.cancel_date})
    L_df = pd.DataFrame(log).sort_values(["№", "время (Варшава)"], key=lambda s: s.map(lambda v: v.zfill(3)) if s.name == "№" else s)
    L_df.to_csv(f"{stem}_звонки.csv", index=False, encoding="utf-8-sig", sep=";")

    # --- пары: все поля API
    pairs = []
    for it in items:
        if it["yt"] is None or it.get("call") is None or not len(it["same_day_out"]):
            continue
        o = extra[extra["uniqueid"].astype(str) == str(it["last_out"]["uniqueid"])]
        i = extra[extra["uniqueid"].astype(str) == it["uid"]]
        if len(o) and len(i):
            pairs.append((it, o.iloc[0].to_dict(), i.iloc[0].to_dict()))
    pd.DataFrame([{"№": it["ph"]["id"], "плечо": side, **rec} for it, o, i in pairs for side, rec in (("исходящий", o), ("входящий", i))]
                 ).to_csv(f"{stem}_пары_поля.csv", index=False, encoding="utf-8-sig", sep=";")

    # --- карточки
    L = []
    say = L.append
    say("---\nstatus: данные (формируется скриптом phone_list_dashboard_check.py, при повторном запуске перезаписывается)")
    say(f"updated: {now:%Y-%m-%d}\n---\n")
    say(f"# Сверка списка номеров с листом «{a.db_label}»: {a.client}, метка `{a.utm_prefix}*`, {a.date_from} - {a.date_to}")
    say(f"\nДанные выгружены {now:%d.%m.%Y %H:%M} (Варшава). Номеров в списке: {len(items)}; строк с телефоном на листе дашборда: {db_count}. "
        f"Последняя строка CRM: {dm(src['sheet']['ts'].max(), '%d.%m.%Y %H:%M')}; последний звонок Ringostat: {dm(src['ringo']['ts'].max(), '%d.%m.%Y %H:%M')}.")
    for k, v in src["errors"].items():
        say(f"- НЕ ПРОЧИТАН источник {k}: {v}")
    say("\n## 0. Правила учёта (из кода)")
    say(f"- Новый учёт, продажи (режим «Наш»): `{src_line(D.sales_with_source)}` - окно {a.window_days} дней НАЗАД ОТ ПЕРВОЙ СТРОКИ ЗАКАЗА в CRM; история номера - строки обоих сайтов ProfiMet; "
        "источник продажи = «Источник» самой ранней строки в этом окне. Исходящие не участвуют: берутся только строки CRM.")
    say(f"- Новый учёт, заявки (режим «Наш»): `{src_line(OL.our_leads)}` - лестница {a.window_days} календарных дней от ПОСЛЕДНЕГО ЗАСЧИТАННОГО обращения; звонки - только входящие Ringostat "
        f"категорий {OL.TRACKED}, формы - только основного сайта. Звонки без метки, на номер сайта и маркетплейсы в лестницу не входят (категория Other, `categorize_source`).")
    say(f"- Старый учёт, конверсии «как у клиента»: `{src_line(D.client_like_daily)}` - первый входящий звонок номера с {a.history_from} среди категорий {R['tracked_cats']}.")
    say(f"- Старый учёт, заказы «как у клиента»: `{src_line(D.client_scheme_orders)}` - вся история номера в CRM (оба сайта).")
    say("\n## 1. Сводка по номерам")
    tab = []
    for it in items:
        c = it.get("call")
        tab.append({"№": it["ph"]["id"], "номер": mask(it["ph"]["phone"]), a.db_label: "да" if it["db"] else "нет",
                    "обращение с меткой": dm(it["t"], "%d.%m %H:%M:%S") if it["yt"] else "-", "dst": c["dst"] if c is not None else "-",
                    "входящий (статус, разговор/всего с)": f"{c['disposition']} {num(c['billsec'])}/{num(c['duration'])}" if c is not None else "-",
                    "наш исходящий в тот же день до него": (f"{dm(it['last_out']['ts'], '%H:%M:%S')} {it['last_out']['disposition']} {num(it['last_out']['billsec'])}/{num(it['last_out']['duration'])} с; "
                                                            f"от начала {dur_text(it['gap_start'])}, от конца {dur_text(max(it['gap_end'], 0))}") if it["yt"] and len(it["same_day_out"]) else "нет",
                    "продажи периода": ", ".join(iso_dm(i["sale"]) for i in period_sales(it, a)[0]) or "-",
                    "лестница заявок": ("новое" if it["ladder"]["new"] else "повтор") if it.get("ladder") is not None else "-",
                    "телефонов у client_id": it.get("cid_n", ""), "причина": it["reason"]})
    say(md_table(pd.DataFrame(tab)))
    have = [it for it in items if it["yt"] is not None]
    same = [it for it in have if len(it["same_day_out"])]
    say(f"\nИз {len(have)} номеров с обращением по метке наш исходящий в тот же день ДО него был у {len(same)}.")
    if same:
        gs = sorted(it["gap_start"] for it in same)
        ge = sorted(it["gap_end"] for it in same)
        du = sorted(num(it["last_out"]["duration"]) for it in same)
        bs = sorted(num(it["last_out"]["billsec"]) for it in same)
        med = lambda v: float(pd.Series(v).median())
        say(f"- от начала исходящего до начала входящего: {dur_text(gs[0])} - {dur_text(gs[-1])}, медиана {dur_text(med(gs))}")
        say(f"- от конца исходящего до начала входящего: {dur_text(ge[0]) if ge[0] >= 0 else 'отрицательный (наложение)'} - {dur_text(ge[-1])}, медиана {dur_text(max(med(ge), 0))}; наложений: {sum(x < 0 for x in ge)}")
        say(f"- длительность исходящего (duration): {du[0]} - {du[-1]} с, медиана {med(du):.0f} с; разговор (billsec): {bs[0]} - {bs[-1]} с, медиана {med(bs):.0f} с")
        say(f"- статусы исходящих: {dict(Counter(it['last_out']['disposition'] for it in same))}")
        say(f"- интервал от начала: до 5 мин {sum(x <= 300 for x in gs)}, до 30 мин {sum(x <= 1800 for x in gs)}, до 60 мин {sum(x <= 3600 for x in gs)}, больше {sum(x > 3600 for x in gs)}")
        say(f"- набранный номер входящих у этих номеров: {dict(Counter(str(it['call']['dst']) for it in same if it['call'] is not None))}")
    rest = [it for it in have if not len(it["same_day_out"])]
    if rest:
        say("- без исходящего в тот день: " + "; ".join(f"№{it['ph']['id']} (dst {it['call']['dst'] if it['call'] is not None else '-'})" for it in rest))
    say(f"\nПричины: {dict(Counter(it['reason_code'] for it in items))}")
    say("\n## 2. Какое простое правило совпадает с листом дашборда (проверка гипотезы, не правило клиента)")
    say(md_table(pd.DataFrame(rule_fit(items))))
    say("\n## 3. Часовой пояс и порядок")
    say(f"Смещение в `calldate` по направлениям ({a.date_from} - {a.date_to}): {dict(S['offsets'])}. Обе стороны разбираются как UTC и переводятся в Варшаву.")
    say("\n## 4. Есть ли в CRM строки от наших исходящих")
    say(md_table(origin[0]))
    if origin[1]:
        say("\nСтроки периода, рядом с которыми только наш исходящий: " + "; ".join(origin[1]) + ".")
    if a.date_header:
        bad = [f"№{it['ph']['id']}: в списке {it['ph']['raw'].get(a.date_header, '')}, по данным {dm(it['t']) if it['yt'] else '-'}" for it in items
               if str(it["ph"]["raw"].get(a.date_header, "")).strip() != (dm(it["t"]) if it["yt"] else "")]
        say(f"\nСверка даты обращения с колонкой списка «{a.date_header}»: расхождений {len(bad)}" + (": " + "; ".join(bad) if bad else "") + ".")
    say("\n## 5. С какого номера мы звоним и что приходит на набранные номера")
    say(f"`caller_number` у исходящих за период: {S['cli']}.")
    say(f"Набранные номера в статистике: {', '.join(S['dsts'])}. Первый входящий с пулом за период по каждому: {S['first_pool']}.")
    say("\nВсе входящие периода на эти номера (без плеч переадресации). «За N мин» - от начала нашего исходящего на этот же номер до начала входящего.")
    b = S["base"]
    say("\nПо меткам, все номера вместе:\n")
    say(md_table(share_table(b, ["метка"], a.pair_minutes)))
    say("\nНомер, с которого мы звоним, против остальных:\n")
    say(md_table(share_table(b, ["номер, с которого мы звоним", "метка"], a.pair_minutes)))
    say("\nПо набранным номерам и меткам:\n")
    say(md_table(share_table(b, ["набранный номер", "метка"], a.pair_minutes)))
    say("\nНомер, с которого мы звоним: с пулом и без пула:\n")
    say(md_table(share_table(b[b["номер, с которого мы звоним"] == "да"], ["пул", "метка"], a.pair_minutes)))
    first = b.sort_values("ts").drop_duplicates("p9")
    say("\nТолько первый входящий каждого телефона за период (повторы не раздувают доли):\n")
    say(md_table(share_table(first, ["номер, с которого мы звоним", "метка"], a.pair_minutes)))
    other = b[b["метка"] == "другая метка"]
    say(f"\nЧто входит в «другая метка» (топ): {other['utm_campaign'].where(other['utm_campaign'] != '', other['utm_source']).value_counts().head(10).to_dict()}")
    say("\n## 6. client_id у входящих: один визит у разных телефонов")
    say("`client_id` - идентификатор браузера, который Ringostat приписал звонку. Один и тот же на разных телефонах значит, что визит приписан не по самому звонящему "
        "(либо один человек звонил с разных телефонов).\n")
    say(md_table(S["cid_tab"]) if len(S["cid_tab"]) else "(client_id нет)")
    for cid, lines in S["cid_worst"]:
        say(f"\n- `{str(cid)[:8]}`: " + " || ".join(lines))
    say(f"\n## 7. Поля API у пар «наш исходящий - входящий с меткой» (первые {a.sample_pairs} по порядку номеров; все пары - в `{stem.name}_пары_поля.csv`)")
    say(f"Запрошенные поля ({len(API_FIELDS.split(','))}): `{API_FIELDS}`.")
    filled = lambda v: str(v) not in ("", "nan", "None")
    if pairs:
        fill = []
        for f in API_FIELDS.split(","):
            fill.append({"поле": f, "заполнено у исходящих (все пары)": f"{sum(filled(o.get(f, '')) for _, o, _ in pairs)} из {len(pairs)}",
                         "заполнено у входящих": f"{sum(filled(i.get(f, '')) for _, _, i in pairs)} из {len(pairs)}"})
        say("")
        say(md_table(pd.DataFrame(fill)))

    def red(k, v):
        if not filled(v):
            return ""
        v = str(v)
        if k in ("caller", "dst", "connected_with"):
            return v if l9(v) not in {it["p9"] for it in items} else mask(v)
        if k in ("landing", "last_page"):
            return v.split("?")[0] + ("?…" + ",".join(sorted(set(re.findall(r"[?&]([a-z_]+)=", v)))) if "?" in v else "")
        return v
    for it, o, i in pairs[:a.sample_pairs]:
        say(f"\n### №{it['ph']['id']} ({mask(it['ph']['phone'])})\n")
        say(md_table(pd.DataFrame([{"поле": f, "наш исходящий": red(f, o.get(f, "")), "входящий с меткой": red(f, i.get(f, ""))}
                                   for f in PAIR_SHOW if filled(o.get(f, "")) or filled(i.get(f, ""))])))
    if a.attribution:
        L += attribution_report(a, items, export_day, dm(src["sheet"]["ts"].max(), "%d.%m.%Y %H:%M"))
    say("\n## 8. Карточки номеров")
    for it in items:
        say(f"\n### №{it['ph']['id']} ({mask(it['ph']['phone'])})")
        if str(it["ph"]["comment"]).strip():
            say("\nКомментарий в таблице уже есть:\n\n> " + str(it["ph"]["comment"]).replace("\n", "\n> "))
            say("\nЧто получается по данным:\n")
        else:
            say("")
        say(texts[it["ph"]["id"]].replace("\n", "  \n"))
        if it["db"]:
            say(f"\nСтроки на листе «{a.db_label}»: " + " || ".join(", ".join(f"{k}={' '.join(str(v).split())}" for k, v in r.items() if k not in ("_row", a.db_phone_header) and v) for r in it["db"]))
        if len(it["crm"]) or len(it["crm_other"]):
            say("\nСтроки CRM (все листы):\n")
            say(md_table(pd.DataFrame([{"время": dm(r.ts, "%d.%m.%Y %H:%M:%S"), "лист": r.site, "тип": r.type, "Источник": r.src, "utm_campaign": r.utm_campaign,
                                        "заказ": str(r.order)[:8], "статус на момент": r.status, "дата заказа": r.order_date[:10], "продажа": r.sale_date,
                                        "отмена": r.cancel_date, "Причина": " ".join(str(r.reason).split())}
                                       for r in pd.concat([it["crm"], it["crm_other"]]).sort_values("ts").itertuples()])))
        calls = it["all_calls"]
        if len(calls):
            say(f"\nRingostat, звонки номера с {a.history_from} (оба направления){' - показаны последние 25, все в CSV' if (calls['ts'] >= pd.Timestamp(a.history_from, tz='UTC')).sum() > 25 else ''}:\n")
            shown = calls[calls["ts"] >= pd.Timestamp(a.history_from, tz="UTC")]
            early = calls[calls["ts"] < pd.Timestamp(a.history_from, tz="UTC")]
            if len(early):
                say(f"(раньше {a.history_from} ещё звонков: {len(early)}, из них входящих {int((early['call_type'] == 'in').sum())})\n")
            say(md_table(pd.DataFrame([{"время": dm(r.ts, "%d.%m.%Y %H:%M:%S"),
                                        "направление": {"in": "входящий", "out": "НАШ исходящий"}.get(r.call_type, r.call_type) + (" (плечо)" if r.Index in R["legs"] else ""),
                                        "dst": mask(r.dst) if r.call_type == "out" else r.dst, "кто": re.sub(r'["<>].*?>|"', "", str(r.caller)).strip() if r.call_type == "out" else "клиент",
                                        "статус": r.disposition, "billsec": num(r.billsec), "duration": num(r.duration),
                                        "метка": r.utm_campaign or r.utm_source, "пул": r.pool_name, "тот день": "да" if it["yt"] and local_day(r.ts) == local_day(it["t"]) else "",
                                        "uniqueid": r.uniqueid} for r in shown.tail(25).itertuples()])))
    Path(f"{stem}_карточки.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    ignore = out_dir / ".gitignore"
    have_ig = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    if "numlist_*" not in have_ig:
        ignore.write_text("".join(x + "\n" for x in have_ig + ["numlist_*"]), encoding="utf-8")
    # консоль: без телефонов
    print("\n".join(L[:L.index("\n## 8. Карточки номеров")]))
    print(f"\nТекстов для записи: {len(todo)} (пропущены №: {', '.join(it['ph']['id'] for it in items if it not in todo) or '-'}).")
    for suf in ("_карточки.md", "_тексты.md", "_комментарии.tsv", "_номера.csv", "_звонки.csv", "_пары_поля.csv"):
        print("Файл:", Path(f"{stem}{suf}").resolve())


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Список номеров против листа дашборда: CRM, Ringostat, правила учёта, наши исходящие. Только чтение.")
    ap.add_argument("--client", default="ProfiMet", choices=list(CLIENTS))
    ap.add_argument("--phones-sheet-id", help="id Google-таблицы со списком номеров")
    ap.add_argument("--phones-tab", help="лист со списком")
    ap.add_argument("--phones-file", help="вместо таблицы: CSV/TSV с колонками номера и id либо по номеру в строке")
    ap.add_argument("--phone-header", default=None, help="название колонки с номером (по умолчанию «Номер», с --history «Телефон»)")
    ap.add_argument("--id-header", default="№", help="название колонки с порядковым номером")
    ap.add_argument("--comment-header", default="Комментарий", help="колонка комментария: строки с непустым не получают нового текста")
    ap.add_argument("--date-header", default=None, help="колонка списка с датой обращения ДД.ММ: сверить с найденной")
    ap.add_argument("--db-sheet-id", help="id таблицы дашборда (по умолчанию та же)")
    ap.add_argument("--db-tab", default="db")
    ap.add_argument("--db-file", help="вместо листа дашборда: CSV/TSV")
    ap.add_argument("--db-phone-header", default="Телефон")
    ap.add_argument("--db-label", default=None, help="как называть дашборд в колонках (по умолчанию --db-tab)")
    ap.add_argument("--channel-label", default="YT", help="короткое имя канала в названии колонки про исходящий")
    ap.add_argument("--utm-prefix", help="префикс utm_campaign, например yt_ (обязателен без --history)")
    ap.add_argument("--from", dest="date_from", help="начало периода обращений с меткой ГГГГ-ММ-ДД (обязательно без --history)")
    ap.add_argument("--to", dest="date_to", help="конец периода ГГГГ-ММ-ДД включительно (обязательно без --history)")
    ap.add_argument("--window-days", type=int, default=60, help="окно нового учёта")
    ap.add_argument("--history-from", default=None, help="начало истории старого учёта (2025-08-01); с --history - с какой даты читать источники (2024-01-01)")
    ap.add_argument("--history", action="store_true", help="только хронология по номерам: оба Ringostat, все листы CRM, формы (phone_history.py)")
    ap.add_argument("--touch-header", default="Первое касание", help="--history: колонка списка с временем спорного касания ДД.ММ.ГГГГ ЧЧ:ММ")
    ap.add_argument("--order-header", default="Заказ в дашборде", help="--history: колонка списка с номером заказа (первое слово)")
    ap.add_argument("--fwd-min", type=float, default=3, help="--history: допуск пары «звонок EA - нога переадресации в ProfiMet», минут")
    ap.add_argument("--max-rows", type=int, default=22, help="--history: строк таблицы на номер в md (всё остальное - в CSV)")
    ap.add_argument("--skip-ids", default="", help="id через запятую: не готовить им текст (их комментарии не трогать)")
    ap.add_argument("--redo-ids", default="", help="id через запятую или all: готовить текст и при непустом комментарии (для замены своих "
                    "прошлых текстов; защита ручных правок - в gsheet_fill_empty_cells.py --replace-from)")
    ap.add_argument("--attribution", action="store_true", help="добавить три колонки: «Продажа после обращения <канал>», "
                    "«Относим к <канал>», «Почему» (канал - --channel-name, окно - --window-days)")
    ap.add_argument("--comment-style", choices=["short", "full"], default="short",
                    help="short - без длительностей и статусов звонков (по умолчанию), full - прежний подробный текст")
    ap.add_argument("--channel-name", default="YouTube", help="название канала в коротком тексте, как источник в дашборде")
    ap.add_argument("--stat-dst", nargs="*", default=[], help="добавить набранные номера в статистику долей")
    ap.add_argument("--pair-minutes", nargs="*", type=int, default=[5, 30, 60])
    ap.add_argument("--sample-pairs", type=int, default=5, help="сколько пар показать со всеми полями API в карточках")
    ap.add_argument("--tol-call-min", type=float, default=10)
    ap.add_argument("--tol-form-min", type=float, default=30)
    ap.add_argument("--no-supabase", action="store_true")
    ap.add_argument("--no-tilda", action="store_true")
    ap.add_argument("--sheet-id", default=None, help="id выгрузки CRM (по умолчанию из настроек клиента)")
    ap.add_argument("--out-dir", default=None, help="папка вывода (по умолчанию Клиенты/<Имя>/Статистика)")
    ap.add_argument("--name", default="list", help="часть имени файлов numlist_<name>_*")
    ap.add_argument("--cache", default=None, help="pickle выгрузок для повторных прогонов (содержит телефоны, держать вне вики)")
    a = ap.parse_args()
    if not a.phones_file and not (a.phones_sheet_id and a.phones_tab):
        ap.error("нужен список: --phones-sheet-id и --phones-tab или --phones-file")
    a.phone_header = a.phone_header or ("Телефон" if a.history else "Номер")
    a.history_from = a.history_from or ("2024-01-01" if a.history else "2025-08-01")
    if a.history:
        import phone_history
        out_dir = Path(a.out_dir) if a.out_dir else client_stats_dir(CLIENTS[a.client]["folder"])
        out_dir.mkdir(parents=True, exist_ok=True)
        phone_history.run(a, read_phones(a), API_FIELDS, out_dir)
        return
    missing = [flag for flag, v in (("--utm-prefix", a.utm_prefix), ("--from", a.date_from), ("--to", a.date_to)) if v is None]
    if missing:
        ap.error("the following arguments are required: " + ", ".join(missing))
    if not a.db_file and not (a.db_sheet_id or a.phones_sheet_id):
        ap.error("нужен дашборд: --db-sheet-id или --db-file")
    a.db_label = a.db_label or a.db_tab
    a.no_ga4 = True     # GA4 не нужен: в нём нет телефонов
    cfg = dict(CLIENTS[a.client])
    out_dir = Path(a.out_dir) if a.out_dir else client_stats_dir(cfg["folder"])
    out_dir.mkdir(parents=True, exist_ok=True)

    phones = read_phones(a)
    db, db_count = read_dashboard(a)
    if a.cache and Path(a.cache).exists():
        with open(a.cache, "rb") as fh:
            src, extra = pickle.load(fh)
    else:
        from profimet_ringostat_full_export import fetch
        src = load_sources(a, cfg)
        extra = fetch(a.date_from, fields=API_FIELDS, d1=a.date_to).fillna("")
        if a.cache:
            with open(a.cache, "wb") as fh:
                pickle.dump((src, extra), fh)
    R = analyse(a, cfg, src, extra, phones, db)
    S = dst_stats(a, cfg, R, src, extra)
    origin = crm_origin_check(cfg, R, src, a, phones)
    write_outputs(a, cfg, R, S, origin, src, extra, out_dir, db_count)


if __name__ == "__main__":
    main()
