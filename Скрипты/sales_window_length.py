#!/usr/bin/env python
# coding: utf-8
"""Какой длины делать окно «заявка → продажа» (30 / 45 / 60 / 90 дней) — ТОЛЬКО ЧТЕНИЕ (2026-12-10).

Зачем. В единой схеме дашборда номер телефона открывает окно первым касанием, всё внутри окна — повторы, продажа идёт на источник первого касания окна.
Скрипт показывает на одном и том же наборе проданных заказов, что меняет длина окна.

Правила (для ProfiMet: `Клиенты/ProfiMet/Работы/2026-12-09_привязка_продаж_к_лестнице/05_методика_для_клиента.md`, разделы 1-5):
  касание — звонок или форма из выгрузки CRM; без номера, выдуманные номера и метка test / test не считаются;
  окно открывается первым касанием номера, W-й день включительно (разница календарных дней ≤ W), на W+1 или позже — новое окно (новая заявка);
  продажа — номер заказа с датой продажи; берётся самое раннее обращение с этим номером заказа; источник продажи — источник первого касания окна,
  в которое это обращение попало.

Что считает.
  A — расстояние в календарных днях от самого первого касания номера (вся история) до самого раннего обращения с номером заказа (доли ≤ W и дольше, по месяцам);
  B — для каждой длины окна: продажи по источникам, сколько заказов меняют источник против базового окна (и из какого в какой), число заявок (открытых окон) в периоде;
  C — то же, что A, по заказам, у номера которых до заказа было касание из --focus (по умолчанию Google Ads / Facebook);
  проверки чувствительности: заказ по строкам всех сайтов касаний; расстояние до «Даты заказа» вместо первой строки.
Период — по дате самого раннего обращения с номером заказа (часовой пояс клиента).

Режим: только чтение. Пишет только в --out-dir: `длина_окна_таблицы.md` и `длина_окна_заказы.csv`. Во внешние системы не пишет, --execute нет.
Загрузка данных клиента — функция в `LOADERS` (сейчас ProfiMet); расчёт от клиента не зависит.

Запуск (из папки Скрипты, без -I):
    PYTHONUTF8=1 python sales_window_length.py --client ProfiMet [--from 2026-08-01] [--to ВЧЕРА] [--windows 30,45,60,90] [--base-window 60]
        [--out-dir путь] [--cache путь.pkl] [--refresh] [--show-orders 123,456]
`--cache`: файл есть — выгрузка берётся из него (дата сохранения печатается), нет — читается заново и сохраняется; `--refresh` — перечитать в любом случае.
Без `--cache` выгрузка каждый раз читается заново. `--show-orders` — сырые строки номера по этим заказам для ручной проверки (файлы не пишутся).
"""
import argparse
import pickle
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
SOURCE_ROWS = ["Google Ads", "Facebook", "YouTube", "Телефон", "Нет метки", "Прочее"]


