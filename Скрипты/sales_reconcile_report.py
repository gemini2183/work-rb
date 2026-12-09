#!/usr/bin/env python
# coding: utf-8
"""Отчёт «две таблицы» для sales_client_xlsx_reconcile.py — ТОЛЬКО ЧТЕНИЕ (2026-12-07). Отдельно не запускается.

Зачем: показать проданные заказы CRM проекта, пришедшие из рекламы, которых нет в ДАШБОРДЕ проекта (таблица 1) или у которых там
реклама не указана (таблица 2), с точным местом, где это проверить (дата, строка CRM, дата в ДАШБОРДЕ).

Подключается из sales_client_xlsx_reconcile.py для клиентов с ключом "report" в CLIENTS (сейчас EkspertAgro). Все настройки клиента
(лист CRM, названия проектов, префикс источника в ДАШБОРДЕ, рекламные метки, где искать следы форм, загрузчик Ringostat) — в CLIENTS.

Метод: продажа = заказ с «Датой продажи» в периоде (отменённые после продажи — отдельно). Реклама = первое обращение телефона заказа
в CRM проекта за 60 дней до даты продажи (вариант Б). Первое обращение - форма без метки: проверяется по следам сайта (gclid, Supabase,
Tilda, GA4 по минуте) готовой функцией profimet_our_leads.resolve_unlabeled с параметрами клиента.

Пишет в --out: 10_отчет.md, 10_отчет.html, Сверка_продаж_<с>_<по>.xlsx, ..._все_заказы.csv. Во внешние системы не пишет.
Запуск — см. docstring sales_client_xlsx_reconcile.py.
"""
import html
import pickle
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import unquote_plus

import openpyxl
import pandas as pd

from _config import VAULT_ROOT
from profimet_our_leads import TEST_PHONES, resolve_unlabeled
from profimet_sales_vs_ringostat import load_sheet

# категории заказа
SAME, T1, T2, OTHER_AD, EARLY, CANC, NOAD_DASH_AD, NOAD = (
    "same", "table1", "table2", "other_ad", "early", "cancelled", "noad_dash_ad", "noad")
CAT_NAME = {
    SAME: "реклама совпала с ДАШБОРДОМ {p}",
    T1: "таблица 1: в ДАШБОРДЕ {p} заказа нет",
    T2: "таблица 2: в ДАШБОРДЕ {p} заказ есть, реклама не указана",
    OTHER_AD: "в ДАШБОРДЕ {p} указана другая реклама",
    EARLY: "заказ создан до начала периода, в ДАШБОРДЕ {p} его нет",
    CANC: "отменён после продажи",
    NOAD_DASH_AD: "по первому обращению не реклама, а в ДАШБОРДЕ {p} реклама указана",
    NOAD: "не реклама по первому обращению",
}


def dmy(x):
    return "" if x is None or pd.isna(x) else f"{x:%d.%m.%Y}"


def dm(x):
    return "" if x is None or pd.isna(x) else f"{x:%d.%m}"


class Ctx:
    def __init__(self, M, cfg, sheet, ringo, C, files):
        self.M, self.cfg, self.sheet, self.ringo, self.C, self.files = M, cfg, sheet, ringo, C, files
        self.P = cfg["project"]
        self.ads = tuple(cfg["ads"])

    def when(self, ts):
        return f"{ts.tz_convert(self.M.W):%d.%m %H:%M}"

    def crm(self, site):
        return f"CRM {self.cfg['projects'][site]}"

    def dash_source(self, s):
        """Источник из ДАШБОРДА без приставки проекта."""
        pre = self.cfg.get("source_prefix", "")
        return " / ".join(x[len(pre):] if pre and x.startswith(pre) else x for x in str(s).split(" / "))

    def row_label(self, f):
        """Метка строки CRM словами."""
        src = f["src"] or "Нет метки"
        if src == "Facebook" and self.cfg.get("fb_cpc_only") and "cpc" not in str(f["utm_medium"]).lower():
            return "Facebook без cpc"
        return src

    def contact_text(self, f):
        return f"{self.when(f['ts'])}, {f['type']}, {self.row_label(f)}, строка {f['row']}"


def campaign_name(x):
    return unquote_plus(str(x)) if x else ""


# ------------------------------------------------------------------ источник заказа
def attribute(X, orders):
    """Первое обращение за 60 дней до продажи и реклама по нему; формы без метки - по следам сайта."""
    M, cfg, sheet = X.M, X.cfg, X.sheet
    out = {}
    unl = []
    for o in orders:
        f = M.first_contact(sheet, cfg, o, *M.window_b(o))
        rec = {"first": f, "ad": "", "src": "Нет обращений за 60 дней", "restored": False, "evidence": "", "form_checked": False}
        if f is not None:
            rec["src"] = X.row_label(f)
            rec["ad"] = rec["src"] if rec["src"] in X.ads else ""
            if f["type"] == "форма" and rec["src"] == "Нет метки":
                unl.append((o["order"], f))
        out[o["order"]] = rec
    if unl:
        forms = pd.DataFrame({"ts": [f["ts"] for _, f in unl], "p9": [f["p9"] for _, f in unl], "gclid": [f["gclid"] for _, f in unl]})
        days = [f["ts"].tz_convert(M.W).date() for _, f in unl]
        tr = cfg["traces"]
        r = resolve_unlabeled(forms, tr["ga4_key"], tr["ga4_property"], min(days), max(days), client=tr["client"], tilda_client=tr["tilda_client"])
        for (order, _), v, e in zip(unl, r["verdict"], r["evidence"]):
            rec = out[order]
            rec["form_checked"], rec["evidence"] = True, e
            if v in X.ads:
                rec.update({"src": v, "ad": v, "restored": True})
    return out


