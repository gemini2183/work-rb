#!/usr/bin/env python
# coding: utf-8
"""Продажи из дашборда клиента (xlsx) против выгрузки CRM, по источникам — ТОЛЬКО ЧТЕНИЕ (2026-12-07).

Зачем: найти неучтённые продажи — в выгрузке CRM есть и по нашей методике относятся к нашей рекламе, а в дашборде клиента
(а) записаны на другой источник, (б) стоят на другом листе, (в) их нет нигде.

Что делает:
  1. Читает ВСЕ листы xlsx клиента (колонки «Дата», «Заказ», «Источник», «Телефон», «Кол-во»; находит строку заголовков по именам).
  2. Читает ВСЕ листы выгрузки CRM (Google-таблица продаж, только чтение) и звонки Ringostat.
  3. Берёт заказы с «Датой продажи» в периоде --from…--to; отменённые после продажи — отдельно.
  4. Источник каждого заказа двумя вариантами:
       А — как в коде дашборда (profimet_sources_dashboard.sales_with_source): первое обращение номера за 60 дней до ПЕРВОЙ СТРОКИ ЗАКАЗА;
       Б — первое обращение номера в окне [дата продажи − 60 дней; конец дня продажи].
     Формы «Нет метки» в обоих проверяются apply_sales_form_check; вспомогательное участие — assist_sources (в счёт не входит).
     Боевую логику дашборда скрипт не меняет, только вызывает.
  5. Сопоставляет с файлом клиента: номер заказа, затем первые 8 символов, затем телефон (9 цифр) + дата заказа ±3 дня.
  6. Пишет Excel (сводка, неучтённые, все заказы, расхождения А и Б, есть у клиента — нет у нас, определения) и CSV всех заказов.
  7. С --extra-xlsx МЕТКА=путь (можно повторять) — другие файлы того же дашборда клиента: каждый заказ выгрузки CRM ищется в них по номеру
     заказа и отдельно по телефону под другим номером; добавляются колонки в «Все заказы»/«Неучтённые» и листы «Другие дашборды» и
     «Двойной учёт». Цифры основного сравнения от этого не меняются (дополнительные файлы в сопоставление основного не входят).
     С --orders номер,номер (или начало номера) печатает по этим заказам, где они стоят.

Режимы: только чтение; записи во внешние системы нет, ключи не печатаются. Пишет только файлы в --out.

Пример (из папки Скрипты; -I, потому что xlsx — файл из «Загрузок»):
    python -I sales_client_xlsx_reconcile.py --client ProfiMet --client-xlsx "D:/Загрузки/файл.xlsx" \
        --from 2026-11-01 [--to 2026-12-04] [--out ../Клиенты/ProfiMet/Работы/<дата>_сверка_продаж] [--cache путь.pkl] \
        [--extra-xlsx "МЕТКА=D:/Загрузки/другой.xlsx" --extra-xlsx "МЕТКА2=…"] [--orders 1234567890,abcd1234]

Клиент EkspertAgro (с 2026-12-07): отчёт «две таблицы» из sales_reconcile_report.py (в дашборде нет; есть, но реклама не указана), только
вариант Б, история первого обращения - лист Ekspertagro.pl, свой Ringostat, следы форм - его Supabase/Tilda/GA4. Пишет в --out 10_отчет.md,
10_отчет.html, Excel и CSV. Свой файл --cache (кэш ProfiMet не подходит). --orders - заказы, по которым показать, куда они попали.
    python -I sales_client_xlsx_reconcile.py --client EkspertAgro --client-xlsx "D:/Загрузки/Продажи_Ekspertagro.xlsx" --from 2026-11-01         --to 2026-12-05 --extra-xlsx "ProfiMet=D:/Загрузки/Продажи_Ноябрь_декабрь.xlsx" --extra-xlsx "SEO=D:/Загрузки/Продажи_SEO.xlsx"         --orders 16a679b9,8851864004

Ограничения: настроены ProfiMet (прежний отчёт, функции источников привязаны к его выгрузке) и EkspertAgro; количества товара в выгрузке CRM нет;
дата «Дата» в файле клиента считается датой заказа (скрипт печатает, сколько раз она совпала с «Датой заказа» CRM).
"""
import argparse
import pickle
import re
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # при запуске с -I папка скрипта не в sys.path

import openpyxl
import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import profimet_sources_dashboard as D
from _config import VAULT_ROOT
from profimet_our_leads import TEST_PHONES
from profimet_sales_vs_ringostat import SHEET_ID, load_sheet
from profimet_season_audit import fetch_ringostat_full
from ea_ringostat_vs_sheet import fetch_ringostat as fetch_ringostat_ea

W = D.W
WINDOW = D.WINDOW
AD = D.AD_SRC  # Google Ads, YouTube, Facebook
CLIENTS = {
    "ProfiMet": {"sheet_id": SHEET_ID, "main": D.SITE, "same_business": ["szklarniaprofimet.pl"], "other": ["Ekspertagro.pl"]},
    # "report": отчёт «две таблицы» (sales_reconcile_report.py), только вариант Б; боевые функции дашборда ProfiMet не применяются
    "EkspertAgro": {
        "sheet_id": SHEET_ID, "main": "Ekspertagro.pl", "same_business": [], "other": ["mocnaszklarnia.pl", "szklarniaprofimet.pl"],
        "report": True, "project": "EkspertAgro",
        "projects": {"Ekspertagro.pl": "EkspertAgro", "mocnaszklarnia.pl": "ProfiMet", "szklarniaprofimet.pl": "SEO"},
        "source_prefix": "Ekspertagro ", "ads": ("Google Ads", "Facebook"), "fb_cpc_only": True,
        "ringo": lambda: fetch_ringostat_ea("2025-08-01"),   # свой аккаунт Ringostat, ключ из конфига мониторинга (не печатается)
        "traces": {"client": "EkspertAgro", "tilda_client": "ExpertAgro", "ga4_key": D.GA4_KEY, "ga4_property": "514863743"},
    },
}
PHONE_DATE_TOL_DAYS = 3
BUCKETS = ["Google Ads", "YouTube", "Facebook", "Телефон", "Нет метки", "Google SEO и прочее", "Реклама другого сайта (не наша)", "Нет обращений в окне"]
G_SAME, G_OTHER, G_SHEET, G_NONE, G_EARLY = ("совпало по источнику", "у клиента другой источник", "на другом листе",
                                             "нет у клиента нигде", "вне периода по дате заказа")
MISSED = (G_OTHER, G_SHEET, G_NONE)


def p9(x):
    d = re.sub(r"\D", "", str(x or ""))
    return d[-9:] if len(d) >= 9 else ""


def bucket(src):
    s = str(src or "").strip()
    if not s:
        return "Нет метки"
    if s in BUCKETS:
        return s
    return "Google SEO и прочее"


# ------------------------------------------------------------------ файл клиента
def read_client_xlsx(path):
    """Все листы файла клиента. Возвращает (строки, описание листов)."""
    need = {"Дата": "date", "Заказ": "order", "Источник": "source", "Телефон": "phone", "Кол-во": "qty"}
    wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    rows, info = [], []
    opt = {"Площадка": "place", "UTM source": "utm_source", "UTM campaign": "utm_campaign"}  # есть не во всех файлах
    for ws in wb.worksheets:
        values = list(ws.iter_rows(values_only=True))
        head_i, head = None, None
        for i, r in enumerate(values[:10]):
            names = [str(c).strip() if c is not None else "" for c in r]
            if "Заказ" in names or "Телефон" in names:
                head_i, head = i, names
                break
        if head is None:
            info.append({"лист": ws.title, "колонки": "строка заголовков не найдена", "строк": len(values), "пропущен": True})
            continue
        n = 0
        for r in values[head_i + 1:]:
            rec = {need[h]: v for h, v in zip(head, r) if h in need}
            if not any(str(v).strip() for v in rec.values() if v is not None):
                continue
            n += 1
            more = {opt[h]: str(v or "").strip() for h, v in zip(head, r) if h in opt}
            ts = pd.to_datetime(rec.get("date"), errors="coerce")
            q = pd.to_numeric(rec.get("qty"), errors="coerce")
            rows.append({"sheet": ws.title, "ts": ts, "day": None if pd.isna(ts) else ts.date(),
                         "order": str(rec.get("order") or "").strip(), "source": str(rec.get("source") or "").strip(),
                         "phone": str(rec.get("phone") or "").strip(), "p9": p9(rec.get("phone")),
                         "qty": 1 if pd.isna(q) else int(q), "has_qty": not pd.isna(q), **{k: more.get(k, "") for k in opt.values()}})
        info.append({"лист": ws.title, "колонки": ", ".join(h for h in head if h), "строк": n, "пропущен": False,
                     "нет колонок": ", ".join(k for k in need if k not in head)})
    return pd.DataFrame(rows), info


def client_orders(rows):
    """Одна строка на заказ (штуки складываются, строки без номера остаются по одной)."""
    r = rows.copy()
    r["key"] = [o if o else f"без номера #{i}" for i, o in zip(r.index, r["order"])]
    return r.groupby("key", sort=False).agg(
        sheet=("sheet", lambda s: ", ".join(sorted(set(s)))), ts=("ts", "min"), day=("day", "min"), order=("order", "first"),
        source=("source", lambda s: " / ".join(sorted(set(x or "(пусто)" for x in s)))), phone=("phone", "first"), p9=("p9", "first"),
        qty=("qty", "sum"), lines=("order", "size"), place=("place", "first"), utm_source=("utm_source", "first"),
        utm_campaign=("utm_campaign", "first")).reset_index(drop=True)


# ------------------------------------------------------------------ заказы выгрузки CRM и их источник
def order_facts(sheet, site, order):
    g = sheet[(sheet["site"] == site) & (sheet["order"] == order)].sort_values("ts", kind="mergesort")
    sd = sorted(d[:10] for d in g["sale_date"] if d)
    cd = sorted(d[:10] for d in g["cancel_date"] if d)
    od = sorted(d[:10] for d in g["order_date"] if d)
    t0 = g.iloc[0]["ts"]
    return {"rows": g, "site": site, "order": order, "t0": t0, "phones": sorted(set(g["p9"]) - {""}), "phone": next((x for x in g["phone"] if x), ""),
            "sale_date": pd.Timestamp(sd[0]).date() if sd else None, "cancel_date": cd[-1] if cd else "",
            "cancelled": bool(sd and cd and cd[-1] >= sd[0]),
            "order_date": pd.Timestamp(od[0]).date() if od else t0.tz_convert(W).date(), "order_date_known": bool(od)}


def history_sites(cfg, site):
    """Сайты, в истории которых ищется первое обращение: для основного и SEO — как в коде дашборда; для чужого — ещё и сам этот сайт."""
    base = [cfg["main"]] + cfg["same_business"]
    return base if site in base else base + [site]


def first_contact(sheet, cfg, o, lo, hi):
    """Первое обращение номеров заказа в [lo; hi]. Строка выгрузки CRM или None."""
    h = sheet[sheet["site"].isin(history_sites(cfg, o["site"])) & sheet["p9"].isin(o["phones"]) & (sheet["ts"] >= lo) & (sheet["ts"] <= hi)]
    return None if h.empty else h.sort_values("ts", kind="mergesort").iloc[0]


def window_b(o):
    lo = pd.Timestamp(o["sale_date"]).tz_localize(W) - pd.Timedelta(days=WINDOW)
    hi = pd.Timestamp(o["sale_date"]).tz_localize(W) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
    return lo, hi


def source_row(cfg, o, f):
    """Строка в формате sales_with_source (для apply_sales_form_check)."""
    if f is None:
        return {"order": o["order"], "sale_date": o["sale_date"], "src2": "Нет обращений в окне", "touch_date": o["sale_date"], "first_type": "",
                "first_ts": o["t0"], "first_p9": "", "first_gclid": "", "ad_older": False, "restored": False, "reason": "", "counted": False}
    foreign = f["site"] in cfg["other"]
    src = f["src"] or "Нет метки"
    if foreign and src in AD:
        src = "Реклама другого сайта (не наша)"
    return {"order": o["order"], "sale_date": o["sale_date"], "src2": src if src in BUCKETS or src == "Прочее" else "Прочее",
            "touch_date": f["ts"].tz_convert(W).date(), "first_type": f"{f['type']} (другой сайт)" if foreign else f["type"],
            "first_ts": f["ts"], "first_p9": f["p9"], "first_gclid": f["gclid"], "ad_older": False, "restored": False, "reason": "", "counted": False}


def describe_contact(sheet, cfg, o, ts, number):
    h = sheet[(sheet["ts"] == ts) & (sheet["p9"] == number) & sheet["site"].isin(history_sites(cfg, o["site"]))]
    if h.empty:
        return {"когда": "", "тип": "", "сайт": "", "метка": "", "кампания": ""}
    f = h.iloc[0]
    return {"когда": f"{f['ts'].tz_convert(W):%Y-%m-%d %H:%M}", "тип": f["type"], "сайт": f["site"], "метка": f["src"] or "Нет метки", "кампания": f["utm_campaign"]}


def crm_orders(sheet, cfg, d0, d1):
    """Все проданные заказы всех листов с датой продажи в периоде; заказ, который есть на нескольких листах, берётся один раз (приоритет: основной)."""
    sites = [cfg["main"]] + cfg["same_business"] + cfg["other"]
    seen, out = {}, []
    for site in sites:
        s = sheet[(sheet["site"] == site) & (sheet["order"] != "")]
        for order in s.loc[s["sale_date"] != "", "order"].unique():
            if order in seen:
                seen[order]["also"].append(site)
                continue
            o = order_facts(sheet, site, order)
            o["also"] = []
            seen[order] = o
            if d0 <= o["sale_date"] <= d1:
                out.append(o)
    return out


# ------------------------------------------------------------------ сопоставление
def match_orders(orders, C):
    """orders: заказы CRM; C: заказы клиента. Возвращает {индекс заказа CRM: (индекс клиента, способ)}."""
    used, m = set(), {}
    for i, o in enumerate(orders):
        hit = C.index[(C["order"] == o["order"]) & ~C.index.isin(used)]
        if len(hit):
            m[i] = (hit[0], "по номеру заказа")
            used.add(hit[0])
    for i, o in enumerate(orders):
        if i in m:
            continue
        key = o["order"][:8]
        hit = C.index[(C["order"].str.len() >= 8) & (C["order"].str[:8] == key) & ~C.index.isin(used)]
        hit = [j for j in hit if len(C.at[j, "order"]) == 8 or len(o["order"]) == 8 or C.at[j, "p9"] in o["phones"]]
        if hit:
            m[i] = (hit[0], "по первым 8 знакам номера")
            used.add(hit[0])
    for i, o in enumerate(orders):
        if i in m:
            continue
        hit = [j for j in C.index if j not in used and C.at[j, "p9"] and C.at[j, "p9"] in o["phones"] and C.at[j, "day"] is not None
               and abs((C.at[j, "day"] - o["order_date"]).days) <= PHONE_DATE_TOL_DAYS]
        if hit:
            m[i] = (hit[0], "по телефону и дате")
            used.add(hit[0])
    return m