# ============================================================ загрузчик клиента (ProfiMet)
def load_profimet(cache, refresh):
    """Возвращает словарь:
    rows — все строки выгрузки по сайтам касаний (колонки: ts, day, key, phone, type, src, site, utm_source, utm_medium, order, sale_date, cancel_date,
           order_date, row, excluded — причина исключения или ""), отсортированы по времени;
    main_site, tz, focus (источники для блока C), meta (строки «откуда данные»), last_rows (сайт → время последней строки)."""
    from profimet_our_leads import TEST_PHONES
    from profimet_sales_vs_ringostat import ATTRIBUTION_SITES, SHEET_ID, load_sheet

    tz, main_site = "Europe/Warsaw", "mocnaszklarnia.pl"
    cache = Path(cache) if cache else None
    if cache and cache.exists() and not refresh:
        sheet = pickle.load(open(cache, "rb"))
        read_note = f"кэш {cache.name}, сохранён {datetime.fromtimestamp(cache.stat().st_mtime):%Y-%m-%d %H:%M} (заново не читалась)"
    else:
        sheet = load_sheet(SHEET_ID, with_row=True)
        read_note = f"прочитана заново {datetime.now():%Y-%m-%d %H:%M}"
        if cache:
            pickle.dump(sheet, open(cache, "wb"))
    r = sheet[sheet["site"].isin(ATTRIBUTION_SITES)].copy()
    r["key"] = r["p9"]
    r["day"] = r["ts"].dt.tz_convert(tz).dt.date
    fake = set(TEST_PHONES) | {d * 9 for d in "0123456789"} | {"987654321"}
    r["excluded"] = ""
    r.loc[(r["utm_source"].str.lower() == "test") & (r["utm_medium"].str.lower() == "test"), "excluded"] = "метка test / test"
    r.loc[r["key"].isin(fake), "excluded"] = "выдуманный номер"
    r.loc[r["key"].str.len() < 9, "excluded"] = "нет номера"
    last = {s: g["ts"].max().tz_convert(tz) for s, g in r.groupby("site")}
    meta = [f"Выгрузка CRM (Google-таблица {SHEET_ID}, `profimet_sales_vs_ringostat.load_sheet`): {read_note}",
            "Касания: сайты " + " и ".join(ATTRIBUTION_SITES) + f", с {r['day'].min():%d.%m.%Y}; последняя строка: "
            + ", ".join(f"{s} {t:%d.%m.%Y %H:%M}" for s, t in last.items()) + " (Варшава)",
            f"Заказы — основного сайта {main_site}. Источник — колонка «Источник (как в CRM)» как есть, без проверки форм по Supabase / Tilda / GA4"]
    return {"rows": r, "main_site": main_site, "tz": tz, "focus": ["Google Ads", "Facebook"], "meta": meta, "last_rows": last}


LOADERS = {"ProfiMet": load_profimet}


# ============================================================ расчёт (от клиента не зависит)
def src_group(s):
    s = s or "Нет метки"
    return s if s in SOURCE_ROWS else "Прочее"


def clean_touches(rows):
    t = rows[rows["excluded"] == ""].sort_values("ts", kind="mergesort").reset_index(drop=True)
    t["grp"] = t["src"].map(src_group)
    return t


def window_openers(touches, window):
    """Для каждого касания — индекс касания, открывшего его окно (touches отсортированы по времени)."""
    opened, out = {}, []
    for i, (key, day) in enumerate(zip(touches["key"], touches["day"])):
        cur = opened.get(key)
        if cur is None or (day - cur[1]).days > window:
            cur = opened[key] = (i, day)
        out.append(cur[0])
    return out


def sold_orders(rows, touches, order_sites):
    """Проданные заказы основного сайта: самое раннее чистое обращение с номером заказа (строки сайтов order_sites).
    order_sites[0] — основной сайт: по нему определяется набор заказов и дата продажи."""
    main = rows[(rows["site"] == order_sites[0]) & (rows["order"] != "")]
    info = {}
    for order, g in main.groupby("order"):
        sd = [d for d in g["sale_date"] if d]
        if not sd:
            continue
        cd = [d for d in g["cancel_date"] if d]
        od = [d for d in g["order_date"] if d]
        info[order] = {"sale_date": min(sd), "order_date": min(od)[:10] if od else "", "cancelled_later": bool(cd) and max(cd) >= min(sd)}
    linked = touches[touches["site"].isin(order_sites) & touches["order"].isin(list(info))]
    first = linked.groupby("order", sort=False).head(1)
    n_phones = linked.groupby("order")["key"].nunique()
    recs = [{"order": o, "idx": i, "key": k, "ts": ts, "day": d, "n_phones": int(n_phones[o]), **info[o]}
            for i, o, k, ts, d in zip(first.index, first["order"], first["key"], first["ts"], first["day"])]
    return pd.DataFrame(recs), sorted(set(info) - set(first["order"]))