def categorize(X, o, rec, cr, d0):
    if o["cancelled"]:
        return CANC
    dash = X.dash_source(cr["source"]) if cr is not None else ""
    dash_ads = [x for x in dash.split(" / ") if x in X.ads]
    if not rec["ad"]:
        return NOAD_DASH_AD if dash_ads else NOAD
    if cr is not None:
        if rec["ad"] in dash.split(" / "):
            return SAME
        return OTHER_AD if dash_ads else T2
    return EARLY if o["order_date"] < d0 else T1


# ------------------------------------------------------------------ примечания
def order_rows(X, site, order):
    return X.sheet[(X.sheet["site"] == site) & (X.sheet["order"] == order)].sort_values("ts", kind="mergesort")


def dash_row_text(X, r):
    camp = campaign_name(r.utm_campaign)
    place = X.cfg["projects"].get(r.place, r.place)
    return (f"{r.order or 'без номера'} от {dm(r.ts) or 'без даты'}, источник «{X.dash_source(r.source)}», штук {r.qty}"
            + (f", кампания «{camp}»" if camp else "") + (f", площадка {place}" if place else ""))


def order_state(g):
    sd = sorted(d[:10] for d in g["sale_date"] if d)
    cd = sorted(d[:10] for d in g["cancel_date"] if d)
    od = sorted(d[:10] for d in g["order_date"] if d)
    parts = [f"дата заказа {dm(pd.Timestamp(od[0]))}" if od else "даты заказа нет",
             f"продан {dm(pd.Timestamp(sd[0]))}" if sd else "даты продажи нет"]
    if cd:
        parts.append(f"отмена {dm(pd.Timestamp(cd[-1]))}")
    return ", ".join(parts)


def dash_found(X, order, phones):
    """{проект: (строки этого заказа, строки того же телефона под другим номером)} по всем ДАШБОРДАМ."""
    return {label: X.M.find_in_file(F, order, phones) for label, F in X.files}


def all_phones(X, o):
    """Телефоны заказа в CRM проекта и ещё телефоны, записанные под тем же номером заказа на листах других проектов."""
    extra = X.sheet[X.sheet["site"].isin(X.cfg["other"]) & (X.sheet["order"] == o["order"]) & (X.sheet["p9"] != "")]
    more = extra[~extra["p9"].isin(o["phones"])].drop_duplicates("p9")
    return list(o["phones"]) + list(more["p9"]), more