def group_of(cfg, o, our_src, client_row, d0):
    if client_row is not None:
        return G_SAME if bucket(client_row["source"]) == bucket(our_src) else G_OTHER
    if o["order_date"] < d0:
        return G_EARLY
    return G_SHEET if (o["site"] != cfg["main"] or o["also"]) else G_NONE


def other_sheet_assist(sheet, cfg, o):
    """Заказ с листа другого сайта: была ли у номера наша реклама (строки основного сайта) за 60 дней до первой строки заказа и до конца дня продажи."""
    hi = max(o["t0"], pd.Timestamp(o["sale_date"]).tz_localize(W) + pd.Timedelta(days=1))
    h = sheet[(sheet["site"] == cfg["main"]) & sheet["p9"].isin(o["phones"]) & (sheet["ts"] >= o["t0"] - pd.Timedelta(days=WINDOW)) & (sheet["ts"] <= hi)]
    return tuple(x for x in AD if x in set(h["src"]))


def earlier_traces(sheet, ringo, cfg, o, first_ts, has_contact):
    """Что было у номера РАНЬШЕ найденного первого обращения (в расчёт источника не входит): строки листов других сайтов и входящие Ringostat."""
    end_of_sale = pd.Timestamp(o["sale_date"]).tz_localize(W) + pd.Timedelta(days=1)
    hi = (first_ts if has_contact else end_of_sale) - pd.Timedelta(minutes=5)
    lo = pd.Timestamp(o["sale_date"]).tz_localize(W) - pd.Timedelta(days=WINDOW)
    notes = []
    skip = [x for x in cfg["other"] if x != o["site"]]
    h = sheet[sheet["site"].isin(skip) & sheet["p9"].isin(o["phones"]) & (sheet["ts"] >= lo) & (sheet["ts"] <= hi)]
    if len(h):
        f = h.sort_values("ts").iloc[0]
        notes.append(f"раньше был контакт на листе {f['site']}: {f['ts'].tz_convert(W):%d.%m %H:%M}, {f['type']}, {f['src'] or 'Нет метки'}")
    c = ringo[(ringo["call_type"] == "in") & ringo["p9"].isin(o["phones"]) & (ringo["ts"] >= lo) & (ringo["ts"] <= hi)]
    if len(c):
        f = c.sort_values("ts").iloc[0]
        notes.append(f"в Ringostat есть более ранний входящий: {f['ts'].tz_convert(W):%d.%m %H:%M}, пул «{f['pool_name'] or 'без пула'}»")
    return notes


def reverse_reason(sheet, cfg, c, d0, d1):
    """Почему заказ клиента не входит в наши «проданные в периоде без отмены»."""
    key = c["order"]
    g = sheet[(sheet["order"] == key)] if key else sheet.iloc[0:0]
    if g.empty and len(key) >= 8:
        g = sheet[(sheet["order"].str[:8] == key[:8]) & (sheet["p9"] == c["p9"])]
    if g.empty:
        h = sheet[sheet["p9"] == c["p9"]] if c["p9"] else sheet.iloc[0:0]
        if h.empty:
            return "В выгрузке CRM нет ни такого заказа, ни обращений с этим телефоном"
        nums = sorted(set(h["order"]) - {""})
        return (f"В выгрузке CRM нет такого номера заказа; обращения с этим телефоном есть ({', '.join(sorted(set(h['site'])))}, "
                f"последнее {h['ts'].max().tz_convert(W):%d.%m.%Y}), " + (f"заказы у телефона: {', '.join(nums)}" if nums else "номера заказа у них нет"))
    sd = sorted(d[:10] for d in g["sale_date"] if d)
    cd = sorted(d[:10] for d in g["cancel_date"] if d)
    if not sd:
        return "В выгрузке CRM у заказа нет даты продажи" + (f", есть дата отмены {cd[-1]}" if cd else "")
    if cd and cd[-1] >= sd[0]:
        return f"В выгрузке CRM заказ продан {sd[0]} и отменён {cd[-1]}"
    if not d0 <= pd.Timestamp(sd[0]).date() <= d1:
        return f"Дата продажи в выгрузке CRM {sd[0]} вне периода сверки"
    return "Заказ есть среди наших, но уже сопоставлен с другой строкой дашборда клиента (двойная запись)"


# ------------------------------------------------------------------ другие файлы дашборда клиента
def same_number(number, phones, other_number, other_p9):
    """Один и тот же заказ: номер целиком или первые 8 знаков (для полных номеров — только вместе с телефоном)."""
    if not number or not other_number:
        return False
    if number == other_number:
        return True
    if len(number) < 8 or len(other_number) < 8 or number[:8] != other_number[:8]:
        return False
    return len(number) == 8 or len(other_number) == 8 or other_p9 in phones


def find_in_file(F, number, phones):
    """F: заказы одного файла. Возвращает (строки этого заказа, строки того же телефона под другим номером)."""
    by_num = F[[same_number(number, phones, n, ph) for n, ph in zip(F["order"], F["p9"])]]
    by_phone = F[F["p9"].isin([x for x in phones if x]) & ~F.index.isin(by_num.index)]
    return by_num, by_phone


def short_row(r):
    day = f"{r.ts:%d.%m}" if not pd.isna(r.ts) else "без даты"
    extra = ", ".join(x for x in (r.place and f"площадка {r.place}", r.utm_campaign and f"кампания «{r.utm_campaign}»") if x)
    return f"{r.source}, {day}, штук {r.qty}" + (f", {extra}" if extra else "")


def in_files(files, number, phones):
    """Текст для двух колонок: где заказ стоит по номеру и где тот же телефон под другим номером."""
    num, ph = [], []
    for label, F in files:
        a, b = find_in_file(F, number, phones)
        num += [f"{label}: {short_row(r)}" for r in a.itertuples()]
        ph += [f"{label}: {r.order or 'без номера'} ({short_row(r)})" for r in b.itertuples()]
    return " | ".join(num), " | ".join(ph)


def describe_extra(label, path, rows, info, F, by_number):
    desc = [f"[{label}] файл: {path.name}"]
    for i in info:
        desc.append(f"[{label}] лист «{i['лист']}»: " + ("пропущен, " if i["пропущен"] else "") + f"колонки: {i['колонки']}; строк с данными: {i['строк']}"
                    + (f"; НЕТ колонок: {i['нет колонок']}" if i.get("нет колонок") else ""))
    dup = F[F["lines"] > 1]
    pairs = [(c.day, by_number[c.order]["order_date"]) for c in F.itertuples() if c.order in by_number]
    desc += [f"[{label}] строк {len(rows)}, заказов {len(F)}, штук {int(rows['qty'].sum())}; даты с {rows['ts'].min():%d.%m.%Y %H:%M} по {rows['ts'].max():%d.%m.%Y %H:%M}.",
             f"[{label}] «Источник» (строк): " + ", ".join(f"{k or '(пусто)'} {v}" for k, v in Counter(rows["source"]).most_common()),
             f"[{label}] «Площадка» (строк): " + ", ".join(f"{k or '(пусто)'} {v}" for k, v in Counter(rows["place"]).most_common()),
             f"[{label}] номера несколькими строками: " + (", ".join(f"{r.order} (строк {r.lines}, штук {r.qty})" for r in dup.itertuples()) or "нет"),
             f"[{label}] дата совпала с «Датой заказа» выгрузки CRM у {sum(x == y for x, y in pairs)} из {len(pairs)} найденных по номеру."]
    return desc


def extra_rows(files, orders, R, sheet, cfg, d0, d1):
    """По строке на каждый заказ каждого дополнительного файла: что это за заказ в выгрузке CRM и чей он по нашей методике."""
    ours = R.set_index("Номер заказа")
    out = []
    for label, F in files[1:]:
        for c in F.itertuples():
            o = next((x for x in orders if same_number(x["order"], x["phones"], c.order, c.p9)), None)
            others = [name for name, G in files if name != label and len(find_in_file(G, c.order, [c.p9])[0])]
            rec = {"Файл": label, "Номер заказа": c.order, "Источник в этом файле": c.source, "Дата в этом файле": "" if pd.isna(c.ts) else f"{c.ts:%Y-%m-%d %H:%M}",
                   "Штук": int(c.qty), "Телефон": c.phone, "Площадка": c.place, "UTM source": c.utm_source, "UTM campaign": c.utm_campaign,
                   "Тот же номер заказа ещё в файлах": ", ".join(others)}
            if o is None:
                row = pd.Series({"order": c.order, "p9": c.p9})
                rec.update({"Лист выгрузки CRM": "", "Дата продажи": "", "Наш источник, вариант А": "", "Наш источник, вариант Б": "",
                            "Первое обращение Б: сайт": "", "Первое обращение Б: когда": "", "Что в выгрузке CRM": reverse_reason(sheet, cfg, row, d0, d1)})
            else:
                r = ours.loc[o["order"]]
                rec.update({"Лист выгрузки CRM": ", ".join([o["site"]] + o["also"]), "Дата продажи": r["Дата продажи"],
                            "Наш источник, вариант А": r["Наш источник, вариант А"], "Наш источник, вариант Б": r["Наш источник, вариант Б"],
                            "Первое обращение Б: сайт": r["_site_b"], "Первое обращение Б: когда": r["Первое обращение Б: когда"],
                            "Что в выгрузке CRM": "продан в периоде" + (f", отменён {o['cancel_date']}" if o["cancelled"] else "")})
            out.append(rec)
    return pd.DataFrame(out)


def double_counted(files):
    """Заказы (по номеру), стоящие больше чем в одном файле дашборда клиента; и телефоны, стоящие в разных файлах под разными номерами."""
    seen = []  # [номер, телефон, {файл: строка}]
    for label, F in files:
        for c in F.itertuples():
            if not c.order:
                continue
            hit = next((x for x in seen if label not in x[2] and same_number(x[0], [x[1]], c.order, c.p9)), None)
            if hit is None:
                seen.append([c.order, c.p9, {label: c}])
            else:
                hit[2][label] = c
    num = [{"Номер заказа": x[0], "Файлов": len(x[2]), "В каких файлах": ", ".join(x[2]), "Что записано": " | ".join(f"{k}: {short_row(v)}" for k, v in x[2].items())}
           for x in seen if len(x[2]) > 1]
    phones = {}
    for number, ph, f in seen:
        if ph:
            phones.setdefault(ph, []).append((number, f))
    other = []
    for ph, items in phones.items():
        names = {k for _, f in items for k in f}
        # только разные номера в разных файлах: хотя бы у одной пары номеров нет общего файла
        if len(names) > 1 and any(not (set(f) & set(g)) for i, (_, f) in enumerate(items) for _, g in items[i + 1:]):
            other.append({"Телефон": next(v.phone for _, f in items for v in f.values()),
                          "Заказы": " | ".join(f"{n}: " + "; ".join(f"{k}: {short_row(v)}" for k, v in f.items()) for n, f in items)})
    return (pd.DataFrame(num, columns=["Номер заказа", "Файлов", "В каких файлах", "Что записано"]),
            pd.DataFrame(other, columns=["Телефон", "Заказы"]))


def orders_table(files, wanted, orders):
    """Где стоят перечисленные заказы (номер или его начало) во всех файлах дашборда клиента."""
    out = []
    for w in wanted:
        hits = [o for o in orders if o["order"] == w] or [o for o in orders if o["order"].startswith(w)]
        if len(hits) != 1:
            out.append({"Запрошен": w, "По номеру": f"среди проданных в периоде найдено заказов: {len(hits)}", "Тот же телефон, другой номер": ""})
            continue
        num, ph = in_files(files, hits[0]["order"], hits[0]["phones"])
        out.append({"Запрошен": w, "По номеру": num or "нет ни в одном файле", "Тот же телефон, другой номер": ph or "нет"})
    return pd.DataFrame(out)