def enrich(orders, touches, windows, focus):
    """Расстояние до первого касания номера, признаки и источник заказа для каждой длины окна."""
    o = orders.copy()
    first = touches.groupby("key", sort=False).head(1).set_index("key")
    o["first_day"] = o["key"].map(first["day"])
    o["first_grp"] = o["key"].map(first["grp"])
    o["dist"] = [(d - f).days for d, f in zip(o["day"], o["first_day"])]
    foc = touches[touches["src"].isin(focus)]
    first_foc = foc.groupby("key")["ts"].min().to_dict()
    o["focus_before"] = [k in first_foc and first_foc[k] <= ts for k, ts in zip(o["key"], o["ts"])]
    o["focus_ever"] = o["key"].isin(list(first_foc))
    # был ли у номера раньше другой проданный заказ (повторный покупатель — частая причина большого расстояния)
    earliest_sold = o.groupby("key")["ts"].min().to_dict()
    o["earlier_sold"] = [earliest_sold[k] < ts for k, ts in zip(o["key"], o["ts"])]
    for w in windows:
        op = window_openers(touches, w)
        idx = [op[i] for i in o["idx"]]
        o[f"src_{w}"] = touches["grp"].to_numpy()[idx]
        o[f"open_{w}"] = touches["day"].to_numpy()[idx]
    return o


def leads(touches, windows, frm, to):
    """Открытые окна (заявки) с датой открытия в периоде по источникам."""
    out = {}
    for w in windows:
        op = window_openers(touches, w)
        is_open = [i == j for i, j in enumerate(op)]
        x = touches[pd.Series(is_open, index=touches.index) & (touches["day"] >= frm) & (touches["day"] <= to)]
        out[w] = x["grp"].value_counts().reindex(SOURCE_ROWS, fill_value=0)
    return out


# ============================================================ таблицы
def pct(n, total):
    return f"{100 * n / total:.1f}%".replace(".", ",") if total else "—"


def cell(n, total):
    return f"{n} ({pct(n, total)})" if total else "—"