def notes_for(X, o, rec, cr, how, fresh_from):
    """Список предложений примечания: всегда с датой и местом."""
    M, cfg, sheet = X.M, X.cfg, X.sheet
    main, P = cfg["main"], X.P
    f = rec["first"]
    lo, hi = M.window_b(o)
    n = []
    own = o["rows"]
    own_rows = ", ".join(str(r) for r in sorted(own["row"]))
    head = f"CRM {P}: "
    if f is not None:
        head += f"первое обращение {X.when(f['ts'])}, строка {f['row']}"
        if f["order"] and f["order"] != o["order"]:
            head += f" (в этой строке стоит другой заказ {f['order']})"
        elif not f["order"]:
            head += " (в этой строке номера заказа нет)"
        head += "; "
    head += f"строки заказа {own_rows}; дата заказа {dm(o['order_date'])}"
    n.append(head + ".")
    if rec["restored"]:
        n.append(f"Реклама найдена по следам сайта ({rec['evidence']}); в CRM {P} у этой формы метки нет.")
    elif rec["form_checked"]:
        n.append(f"Форма без метки, следы сайта проверены, реклама не найдена ({rec['evidence']}).")
    phones, more = all_phones(X, o)
    # тот же номер заказа на других листах CRM
    shown = set()                       # (лист, строка), уже названные в примечании
    for site in o["also"]:
        g = order_rows(X, site, o["order"])
        shown |= {(site, r) for r in g["row"].head(3)}
        n.append(f"Тот же номер заказа есть в {X.crm(site)}: " + "; ".join(X.contact_text(r) for _, r in g.head(3).iterrows())
                 + (f" и ещё строк {len(g) - 3}" if len(g) > 3 else "") + ".")
    for _, r in more.iterrows():
        own_main = sheet[(sheet["site"] == main) & (sheet["p9"] == r["p9"]) & (sheet["ts"] >= lo) & (sheet["ts"] <= hi)].sort_values("ts", kind="mergesort")
        n.append(f"У этого заказа есть второй телефон {r['phone']} (записан в {X.crm(r['site'])}, строка {r['row']}). "
                 + (f"По нему в CRM {P}: " + "; ".join(X.contact_text(x) for _, x in own_main.head(3).iterrows()) + " (в расчёт источника не входит, проверить)."
                    if len(own_main) else f"В CRM {P} по нему обращений за 60 дней нет."))
    # другие номера заказов того же телефона во всех листах CRM
    ph = sheet[sheet["p9"].isin(phones) & (sheet["order"] != "") & (sheet["order"] != o["order"]) & (sheet["ts"] >= lo)]
    for (site, order), g in ph.groupby(["site", "order"], sort=False):
        full = order_rows(X, site, order)
        n.append(f"Другой заказ того же телефона: {order} в {X.crm(site)}, {order_state(full)}, "
                 + ("строка " if len(g) == 1 else "строки ") + ", ".join(str(r) for r in sorted(g["row"])) + ".")
    # ДАШБОРДЫ
    found = dash_found(X, o["order"], phones)
    absent = []
    for label, (by_num, by_phone) in found.items():
        if label == P:
            if cr is not None:
                if how != "по номеру заказа":
                    n.append(f"В ДАШБОРДЕ {P} найден {how}: {dash_row_text(X, next(cr_row(X, cr)))}.")
            elif by_phone.empty:
                n.append(f"В ДАШБОРДЕ {P} нет ни этого номера заказа, ни этого телефона.")
            else:
                n.append(f"В ДАШБОРДЕ {P} этого номера заказа нет, но есть тот же телефон: "
                         + "; ".join(dash_row_text(X, r) for r in by_phone.itertuples()) + ".")
            if cr is not None and not by_phone.empty:
                n.append(f"В ДАШБОРДЕ {P} тот же телефон есть и под другим номером: "
                         + "; ".join(dash_row_text(X, r) for r in by_phone.itertuples()) + ".")
            continue
        if by_num.empty and by_phone.empty:
            absent.append(label)
            continue
        if not by_num.empty:
            n.append(f"ДАШБОРД {label}: этот заказ есть, " + "; ".join(dash_row_text(X, r) for r in by_num.itertuples()) + ".")
        if not by_phone.empty:
            n.append(f"ДАШБОРД {label}: тот же телефон под другим номером, " + "; ".join(dash_row_text(X, r) for r in by_phone.itertuples()) + ".")
    if absent:
        n.append(("В ДАШБОРДЕ " if len(absent) == 1 else "В ДАШБОРДАХ ") + " и ".join(absent) + " нет ни заказа, ни телефона.")
    # контакты на листах других проектов
    first_ts = f["ts"] if f is not None else hi
    for site in cfg["other"]:
        h = sheet[(sheet["site"] == site) & sheet["p9"].isin(phones) & (sheet["ts"] >= lo) & (sheet["ts"] <= hi)].sort_values("ts", kind="mergesort")
        if h.empty:
            continue
        earlier = h[h["ts"] < first_ts]
        paid = h[[X.row_label(r) in X.M.AD for _, r in h.iterrows()]]
        said = set()
        if len(earlier):
            r = earlier.iloc[0]
            said.add(r["row"])
            extra_txt = ""
            if X.row_label(r) in X.M.AD:
                camp = campaign_name(r["utm_campaign"])
                extra_txt = (f", кампания «{camp}»" if camp else "") + f" (это реклама не {P}, в расчёт не входит)"
            n.append(f"Раньше первого обращения в CRM {P} был контакт в {X.crm(site)}: {X.contact_text(r)}{extra_txt}.")
        if len(paid) and paid.iloc[0]["row"] not in said and (site, paid.iloc[0]["row"]) not in shown:
            r = paid.iloc[0]
            camp = campaign_name(r["utm_campaign"])
            n.append(f"Рекламный контакт в {X.crm(site)} (в рекламу {P} не засчитан): {X.contact_text(r)}" + (f", кампания «{camp}»" if camp else "") + ".")
        rest = h[[(site, r) not in shown for r in h["row"]]]
        if not len(earlier) and not len(paid) and len(rest) and site not in o["also"]:
            r = rest.iloc[0]
            n.append(f"Тот же телефон есть в {X.crm(site)} без рекламной метки: {X.contact_text(r)}.")
    # более ранние звонки Ringostat проекта
    c = X.ringo[(X.ringo["call_type"] == "in") & X.ringo["p9"].isin(o["phones"]) & (X.ringo["ts"] >= lo) & (X.ringo["ts"] <= first_ts - pd.Timedelta(minutes=5))]
    if len(c):
        r = c.sort_values("ts").iloc[0]
        n.append(f"В Ringostat {P} есть более ранний входящий звонок, которого нет первым в CRM: {X.when(r['ts'])}, пул «{r['pool_name'] or 'без пула'}».")
    # старше окна
    for site in [main] + cfg["other"]:
        old = sheet[(sheet["site"] == site) & sheet["p9"].isin(phones) & (sheet["ts"] < lo)].sort_values("ts", kind="mergesort")
        if len(old):
            r = old.iloc[0]
            n.append(f"Этот телефон обращался в {X.crm(site)} и раньше 60 дней до продажи (в расчёт не входит): {dmy(r['ts'].tz_convert(M.W))}, "
                     f"{r['type']}, {X.row_label(r)}, строка {r['row']}.")
    if o["cancel_date"] and not o["cancelled"]:
        n.append(f"До продажи была отмена {dm(pd.Timestamp(o['cancel_date']))}.")
    if o["sale_date"] >= fresh_from:
        n.append(f"Свежая продажа ({dm(o['sale_date'])}): ДАШБОРД мог ещё не обновиться.")
    if set(o["phones"]) & TEST_PHONES:
        n.append("Тестовый номер.")
    if not o["order_date_known"]:
        n.append(f"«Даты заказа» в CRM {P} нет, взят день первой строки.")
    return n


def earlier_elsewhere(X, o, first):
    """Был ли у заказа в окне 60 дней контакт в CRM другого проекта раньше первого обращения в CRM основного."""
    if first is None:
        return False
    lo, _ = X.M.window_b(o)
    s = X.sheet
    return bool(len(s[s["site"].isin(X.cfg["other"]) & s["p9"].isin(all_phones(X, o)[0]) & (s["ts"] >= lo) & (s["ts"] < first["ts"])]))


def cr_row(X, cr):
    """Строка заказа ДАШБОРДА проекта в виде, который понимает dash_row_text."""
    yield from pd.DataFrame([cr.to_dict()]).itertuples()


