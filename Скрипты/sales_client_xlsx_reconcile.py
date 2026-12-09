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
from datetime import date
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


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Продажи из дашборда клиента (xlsx) против выгрузки CRM по источникам. Только чтение.")
    ap.add_argument("--client", required=True, choices=sorted(CLIENTS))
    ap.add_argument("--client-xlsx", required=True, help="файл продаж из дашборда клиента (читаются все листы)")
    ap.add_argument("--from", dest="frm", required=True, help="дата продажи с, ГГГГ-ММ-ДД")
    ap.add_argument("--to", dest="to", default=None, help="дата продажи по (по умолчанию — конец данных выгрузки CRM)")
    ap.add_argument("--out", default=None, help="папка результата (по умолчанию Клиенты/<клиент>/Работы/<сегодня>_сверка_продаж)")
    ap.add_argument("--fresh-days", type=int, default=3, help="продажи за последние N дней файла клиента помечать как возможную задержку")
    ap.add_argument("--cache", default=None, help="pickle (выгрузка CRM, звонки Ringostat): есть — читать из него, нет — создать")
    ap.add_argument("--extra-xlsx", action="append", default=[], metavar="МЕТКА=ПУТЬ", help="другой файл продаж из дашборда клиента (можно повторять)")
    ap.add_argument("--main-label", default="основной", help="как называть файл из --client-xlsx в колонках про другие файлы")
    ap.add_argument("--orders", default="", help="номера заказов (или их начало) через запятую: напечатать, в каких файлах они стоят")
    a = ap.parse_args()
    cfg = CLIENTS[a.client]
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