# ------------------------------------------------------------------ Excel
def add_sheet(wb, title, blocks, widths=None, wrap_all=False):
    """blocks: список (заголовок, DataFrame или список строк)."""
    ws = wb.create_sheet(title)
    bold, head = Font(bold=True), PatternFill("solid", fgColor="DDEBF7")
    freeze = None
    for caption, data in blocks:
        if ws.max_row > 1 or ws["A1"].value is not None:
            ws.append([])
        if caption:
            ws.append([caption])
            ws.cell(ws.max_row, 1).font = Font(bold=True, size=12)
        if isinstance(data, list):
            for line in data:
                ws.append([line])
                ws.cell(ws.max_row, 1).alignment = Alignment(wrap_text=True, vertical="top")
            continue
        if data.empty:
            ws.append(["нет таких заказов"])
            continue
        ws.append(list(data.columns))
        for c in ws[ws.max_row]:
            c.font, c.fill = bold, head
            c.alignment = Alignment(wrap_text=True, vertical="top")
        freeze = freeze or f"B{ws.max_row + 1}"
        for rec in data.itertuples(index=False):
            ws.append([("" if (not isinstance(v, str) and pd.isna(v)) else v) for v in rec])
            for c in ws[ws.max_row]:
                c.alignment = Alignment(wrap_text=wrap_all, vertical="top")
    for i, w in enumerate(widths or [], 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    if freeze and len(blocks) == 1:
        ws.freeze_panes = freeze
        ws.auto_filter.ref = f"A{int(freeze[1:]) - 1}:{get_column_letter(ws.max_column)}{ws.max_row}"
    return ws


# ------------------------------------------------------------------ режим ТЗ: заявки и продажи по правилам истории обращений (2026-12-18)
# Правила - База_знаний/Паттерны/Правила-истории-обращений-60-дней-ТЗ-дашборд-ProfiMet.md (ТЗ разработчику дашборда, подтверждено 18.12).
# Боевой profimet_sources_dashboard.py не меняется: берём из него только константы (W, WINDOW, SOURCES, AD_SRC).
TZ_GAP = D.WINDOW                      # история обрывается, если между СОСЕДНИМИ обращениями больше этого числа календарных дней
TZ_SRC_ORDER = ["Google Ads", "YouTube", "Facebook", "Google SEO", "Нет метки", "Телефон", "Прочее", "Без обращения"]
TZ_KNOWN_SRC = {"Google Ads", "YouTube", "Facebook", "Google SEO", "Нет метки", "Телефон", "Прочее"}
TZ_TEST_TAGS = {"тест"}                               # тестовые формы
TZ_COMMON = {
    "sheet_id": SHEET_ID, "orders_sheet": "Все заказы",
    # Схема «Заявки / Нецелевые» (решение пользователя 18.12.2026). Отметки читаются из колонки «Причина» строки звонка БЕЗ заказа (у звонка с заказом там тег заказа, тега звонка в выгрузке нет, П-105).
    # nontarget_tags: звонок с такой отметкой - НЕ заявка и не обращение (срок 60 дней не продлевает), идёт в «Нецелевые» с разбивкой по тегам (Сервис и Opinia - по ТЗ; Спам и Ошибка - решение 18.12,
    #                 что они не продлевают срок, как Сервис/Opinia, - допущение скрипта, ТЗ его не даёт).
    # lead_tags:      звонок с такой отметкой остаётся заявкой (исход = отметка), в «Нецелевые» не входит. Отметка вне обоих списков - заявка; сравнение без учёта регистра.
    "nontarget_tags": ["Сервис", "Opinia", "Спам", "Ошибка"],
    "lead_tags": ["Отказ", "Нет модели", "Не размечено"],
    "projects": {"ProfiMet": ["mocnaszklarnia.pl", "szklarniaprofimet.pl"], "Ekspertagro": ["Ekspertagro.pl"]},   # проект -> листы выгрузки CRM
    # площадки заказов, которые не считаются (маркетплейсы); сравнение без учёта регистра. Arena - предположение, проверить с клиентом
    "marketplaces": {"allegro", "allegro_tig_pl", "erly", "erly_tig", "olx", "tig_olx", "ceneo", "empik", "arena"},
    # источник строки «Все заказы» (колонка «Источник (как в CRM)») с этим началом и временем звонка - обращение маркетплейса, отдельная строка вкладки
    # с marketplace_rows (название строки = значение источника: «Маркетплейс Allegro TIG» и т.д.); список меняется параметром --marketplace-src
    "marketplace_src_prefixes": ["Маркетплейс"],
    # звонок на этот номер дублируется Ringostat-переадресацией в другой проект: в ProfiMet не считаем (ТЗ, п. 5)
    "forward_dst": "579774289", "forward_tol_sec": 10,   # дубль - строка того же звонка (проверено 18.12: у настоящих дублей разница 0-5 с, другие звонки того же номера - от 26 с)
    # проект-получатель переадресации: строки его листа тоже бывают дублем (CRM пишет звонок дважды: с источником рекламы и «Телефон» с названием пула переадресации);
    # дубль внутри листа получателя - строка «Телефон»-звонок, у которой есть переадресованный звонок Ringostat и рядом (в пределах forward_tol_sec) строка звонка того же номера с другим источником
    "forward_to_project": "Ekspertagro",
    # «Телефон» по ТЗ - перезвон на номер менеджеров или СМС. Звонок клиента на номер сайта без метки CRM тоже пишет как «Телефон» - по ТЗ это «Нет метки».
    # Правило включается по проекту листа: {проект: значения utm_campaign (строчными), которыми CRM помечает такой звонок}. Перезвоны («Дзвінки з СМС», «Исходящие») остаются «Телефон».
    # Проекты без записи не меняются.
    "unlabeled_call_campaigns": {"Ekspertagro": {"", "(direct)", "ekspertagro.pl"}},
    "unlabeled_tol_sec": 60,   # время строки CRM и звонка Ringostat у звонка без метки расходятся до 40 с (проверено 18.12: 4 из 5 строк 01-17.12 - до 1 с, одна - 40 с); у дублей 0-5 с
}
TZ_TABS = {   # набор вкладки клиентского дашборда: проект и источники первого обращения
    "ads_fb": {"project": "ProfiMet", "sources": ["Google Ads", "Facebook", "YouTube", "Нет метки", "Телефон", "Прочее", "Без обращения"], "title": "Ads + FB"},
    "seo": {"project": "ProfiMet", "sources": ["Google SEO"], "title": "SEO"},
    "all": {"project": "ProfiMet", "sources": None, "title": "Все источники ProfiMet (без Ekspertagro)", "marketplace_rows": True},
    "ekspertagro": {"project": "Ekspertagro", "sources": None, "title": "Ekspertagro"},
}
TZ_DEFAULT_TAB = {"ProfiMet": "ads_fb", "EkspertAgro": "ekspertagro"}
TZ_COLS = {"Дата и время обращения": "ts_raw", "Номер телефона": "phone", "Тип обращения": "type", "Источник (как в CRM)": "src", "utm_campaign": "campaign",
           "Номер заказа": "order", "Статус заказа на момент обращения": "status_then", "Дата продажи": "sale_date", "Дата отмены заказа": "cancel_date",
           "Причина": "reason", "Дата заказа": "order_date", "Текущий статус заказа": "cur", "Площадка": "platform", "Проект": "project"}
TZ_STATUS = {"Продажа": "sold", "предзаказ": "pre", "заказ отменён": "cancel"}
OUTCOME_SALE, OUTCOME_PRE, OUTCOME_CANCEL = "Продажа", "Предзаказ", "Заказ отменён"
TZ_MP = "Маркетплейс"   # заказ маркетплейса в истории номера: начинает историю (источник «Маркетплейс»), в вкладки сайта не входит


def tz_day(x):
    t = pd.to_datetime(x, errors="coerce")
    return None if pd.isna(t) else t.date()


def tz_tag(reason):
    """Отметка звонка/заказа: текст до « — » в первой строке («Отказ — ...» -> «Отказ»)."""
    return str(reason or "").strip().split("\n")[0].split(" — ")[0].strip()


def tz_read_crm(src, cfg):
    """Выгрузка CRM: id Google-таблицы (сервисный аккаунт, только чтение) или путь к xlsx-копии. Возвращает {лист: DataFrame по названиям колонок}."""
    need = [t for ts in cfg["projects"].values() for t in ts] + [cfg["orders_sheet"]]
    if Path(str(src)).is_file():
        raw = pd.read_excel(src, sheet_name=None, dtype=str).items()
        return {k: v.fillna("") for k, v in raw if k in need}
    import gspread
    from google.oauth2.service_account import Credentials
    from _config import SCOPES, SERVICE_ACCOUNT_FILE
    sh = gspread.authorize(Credentials.from_service_account_file(str(SERVICE_ACCOUNT_FILE), scopes=SCOPES)).open_by_key(str(src))
    out = {}
    for ws in sh.worksheets():
        if ws.title in need:
            v = ws.get_all_values()
            out[ws.title] = pd.DataFrame(v[1:], columns=v[0])
    return out


def tz_norm(df, title):
    """Колонки читаются по названиям (формат выгрузки с 17.12.2026 - 17 колонок, на листе заказов ещё «Площадка» и «Проект»)."""
    miss = [c for c in ("Текущий статус заказа", "Номер заказа", "Дата и время обращения", "Номер телефона") if c not in df.columns]
    if miss:
        sys.exit(f"Лист «{title}»: нет колонок {miss} - это выгрузка старого формата, режим ТЗ её не читает")
    r = df.rename(columns=TZ_COLS)[[v for k, v in TZ_COLS.items() if k in df.columns]].copy()
    for c in TZ_COLS.values():
        if c not in r.columns:
            r[c] = ""
    r = r.replace("—", "")
    r["p9"] = r["phone"].map(p9)
    return r


def tz_prepare(crm, cfg):
    """Обращения (все листы сайтов) и заказы (лист «Все заказы», один раз на номер+площадку)."""
    site_project = {s: p for p, ss in cfg["projects"].items() for s in ss}
    cs = []
    for site, project in site_project.items():
        c = tz_norm(crm[site], site)
        c["site"], c["project_sheet"] = site, project
        cs.append(c)
    C = pd.concat(cs, ignore_index=True)
    C["ts"] = pd.to_datetime(C["ts_raw"], utc=True, errors="coerce")
    n_bad = int(C["ts"].isna().sum())
    C = C[C["ts"].notna() & (C["p9"] != "")].copy()
    C["day"] = C["ts"].dt.tz_convert(W).dt.date
    C["tag"] = C["reason"].map(tz_tag)
    C["src"] = [s if s in TZ_KNOWN_SRC else ("Нет метки" if not s else "Прочее") for s in C["src"]]
    C = C.sort_values("ts", kind="mergesort").reset_index(drop=True)
    O = tz_norm(crm[cfg["orders_sheet"]], cfg["orders_sheet"])
    O["has_contact"] = O["type"] != ""
    n_rows = len(O)
    O = O.sort_values("has_contact", ascending=False, kind="mergesort").drop_duplicates(["order", "platform"]).copy()
    O = O[O["order"] != ""]
    is_test_order = O["reason"].map(lambda x: tz_tag(x).lower() in TZ_TEST_TAGS)   # заказ с причиной «Тест ...» - тестовый, как и тестовое обращение
    n_test_orders = int(is_test_order.sum())
    O = O[~is_test_order].copy()
    O["kind"] = O["cur"].map(TZ_STATUS).fillna("other")
    for a_, b_ in (("order_day", "order_date"), ("sale_day", "sale_date"), ("cancel_day", "cancel_date")):
        O[a_] = O[b_].map(tz_day)
    O["marketplace"] = O["platform"].str.lower().isin(cfg["marketplaces"])
    # строка заказа с источником маркетплейса и временем звонка: обращение маркетплейса (у заказа без строки звонка источник «Без обращения»/«Не засчитан» - такие не показываются)
    O["ts"] = pd.to_datetime(O["ts_raw"], utc=True, errors="coerce")
    prefixes = tuple(cfg.get("marketplace_src_prefixes") or ())
    O["mp_call"] = (O["src"].str.startswith(prefixes) if prefixes else False) & O["has_contact"] & O["ts"].notna() & (O["p9"] != "")
    return C, O, {"contact_rows_bad_time_or_phone": n_bad, "order_rows": n_rows, "orders_unique": len(O), "test_orders_excluded": n_test_orders}


def tz_forward_calls(ringo_pm, cfg):
    """Входящие звонки Ringostat на номер переадресации (звонки на номер сайта другого проекта): {телефон (9 цифр): [время]}."""
    if ringo_pm is None or "dst" not in ringo_pm.columns:
        return {}
    f = ringo_pm[(ringo_pm["call_type"] == "in") & (ringo_pm["dst"].map(last9_) == cfg["forward_dst"])]
    return {p: g["ts"].tolist() for p, g in f.groupby("p9")}


def tz_forward_dups(C, ringo_pm, cfg):
    """Звонки, которые Ringostat переадресовал с номера другого проекта (дубль): совпадение по телефону и времени.
    (а) строки листов проектов, кроме получателя переадресации; (б) строки «Телефон» на листе самого получателя, если рядом есть строка того же звонка с другим источником."""
    by = tz_forward_calls(ringo_pm, cfg)
    if not by:
        return pd.Series(False, index=C.index)
    tol = pd.Timedelta(seconds=cfg["forward_tol_sec"])
    target = cfg.get("forward_to_project")
    real = C[(C["project_sheet"] == target) & (C["type"] == "звонок") & (C["src"] != "Телефон")]
    sib = {p: g["ts"].tolist() for p, g in real.groupby("p9")}
    flags = []
    for p, t, typ, proj, src in zip(C["p9"], C["ts"], C["type"], C["project_sheet"], C["src"]):
        fwd = typ == "звонок" and any(abs(t - x) <= tol for x in by.get(p, ()))
        if not fwd:
            flags.append(False)
        elif proj != target:
            flags.append(True)
        else:
            flags.append(src == "Телефон" and any(abs(t - x) <= tol for x in sib.get(p, ())))
    return pd.Series(flags, index=C.index)


def tz_unlabeled_calls(C, ringo_pm, cfg):
    """Строки «Телефон»-звонок без метки на номер сайта проекта: по ТЗ это «Нет метки», а не «Телефон» (перезвон на номер менеджеров или СМС).
    Условия: проект листа есть в cfg['unlabeled_call_campaigns'], utm_campaign строки в его списке меток «без метки», и звонок подтверждён Ringostat (входящий на номер переадресации
    пула сайта в пределах cfg['unlabeled_tol_sec'], время строки CRM и звонка расходятся сильнее, чем у дубля). Без подтверждения (в том числе до начала данных Ringostat) строка остаётся «Телефон».
    Возвращает (маска, число строк с нужной меткой, но без подтверждения)."""
    rules = cfg.get("unlabeled_call_campaigns") or {}
    by = tz_forward_calls(ringo_pm, cfg)
    tol = pd.Timedelta(seconds=cfg["unlabeled_tol_sec"])
    camp = C["campaign"].str.strip().str.lower()
    base = [(src == "Телефон" and typ == "звонок" and not dup and proj in rules and c_ in rules[proj])
            for src, typ, dup, proj, c_ in zip(C["src"], C["type"], C["dup_forward"], C["project_sheet"], camp)]
    ok = [b_ and any(abs(t - x) <= tol for x in by.get(p, ())) for b_, p, t in zip(base, C["p9"], C["ts"])]
    return pd.Series(ok, index=C.index), int(sum(base) - sum(ok))


def last9_(x):
    return p9(x)


def tz_out_days(ringo):
    """Исходящие звонки Ringostat: {телефон клиента (9 цифр): отсортированные даты}. Любой исходящий звонок считается следом (ТЗ, п. 4)."""
    if ringo is None:
        return {}
    o = ringo[ringo["call_type"] == "out"]
    key = o["dst9"] if "dst9" in o.columns else o["p9"]
    days = o["ts"].dt.tz_convert(W).dt.date
    res = {}
    for k, d in zip(key, days):
        if k:
            res.setdefault(k, []).append(d)
    return {k: sorted(v) for k, v in res.items()}


def tz_nt_map(cfg):
    """{отметка строчными: название как в конфиге} для нецелевых звонков."""
    return {t.lower(): t for t in cfg["nontarget_tags"]}


def tz_histories(C, O, out_days, gap=TZ_GAP, cfg=None):
    """Строит истории обращений по ТЗ и привязывает к ним заказы. Возвращает (список историй, нецелевые звонки, журнал решений)."""
    log = Counter()
    nt_map = tz_nt_map(cfg or TZ_COMMON)
    nt_tag = C["tag"].str.lower().isin(nt_map) & (C["type"] == "звонок")        # формы с такой отметкой остаются заявкой (схема - про звонки)
    is_nc = nt_tag & (C["order"] == "")                                          # у звонка с заказом отметка принадлежит заказу, тега звонка нет (П-105): не гадаем
    log["нецелевые звонки с отметкой у звонка с заказом: отметка заказа, не применена (Пробел, П-105)"] = int((nt_tag & ~is_nc).sum())
    log["форма с отметкой нецелевого: остаётся заявкой"] = int((C["tag"].str.lower().isin(nt_map) & (C["type"] != "звонок")).sum())
    # тест: отметка «Тест», известные тестовые номера и номера из не более чем двух разных цифр (111111122, 121212121 - не бывают настоящими)
    # Признак «номер не более чем из двух разных цифр» - допущение скрипта, в ТЗ его нет. Отметка «Тест» и список известных тестовых номеров - прямые данные CRM и остаются.
    # Признак не применяется, если обращение привязано к настоящему (не тестовому) заказу выгрузки: заказ в CRM - более сильное свидетельство, чем вид номера.
    # Заказ с «Причина» = Тест из O уже убран, поэтому такие обращения остаются тестовыми.
    explicit_test = C["tag"].str.lower().isin(TZ_TEST_TAGS) | C["p9"].isin(TEST_PHONES)
    pattern_test = C["p9"].map(lambda x: len(set(x)) <= 2)
    has_real_order = (C["order"] != "") & C["order"].isin(set(O["order"]))
    is_test = explicit_test | (pattern_test & ~has_real_order)
    log["номер из ≤2 цифр с настоящим заказом в CRM: не тест"] = int((pattern_test & has_real_order & ~explicit_test).sum())
    nc = C[is_nc & ~is_test & ~C["dup_forward"]].copy()
    nc["ntag"] = nc["tag"].str.lower().map(nt_map)
    log["нецелевые звонки (не заявка, не обращение): " + "/".join(cfg["nontarget_tags"] if cfg else TZ_COMMON["nontarget_tags"])] = len(nc)
    log["тестовые обращения"] = int(is_test.sum())
    K = C[~is_nc & ~is_test & ~C["dup_forward"]].copy().reset_index(drop=True)
    log["переадресация (дубль другого проекта)"] = int(C["dup_forward"].sum())

    # проект для «Телефон»: проект последнего обращения не-«Телефон» за gap дней (ТЗ, п. 5); иначе лист, где строка стоит
    K["project"] = K["project_sheet"]
    K["pseudo"] = False
    K["mp"], K["mp_rec"] = False, None
    by_phone_nt = {p: list(zip(g["ts"], g["day"], g["project_sheet"])) for p, g in K[K["src"] != "Телефон"].groupby("p9")}
    for i in K.index[K["src"] == "Телефон"]:
        t, d_ = K.at[i, "ts"], K.at[i, "day"]
        prev = [x for x in by_phone_nt.get(K.at[i, "p9"], ()) if x[0] <= t and (d_ - x[1]).days <= gap]
        if prev and prev[-1][2] != K.at[i, "project"]:
            K.at[i, "project"] = prev[-1][2]
            log["«Телефон» перенесён в другой проект по последнему обращению"] += 1

    real = O[~O["marketplace"]]
    # заказ маркетплейса - обращение номера для истории; время заказа неизвестно, ставим конец дня (обращения сайта того же дня идут раньше) (как в листе «Все заказы» CRM: Facebook-форма через 2 дня после заказа Allegro остаётся в истории маркетплейса)
    # (1) заказ маркетплейса со строкой звонка в «Все заказы» и источником «Маркетплейс ...»: обращение в момент звонка, источник строки = значение источника; заказ площадки
    #     привязывается к истории (вкладка с marketplace_rows показывает строку, остальные вкладки - нет)
    mc = O[O["mp_call"]].sort_values("marketplace", ascending=False, kind="mergesort").drop_duplicates(["p9", "ts", "src", "project"])
    frames = []
    if len(mc):
        calls = pd.DataFrame({"ts": list(mc["ts"]), "day": list(mc["ts"].dt.tz_convert(W).dt.date), "p9": list(mc["p9"]), "phone": list(mc["phone"]), "src": list(mc["src"]),
                              "type": list(mc["type"]), "campaign": list(mc["platform"]), "order": "", "tag": "", "project": list(mc["project"]), "pseudo": False, "mp": True,
                              "mp_rec": [{**r, "mp_attached": True} if r["marketplace"] else None for r in mc.to_dict("records")]})
        frames.append(calls)
        log["обращения маркетплейса (строка звонка в «Все заказы»)"] = len(calls)
    # (2) остальные заказы маркетплейса (источник «Без обращения»/«Не засчитан», времени звонка нет): обращение номера для истории, время неизвестно (конец дня),
    #     история в вкладках не показывается, заказ в историю не привязывается (клиент такие не показывает)
    mp = O[O["marketplace"] & ~O["mp_call"] & O["order_day"].notna() & (O["p9"] != "")]
    if len(mp):
        pseudo = pd.DataFrame({"ts": [pd.Timestamp(d_).tz_localize(W) + pd.Timedelta(hours=23, minutes=59) for d_ in mp["order_day"]], "day": mp["order_day"].values, "p9": mp["p9"].values,
                               "phone": mp["phone"].values, "src": TZ_MP, "type": "заказ", "campaign": mp["platform"].values, "order": "", "tag": "", "project": mp["project"].values,
                               "pseudo": True, "mp": False, "mp_rec": None})
        frames.append(pseudo)
        log["заказы маркетплейсов как начало истории"] = len(pseudo)
    if frames:
        K = pd.concat([K] + frames, ignore_index=True).sort_values("ts", kind="mergesort").reset_index(drop=True)
    ords_by_phone = {}
    for r in real.to_dict("records"):
        ords_by_phone.setdefault(r["p9"], []).append(r)

    def bought_before(p, project, day):
        return any(o["kind"] == "sold" and o["project"] == project and o["sale_day"] and o["sale_day"] <= day for o in ords_by_phone.get(p, ()))

    odays = dict(zip(real["order"], real["order_day"]))     # номер заказа сайта -> день создания
    oproj = dict(zip(real["order"], real["project"]))       # проект заказа по колонке «Проект» листа «Все заказы» (так считает и клиент)
    ophone = dict(zip(real["order"], real["p9"]))           # телефон заказа в «Все заказы»
    oreason = dict(zip(real["order"], real["reason"]))      # тег заказа и комментарий менеджера
    projects_known = set(K["project"])
    mk_numbers = set(O.loc[O["marketplace"], "order"]) - set(odays)

    def valid_link(c):
        """Связь обращения с заказом в выгрузке CRM годится, если заказ создан не раньше чем за gap дней до обращения (иначе это звонок по старому заказу)."""
        d_ = odays.get(c["order"]) if c["order"] else None
        if d_ is not None and oproj.get(c["order"]) in projects_known and oproj[c["order"]] != c["project"]:
            return False       # заказ другого проекта в историю этого проекта не попадает
        return d_ is not None and (c["day"] - d_).days <= gap

    def foreign_order(c):
        """Звонок привязан к заказу, у которого другой телефон: заказ ему не принадлежит, исход берётся из тега заказа."""
        return bool(c["order"]) and bool(ophone.get(c["order"])) and ophone[c["order"]] != c["p9"]

    def has_new_order(p, project, day, c):
        linked = c["order"] if (c["order"] in odays and odays[c["order"]] and odays[c["order"]] >= day - timedelta(days=1)) else ""
        return bool(linked) or any(o["project"] == project and o["order_day"] and o["order_day"] >= day for o in ords_by_phone.get(p, ()))

    hists, link = [], {}   # link: номер заказа -> (индекс истории, время обращения)
    for (project, p), g in K.groupby(["project", "p9"], sort=False):
        cur = None
        for c in g.sort_values("ts", kind="mergesort").to_dict("records"):
            if c["src"] == "Телефон" and c["order"] in mk_numbers:
                log["«Телефон» по заказу маркетплейса: не обращение сайта"] += 1
                continue
            if cur is None and c["src"] == "Телефон":
                # первое обращение номера в проекте - «Телефон», но заказ у номера уже был (заказ без обращения): та же логика, что при паузе (ТЗ, п. 3)
                prior = [o for o in ords_by_phone.get(p, ()) if o["project"] == project and o["order_day"] and o["order_day"] < c["day"] and o["order"] != c["order"]]
                if prior:
                    if (c["day"] - max(o["order_day"] for o in prior)).days <= gap or not bought_before(p, project, c["day"]) or not has_new_order(p, project, c["day"], c):
                        log["«Телефон» после заказа без обращения: заявку не считаем"] += 1
                        continue
            if cur is not None:
                days = (c["day"] - cur["last_day"]).days
                if days > gap:
                    if c["src"] == "Телефон":
                        if not bought_before(p, project, c["day"]):
                            log["пауза>60, «Телефон», раньше не покупал: старая история"] += 1
                        elif has_new_order(p, project, c["day"], c):
                            log["пауза>60, «Телефон», раньше покупал, новый заказ: новая история «Телефон»"] += 1
                            cur = None
                        else:
                            log["пауза>60, «Телефон», раньше покупал, заказа нет: заявку не считаем"] += 1
                            continue
                    else:
                        cur = None
            if cur is None:
                cur = {"project": project, "p9": p, "phone": c["phone"], "kind": "contact", "contacts": [], "orders": [], "tags": [], "first_ts": c["ts"],
                       "first_day": c["day"], "src": c["src"], "type": c["type"], "campaign": c["campaign"], "last_day": c["day"], "last_ts": c["ts"],
                       "mp": bool(c["mp"])}
                hists.append(cur)
            cur["contacts"].append(c)
            if isinstance(c.get("mp_rec"), dict):
                cur["orders"].append(c["mp_rec"])
                log["заказ маркетплейса привязан к истории (при начале истории)" if cur["mp"] and cur["first_ts"] == c["ts"] else "заказ маркетплейса привязан к истории сайта"] += 1
            cur["last_day"], cur["last_ts"] = c["day"], c["ts"]
            if c["tag"] and c["tag"] not in ("Продажа",):
                cur["tags"].append(c["tag"])
            elif not c["tag"] and foreign_order(c) and tz_tag(oreason.get(c["order"])) not in ("", "Продажа"):
                cur["tags"].append(tz_tag(oreason[c["order"]]))
                log["тег заказа другого номера как исход обращения"] += 1
            if valid_link(c) and not foreign_order(c):
                if c["order"] not in link or c["ts"] < link[c["order"]][1]:
                    link[c["order"]] = (len(hists) - 1, c["ts"])
    by_hist = {}
    for i, h in enumerate(hists):
        by_hist.setdefault((h["project"], h["p9"]), []).append(i)

    # заказы -> истории
    orphans = []
    for o in sorted(real.to_dict("records"), key=lambda x: (x["order_day"] or date.min, x["order"])):
        if o["order"] in link:
            hists[link[o["order"]][0]]["orders"].append(o)
            log["заказ привязан по строке обращения в CRM"] += 1
            continue
        day = o["order_day"]
        if day is None:
            log["заказ без даты: не учтён"] += 1
            continue
        # проект: последнее обращение не-«Телефон» за gap дней в любом проекте, иначе проект из выгрузки CRM
        best = None
        for proj in cfg_projects(K):
            for hi in by_hist.get((proj, o["p9"]), ()):
                for c in hists[hi]["contacts"]:
                    if c["src"] != "Телефон" and c["day"] <= day and (day - c["day"]).days <= gap and (best is None or c["ts"] > best[0]):
                        best = (c["ts"], proj)
        project = o["project"] if o["project"] in projects_known else (best[1] if best else o["project"])   # проект заказа - по колонке «Проект» ВЗ
        if best and best[1] != project:
            log["заказ отнесён к другому проекту по последнему обращению"] += 1
        pick = None
        for hi in by_hist.get((project, o["p9"]), ()):
            h = hists[hi]
            if h["first_day"] <= day and (day - h["last_day"]).days <= gap and (pick is None or h["first_ts"] > hists[pick]["first_ts"]):
                pick = hi
        if pick is not None:
            hists[pick]["orders"].append(o)
            log["заказ привязан по дате (обращение за 60 дней до заказа)"] += 1
        else:
            orphans.append((project, o))
    # заказы без обращения за 60 дней: «Телефон» (был наш исходящий) или «Без обращения» (следов нет); заказы в пределах 60 дней - одна история
    last_orphan = {}
    for project, o in orphans:
        key = (project, o["p9"])
        h = last_orphan.get(key)
        if h is not None and (o["order_day"] - h["last_day"]).days <= gap:
            h["orders"].append(o)
            h["last_day"] = o["order_day"]
            continue
        outs = [d_ for d_ in out_days.get(o["p9"], ()) if 0 <= (o["order_day"] - d_).days <= gap]
        src = "Телефон" if outs else "Без обращения"
        log[f"заказ без обращения: источник «{src}»"] += 1
        h = {"project": project, "p9": o["p9"], "phone": o["phone"], "kind": "order_phone" if outs else "order_none", "contacts": [], "orders": [o], "tags": [],
             "first_ts": pd.Timestamp(o["order_day"]).tz_localize(W), "first_day": o["order_day"], "src": src, "type": "звонок" if outs else "",
             "campaign": "", "last_day": o["order_day"], "last_ts": pd.Timestamp(o["order_day"]).tz_localize(W)}
        hists.append(h)
        last_orphan[key] = h
    return hists, nc, log


def cfg_projects(K):
    return sorted(set(K["project"]))


def tz_outcome(h, mp=True):
    """Исход истории: заказ (продажа > предзаказ > отменён) или отметка звонка. mp=False - заказы маркетплейсов (mp_attached) не учитываются (вкладки без строк маркетплейсов)."""
    kinds = {o["kind"] for o in h["orders"] if mp or not o.get("mp_attached")}
    if "sold" in kinds:
        return OUTCOME_SALE
    if "pre" in kinds:
        return OUTCOME_PRE
    if "cancel" in kinds:
        return OUTCOME_CANCEL
    real_tags = [t for t in h["tags"] if t != "Не размечено"]
    return real_tags[0] if real_tags else "Не размечено"


def tz_helpers(h, upto=None):
    """«Помогли»: источники остальных обращений истории (кроме источника истории), в порядке появления.
    upto - день продажи: помощник - обращение не позже этого дня (определение клиента, восстановлено по его файлам 18.12)."""
    seen = []
    for c in h["contacts"]:
        if upto is not None and c["day"] > upto:
            continue
        if c["src"] != h["src"] and c["src"] != TZ_MP and not c.get("mp") and c["src"] not in seen:
            seen.append(c["src"])
    return seen


def tz_fmt_ts(t):
    return f"{t.tz_convert(W):%d.%m.%Y, %H:%M}"


def tz_tables(hists, nc, tab, d0, d1, cfg=None):
    """Из историй - строки по колонкам вкладки и списки (как файлы клиента)."""
    cfg = cfg or TZ_COMMON
    nt_names = list(cfg["nontarget_tags"])
    sources = tab["sources"]
    mp_rows = bool(tab.get("marketplace_rows"))    # строки «Маркетплейс ...» отдельными строками вкладки (история начата обращением маркетплейса со строкой звонка)
    HP = [h for h in hists if h["project"] == tab["project"]]
    tab_has = lambda h: (h["src"] != TZ_MP and (mp_rows or not h.get("mp"))) if sources is None else h["src"] in sources
    H = [h for h in HP if tab_has(h)]
    for h in HP:
        h["outcome"] = tz_outcome(h, mp=mp_rows)
        h["is_lead"] = h["kind"] != "order_none"          # «Без обращения» - только продажа, заявки нет (ТЗ)
        h["n_contacts"] = sum(1 for c in h["contacts"] if not c.get("pseudo"))
        h["helpers"] = tz_helpers(h)
    inp = lambda h: d0 <= h["first_day"] <= d1
    lead_rows, sale_rows, pre_rows, cancel_rows, nt_rows, past_rows, help_rows = [], [], [], [], [], [], []
    for h in HP:                      # заказы и «помощь» берутся по всем историям проекта (продажу с другого источника тоже может «помочь» источник вкладки)
        in_tab = tab_has(h)
        if in_tab and inp(h):
            if h["is_lead"]:
                lead_rows.append({"Дата заявки": tz_fmt_ts(h["first_ts"]) if h["kind"] == "contact" else f"{h['first_day']:%d.%m.%Y}", "Телефон": h["phone"],
                                  "Обращение": h["type"] or "заказ по нашему звонку", "Источник": h["src"], "Кампания": h["campaign"],
                                  "Обращений в истории": h["n_contacts"], "Последнее обращение": tz_fmt_ts(h["last_ts"]) if h["kind"] == "contact" else "",
                                  "Исход": h["outcome"], "Заказы": ", ".join(o["order"] for o in h["orders"]), "Проект": h["project"],
                                  "_first_day": h["first_day"], "_p9": h["p9"],
                                  "_call_with_order": bool(h["contacts"]) and h["type"] == "звонок" and bool(h["contacts"][0].get("order"))})
            if h["outcome"] == OUTCOME_CANCEL:
                cancel_rows.append({"Дата заявки": f"{h['first_day']:%d.%m.%Y}", "Телефон": h["phone"], "Источник": h["src"], "Кампания": h["campaign"],
                                    "Заказы": ", ".join(o["order"] for o in h["orders"]), "_first_day": h["first_day"], "_p9": h["p9"]})
        for o in h["orders"]:
            if o.get("mp_attached") and not mp_rows:
                continue
            row = {"Заказ": o["order"], "Статус": {"sold": "Продажа", "pre": "Предзаказ", "cancel": "Заказ отменён"}.get(o["kind"], "—"), "Площадка": o["platform"],
                   "Дата заказа": f"{o['order_day']:%d.%m.%Y}" if o["order_day"] else "", "Дата покупки": f"{o['sale_day']:%d.%m.%Y}" if o["sale_day"] else "—",
                   "Дата заявки": f"{h['first_day']:%d.%m.%Y}", "Телефон": o["phone"], "Источник продажи": h["src"], "Кампания": h["campaign"],
                   "Помогли": ", ".join(tz_helpers(h, o["sale_day"]) if (o["kind"] == "sold" and o["sale_day"]) else h["helpers"]), "Источник в листе «Все заказы» (CRM)": o["src"], "Проект": h["project"]}
            if in_tab and inp(h) and o["kind"] == "sold":
                sale_rows.append(row)
            if in_tab and inp(h) and o["kind"] == "pre":
                pre_rows.append(row)
            if in_tab and o["kind"] == "sold" and o["sale_day"] and d0 <= o["sale_day"] <= d1 and h["first_day"] < d0:
                past_rows.append(row)
            if o["kind"] == "sold" and inp(h):    # продажи историй из прошлых периодов в «Помог» не входят (определение клиента)
                # помощник - только источник из набора вкладки (клиент: заказ 12-113 с единственным помощником «Google SEO» в «Помог» вкладки Ads + FB отсутствует)
                hp = [x for x in row["Помогли"].split(", ") if x and (sources is None or x in sources)]
                if hp:
                    help_rows.append({**row, "Помогли": ", ".join(hp)})
    ncs = nc[(nc["project_sheet"] == tab["project"]) & (nc["day"] >= d0) & (nc["day"] <= d1) & (nc["src"].isin(sources) if sources else True)]
    nc_rows = [{"Дата заявки": tz_fmt_ts(r.ts), "Телефон": r.phone, "Обращение": "звонок", "Источник": r.src, "Кампания": r.campaign, "Тег": r.ntag, "Обращений в истории": 0,
                "Последнее обращение": tz_fmt_ts(r.ts), "Исход": r.ntag, "Заказы": "", "Проект": r.project_sheet, "_first_day": r.day, "_p9": r.p9} for r in ncs.itertuples()]
    helper_src = {x for r in help_rows for x in r["Помогли"].split(", ")}   # источник может только помогать (историй с ним нет): строка нужна, иначе «Помог» теряется
    names = [s for s in TZ_SRC_ORDER if (sources is None and (any(h["src"] == s for h in H) or s in helper_src)) or (sources and s in sources)]
    extra = sorted({h["src"] for h in H if inp(h)} - set(names))   # строки маркетплейсов («Маркетплейс Allegro TIG» ...) - только те, что есть в периоде
    names += extra
    cnt = lambda rows, s: sum(1 for r in rows if r["Источник" if "Источник" in r else "Источник продажи"] == s)
    rows = []
    for s in names:
        Hs = [h for h in H if h["src"] == s and inp(h)]
        leads = [h for h in Hs if h["is_lead"]]
        row = {"Источник": s, "Заявки": len(leads), "Звонки": sum(h["type"] == "звонок" for h in leads), "Формы": sum(h["type"] == "форма" for h in leads),
               "Продажи": cnt(sale_rows, s), "Предзаказы": cnt(pre_rows, s), "Заказ отменён": len([h for h in Hs if h["outcome"] == OUTCOME_CANCEL]),
               "Нецелевые": cnt(nc_rows, s),
               "Продажи из прошлых периодов": cnt(past_rows, s),
               "Помог в продажах": sum(1 for r in help_rows if s in r["Помогли"].split(", "))}
        for t_ in nt_names:
            row["Нецелевые: " + t_] = sum(1 for r in nc_rows if r["Источник"] == s and r["Тег"] == t_)
        row["Заявок с исходом «Продажа»"] = len([h for h in leads if h["outcome"] == OUTCOME_SALE])
        row["Заявок с исходом «Предзаказ»"] = len([h for h in leads if h["outcome"] == OUTCOME_PRE])
        rows.append(row)
    S = pd.DataFrame(rows)
    if len(S):
        S = pd.concat([S, pd.DataFrame([{"Источник": "Итого", **S.drop(columns="Источник").sum().to_dict()}])], ignore_index=True)
    lists = {"Заявки": lead_rows, "Продажи": sale_rows, "Предзаказы": pre_rows, "Заказ отменён": cancel_rows, "Нецелевые": nc_rows,
             "Продажи из прошлых периодов": past_rows, "Помог в продажах": help_rows}
    return S, {k: pd.DataFrame(v) for k, v in lists.items()}, H


# ------------------------------------------------------------------ сравнение с файлами клиента (только чтение)
TZ_FILE_PREFIX = {"Заявки": "Заявки_", "Продажи": "Продажи_Итого", "Предзаказы": "Предзаказы_", "Заказ отменён": "Заказ_отменён_", "Нецелевые": "Нецелевые_",
                  "Продажи из прошлых периодов": "Продажи_из_прошлых_периодов_", "Помог в продажах": "Помог_в_продажах_"}


def tz_read_client_files(folder):
    res = {}
    for name, pref in TZ_FILE_PREFIX.items():
        hit = sorted(Path(folder).glob(pref + "*.xlsx"))
        if hit:
            res[name] = pd.read_excel(hit[0], dtype=str).fillna("")
    return res


def tz_compare(S, lists, client, d0, d1):
    """Число строк по источникам: наше / файл клиента; и расхождения по номерам заказов (файлы заказов) или телефону+дню (файлы заявок)."""
    out_rows, diffs = [], {}
    for name, cf in client.items():
        ours = lists[name]
        col_c = "Источник продажи" if "Источник продажи" in cf.columns else "Источник"
        col_o = "Источник продажи" if "Источник продажи" in ours.columns else "Источник"
        if name == "Помог в продажах":      # здесь считается не источник продажи, а тот, кто помог
            cf = cf.assign(**{"Помог": cf["Помогли"].str.split(", ")}).explode("Помог")
            ours = ours.assign(**{"Помог": ours["Помогли"].str.split(", ")}).explode("Помог") if len(ours) else ours
            col_c = col_o = "Помог"
        for s in sorted(set(cf[col_c]) | (set(ours[col_o]) if len(ours) else set())):
            out_rows.append({"Колонка": name, "Источник": s, "Наше": int((ours[col_o] == s).sum()) if len(ours) else 0, "Файл клиента": int((cf[col_c] == s).sum())})
        if "Заказ" in cf.columns:
            a_, b_ = set(ours["Заказ"]) if len(ours) else set(), set(cf["Заказ"])
            diffs[name] = {"только у нас": sorted(a_ - b_), "только у клиента": sorted(b_ - a_)}
        else:
            kc = {(p9(r["Телефон"]), pd.to_datetime(r["Дата заявки"], dayfirst=True, errors="coerce").date()) for _, r in cf.iterrows()}
            ko = {(r["_p9"], r["_first_day"]) for _, r in ours.iterrows()} if len(ours) else set()
            diffs[name] = {"только у нас": sorted(ko - kc), "только у клиента": sorted(kc - ko)}
    R = pd.DataFrame(out_rows)
    R["Разница (наше - клиент)"] = R["Наше"] - R["Файл клиента"]
    return R, diffs

def tz_gap_calls(C, tab, d0, d1):
    """Пробел П-105: звонки периода (проект и источники вкладки), привязанные к заказу. Тега звонка в выгрузке нет (в «Причине» - тег заказа), поэтому
    нецелевой звонок среди них не отличить: они считаются обращением/заявкой, клиент часть из них (Сервис) в «Нецелевые» кладёт."""
    m = (C["project_sheet"] == tab["project"]) & (C["type"] == "звонок") & (C["order"] != "") & (C["day"] >= d0) & (C["day"] <= d1) & ~C["dup_forward"]
    if tab["sources"]:
        m &= C["src"].isin(tab["sources"])
    g = C[m]
    return pd.DataFrame({"Дата": [tz_fmt_ts(t) for t in g["ts"]], "Телефон": list(g["phone"]), "Источник": list(g["src"]), "Кампания": list(g["campaign"]),
                         "Заказ": list(g["order"]), "Причина в выгрузке (тег заказа, не звонка)": list(g["tag"]), "Статус": "Пробел П-105: тег звонка неизвестен, считается заявкой"})


def tz_ph4(p):
    return str(p9(p))[-4:]


def tz_client_table(S, lists, client, tab_title, cfg, order_calls=frozenset()):
    """Таблица «клиент / наш / сошлось / причина» по источникам вкладки. order_calls - {(телефон 9 цифр, день)} звонков с заказом в нашей выгрузке (для пометки Пробел П-105). Заявки, Звонки, Формы, Нецелевые - с разбором строк по телефону и дню (последние 4 цифры + дата);
    остальные колонки - счёт и номера заказов только у нас / только у клиента. Расхождения со схемой «Заявки / Нецелевые» (решение 18.12) помечаются причиной."""
    nt = {t.lower() for t in cfg["nontarget_tags"]}
    lead_t = {t.lower() for t in cfg["lead_tags"]}
    rows = []
    day_ = lambda x: pd.to_datetime(x, dayfirst=True, errors="coerce").date()
    key = lambda r: (p9(r["Телефон"]), day_(r["Дата заявки"]))
    fmt = lambda k, extra="": f"{str(k[0])[-4:]} {k[1]:%d.%m}{extra}"
    def add(col, s_, c, o, reason):
        rows.append({"Вкладка": tab_title, "Колонка": col, "Источник": s_, "Клиент": c, "Наш": o, "Сошлось": "да" if c == o else "нет", "Причина": reason if c != o else ""})
    cl_l, our_l = client.get("Заявки"), lists["Заявки"]
    cl_n, our_n = client.get("Нецелевые"), lists["Нецелевые"]
    srcs = sorted({*(S["Источник"][S["Источник"] != "Итого"] if len(S) else []), *(cl_l["Источник"] if cl_l is not None else []), *(cl_n["Источник"] if cl_n is not None else [])})
    for s_ in srcs + ["Итого"]:
        sel = (lambda df: df) if s_ == "Итого" else (lambda df, s_=s_: df[df["Источник"] == s_] if len(df) else df)
        if cl_l is not None:
            cl, ou = sel(cl_l), sel(our_l)
            kc = {}
            for _, r in cl.iterrows():
                kc.setdefault(key(r), []).append(r)
            ko = {}
            for _, r in ou.iterrows():
                ko.setdefault((r["_p9"], r["_first_day"]), []).append(r)
            only_c = [(k, r) for k, v in kc.items() for r in v if k not in ko]
            only_o = [(k, r) for k, v in ko.items() for r in v if k not in kc]
            scheme = [(k, r) for k, r in only_c if str(r.get("Исход", "")).lower() in nt]
            rest_c = [(k, r) for k, r in only_c if str(r.get("Исход", "")).lower() not in nt]
            parts = []
            if scheme:
                parts.append(f"иное определение клиента (решение пользователя 18.12): в заявках клиента звонки с исходом из нецелевых тегов ({len(scheme)}), по схеме не заявка: "
                             + "; ".join(fmt(k, f" {r['Исход']}") for k, r in scheme))
            if rest_c:
                parts.append(f"только у клиента, не из схемы ({len(rest_c)}): " + "; ".join(fmt(k, f" {r.get('Исход','')}") for k, r in rest_c))
            if only_o:
                p105 = [x for x in only_o if x[1].get("_call_with_order")]
                other = [x for x in only_o if not x[1].get("_call_with_order")]
                if p105:
                    parts.append(f"только у нас, у первого звонка заказ - возможен скрытый тег клиента (Пробел П-105) ({len(p105)}): " + "; ".join(fmt(k, f" {r['Исход']}") for k, r in p105))
                if other:
                    parts.append(f"только у нас, причина не установлена ({len(other)}): " + "; ".join(fmt(k, f" {r['Исход']}") for k, r in other))
            reason = " | ".join(parts) or ("телефон и день совпадают, различается число строк (повторные заявки одного номера в тот же день)" if len(cl) != len(ou) else "")
            add("Заявки", s_, len(cl), len(ou), reason)
            ct = lambda df, t: int((df["Обращение"] == t).sum()) if len(df) else 0
            add("Звонки", s_, ct(cl, "звонок"), ct(ou, "звонок"), "те же строки, что в «Заявки» (разбор там)")
            add("Формы", s_, ct(cl, "форма"), ct(ou, "форма"), "те же строки, что в «Заявки» (разбор там)")
        if cl_n is not None:
            cl, ou = sel(cl_n), sel(our_n)
            tags_c = Counter(str(x) for x in cl["Исход"])
            kc = {(p9(r["Телефон"]), day_(r["Дата заявки"])): str(r["Исход"]) for _, r in cl.iterrows()}
            ko = {(r["_p9"], r["_first_day"]): r["Тег"] for _, r in ou.iterrows()} if len(ou) else {}
            only_c = [(k, t) for k, t in kc.items() if k not in ko]
            only_o = [(k, t) for k, t in ko.items() if k not in kc]
            by_scheme = [(k, t) for k, t in only_c if t.lower() in lead_t]
            rest_c = [(k, t) for k, t in only_c if t.lower() not in lead_t]
            parts = []
            if by_scheme:
                parts.append(f"иное определение клиента (решение пользователя 18.12): у клиента в «Нецелевых» отметки Отказ/Нет модели/Не размечено ({len(by_scheme)}), по схеме заявка: " + "; ".join(fmt(k, f" {t}") for k, t in by_scheme))
            if rest_c:
                hid = [(k, t) for k, t in rest_c if k in order_calls]
                oth = [(k, t) for k, t in rest_c if k not in order_calls]
                if hid:
                    parts.append(f"только у клиента, у нашего звонка есть заказ - тег звонка в выгрузке скрыт (Пробел П-105) ({len(hid)}): " + "; ".join(fmt(k, f" {t}") for k, t in hid))
                if oth:
                    parts.append(f"только у клиента, заказа у звонка нет - причина не установлена ({len(oth)}): " + "; ".join(fmt(k, f" {t}") for k, t in oth))
            lead_out = {key(r): str(r.get("Исход", "")) for _, r in cl_l.iterrows()} if cl_l is not None else {}
            sch_o = [(k, t) for k, t in only_o if lead_out.get(k, "").lower() in nt]
            rest_o = [(k, t) for k, t in only_o if lead_out.get(k, "").lower() not in nt]
            if sch_o:
                parts.append(f"иное определение клиента (решение пользователя 18.12): у клиента этот звонок в «Заявках» с исходом из нецелевых тегов, по схеме нецелевой ({len(sch_o)}): " + "; ".join(fmt(k, f" {t}") for k, t in sch_o))
            if rest_o:
                parts.append(f"только у нас ({len(rest_o)}): " + "; ".join(fmt(k, f" {t}") for k, t in rest_o))
            if not parts and len(cl) != len(ou):
                parts.append("телефон и день совпадают, различается число строк (повторные звонки одного номера в тот же день)")
            add("Нецелевые", s_, len(cl), len(ou), " | ".join(parts))
        for name, cf in client.items():
            if name in ("Заявки", "Нецелевые"):
                continue
            ours = lists[name]
            col_c = "Источник продажи" if "Источник продажи" in cf.columns else "Источник"
            col_o = "Источник продажи" if "Источник продажи" in ours.columns else "Источник"
            if name == "Помог в продажах":
                cf = cf.assign(**{"Помог": cf["Помогли"].str.split(", ")}).explode("Помог")
                ours = ours.assign(**{"Помог": ours["Помогли"].str.split(", ")}).explode("Помог") if len(ours) else ours
                col_c = col_o = "Помог"
            cc = cf if s_ == "Итого" else cf[cf[col_c] == s_]
            oo = ours if (s_ == "Итого" or not len(ours)) else ours[ours[col_o] == s_]
            oc = set(oo["Заказ"]) if len(oo) and "Заказ" in oo.columns else set()
            cs = set(cc["Заказ"]) if "Заказ" in cc.columns else set()
            allc = set(cf["Заказ"]) if "Заказ" in cf.columns else set()
            allo = set(ours["Заказ"]) if len(ours) and "Заказ" in ours.columns else set()
            reason = ""
            if "Заказ" in cf.columns:
                oo_, cc_ = sorted(oc - allc), sorted(cs - allo)
                reason = "не из схемы «Заявки / Нецелевые»; " + ("только у нас: " + ", ".join(oo_) if oo_ else "") + ("; " if oo_ and cc_ else "") + ("только у клиента: " + ", ".join(cc_) if cc_ else "")
                if not oo_ and not cc_:
                    reason = "не из схемы; те же заказы по другим источникам (источник заказа разный)"
            else:
                reason = "не из схемы"
            add(name, s_, len(cc), len(oo), reason)
    return pd.DataFrame(rows)


def tz_run(a, cfg_client):
    """Режим ТЗ: заявки и продажи по правилам истории обращений. Только чтение; пишет локальные файлы в --out, если он задан."""
    cfg = dict(TZ_COMMON)
    if a.marketplace_src:
        cfg["marketplace_src_prefixes"] = list(a.marketplace_src)
    if a.marketplaces:
        cfg["marketplaces"] = {x.strip().lower() for x in a.marketplaces.split(",") if x.strip()}
    tab_name = a.tab or TZ_DEFAULT_TAB[a.client]
    tab = TZ_TABS[tab_name]
    if not a.frm or not a.to:
        sys.exit("Режим ТЗ: нужны --from и --to")
    d0, d1 = pd.Timestamp(a.frm).date(), pd.Timestamp(a.to).date()
    crm_src = a.crm or cfg["sheet_id"]
    need_ea = tab["project"] == "Ekspertagro"
    if a.cache and Path(a.cache).exists():
        pack = pickle.load(open(a.cache, "rb"))
        if not isinstance(pack, dict) or pack.get("kind") != "tz":
            sys.exit(f"{a.cache}: кэш другого формата (старый режим); для режима ТЗ укажите другой путь")
        crm, ringo_pm, ringo_ea = pack["crm"], pack["ringo_pm"], pack["ringo_ea"]
    else:
        crm, ringo_pm, ringo_ea = tz_read_crm(crm_src, cfg), fetch_ringostat_full(), None
    refetched = False
    if need_ea and ringo_ea is None:
        ringo_ea, refetched = ringo_ea_fetch(), True      # свой аккаунт Ringostat EkspertAgro; ключ из конфига мониторинга, не печатается
    if a.cache and (refetched or not Path(a.cache).exists()):
        pickle.dump({"kind": "tz", "crm": crm, "ringo_pm": ringo_pm, "ringo_ea": ringo_ea}, open(a.cache, "wb"))
    C, O, info = tz_prepare(crm, cfg)
    if a.unlabeled_campaigns is not None:
        cfg["unlabeled_call_campaigns"] = {pr: {x.strip().lower() for x in a.unlabeled_campaigns.split("|")} for pr in cfg["unlabeled_call_campaigns"]}
    C["dup_forward"] = tz_forward_dups(C, ringo_pm, cfg)
    unl, n_unl_no_proof = tz_unlabeled_calls(C, ringo_pm, cfg)
    n_unl = int(unl.sum())
    C.loc[unl, "src"] = "Нет метки"
    out_days = tz_out_days(ringo_ea if need_ea else ringo_pm)
    hists, nc, log = tz_histories(C, O, out_days, a.gap_days, cfg)
    if n_unl or n_unl_no_proof:
        log["звонок без метки на номер сайта (подтверждён Ringostat): «Телефон» -> «Нет метки»"] = n_unl
        log["«Телефон»-звонок с меткой «без метки», но без звонка в Ringostat: остался «Телефон»"] = n_unl_no_proof
    log["исходящих звонков Ringostat (номеров клиентов)"] = len(out_days)
    S, lists, H = tz_tables(hists, nc, tab, d0, d1, cfg)

    print(f"=== Режим ТЗ: клиент {a.client}, вкладка «{tab['title']}» ({tab_name}), заявки с {d0} по {d1} (дата первого обращения истории) ===")
    print(f"Выгрузка CRM: {crm_src if Path(str(crm_src)).is_file() else 'Google-таблица ' + str(crm_src)[:6] + '...'}; обращений на листах сайтов {len(C)} "
          f"(последнее {C['ts'].max().tz_convert(W):%Y-%m-%d %H:%M}), заказов на листе «{cfg['orders_sheet']}» {info['orders_unique']} из строк {info['order_rows']}; "
          f"строк без времени/телефона отброшено {info['contact_rows_bad_time_or_phone']}; тестовых заказов («Причина» = Тест) исключено {info['test_orders_excluded']}.")
    print(f"Окно: пауза больше {a.gap_days} календарных дней между соседними обращениями (варшавская дата) начинает новую историю.")
    print("Журнал решений:", dict(log))
    print(f"Историй всего {len(hists)}, во вкладке и в периоде {sum(1 for h in H if d0 <= h['first_day'] <= d1)}.")
    n_mp_hidden = sum(1 for h in hists if h["project"] == tab["project"] and h["src"] == TZ_MP and d0 <= h["first_day"] <= d1)
    print(f"Маркетплейсы: строки вкладки - источники, начинающиеся с {cfg['marketplace_src_prefixes']} (колонка «Источник (как в CRM)» листа «{cfg['orders_sheet']}», со временем звонка); "
          f"историй, начатых заказом маркетплейса без строки звонка (клиент их не показывает), в периоде: {n_mp_hidden} - не показываются. "
          f"Пробел: звонки на пулы маркетплейсов без заказа в выгрузке CRM (Ringostat) и теги «Сервис» у них не воспроизводятся.")
    print("\n=== Итоговая таблица по источникам ===")
    print(S.to_string(index=False))
    # сверка с «Все заказы» CRM: источник по нашему расчёту против столбца «Источник» листа
    sold = lists["Продажи"]
    if len(sold):
        print("\n=== Продажи периода: наш источник (строки) против столбца «Источник» листа «Все заказы» CRM (столбцы) ===")
        print(pd.crosstab(sold["Источник продажи"], sold["Источник в листе «Все заказы» (CRM)"], margins=True, margins_name="Итого").to_string())
    cmp_t, diffs, cl_t = None, {}, None
    if a.client_files:
        client = tz_read_client_files(a.client_files)
        if client:
            cmp_t, diffs = tz_compare(S, lists, client, d0, d1)
            ocalls = {(r.p9, r.day) for r in C[(C["type"] == "звонок") & (C["order"] != "")].itertuples()}
            cl_t = tz_client_table(S, lists, client, tab["title"], cfg, ocalls)
            print(f"\n=== Сравнение с файлами клиента из {a.client_files}: файлы {', '.join(client)} ===")
            print(cmp_t.to_string(index=False))
            for k, v in diffs.items():
                print(f"{k}: только у нас {len(v['только у нас'])}, только у клиента {len(v['только у клиента'])}")
            print("\n=== Клиент / наш / сошлось / причина (схема «Заявки / Нецелевые» от 18.12; последние 4 цифры телефона + дата) ===")
            with pd.option_context("display.max_colwidth", 400, "display.width", 250):
                print(cl_t[cl_t["Колонка"].isin(["Заявки", "Звонки", "Формы", "Нецелевые"]) | (cl_t["Сошлось"] == "нет")].to_string(index=False))
    gap_df = tz_gap_calls(C, tab, d0, d1)
    print(f"\nПробел П-105: звонков периода (вкладка «{tab['title']}»), привязанных к заказу, - {len(gap_df)}: тега звонка в выгрузке нет, они считаются обращением/заявкой (список - лист «Пробел П-105» в xlsx).")
    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        xlsx = out / f"Заявки_и_продажи_ТЗ_{tab_name}_{d0}_{d1}.xlsx"
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        notes = [f"Правила: {RULES_PAGE}. Окно {a.gap_days} дн. между соседними обращениями; источник и продажа - по первому обращению истории.",
                 "Не обращение (не продлевает срок): звонок без заказа с отметкой " + " / ".join(cfg["nontarget_tags"]) + "; тестовые формы и номера; дубль Ringostat-переадресации на номер " + cfg["forward_dst"] + ".",
                 "Тест: отметка «Тест», известные тестовые номера; номер из не более чем двух разных цифр - тест только если обращение не привязано к настоящему (не тестовому) заказу выгрузки (допущение скрипта, в ТЗ нет).",
                 "Дубль переадресации внутри листа проекта-получателя (" + str(cfg.get("forward_to_project")) + "): строка «Телефон»-звонок, у которой есть переадресованный звонок Ringostat и рядом (до " + str(cfg["forward_tol_sec"]) + " с) строка звонка того же номера с другим источником - не считается.",
                 "«Телефон»-звонок без метки на номер сайта (метки utm_campaign: " + "; ".join(f"{k}: {sorted(v)}" for k, v in (cfg.get("unlabeled_call_campaigns") or {}).items()) + ") с подтверждающим звонком Ringostat (номер переадресации " + cfg["forward_dst"] + ", до " + str(cfg["unlabeled_tol_sec"]) + " с) считается источником «Нет метки»; перезвоны по СМС и «Исходящие» остаются «Телефон» (ТЗ).",
                 "Журнал решений: " + "; ".join(f"{k}: {v}" for k, v in log.items()),
                 "В выгрузке CRM нет товаров: «Теплиц» и фильтр «Заказы с теплицами» не считаются. Заказ маркетплейса (площадки " + ", ".join(sorted(cfg["marketplaces"])) + ") - обращение номера; строкой вкладки он показывается "
                 "только во вкладках с marketplace_rows (all) и только если в «Все заказы» у него есть время звонка и источник на «" + "», «".join(cfg["marketplace_src_prefixes"]) + "...»; "
                 "истории, начатые заказом маркетплейса без строки звонка, не показываются. Пробел: звонки на пулы маркетплейсов без заказа в выгрузке CRM и теги «Сервис» у них не воспроизводятся.",
                 "Схема «Заявки / Нецелевые» (решение пользователя 18.12): звонки с отметкой " + ", ".join(cfg["nontarget_tags"]) + " - не заявка и не обращение, идут в «Нецелевые» с разбивкой по тегам (колонка «Тег», столбцы «Нецелевые: <тег>»); "
                 "отметки " + ", ".join(cfg["lead_tags"]) + " - заявка, в «Нецелевые» не входят. Отметка читается из «Причины» звонка без заказа; у звонка с заказом тега звонка в выгрузке нет (П-105) - такие звонки считаются заявкой, список на листе «Пробел П-105».",
                 "Продажи / предзаказы - заказы с текущим статусом на момент выгрузки, в историях с первым обращением в периоде; «Продажи из прошлых периодов» - дата продажи в периоде, история раньше."]
        add_sheet(wb, "Сводка", [(f"Вкладка «{tab['title']}», {d0} - {d1}", S), ("Допущения", notes)] + ([("Сравнение с файлами клиента", cmp_t)] if cmp_t is not None else []),
                  [30, 10, 10, 10, 10, 11, 14, 11, 16, 12, 22, 14, 14])
        if cl_t is not None:
            add_sheet(wb, "Клиент-наш", [("Клиент / наш / сошлось / причина", cl_t)], [16, 22, 16, 9, 9, 9, 120])
        add_sheet(wb, "Пробел П-105", [("Звонки с заказом: тега звонка в выгрузке нет", gap_df)], [18, 16, 14, 30, 16, 40, 50])
        for name, df in lists.items():
            add_sheet(wb, name[:31], [("", df.drop(columns=[c for c in df.columns if c.startswith("_")]) if len(df) else df)], [18, 14, 22, 14, 30, 12, 20, 16, 40, 12, 14, 20])
        hist_rows = [{"Проект": h["project"], "Телефон": h["phone"], "Первое обращение": tz_fmt_ts(h["first_ts"]), "Последнее": tz_fmt_ts(h["last_ts"]), "Источник": h["src"],
                      "Тип": h["type"], "Обращений": len(h["contacts"]), "Исход": h.get("outcome", ""), "Вид истории": h["kind"], "Заказы": ", ".join(o["order"] for o in h["orders"]),
                      "Источники обращений по порядку": " > ".join(c["src"] for c in h["contacts"])} for h in H if d0 <= h["first_day"] <= d1]
        add_sheet(wb, "Истории", [("", pd.DataFrame(hist_rows))], [12, 16, 18, 18, 14, 8, 10, 14, 14, 36, 60])
        for k, v in diffs.items():
            add_sheet(wb, ("Расхожд. " + k)[:31], [("только у нас", pd.DataFrame({"ключ": [str(x) for x in v["только у нас"]]})),
                                                    ("только у клиента", pd.DataFrame({"ключ": [str(x) for x in v["только у клиента"]]}))], [40])
        wb.save(xlsx)
        print(f"\nExcel: {xlsx}")
    print("\nЗапись в Google Таблицы / кабинеты не выполнялась (режим только чтение).")


RULES_PAGE = "База_знаний/Паттерны/Правила-истории-обращений-60-дней-ТЗ-дашборд-ProfiMet.md"


def ringo_ea_fetch():
    return fetch_ringostat_ea("2025-08-01")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Продажи из дашборда клиента (xlsx) против выгрузки CRM по источникам. Только чтение.")
    ap.add_argument("--client", required=True, choices=sorted(CLIENTS))
    ap.add_argument("--client-xlsx", default=None, help="файл продаж из дашборда клиента (читаются все листы); обязателен в старом режиме (без --tab)")
    ap.add_argument("--from", dest="frm", default=None, help="дата продажи с, ГГГГ-ММ-ДД (в режиме --tab: дата первого обращения с)")
    ap.add_argument("--to", dest="to", default=None, help="дата продажи по (по умолчанию — конец данных выгрузки CRM)")
    ap.add_argument("--out", default=None, help="папка результата (по умолчанию Клиенты/<клиент>/Работы/<сегодня>_сверка_продаж)")
    ap.add_argument("--fresh-days", type=int, default=3, help="продажи за последние N дней файла клиента помечать как возможную задержку")
    ap.add_argument("--cache", default=None, help="pickle (выгрузка CRM, звонки Ringostat): есть — читать из него, нет — создать")
    ap.add_argument("--extra-xlsx", action="append", default=[], metavar="МЕТКА=ПУТЬ", help="другой файл продаж из дашборда клиента (можно повторять)")
    ap.add_argument("--main-label", default="основной", help="как называть файл из --client-xlsx в колонках про другие файлы")
    ap.add_argument("--orders", default="", help="номера заказов (или их начало) через запятую: напечатать, в каких файлах они стоят")
    ap.add_argument("--tab", choices=sorted(TZ_TABS), default=None, help="режим ТЗ (история обращений 60 дней): набор вкладки дашборда клиента; нужны --from и --to")
    ap.add_argument("--crm", default=None, help="режим ТЗ: id Google-таблицы выгрузки CRM или путь к её xlsx-копии (по умолчанию таблица продаж ProfiMet)")
    ap.add_argument("--client-files", default=None, help="режим ТЗ: папка с файлами клиента (Заявки_*.xlsx, Продажи_*.xlsx и др.) для сравнения; только чтение")
    ap.add_argument("--gap-days", type=int, default=TZ_GAP, help="режим ТЗ: пауза в днях, после которой начинается новая история (по ТЗ 60)")
    ap.add_argument("--marketplace-src", action="append", default=None, metavar="НАЧАЛО",
                    help="режим ТЗ: начало значения «Источник (как в CRM)» строк маркетплейсов (можно повторять; по умолчанию из TZ_COMMON['marketplace_src_prefixes'])")
    ap.add_argument("--unlabeled-campaigns", default=None, metavar="a|b|c",
                    help="режим ТЗ: значения utm_campaign (через |, пусто = пустая метка), по которым «Телефон»-звонок проектов из TZ_COMMON['unlabeled_call_campaigns'] считается звонком без метки («Нет метки»); "
                         "по умолчанию список из TZ_COMMON")
    ap.add_argument("--marketplaces", default=None, metavar="a,b,c", help="режим ТЗ: площадки заказов-маркетплейсов через запятую (по умолчанию TZ_COMMON['marketplaces'])")
    a = ap.parse_args()
    cfg = CLIENTS[a.client]
    if a.tab:
        tz_run(a, cfg)
        return
    if not a.client_xlsx or not a.frm:
        ap.error("нужны --client-xlsx и --from (сверка с файлом клиента) либо --tab (режим ТЗ)")
    extra_paths = []
    for item in a.extra_xlsx:
        label, sep, value = item.partition("=")
        if not sep or not label.strip() or not Path(value).is_file():
            sys.exit(f"--extra-xlsx ждёт МЕТКА=путь к существующему файлу, получено: {item}")
        extra_paths.append((label.strip(), Path(value)))
    labels = [a.main_label] + [x for x, _ in extra_paths]
    if len(set(labels)) != len(labels):
        sys.exit(f"Метки файлов должны быть разными: {', '.join(labels)}")
    path = Path(a.client_xlsx)
    if not path.is_file():
        sys.exit(f"Нет файла {path}")

    rows, info = read_client_xlsx(path)
    if rows.empty:
        sys.exit("В файле клиента не найдено строк с колонками «Заказ»/«Телефон»: " + "; ".join(f"{i['лист']}: {i['колонки']}" for i in info))
    C = client_orders(rows)
    files, extra_raw = [(a.main_label, C.copy())], []
    for label, p in extra_paths:
        r_, i_ = read_client_xlsx(p)
        if r_.empty:
            sys.exit(f"[{label}] не найдено строк с колонками «Заказ»/«Телефон»")
        files.append((label, client_orders(r_)))
        extra_raw.append((label, p, r_, i_))

    if cfg.get("report"):
        import sales_reconcile_report
        sales_reconcile_report.run(sys.modules[__name__], a, cfg, rows, C, files, extra_raw)
        return

    if a.cache and Path(a.cache).exists():
        sheet, ringo = pickle.load(open(a.cache, "rb"))
    else:
        sheet, ringo = load_sheet(cfg["sheet_id"]), fetch_ringostat_full()
        if a.cache:
            pickle.dump((sheet, ringo), open(a.cache, "wb"))
    ringo, sheet, _, _ = D.tag_youtube(ringo, sheet)
    last_row = {s: g["ts"].max().tz_convert(W) for s, g in sheet.groupby("site")}
    max_sale = max(d[:10] for d in sheet["sale_date"] if d)
    d0 = pd.Timestamp(a.frm).date()
    d1 = pd.Timestamp(a.to).date() if a.to else sheet["ts"].max().tz_convert(W).date()
    client_last = rows["ts"].max()
    fresh_from = client_last.date() - pd.Timedelta(days=a.fresh_days - 1)

    orders = crm_orders(sheet, cfg, d0, d1)
    keys = [o["order"] for o in orders]
    main_set = {o["order"] for o in orders if o["site"] == cfg["main"]}

    # --- вариант А: боевая функция для основного сайта, то же правило окна для остальных листов
    sa = D.sales_with_source(sheet)
    sa = sa[sa["order"].isin(main_set)]
    extra = [source_row(cfg, o, first_contact(sheet, cfg, o, o["t0"] - pd.Timedelta(days=WINDOW), o["t0"])) for o in orders if o["site"] != cfg["main"]]
    sa = pd.concat([sa, pd.DataFrame(extra)], ignore_index=True)
    sa = D.apply_sales_form_check(sa)
    # --- вариант Б: окно от даты продажи
    sb = pd.DataFrame([source_row(cfg, o, first_contact(sheet, cfg, o, *window_b(o))) for o in orders])
    sb = D.apply_sales_form_check(sb)
    # --- вспомогательное участие (только заказы основного сайта, как в боевой функции)
    assist = D.assist_sources(sa[sa["order"].isin(main_set)].reset_index(drop=True), sheet, ringo)
    assist = dict(zip(assist["order"], assist["assist"]))
    A, B = sa.set_index("order").loc[keys], sb.set_index("order").loc[keys]

    scheme, _ = D.client_scheme_orders(sheet, None, None, None)
    scheme_rule = dict(zip(scheme["order"], scheme["rule"]))
    m = match_orders(orders, C)
    matched_numbers = {orders[i]["order"] for i in m}

    recs, site_b = [], {}
    for i, o in enumerate(orders):
        ra, rb = A.loc[o["order"]], B.loc[o["order"]]
        cr = C.loc[m[i][0]] if i in m else None
        src_a, src_b = bucket(ra["src2"]), bucket(rb["src2"])
        ca = describe_contact(sheet, cfg, o, ra["first_ts"], ra["first_p9"])
        cb = describe_contact(sheet, cfg, o, rb["first_ts"], rb["first_p9"])
        site_b[o["order"]] = cb["сайт"]
        same_phone = C[C["p9"].isin(o["phones"]) & (~C.index.isin([m[i][0]] if i in m else []))]
        notes = []
        if o["sale_date"] >= fresh_from:
            notes.append("свежая продажа: возможна задержка выгрузки клиента")
        notes += earlier_traces(sheet, ringo, cfg, o, ra["first_ts"], bool(ca["когда"]))
        if ca["когда"] and ra["first_ts"] >= pd.Timestamp(o["sale_date"]).tz_localize(W) + pd.Timedelta(days=1):
            notes.append("вариант А берёт обращение, которое было ПОСЛЕ дня продажи")
        if o["cancel_date"] and not o["cancelled"]:
            notes.append(f"была отмена до продажи ({o['cancel_date']})")
        twins = [x for x in orders if x["order"] != o["order"] and set(x["phones"]) & set(o["phones"])]
        if o["also"]:
            notes.append("тот же номер заказа есть и на листе " + ", ".join(o["also"]))
        if len(same_phone):
            notes.append("тот же телефон в дашборде клиента у другого заказа: " + "; ".join(f"{r.order} ({r.source}, {r.day:%d.%m})" for r in same_phone.itertuples()))
        if set(o["phones"]) & TEST_PHONES:
            notes.append("тестовый номер")
        if ra["restored"] or rb["restored"]:
            notes.append("форма без метки: реклама найдена по следам (" + "/".join(v for v, r in (("А", ra), ("Б", rb)) if r["restored"]) + ")")
        elif str(ra["reason"]).startswith("форма:") or str(rb["reason"]).startswith("форма:"):
            notes.append("форма без метки: следы рекламы проверены — " + str(ra["reason"] or rb["reason"]).replace("форма: ", ""))
        if bool(ra["ad_older"]):
            notes.append("был рекламный контакт старше 60 дней (в источник не засчитан)")
        if not o["order_date_known"]:
            notes.append("«Даты заказа» в выгрузке CRM нет, взят день первой строки")
        recs.append({
            "Номер заказа": o["order"], "Лист выгрузки CRM": o["site"], "Телефон": o["phone"],
            "Дата заказа": str(o["order_date"]), "Дата продажи": str(o["sale_date"]),
            "Отменён после продажи": f"да, {o['cancel_date']}" if o["cancelled"] else "",
            "Наш источник, вариант А": src_a, "Наш источник, вариант Б": src_b,
            "Есть в дашборде клиента": "да" if cr is not None else "нет",
            "Источник в дашборде клиента": cr["source"] if cr is not None else "",
            "Штук в дашборде клиента": int(cr["qty"]) if cr is not None else None,
            "Дата в дашборде клиента": f"{cr['ts']:%Y-%m-%d %H:%M}" if cr is not None and not pd.isna(cr["ts"]) else "",
            "Как сопоставлен": m[i][1] if i in m else "",
            "Группа, вариант А": group_of(cfg, o, src_a, cr, d0), "Группа, вариант Б": group_of(cfg, o, src_b, cr, d0),
            "Вспомогательное участие рекламы": ", ".join(assist.get(o["order"], ()) if o["site"] == cfg["main"] else
                                                         [x for x in other_sheet_assist(sheet, cfg, o) if x != src_a]),
            "Другие проданные заказы этого телефона в периоде": "; ".join(
                f"{x['order']} ({x['sale_date']:%d.%m}, {'есть в дашборде клиента' if x['order'] in matched_numbers else 'нет в дашборде клиента'})" for x in twins),
            "Первое обращение А: когда": ca["когда"], "Первое обращение А: тип": ca["тип"], "Первое обращение А: сайт": ca["сайт"],
            "Первое обращение А: метка в выгрузке CRM": ca["метка"], "Первое обращение А: кампания": ca["кампания"],
            "Первое обращение Б: когда": cb["когда"], "Первое обращение Б: тип": cb["тип"], "Первое обращение Б: метка в выгрузке CRM": cb["метка"],
            "Примечания": "; ".join(notes),
        })
    R = pd.DataFrame(recs).sort_values(["Дата продажи", "Номер заказа"], ascending=[False, True]).reset_index(drop=True)
    X_NUM, X_PH = "Другие файлы дашборда клиента: этот заказ", "Другие файлы дашборда клиента: тот же телефон, другой номер"
    if extra_paths:
        phones_of = {o["order"]: o["phones"] for o in orders}
        found_x = [in_files(files[1:], n, phones_of[n]) for n in R["Номер заказа"]]
        R[X_NUM], R[X_PH] = [x[0] for x in found_x], [x[1] for x in found_x]

    active = R[R["Отменён после продажи"] == ""]
    cancelled = R[R["Отменён после продажи"] != ""]
    on_main = active["Лист выгрузки CRM"] == cfg["main"]
    in_period = active["Дата заказа"] >= str(d0)

    # --- есть у клиента, нет у нас
    matched_active = {m[i][0] for i, o in enumerate(orders) if i in m and not o["cancelled"]}
    rev = []
    for j, c in C[~C.index.isin(matched_active)].iterrows():
        rev.append({"Номер заказа в дашборде клиента": c["order"], "Лист файла клиента": c["sheet"], "Дата": f"{c['ts']:%Y-%m-%d %H:%M}",
                    "Телефон": c["phone"], "Источник в дашборде клиента": c["source"], "Штук": int(c["qty"]),
                    "Что в выгрузке CRM": reverse_reason(sheet, cfg, c, d0, d1)})
    rev = pd.DataFrame(rev, columns=["Номер заказа в дашборде клиента", "Лист файла клиента", "Дата", "Телефон", "Источник в дашборде клиента", "Штук", "Что в выгрузке CRM"])

    # --- сводка
    C["bucket"] = C["source"].map(bucket)
    table = []
    for b in BUCKETS:
        cc = C[C["bucket"] == b]
        row = {"Источник": b, "Дашборд клиента: заказов": len(cc), "Дашборд клиента: штук": int(cc["qty"].sum())}
        for v in ("А", "Б"):
            col, grp = f"Наш источник, вариант {v}", f"Группа, вариант {v}"
            ours = active[(active[col] == b) & on_main & in_period]
            row[f"Выгрузка CRM, {v}: заказов (дата заказа в периоде)"] = len(ours)
            row[f"{v}: совпало с клиентом"] = int((ours[grp] == G_SAME).sum())
            row[f"{v}: у клиента другой источник"] = int((ours[grp] == G_OTHER).sum())
            row[f"{v}: нет у клиента"] = int(ours[grp].isin([G_NONE, G_SHEET]).sum())
            row[f"{v}: разница наши − клиент"] = len(ours) - len(cc)
            row[f"{v}: заказ создан до периода, продан в периоде"] = int(((active[col] == b) & on_main & ~in_period).sum())
            row[f"{v}: заказы других листов выгрузки CRM"] = int(((active[col] == b) & ~on_main).sum())
        table.append(row)
    S = pd.DataFrame(table)
    S = S[(S.drop(columns="Источник") != 0).any(axis=1)]
    tot = S.drop(columns="Источник").sum()
    S = pd.concat([S, pd.DataFrame([{"Источник": "Итого", **tot.to_dict()}])], ignore_index=True)
    for v in ("А", "Б"):
        parts = S[[f"{v}: совпало с клиентом", f"{v}: у клиента другой источник", f"{v}: нет у клиента"]].sum(axis=1)
        if not (parts == S[f"Выгрузка CRM, {v}: заказов (дата заказа в периоде)"]).all():
            sys.exit(f"Сводка, вариант {v}: части не складываются в итог — результат не пишется")
    # компактная сводка: по блоку на вариант
    compact = {}
    for v in ("А", "Б"):
        compact[v] = S[["Источник", "Дашборд клиента: заказов", "Дашборд клиента: штук", f"Выгрузка CRM, {v}: заказов (дата заказа в периоде)", f"{v}: совпало с клиентом",
                        f"{v}: у клиента другой источник", f"{v}: нет у клиента", f"{v}: разница наши − клиент", f"{v}: заказ создан до периода, продан в периоде",
                        f"{v}: заказы других листов выгрузки CRM"]].rename(columns=lambda c: c.replace(f"{v}: ", "").replace(f"Выгрузка CRM, {v}:", "Выгрузка CRM:"))

    found = active[active["Есть в дашборде клиента"] == "да"]
    crosses = {}
    for v in ("А", "Б"):
        t = pd.crosstab(found["Источник в дашборде клиента"], found[f"Наш источник, вариант {v}"], margins=True, margins_name="Итого")
        crosses[v] = t.reset_index().rename(columns={"Источник в дашборде клиента": "У клиента \\ у нас"})
    rule_pairs = [(scheme_rule.get(o["order"]), C.at[m[i][0], "source"]) for i, o in enumerate(orders) if i in m]
    rule_ok = sum(x == y for x, y in rule_pairs)

    missed_rows = []
    for src in AD:
        for g in MISSED + (G_EARLY,):
            a_ = active[(active["Наш источник, вариант А"] == src) & (active["Группа, вариант А"] == g)]
            b_ = active[(active["Наш источник, вариант Б"] == src) & (active["Группа, вариант Б"] == g)]
            missed_rows.append({"Наш источник": src, "Группа": g, "Заказов, вариант А": len(a_), "Заказов, вариант Б": len(b_)})
    MS = pd.DataFrame(missed_rows)
    MS = MS[(MS["Заказов, вариант А"] > 0) | (MS["Заказов, вариант Б"] > 0)]

    def flag(v, groups):
        return active[f"Наш источник, вариант {v}"].isin(AD) & active[f"Группа, вариант {v}"].isin(groups)

    miss_cols = ["Номер заказа", "Наш источник, вариант А", "Группа, вариант А", "Наш источник, вариант Б", "Группа, вариант Б", "Источник в дашборде клиента",
                 "Лист выгрузки CRM", "Телефон", "Дата заказа", "Дата продажи", "Вспомогательное участие рекламы", "Первое обращение А: когда", "Первое обращение А: тип",
                 "Первое обращение А: метка в выгрузке CRM", "Первое обращение А: кампания", "Первое обращение Б: когда", "Первое обращение Б: тип",
                 "Первое обращение Б: метка в выгрузке CRM", "Другие проданные заказы этого телефона в периоде", "Примечания"]
    if extra_paths:
        miss_cols += [X_NUM, X_PH]
    missed = active[flag("А", MISSED) | flag("Б", MISSED)][miss_cols].sort_values(["Наш источник, вариант А", "Группа, вариант А", "Дата продажи"])
    early = active[(flag("А", (G_EARLY,)) | flag("Б", (G_EARLY,))) & ~(flag("А", MISSED) | flag("Б", MISSED))][miss_cols].sort_values(["Наш источник, вариант А", "Дата продажи"])
    diff_ab = R[R["Наш источник, вариант А"] != R["Наш источник, вариант Б"]]
    diff_cols = ["Номер заказа", "Лист выгрузки CRM", "Дата заказа", "Дата продажи", "Отменён после продажи", "Наш источник, вариант А", "Первое обращение А: когда",
                 "Первое обращение А: метка в выгрузке CRM", "Наш источник, вариант Б", "Первое обращение Б: когда", "Первое обращение Б: метка в выгрузке CRM",
                 "Источник в дашборде клиента", "Телефон", "Примечания"]

    # --- описание файла и данных
    dated = [(C.at[m[i][0], "day"], o["order_date"]) for i, o in enumerate(orders) if i in m]
    same_day = sum(x == y for x, y in dated)
    noorder = sheet[(sheet["order"] == "") & (sheet["sale_date"] >= str(d0))]
    dup = C[C["lines"] > 1]
    desc = [f"Файл клиента: {path.name}"]
    for i in info:
        desc.append(f"Лист «{i['лист']}»: " + ("пропущен, " if i["пропущен"] else "") + f"колонки: {i['колонки']}; строк с данными: {i['строк']}"
                    + (f"; НЕТ колонок: {i['нет колонок']}" if i.get("нет колонок") else ""))
    desc += [f"Всего строк {len(rows)}, заказов {len(C)}, штук {int(rows['qty'].sum())}; даты в файле с {rows['ts'].min():%d.%m.%Y %H:%M} по {client_last:%d.%m.%Y %H:%M}.",
             "Значения колонки «Источник» (строк): " + ", ".join(f"{k or '(пусто)'} {v}" for k, v in Counter(rows["source"]).most_common()),
             "Номера заказов, записанные несколькими строками: " + (", ".join(f"{r.order} (строк {r.lines}, штук {r.qty})" for r in dup.itertuples()) or "нет"),
             f"Дата в файле клиента совпала с «Датой заказа» выгрузки CRM у {same_day} из {len(dated)} сопоставленных заказов.",
             "Выгрузка CRM, последняя строка по листам: " + "; ".join(f"{k} {v:%d.%m.%Y %H:%M}" for k, v in last_row.items()) + f"; последняя дата продажи {max_sale}.",
             f"Период сверки по дате продажи: {d0} — {d1}.",
             f"Заказов с датой продажи в периоде (все листы): {len(R)}, из них отменены после продажи {len(cancelled)}; действующих на листе {cfg['main']}: {int(on_main.sum())} "
             f"(дата заказа в периоде {int((on_main & in_period).sum())}, раньше {int((on_main & ~in_period).sum())}); на других листах {int((~on_main).sum())}.",
             f"Строк выгрузки CRM с датой продажи в периоде, но без номера заказа: {len(noorder)} (в сверку не входят).",
             f"Свежими помечены продажи с {fresh_from:%d.%m.%Y}.",
             f"Старая реконструкция правила меток клиента (client_scheme_orders: заказ со звонка → «Телефон») совпала с меткой в файле у {rule_ok} из {len(rule_pairs)} "
             "сопоставленных заказов; на неё в этой сверке не опираемся.",
             f"Сформировано {pd.Timestamp.now(tz=W):%d.%m.%Y %H:%M} (Варшава)."]
    defs = [
        "«Дашборд клиента» — присланный файл продаж. «Выгрузка CRM» — Google-таблица «Данные по продажам» (листы сайтов).",
        "Заказ — один номер заказа. Единица товара (штуки) есть только в дашборде клиента, в выгрузке CRM количества нет.",
        "Продажа — заказ с «Датой продажи» в периоде. Отменённые (дата отмены не раньше даты продажи) в счёт не входят и показаны на листе «Все заказы».",
        f"Вариант А (как в коде нашего дашборда): источник первого обращения номера за {WINDOW} дней до первой строки заказа.",
        f"Вариант Б: источник первого обращения номера в окне от «дата продажи минус {WINDOW} дней» до конца дня продажи. Если обращений в окне нет — «Нет обращений в окне».",
        f"Обращения для поиска первого: листы {cfg['main']} и {', '.join(cfg['same_business'])}; для заказов с листа {', '.join(cfg['other'])} добавлен сам этот лист, "
        "и реклама того сайта нашей не считается.",
        "Форма без метки, оказавшаяся первым обращением, проверяется по следам (gclid, Supabase, Tilda, Google Analytics 4). Поминутные данные Google Analytics 4 хранятся около 60 дней.",
        "Наша реклама: Google Ads, YouTube (utm_campaign начинается с yt_, отдельный проект), Facebook. Каждый показан отдельной строкой.",
        "Вспомогательное участие — реклама была у номера, но не первой; в основной счёт не входит. Считается к источнику по варианту А; для заказов других листов — только по строкам основного сайта выгрузки CRM.",
        "Метка «Телефон» в дашборде клиента — его осознанное правило (заказ, оформленный менеджером по звонку), а не ошибка.",
        f"Сопоставление: номер заказа; затем первые 8 знаков номера; затем последние 9 цифр телефона и дата заказа ±{PHONE_DATE_TOL_DAYS} дня.",
        f"Группы: «{G_SAME}»; «{G_OTHER}»; «{G_SHEET}» (заказ целиком или частично стоит на листе другого сайта выгрузки CRM и в дашборде клиента не найден); «{G_NONE}»; "
        f"«{G_EARLY}» (дата заказа раньше {d0}, клиент относит продажу к дате заказа — это не пропажа).",
        "Если заказ найден в дашборде клиента, он попадает в «совпало» или «другой источник» независимо от листа и даты заказа.",
        "«Раньше был контакт…» и «в Ringostat есть более ранний входящий» в примечаниях — справка: такие контакты (другой сайт, номера маркетплейсов) в расчёт источника не входят.",
    ]

    if extra_paths:
        by_number = {o["order"]: o for o in orders}
        extra_desc = [line for label, p, r_, i_ in extra_raw for line in describe_extra(label, p, r_, i_, dict(files)[label], by_number)]
        X = extra_rows(files, orders, R.assign(_site_b=R["Номер заказа"].map(site_b)), sheet, cfg, d0, d1)
        dbl, dbl_ph = double_counted(files)
        defs.append("«Другие файлы дашборда клиента» — присланные дополнительно файлы продаж; в сводку и группы основного сравнения они не входят. "
                    f"«{a.main_label}» — файл основного сравнения. Заказ ищется по номеру (или первым 8 знакам), отдельно — тот же телефон под другим номером.")

    out = Path(a.out) if a.out else VAULT_ROOT / "Клиенты" / a.client / "Работы" / f"{date.today():%Y-%m-%d}_сверка_продаж"
    out.mkdir(parents=True, exist_ok=True)
    xlsx = out / f"Сверка_продаж_{d0}_{d1}.xlsx"
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    add_sheet(wb, "Сводка по источникам", [("Вариант А: 60 дней до первой строки заказа. «Совпало» + «другой источник» + «нет у клиента» = заказы выгрузки CRM с датой заказа в периоде", compact["А"]), ("Вариант Б: 60 дней от даты продажи", compact["Б"]),
                                           ("Наша реклама: заказы по группам (действующие)", MS),
                                           ("Найденные в дашборде клиента: его источник (строки) против нашего, вариант А (столбцы)", crosses["А"]),
                                           ("То же, вариант Б", crosses["Б"]), ("Данные", desc)],
              [34, 18, 15, 22, 18, 20, 16, 18, 22, 22], wrap_all=False)
    add_sheet(wb, "Неучтённые", [("Наша реклама по варианту А или Б; у клиента другой источник, другой лист или нет нигде", missed),
                                 ("Отдельно: заказ создан до периода — это не пропажа, клиент относит продажу к дате заказа", early)],
              [38, 18, 24, 18, 24, 20, 22, 15, 12, 13, 20, 18, 12, 20, 24, 18, 12, 20, 60, 90, 70, 70])
    add_sheet(wb, "Все заказы", [("", R)], [38, 22, 15, 12, 13, 16, 18, 18, 12, 18, 12, 18, 20, 24, 24, 22, 60, 18, 12, 22, 18, 24, 18, 12, 18, 90, 70, 70])
    add_sheet(wb, "Расхождения А и Б", [("", diff_ab[diff_cols])], [38, 22, 12, 13, 16, 18, 18, 20, 18, 18, 20, 20, 15, 80])
    add_sheet(wb, "Есть у клиента нет у нас", [("", rev)], [40, 18, 18, 15, 20, 8, 100])
    if extra_paths:
        add_sheet(wb, "Другие дашборды", [("", X)], [18, 40, 24, 18, 8, 15, 24, 14, 40, 26, 30, 13, 18, 18, 24, 18, 80])
        add_sheet(wb, "Двойной учёт", [("Один номер заказа в нескольких файлах дашборда клиента", dbl),
                                       ("Один телефон в разных файлах под разными номерами (двойной учёт это или две покупки — по этим данным не видно)", dbl_ph),
                                       ("Что в дополнительных файлах", extra_desc)], [40, 90, 40, 140])
    add_sheet(wb, "Определения", [("", defs)], [160])
    wb.save(xlsx)
    csv = out / f"Сверка_продаж_{d0}_{d1}_все_заказы.csv"
    R.to_csv(csv, index=False, encoding="utf-8-sig")

    print("\n".join(desc))
    for v in ("А", "Б"):
        print(f"\n=== Сводка, вариант {v} ===")
        print(compact[v].to_string(index=False))
    for v in ("А", "Б"):
        print(f"\n=== Найденные у клиента: его источник × наш, вариант {v} ===")
        print(crosses[v].to_string(index=False))
    print("\n=== Наша реклама по группам ===")
    print(MS.to_string(index=False))
    show = ["Номер заказа", "Наш источник, вариант А", "Группа, вариант А", "Группа, вариант Б", "Источник в дашборде клиента",
            "Дата заказа", "Дата продажи", "Вспомогательное участие рекламы"]
    print(f"\n=== Неучтённые ({len(missed)}) ===")
    print(missed[show].to_string(index=False) if len(missed) else "нет")
    print(f"\n=== Наша реклама, заказ создан до периода ({len(early)}) ===")
    print(early[["Номер заказа", "Наш источник, вариант А", "Наш источник, вариант Б", "Дата заказа", "Дата продажи"]].to_string(index=False) if len(early) else "нет")
    print(f"\n=== Расхождения А и Б ({len(diff_ab)}, из них отменённых {int((diff_ab['Отменён после продажи'] != '').sum())}) ===")
    print(diff_ab[["Номер заказа", "Наш источник, вариант А", "Наш источник, вариант Б", "Дата заказа", "Дата продажи", "Источник в дашборде клиента"]].to_string(index=False)
          if len(diff_ab) else "нет")
    print(f"\n=== Есть у клиента, нет у нас ({len(rev)}) ===")
    print(rev[["Номер заказа в дашборде клиента", "Источник в дашборде клиента", "Что в выгрузке CRM"]].to_string(index=False) if len(rev) else "нет")
    print(f"\nОтменённые после продажи ({len(cancelled)}): по источнику А {dict(Counter(cancelled['Наш источник, вариант А']))}; "
          f"из них есть в дашборде клиента {int((cancelled['Есть в дашборде клиента'] == 'да').sum())}")
    print("Способ сопоставления:", dict(Counter(v[1] for v in m.values())))
    if extra_paths:
        print("\n=== Другие файлы дашборда клиента ===")
        print("\n".join(extra_desc))
        for label, _ in files[1:]:
            x = X[X["Файл"] == label]
            print(f"\n[{label}] заказов {len(x)}: " + str(dict(Counter(x["Что в выгрузке CRM"].map(lambda t: t.split(";")[0].split(",")[0])))))
            print(f"[{label}] наш источник, вариант Б (проданные в периоде): {dict(Counter(x.loc[x['Наш источник, вариант Б'] != '', 'Наш источник, вариант Б']))}")
        print(f"\n=== Один номер заказа в нескольких файлах ({len(dbl)}) ===")
        for r in dbl.itertuples(index=False):
            print(f"{r[0]} | {r[3]}")
        print(f"\n=== Один телефон в разных файлах под разными номерами ({len(dbl_ph)}) ===")
        for r in dbl_ph.itertuples(index=False):
            print(f"{r[0]} | {r[1]}")
    wanted = [w.strip() for w in a.orders.split(",") if w.strip()]
    if wanted:
        print(f"\n=== Запрошенные заказы ({len(wanted)}) ===")
        for r in orders_table(files, wanted, orders).itertuples(index=False):
            print(f"{r[0]} | {r[1]} | телефон: {r[2]}")
    print(f"\nExcel: {xlsx}\nCSV:   {csv}")


if __name__ == "__main__":
    main()