def reverse_text(X, c, d0, d1):
    """Почему строка ДАШБОРДА проекта не среди действующих продаж CRM проекта за период."""
    cfg, sheet, P = X.cfg, X.sheet, X.P
    key, ph = c["order"], c["p9"]

    def find(site):
        g = sheet[(sheet["site"] == site) & (sheet["order"] == key)] if key else sheet.iloc[0:0]
        if g.empty and len(key) >= 8:
            g = sheet[(sheet["site"] == site) & (sheet["order"].str[:8] == key[:8]) & (sheet["p9"] == ph)]
        return g.sort_values("ts", kind="mergesort")

    g = find(cfg["main"])
    if not g.empty:
        return f"В CRM {P} заказ есть: {order_state(g)}, строки " + ", ".join(str(r) for r in sorted(g["row"]))
    parts = [f"В CRM {P} такого номера заказа нет"]
    for site in cfg["other"]:
        g = find(site)
        if not g.empty:
            parts.append(f"номер есть в {X.crm(site)}: {order_state(g)}, строки " + ", ".join(str(r) for r in sorted(g["row"])))
    h = sheet[(sheet["site"] == cfg["main"]) & (sheet["p9"] == ph)].sort_values("ts", kind="mergesort") if ph else sheet.iloc[0:0]
    if h.empty:
        parts.append(f"по телефону обращений в CRM {P} нет")
    for _, r in h.tail(4).iterrows():
        camp = campaign_name(r["utm_campaign"])
        parts.append(f"по этому телефону в CRM {P} обращение {X.contact_text(r)}" + (f", кампания «{camp}»" if camp else "")
                     + (f", заказ {r['order']} ({order_state(order_rows(X, cfg['main'], r['order']))})" if r["order"] else ", без номера заказа"))
    if len(h) > 4:
        parts.append(f"более ранних обращений ещё {len(h) - 4}")
    return "; ".join(parts)


# ------------------------------------------------------------------ вывод
def md_table(df):
    if df.empty:
        return "Таких заказов нет (0).\n"
    esc = lambda v: str(v).replace("|", "/").replace("\n", " ")
    lines = ["| " + " | ".join(df.columns) + " |", "|" + "---|" * len(df.columns)]
    lines += ["| " + " | ".join(esc(v) for v in r) + " |" for r in df.itertuples(index=False)]
    return "\n".join(lines) + "\n"


def html_table(df):
    if df.empty:
        return "<p>Таких заказов нет (0).</p>"
    out = ["<table><thead><tr>" + "".join(f"<th>{html.escape(str(c))}</th>" for c in df.columns) + "</tr></thead><tbody>"]
    for r in df.itertuples(index=False):
        cells = []
        for name, v in zip(df.columns, r):
            long = name.startswith(("Примечание", "Что "))
            body = html.escape(str(v)).replace("\n", "<br>")
            cells.append(f'<td class="{"note" if long else "short"}">{body}</td>')
        out.append("<tr>" + "".join(cells) + "</tr>")
    out.append("</tbody></table>")
    return "".join(out)


def render_md(title, blocks):
    out = [f"# {title}", ""]
    for kind, data in blocks:
        if kind == "h2":
            out += [f"## {data}", ""]
        elif kind == "p":
            out += [data, ""]
        elif kind == "ul":
            out += [f"- {x}" for x in data] + [""]
        else:
            out += [md_table(data)]
    return "\n".join(out)