def md(header, rows):
    return "\n".join(["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
                     + ["| " + " | ".join(str(v) for v in r) + " |" for r in rows])


def months_of(o):
    return sorted({d.strftime("%Y-%m") for d in o["day"]})


def distance_table(o, windows, zero=True):
    """zero=False — без колонки «в тот же день» (для набора, где расстояний 0 нет)."""
    head = ["Месяц заказа", "Заказов (100%)"] + (["в тот же день (0 дн)"] if zero else []) + [f"≤{w} дн" for w in windows] + [f">{max(windows)} дн", "максимум, дн"]
    rows = []
    ym = o["day"].map(lambda d: d.strftime("%Y-%m"))
    for m in months_of(o) + ["Всего"]:
        x = o if m == "Всего" else o[ym == m]
        n = len(x)
        rows.append([m, n] + ([cell(int((x["dist"] == 0).sum()), n)] if zero else []) + [cell(int((x["dist"] <= w).sum()), n) for w in windows]
                    + [cell(int((x["dist"] > max(windows)).sum()), n), int(x["dist"].max()) if n else "—"])
    return md(head, rows)


def distance_notes(o, base):
    nz = o[o["dist"] > 0]
    q = ", ".join(f"{int(p * 100)}% — до {int(nz['dist'].quantile(p, interpolation='higher'))} дн" for p in (0.5, 0.75, 0.9, 0.95)) if len(nz) else "—"
    far = o[o["dist"] > base]
    return (f"Заказы с расстоянием не 0 дней ({len(nz)}): {q}.\n\n"
            f"Заказов с расстоянием больше {base} дн: {len(far)}; у {int(far['earlier_sold'].sum())} из них у этого номера раньше уже был другой проданный заказ "
            f"(за всю историю выгрузки). Источник самого первого касания у них: " + (", ".join(f"{k} {v}" for k, v in far["first_grp"].value_counts().items()) or "—") + ".")


def sales_table(o, windows, base, sources=SOURCE_ROWS, label="окно {}"):
    """windows — любые ключи вариантов (колонки o[f"src_{ключ}"]); label — подпись колонки, sources — строки источников."""
    n = len(o)
    rows = []
    for s in sources:
        b = int((o[f"src_{base}"] == s).sum())
        r = [s]
        for w in windows:
            v = int((o[f"src_{w}"] == s).sum())
            r.append(cell(v, n) + ("" if w == base else f" [{v - b:+d}]"))
        rows.append(r)
    rows.append(["Всего заказов"] + [n] * len(windows))
    return md(["Источник продажи"] + [label.format(w) for w in windows], rows)


def transitions_table(o, windows, base, sources=SOURCE_ROWS, label="окно {}", open_note="Окно открыто другим днём (источник тот же или другой)"):
    others = [w for w in windows if w != base]
    pairs = sorted({(a, b) for w in others for a, b in zip(o[f"src_{base}"], o[f"src_{w}"]) if a != b},
                   key=lambda p: (sources.index(p[0]), sources.index(p[1])))
    rows = [[f"{a} → {b}"] + [int(((o[f"src_{base}"] == a) & (o[f"src_{w}"] == b)).sum()) for w in others] for a, b in pairs]
    rows.append([f"Всего меняют источник (из {len(o)})"] + [cell(int((o[f"src_{base}"] != o[f"src_{w}"]).sum()), len(o)) for w in others])
    rows.append([open_note] + [cell(int((o[f"open_{base}"] != o[f"open_{w}"]).sum()), len(o)) for w in others])
    return md([f"Было при {base} → стало"] + [label.format(w) for w in others], rows)


def leads_table(ld, windows, base, sources=SOURCE_ROWS, label="окно {}"):
    rows = []
    for s in sources + ["Всего заявок"]:
        r = [s]
        for w in windows:
            total = int(ld[w].sum())
            v = total if s == "Всего заявок" else int(ld[w][s])
            b = int(ld[base].sum()) if s == "Всего заявок" else int(ld[base][s])
            txt = str(v) if s == "Всего заявок" else cell(v, total)
            if w != base:
                txt += f" [{v - b:+d}" + (f", {100 * (v - b) / b:+.1f}%".replace(".", ",") if b else "") + "]"
            r.append(txt)
        rows.append(r)
    return md(["Источник заявки"] + [label.format(w) for w in windows], rows)


# ============================================================ ручная проверка
def show_orders(data, o, touches, windows, wanted):
    r = data["rows"]
    for order in wanted:
        x = o[o["order"] == order]
        if x.empty:
            print(f"\nЗаказ {order}: нет среди проданных заказов периода")
            continue
        x = x.iloc[0]
        print(f"\n=== Заказ {order}, номер ...{x['key']}, продажа {x['sale_date']}, дата заказа {x['order_date']}; расстояние {x['dist']} дн")
        print("Сырые строки номера (лист, строка листа, время, тип, источник, номер заказа, дата продажи, исключение):")
        for t in r[r["key"] == x["key"]].itertuples():
            print(f"  {t.site} стр.{t.row} | {t.ts_raw} | {t.type} | {t.src or 'Нет метки'} | {t.order or '—'} | {t.sale_date or '—'} | {t.excluded or ''}")
        print("Результат скрипта: " + "; ".join(f"окно {w}: открыто {x[f'open_{w}']:%d.%m.%Y}, источник {x[f'src_{w}']}" for w in windows))


def main():
    ap = argparse.ArgumentParser(description="Длина окна «заявка → продажа»: расстояние до первого касания и продажи/заявки по источникам при разных окнах. Только чтение.")
    ap.add_argument("--client", choices=sorted(LOADERS), default="ProfiMet")
    ap.add_argument("--from", dest="frm", default="2026-08-01", help="начало периода заказов (по самому раннему обращению с номером заказа)")
    ap.add_argument("--to", dest="to", default=(date.today() - timedelta(days=1)).isoformat(), help="конец периода, по умолчанию вчера")
    ap.add_argument("--windows", default="30,45,60,90", help="длины окна через запятую")
    ap.add_argument("--base-window", type=int, default=60, help="с каким окном сравнивать")
    ap.add_argument("--cache", default=None, help="pickle выгрузки CRM: читается, если есть, иначе создаётся")
    ap.add_argument("--refresh", action="store_true", help="перечитать выгрузку, даже если кэш есть")
    ap.add_argument("--out-dir", default=None, help="по умолчанию Клиенты/<клиент>/Статистика")
    ap.add_argument("--show-orders", default=None, help="номера заказов через запятую: показать сырые строки и результат")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    frm, to = date.fromisoformat(a.frm), date.fromisoformat(a.to)
    windows = sorted({int(x) for x in a.windows.split(",")} | {a.base_window})
    base = a.base_window
    data = LOADERS[a.client](a.cache, a.refresh)
    rows, focus = data["rows"], data["focus"]
    sites = [data["main_site"]] + sorted(set(rows["site"]) - {data["main_site"]})
    touches = clean_touches(rows)

    def build(order_sites):
        orders, lost = sold_orders(rows, touches, order_sites)
        x = enrich(orders, touches, windows, focus)          # по всей истории: «раньше был другой проданный заказ» видит и заказы до периода
        return x[(x["day"] >= frm) & (x["day"] <= to)].copy(), lost

    o, lost = build(sites[:1])
    if a.show_orders:
        show_orders(data, o, touches, windows, [x.strip() for x in a.show_orders.split(",")])
        return
    ld = leads(touches, windows, frm, to)

    period = f"{frm:%d.%m.%Y} - {to:%d.%m.%Y}"
    focus_txt = " или ".join(focus)
    src_note = "выгрузка CRM"
    L = [f"Клиент {a.client}, период заказов {period} (по дате самого раннего обращения с номером заказа). Только чтение."]
    L += [f"- {m}" for m in data["meta"]]
    stale = [f"{s} ({t:%d.%m.%Y})" for s, t in data["last_rows"].items() if t.date() < date.today() - timedelta(days=1)]
    L.append("- Свежесть: " + (f"основной сайт — последняя строка {data['last_rows'][data['main_site']]:%d.%m.%Y %H:%M}; "
                              + ("старше вчерашнего дня: " + ", ".join(stale) if stale else "все листы не старше вчерашнего дня")))
    exc = rows[rows["excluded"] != ""]
    L.append(f"- Исключено строк за всю историю: {len(exc)} из {len(rows)} (" + ", ".join(f"{k} {v}" for k, v in exc["excluded"].value_counts().items())
             + f"); касаний осталось {len(touches)}, номеров {touches['key'].nunique()}")
    L.append(f"- Проданных заказов в периоде: {len(o)}; отменены после продажи (в счёт входят): {int(o['cancelled_later'].sum())}; "
             f"с двумя и более номерами (берётся номер самого раннего обращения): {int((o['n_phones'] > 1).sum())}; проданных заказов всей истории без единой чистой строки: {len(lost)}")

    L.append("\n## A. Сколько дней от самого первого касания номера до заказа\n")
    L.append(f"Период: {period}. Источник: {src_note}, история касаний с начала выгрузки. 100% — все проданные заказы строки. Колонки «≤N дн» накопительные.\n")
    L.append(distance_table(o, windows))
    nz = o[o["dist"] > 0]
    L.append(f"\n### A2. То же только по заказам, где расстояние не 0 дней\n")
    L.append(f"Период: {period}. Источник: {src_note}. 100% — проданные заказы строки с расстоянием 1 день и больше.\n")
    L.append(distance_table(nz, windows, zero=False))
    L.append("\n" + distance_notes(o, base))

    L.append("\n## B. Что меняет длина окна (один и тот же набор заказов)\n")
    L.append(f"### B1. Продажи по источникам\n\nПериод: {period}. Источник: {src_note}. 100% — все {len(o)} проданных заказов. В скобках [] — разница с окном {base}. «Прочее» включает Google SEO.\n")
    L.append(sales_table(o, windows, base))
    L.append(f"\n### B2. Какие заказы меняют источник против окна {base}\n\nПериод: {period}. Источник: {src_note}. 100% — все {len(o)} проданных заказов.\n")
    L.append(transitions_table(o, windows, base))
    L.append(f"\nУ заказов окно открыто раньше начала периода: " + ", ".join(f"окно {w} — {int((o[f'open_{w}'] < frm).sum())}" for w in windows) + ".")
    L.append(f"\n### B3. Заявки (окна, открытые в периоде) по источникам первого касания\n\nПериод открытия окна: {period}. Источник: {src_note}, все номера (не только с заказом). "
             f"100% — все заявки этого окна. В скобках [] — разница с окном {base}.\n")
    L.append(leads_table(ld, windows, base))

    c = o[o["focus_before"]]
    L.append(f"\n## C. Заказы, где у номера до заказа было касание {focus_txt}\n")
    L.append(f"Период: {period}. Источник: {src_note}. 100% — проданные заказы строки, у номера которых было хотя бы одно касание {focus_txt} не позже самого раннего обращения с номером заказа "
             f"(таких {len(c)} из {len(o)}; если считать и касания после заказа — {int(o['focus_ever'].sum())}). Расстояние — от самого первого касания номера из любого источника.\n")
    L.append(distance_table(c, windows))
    L.append(f"\n### C2. Те же заказы с расстоянием не 0 дней\n")
    L.append(f"Период: {period}. Источник: {src_note}. 100% — заказы раздела C с расстоянием 1 день и больше.\n")
    L.append(distance_table(c[c["dist"] > 0], windows, zero=False))
    L.append("\n" + distance_notes(c, base))

    # чувствительность
    L.append("\n## D. Проверки чувствительности\n")
    o2, _ = build(sites)
    j = o.set_index("order").join(o2.set_index("order"), rsuffix="_all", how="inner")
    L.append(f"### D1. Самое раннее обращение с номером заказа искать по всем сайтам касаний (а не только по основному)\n\nПериод: {period}. Источник: {src_note}. "
             f"Заказов {len(o2)} (в основном расчёте {len(o)}); самое раннее обращение сдвинулось раньше у {int((j['idx'] != j['idx_all']).sum())} заказов.\n")
    L.append(md(["Показатель"] + [f"окно {w}" for w in windows],
                [["доля заказов с расстоянием ≤ окна, основной расчёт"] + [cell(int((o["dist"] <= w).sum()), len(o)) for w in windows],
                 ["то же, по всем сайтам"] + [cell(int((o2["dist"] <= w).sum()), len(o2)) for w in windows],
                 ["заказов с другим источником против основного расчёта"] + [int((j[f"src_{w}"] != j[f"src_{w}_all"]).sum()) for w in windows]]
                + [[f"продаж {s}: основной / все сайты"] + [f"{int((o[f'src_{w}'] == s).sum())} / {int((o2[f'src_{w}'] == s).sum())}" for w in windows] for s in focus]))
    od = o[o["order_date"] != ""].copy()
    od["dist"] = [max((date.fromisoformat(x) - f).days, 0) for x, f in zip(od["order_date"], od["first_day"])]
    later = sum(date.fromisoformat(x) < d for x, d in zip(od["order_date"], od["day"]))
    L.append(f"\n### D2. Расстояние до «Даты заказа» вместо самого раннего обращения с номером заказа\n\nПериод: {period}. Источник: {src_note}, колонка «Дата заказа». "
             f"100% — {len(od)} заказов с заполненной датой. У {later} заказов «Дата заказа» раньше самого раннего обращения с этим номером заказа.\n")
    L.append(distance_table(od, windows))

    out_dir = Path(a.out_dir) if a.out_dir else ROOT / "Клиенты" / a.client / "Статистика"
    out_dir.mkdir(parents=True, exist_ok=True)
    text = "\n".join(L) + "\n"
    (out_dir / "длина_окна_таблицы.md").write_text(text, encoding="utf-8")
    csv = pd.DataFrame({"Заказ": o["order"], "Телефон (последние 9)": o["key"], "Самое раннее обращение с номером заказа": o["day"], "Дата заказа": o["order_date"],
                        "Дата продажи": o["sale_date"], "Самое первое касание номера": o["first_day"], "Источник самого первого касания": o["first_grp"],
                        "Расстояние, дней": o["dist"], f"Было касание {focus_txt} до заказа": o["focus_before"].map({True: "да", False: "нет"}),
                        "Раньше был другой проданный заказ": o["earlier_sold"].map({True: "да", False: "нет"})})
    for w in windows:
        csv[f"Окно {w}: открыто"] = o[f"open_{w}"]
        csv[f"Окно {w}: источник"] = o[f"src_{w}"]
    for w in windows:
        if w != base:
            csv[f"Источник {w} ≠ {base}"] = (o[f"src_{w}"] != o[f"src_{base}"]).map({True: "да", False: "нет"})
    csv.sort_values(["Самое раннее обращение с номером заказа", "Заказ"]).to_csv(out_dir / "длина_окна_заказы.csv", index=False, encoding="utf-8-sig")
    print(text)
    print(f"Таблицы: {out_dir / 'длина_окна_таблицы.md'}\nCSV: {out_dir / 'длина_окна_заказы.csv'}")


if __name__ == "__main__":
    main()