def render_html(title, blocks):
    css = ("body{font-family:Segoe UI,Arial,sans-serif;font-size:14px;margin:24px;color:#1a1a1a}h1{font-size:21px}h2{font-size:17px;margin-top:28px}"
           "table{border-collapse:collapse;width:100%;margin:8px 0 16px}th,td{border:1px solid #bbb;padding:5px 7px;vertical-align:top;text-align:left}"
           "th{background:#ddebf7}td.short{overflow-wrap:anywhere;max-width:190px}td.note{min-width:340px;font-size:13px}li{margin:3px 0}")
    out = [f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>{html.escape(title)}</title><style>{css}</style></head><body>',
           f"<h1>{html.escape(title)}</h1>"]
    for kind, data in blocks:
        if kind == "h2":
            out.append(f"<h2>{html.escape(data)}</h2>")
        elif kind == "p":
            out.append(f"<p>{html.escape(data)}</p>")
        elif kind == "ul":
            out.append("<ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in data) + "</ul>")
        else:
            out.append(html_table(data))
    out.append("</body></html>")
    return "\n".join(out)


def load_data(a, cfg, client):
    """CRM (с номерами строк) и звонки Ringostat клиента; --cache - свой файл на клиента."""
    if a.cache and Path(a.cache).exists():
        data = pickle.load(open(a.cache, "rb"))
        if not isinstance(data, dict) or data.get("client") != client:
            sys.exit(f"Кэш {a.cache} не от клиента {client}: укажите другой --cache")
        return data["sheet"], data["ringo"], data["taken"]
    sheet, ringo = load_sheet(cfg["sheet_id"], with_row=True), cfg["ringo"]()
    taken = pd.Timestamp.now(tz="Europe/Warsaw")
    if a.cache:
        pickle.dump({"client": client, "sheet": sheet, "ringo": ringo, "taken": taken}, open(a.cache, "wb"))
    return sheet, ringo, taken


# ------------------------------------------------------------------ главный ход
def run(M, a, cfg, rows, C, files, extra_raw):
    """M - модуль sales_client_xlsx_reconcile; rows/C - строки и заказы ДАШБОРДА проекта; files - [(проект, заказы)], первым - сам проект."""
    P, main = cfg["project"], cfg["main"]
    files = [(P, files[0][1])] + files[1:]
    sheet, ringo, taken = load_data(a, cfg, a.client)
    d0 = pd.Timestamp(a.frm).date()
    d1 = pd.Timestamp(a.to).date() if a.to else sheet["ts"].max().tz_convert(M.W).date()
    X = Ctx(M, cfg, sheet, ringo, C, files)
    fresh_from = rows["ts"].max().date() - pd.Timedelta(days=a.fresh_days - 1)

    orders = [o for o in M.crm_orders(sheet, cfg, d0, d1) if o["site"] == main]
    # crm_orders берёт заказ один раз с приоритетом основного листа, поэтому все проданные заказы основного листа здесь
    m = M.match_orders(orders, C)
    rec = attribute(X, orders)

    items = []
    for i, o in enumerate(orders):
        cr = C.loc[m[i][0]] if i in m else None
        r = rec[o["order"]]
        cat = categorize(X, o, r, cr, d0)
        notes = notes_for(X, o, r, cr, m[i][1] if i in m else "", fresh_from)
        f = r["first"]
        items.append({"o": o, "cr": cr, "how": m[i][1] if i in m else "", "cat": cat, "notes": notes, "ad": r["ad"], "src": r["src"],
                      "restored": r["restored"], "evidence": r["evidence"], "first": f,
                      "campaign": campaign_name(f["utm_campaign"]) if f is not None else ""})
    items.sort(key=lambda x: (x["o"]["sale_date"], x["o"]["order"]))

    def dash_text(it):
        cr = it["cr"]
        if cr is None:
            return "заказа нет"
        return dash_row_text(X, next(cr_row(X, cr)))

    def base(it, n):
        o, f = it["o"], it["first"]
        return {"№": n, "Номер заказа": o["order"], "Телефон": o["phone"], "Дата продажи": dmy(o["sale_date"]),
                "Первое обращение": f"{f['ts'].tz_convert(M.W):%d.%m.%Y %H:%M}" if f is not None else "нет за 60 дней",
                "Звонок/форма": f["type"] if f is not None else "", "Реклама": it["ad"] or f"не реклама ({it['src']})",
                "Кампания": it["campaign"] or "в CRM не указана"}

    COLS = ["№", "Номер заказа", "Телефон", "Дата продажи", "Первое обращение", "Звонок/форма", "Реклама", "Кампания"]
    NOTE, DASH = "Примечание: где искать", f"Что написано в ДАШБОРДЕ {P}"

    def table(cat, last=NOTE, ad_only=False):
        out = []
        for it in (x for x in items if x["cat"] == cat and (x["ad"] or not ad_only)):
            note = " ".join(it["notes"])
            row = base(it, len(out) + 1)
            row[last] = note if last == NOTE else f"{dash_text(it)}.\nГде искать: {note}"
            out.append(row)
        return pd.DataFrame(out, columns=COLS + [last])

    t1, t2 = table(T1), table(T2, DASH)
    other_ad, early = table(OTHER_AD, DASH), table(EARLY)
    canc_ad = table(CANC, NOTE, ad_only=True)
    if len(canc_ad):
        by = {x["o"]["order"]: x for x in items if x["cat"] == CANC}
        canc_ad.insert(len(COLS), "Дата отмены", [dmy(pd.Timestamp(by[n]["o"]["cancel_date"])) for n in canc_ad["Номер заказа"]])
        canc_ad.insert(len(COLS) + 1, f"Что в ДАШБОРДЕ {P}", [dash_text(by[n]) for n in canc_ad["Номер заказа"]])
    noad_dash = table(NOAD_DASH_AD, DASH)
    noad_all = table(NOAD, DASH)
    same_early = [x for x in items if x["cat"] == SAME and earlier_elsewhere(X, x["o"], x["first"])]
    where = "\nГде искать: "
    same_early = pd.DataFrame([{**base(x, n), DASH: f"{dash_text(x)}.{where}{' '.join(x['notes'])}"} for n, x in enumerate(same_early, 1)],
                              columns=COLS + [DASH])

    # ---------- итог
    cnt = Counter(x["cat"] for x in items)
    sold, canc = len(items), cnt[CANC]
    active = sold - canc
    ad_items = [x for x in items if x["cat"] != CANC and x["ad"]]
    noad_items = [x for x in items if x["cat"] != CANC and not x["ad"]]
    parts = [("Реклама совпала с ДАШБОРДОМ " + P, SAME), (f"Таблица 1: в ДАШБОРДЕ {P} заказа нет", T1),
             (f"Таблица 2: заказ в ДАШБОРДЕ {P} есть, реклама не указана", T2), (f"В ДАШБОРДЕ {P} указана другая реклама", OTHER_AD),
             (f"Заказ создан до {dmy(d0)}, в ДАШБОРДЕ {P} его нет", EARLY)]

    def split(sel):
        return {"Всего": len(sel), **{s: sum(x["ad"] == s for x in sel) for s in X.ads}}

    S = [{"Действующие продажи из рекламы по первому обращению": name, **split([x for x in ad_items if x["cat"] == cat])} for name, cat in parts]
    S.append({"Действующие продажи из рекламы по первому обращению": "Всего из рекламы", **split(ad_items)})
    S = pd.DataFrame(S)
    check = S.iloc[:-1][["Всего", *X.ads]].sum()
    if not (check == S.iloc[-1][["Всего", *X.ads]]).all() or len(ad_items) + len(noad_items) != active or S.iloc[-1]["Всего"] != sum(split(ad_items)[s] for s in X.ads):
        sys.exit("Части не складываются в итог - отчёт не пишется")
    noad_src = Counter(x["src"] for x in noad_items)

    # ---------- строки ДАШБОРДА проекта
    matched = {m[i][0]: next(x for x in items if x["o"]["order"] == o["order"]) for i, o in enumerate(orders) if i in m}
    dash_cats = Counter(matched[j]["cat"] for j in matched)
    reverse = []
    for j, c in C[~C.index.isin(list(matched))].iterrows():
        reverse.append({"Номер заказа": c["order"], "Телефон": c["phone"], "Дата в ДАШБОРДЕ": f"{c['ts']:%d.%m.%Y %H:%M}",
                        "Источник в ДАШБОРДЕ": X.dash_source(c["source"]), f"Что про него в CRM": reverse_text(X, c, d0, d1)})
    reverse = pd.DataFrame(reverse, columns=["Номер заказа", "Телефон", "Дата в ДАШБОРДЕ", "Источник в ДАШБОРДЕ", "Что про него в CRM"])
    D = pd.DataFrame([{f"Заказы ДАШБОРДА {P} ({len(C)}) по результату сверки": CAT_NAME[k].format(p=P), "Заказов": dash_cats[k]}
                      for k in (SAME, T2, OTHER_AD, NOAD_DASH_AD, NOAD, CANC) if dash_cats[k]]
                     + [{f"Заказы ДАШБОРДА {P} ({len(C)}) по результату сверки": f"нет среди проданных в периоде в CRM {P}", "Заказов": len(reverse)}])
    if int(D["Заказов"].sum()) != len(C):
        sys.exit("Заказы ДАШБОРДА не складываются в итог - отчёт не пишется")

    # ---------- запрошенные отдельно
    wanted = []
    for w in [w.strip() for w in a.orders.split(",") if w.strip()]:
        hit = [x for x in items if x["o"]["order"] == w] or [x for x in items if x["o"]["order"].startswith(w)]
        if len(hit) != 1:
            d = C[C["order"].str.startswith(w)]
            if len(hit) == 0 and len(d) == 1:
                c = d.iloc[0]
                where = " ".join(f"ДАШБОРД {label}: " + ("; ".join(dash_row_text(X, r) for r in a_.itertuples()) if len(a_) else "этого номера заказа нет") + "."
                                 for label, F in files for a_ in [M.find_in_file(F, c["order"], [c["p9"]])[0]])
                wanted.append({"Заказ": c["order"], "Куда попал": f"не в таблицах 1 и 2: в CRM {P} нет такого проданного в периоде заказа",
                               "Почему": f"{reverse_text(X, c, d0, d1)}. {where}"})
            else:
                wanted.append({"Заказ": w, "Куда попал": f"среди проданных в периоде в CRM {P} найдено: {len(hit)}", "Почему": ""})
            continue
        it, o, f = hit[0], hit[0]["o"], hit[0]["first"]
        why = (f"Первое обращение в CRM {P} за 60 дней до продажи: " + (X.contact_text(f) if f is not None else "нет")
               + (f", кампания «{it['campaign']}»" if it["campaign"] else "") + f". В ДАШБОРДЕ {P}: {dash_text(it)}. " + " ".join(it["notes"]))
        wanted.append({"Заказ": o["order"], "Куда попал": CAT_NAME[it["cat"]].format(p=P), "Почему": why})
    wanted = pd.DataFrame(wanted, columns=["Заказ", "Куда попал", "Почему"])

    # ---------- проверки и факты о данных
    dated = [(it["cr"]["day"], it["o"]["order_date"]) for it in items if it["cr"] is not None]
    last = {cfg["projects"][s]: g["ts"].max().tz_convert(M.W) for s, g in sheet.groupby("site")}
    first_main = sheet.loc[sheet["site"] == main, "ts"].min().tz_convert(M.W)
    max_sale = max(d[:10] for d in sheet.loc[sheet["site"] == main, "sale_date"] if d)
    noorder = sheet[(sheet["site"] == main) & (sheet["order"] == "") & (sheet["sale_date"] >= str(d0)) & (sheet["sale_date"] <= str(d1))]
    how = Counter(it["how"] for it in items if it["cr"] is not None)
    unlabeled = [x for x in items if x["first"] is not None and rec[x["o"]["order"]]["form_checked"]]
    nocheck_calls = [x for x in noad_items if x["first"] is not None and x["first"]["type"] == "звонок" and x["src"] == "Нет метки"]
    phone_label = [x for x in noad_items if x["src"] == "Телефон"]
    later_ad = []
    for it in noad_items:
        o = it["o"]
        lo, hi = M.window_b(o)
        h = sheet[(sheet["site"] == main) & sheet["p9"].isin(o["phones"]) & (sheet["ts"] >= lo) & (sheet["ts"] <= hi)]
        if any(X.row_label(r) in X.ads for _, r in h.iterrows()):
            later_ad.append(o["order"])
    fb_nocpc = sheet[(sheet["site"] == main) & (sheet["src"] == "Facebook") & ~sheet["utm_medium"].str.contains("cpc", case=False)]
    two_phones = [it["o"]["order"] for it in items if len(all_phones(X, it["o"])[1])]
    after_order = [it["o"]["order"] for it in items if it["first"] is not None and it["o"]["order_date_known"]
                   and it["first"]["ts"].tz_convert(M.W).date() > it["o"]["order_date"]]
    p9_sold = {p for it in items for p in it["o"]["phones"]}
    fb_nocpc_sold = [x for x in items if x["src"] == "Facebook без cpc"]
    labels = Counter(X.row_label(r) for _, r in sheet[(sheet["site"] == main) & sheet["p9"].isin(p9_sold)].iterrows())

    # ---------- документ
    title = f"{P}: проданные заказы из рекламы и ДАШБОРД {P}, продажи {dmy(d0)}-{dmy(d1)}"
    B = []
    add = lambda k, v: B.append((k, v))
    add("h2", "Короткий итог")
    add("ul", [f"Проданных заказов в CRM {P} за период: {sold}. Отменены после продажи: {canc}. Действующих: {active}.",
               f"Из действующих пришли из рекламы по первому обращению: {len(ad_items)} ("
               + ", ".join(f"{s} {split(ad_items)[s]}" for s in X.ads) + f"). Не из рекламы: {len(noad_items)} ("
               + ", ".join(f"{k} {v}" for k, v in noad_src.most_common()) + ").",
               f"Из {len(ad_items)} рекламных совпали с ДАШБОРДОМ {P}: {cnt[SAME]}. Таблица 1 (в ДАШБОРДЕ нет): {len(t1)}. "
               f"Таблица 2 (есть, реклама не указана): {len(t2)}. Другая реклама в ДАШБОРДЕ: {len(other_ad)}. "
               f"Созданы до {dmy(d0)} и в ДАШБОРДЕ нет: {len(early)}.",
               f"Время чтения CRM и Ringostat: {taken:%d.%m.%Y %H:%M} (Варшава). Последнее обращение в CRM {P}: {last[P]:%d.%m.%Y %H:%M}; "
               f"последняя дата продажи в CRM {P}: {dmy(pd.Timestamp(max_sale))}."])
    add("t", S)
    add("t", D)
    add("h2", f"Таблица 1. Заказы из рекламы, которых нет в ДАШБОРДЕ {P}: {len(t1)}")
    add("t", t1)
    add("h2", f"Таблица 2. Заказы из рекламы, которые есть в ДАШБОРДЕ {P}, но реклама там не указана: {len(t2)}")
    add("t", t2)
    add("h2", f"Отдельно: в ДАШБОРДЕ {P} указана другая реклама, чем по первому обращению в CRM {P}: {len(other_ad)}")
    add("t", other_ad)
    add("h2", f"Отдельно: реклама совпала с ДАШБОРДОМ {P}, но раньше был контакт в CRM другого проекта: {len(same_early)}")
    add("p", f"Эти заказы входят в {cnt[SAME]} совпавших. Показаны, чтобы было видно, что тот же человек раньше обращался в другой проект.")
    add("t", same_early)
    add("h2", f"Отдельно: заказ из рекламы создан до {dmy(d0)}, продан в периоде, в ДАШБОРДЕ {P} его нет: {len(early)}")
    add("p", f"ДАШБОРД {P} показывает заказы по дате заказа и начинается с {dmy(rows['ts'].min())}, поэтому это не обязательно пропажа.")
    add("t", early)
    add("h2", f"Отдельно: отменены после продажи, из рекламы: {len(canc_ad)} (всего отменённых после продажи {canc})")
    add("t", canc_ad)
    rest = [x for x in items if x["cat"] == CANC and not x["ad"]]
    if rest:
        add("p", "Отменённые не из рекламы: " + ", ".join(f"{x['o']['order']} (продажа {dm(x['o']['sale_date'])}, {x['src']})" for x in rest) + ".")
    add("h2", f"Отдельно: в ДАШБОРДЕ {P} реклама указана, а первое обращение в CRM {P} не рекламное: {len(noad_dash)}")
    add("t", noad_dash)
    add("h2", f"Отдельно: действующие продажи не из рекламы по первому обращению, в ДАШБОРДЕ {P} реклама тоже не указана или заказа нет: {len(noad_all)}")
    add("t", noad_all)
    add("h2", f"Отдельно: заказы ДАШБОРДА {P}, которых нет среди проданных в периоде в CRM {P}: {len(reverse)}")
    add("t", reverse)
    if len(wanted):
        add("h2", f"Заказы, проверенные отдельно: {len(wanted)}")
        add("t", wanted)
    add("h2", "Легенда")
    legend = [f"CRM {cfg['projects'][s]} - лист «{s}» таблицы «Данные по продажам» (перезаписывается из CRM каждую ночь)." for s in [main] + cfg["other"]]
    legend.append(f"ДАШБОРД {P} - выгрузка продаж «{Path(a.client_xlsx).name}».")
    legend += [f"ДАШБОРД {label} - выгрузка продаж «{p.name}»." for label, p, _, _ in extra_raw]
    legend += [
        "Продажа - заказ, у которого в CRM есть «Дата продажи» в периоде. Отменён после продажи - дата отмены не раньше даты продажи.",
        f"Реклама - источник первого обращения телефона в CRM {P} за {M.WINDOW} дней до даты продажи. Рекламой считаются метки: {', '.join(X.ads)}"
        + (" (Facebook только платный, с пометкой cpc)" if cfg.get("fb_cpc_only") else "") + ". Кампании со словом test не отбрасываются.",
        f"Реклама других проектов ({', '.join(cfg['projects'][s] for s in cfg['other'])}) рекламой {P} не считается, но такие контакты названы в примечаниях.",
        "«Телефон» - так CRM помечает номер менеджера, перезвон и обратный звонок. Это не реклама и не потеря метки.",
        "«Строка» - номер строки на листе CRM на время чтения; после ночной перезаписи номера могут сдвинуться.",
        "Следы сайта: gclid (метка клика Google), Supabase (база заявок сайта), Tilda (список заявок конструктора сайта), GA4 (Google Analytics, поминутно).",
        "Ringostat - система учёта звонков. Звонки Ringostat в расчёт источника не входят, только в примечания.",
        f"Заказ в ДАШБОРДЕ ищется по номеру, затем по первым 8 знакам номера, затем по телефону и дате заказа (разница до {M.PHONE_DATE_TOL_DAYS} дней).",
    ]
    add("ul", legend)
    add("h2", "Не проверено и ограничения")
    nv = [
        "Карточки заказов в CRM не открывались: всё по таблице «Данные по продажам» и выгрузкам ДАШБОРДОВ.",
        "Почему заказа нет в ДАШБОРДЕ или не указана реклама - в этих данных не видно.",
        "Два номера заказа у одного телефона: вторая покупка это или дубль, по этим данным не видно.",
        f"CRM {P} начинается с {dmy(first_main)}; обращения раньше этой даты не видны.",
        f"Звонки без метки по следам сайта проверить нельзя; действующих продаж, где первое обращение - такой звонок: {len(nocheck_calls)}"
        + (f" ({', '.join(x['o']['order'] for x in nocheck_calls)})" if nocheck_calls else "") + ".",
        f"Форм без метки, оказавшихся первым обращением и проверенных по следам: {len(unlabeled)}, реклама найдена у {sum(x['restored'] for x in unlabeled)}. "
        "Поминутные данные GA4 хранятся около 60 дней.",
        f"Продажи, где первое обращение не рекламное, а реклама {P} в тех же 60 днях была позже, в рекламу не засчитаны: {len(later_ad)}"
        + (f" ({', '.join(later_ad)})" if later_ad else "") + ".",
        f"Продажи с первым обращением «Телефон»: {len(phone_label)}. Откуда человек узнал номер, в данных нет.",
        f"Заказы, у которых под тем же номером в CRM другого проекта записан ещё один телефон: {len(two_phones)}"
        + (f" ({', '.join(two_phones)})" if two_phones else "") + ". Этот второй телефон в расчёт источника не входит, он указан в примечаниях там, где заказ показан.",
        f"Заказы, где первое обращение в CRM {P} позже даты самого заказа (заказ появился до обращения в этом проекте): {len(after_order)}"
        + (f" ({', '.join(after_order)})" if after_order else "") + ". Реклама у них посчитана по этому более позднему обращению.",
        f"Совпадение с ДАШБОРДОМ {P} проверяется по рекламной системе ({', '.join(X.ads)}), а не по названию кампании.",
        f"Строк Facebook без cpc в CRM {P}: {len(fb_nocpc)}; продаж, где такая строка стала первым обращением: {len(fb_nocpc_sold)}.",
        f"Строк CRM {P} с датой продажи в периоде без номера заказа: {len(noorder)} (в расчёт не входят).",
        "Метки в строках телефонов проданных заказов (строк): " + ", ".join(f"{k} {v}" for k, v in labels.most_common()) + ".",
        f"Дата в ДАШБОРДЕ {P} совпала с «Датой заказа» в CRM {P} у {sum(x == y for x, y in dated)} из {len(dated)} сопоставленных заказов.",
        "Способ, которым заказы найдены в ДАШБОРДЕ: " + ", ".join(f"{k} {v}" for k, v in how.items()) + ".",
        f"Продажи после {dm(pd.Timestamp(max_sale))} в CRM {P} на время чтения отсутствуют.",
    ]
    add("ul", nv)

    out = Path(a.out) if a.out else VAULT_ROOT / "Клиенты" / a.client / "Работы" / f"{date.today():%Y-%m-%d}_сверка_продаж"
    out.mkdir(parents=True, exist_ok=True)
    (out / "10_отчет.md").write_text(f"---\nstatus: черновик, не проверено пользователем\nupdated: {date.today():%Y-%m-%d}\n---\n\n" + render_md(title, B), encoding="utf-8")
    (out / "10_отчет.html").write_text(render_html(title, B), encoding="utf-8")

    all_orders = pd.DataFrame([{**base(it, n), "Результат сверки": CAT_NAME[it["cat"]].format(p=P), "Дата заказа": dmy(it["o"]["order_date"]),
                                "Дата отмены": it["o"]["cancel_date"], "Реклама найдена по следам сайта": it["evidence"] if it["restored"] else "",
                                f"Что написано в ДАШБОРДЕ {P}": dash_text(it), "Как найден в ДАШБОРДЕ": it["how"], NOTE: " ".join(it["notes"])}
                               for n, it in enumerate(items, 1)])
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    w = [6, 38, 15, 12, 17, 10, 14, 34, 120]
    M.add_sheet(wb, "Итог", [("Действующие продажи из рекламы", S), (f"Заказы ДАШБОРДА {P}", D)], [62, 10, 12, 12])
    for name, df in (("Таблица 1", t1), ("Таблица 2", t2), ("Другая реклама", other_ad), ("Созданы до периода", early),
                     ("Отменённые из рекламы", canc_ad), ("ДАШБОРД реклама, CRM нет", noad_dash), ("Не реклама", noad_all),
                     ("Совпало, раньше другой проект", same_early)):
        M.add_sheet(wb, name, [("", df)], w if name != "Отменённые из рекламы" else [6, 38, 15, 12, 17, 10, 14, 34, 12, 40, 120], wrap_all=True)
    M.add_sheet(wb, "ДАШБОРД нет среди продаж CRM", [("", reverse)], [40, 15, 18, 20, 120], wrap_all=True)
    M.add_sheet(wb, "Все заказы", [("", all_orders)], [6, 38, 15, 12, 17, 10, 22, 34, 50, 12, 12, 40, 70, 22, 120])
    M.add_sheet(wb, "Легенда", [("Легенда", legend), ("Не проверено и ограничения", nv)], [170])
    xlsx = out / f"Сверка_продаж_{d0}_{d1}.xlsx"
    wb.save(xlsx)
    csv = out / f"Сверка_продаж_{d0}_{d1}_все_заказы.csv"
    all_orders.to_csv(csv, index=False, encoding="utf-8-sig")

    print(title)
    for line in B[1][1]:
        print(line)
    print(S.to_string(index=False))
    print(D.to_string(index=False))
    for name, df in (("Таблица 1", t1), ("Таблица 2", t2), ("Другая реклама", other_ad), ("Созданы до периода", early), ("Отменённые из рекламы", canc_ad),
                     ("ДАШБОРД реклама, CRM нет", noad_dash), ("Совпало, но раньше контакт в другом проекте", same_early)):
        print(f"\n=== {name} ({len(df)}) ===")
        if len(df):
            print(df[["№", "Номер заказа", "Дата продажи", "Первое обращение", "Звонок/форма", "Реклама", "Кампания"]].to_string(index=False))
    print(f"\n=== Строки ДАШБОРДА вне продаж CRM ({len(reverse)}) ===")
    print(reverse.to_string(index=False))
    for r in wanted.itertuples(index=False):
        print(f"\nОтдельно {r[0]}: {r[1]}\n  {r[2]}")
    print("\n=== Не проверено ===")
    print("\n".join(nv))
    print(f"\nОтчёт: {out / '10_отчет.md'}\n       {out / '10_отчет.html'}\nExcel: {xlsx}\nCSV:   {csv}")
