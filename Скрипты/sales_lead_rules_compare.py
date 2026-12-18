#!/usr/bin/env python
# coding: utf-8
"""Два правила «когда заявка новая»: окно от первого касания против молчания номера — ТОЛЬКО ЧТЕНИЕ (2026-12-10).

Зачем. Сравнить на одной выгрузке CRM и одном наборе проданных заказов:
  W   — окно --window дней от первого касания (--window-й день включительно), дальше новое окно;
  S N — молчание: новая история, только если с ПРЕДЫДУЩЕГО касания номера прошло больше N дней (--silence 30,60).
Считает заявки по источникам, продажи по источникам и переходы против W, длину историй до заказа и «Помог в продажах».

Общие правила обоих вариантов:
  касание — строка выгрузки CRM (входящий звонок или форма); без номера, выдуманные номера, test / test и звонки с тегом из --exclude-reasons
  (колонка «Причина», по умолчанию Opinia) не считаются;
  перезвон: если новое окно / историю открывает касание с источником --callback-source («Телефон»), номер уже обращался и ещё не купил
  (--bought-scope ever: ни одной продажи раньше этого дня; since-lead: ни одной с начала предыдущей заявки), новой заявки нет, источник
  наследуется (по цепочке);
  продажа — самое раннее обращение с номером заказа → его заявка → источник её первого касания;
  «Помог» — другие источники того же номера, каждый не больше 1 на заказ, не позже даты продажи; касания в день прошлой покупки и раньше не берутся.
    W: за --help-days дней до даты продажи; W (способ Б): от первого касания заявки, на которое записана продажа; S: касания этой же заявки.

Режим: только чтение. Пишет только --out (таблицы .md) и рядом <имя>_заказы.csv (телефон — последние 4 цифры). --execute нет.
Загрузка клиента, выбор проданных заказов, окна и таблицы — из `sales_window_length.py` (LOADERS, clean_touches, window_openers, sold_orders).

Запуск (из папки Скрипты, без -I):
    PYTHONUTF8=1 python sales_lead_rules_compare.py --client ProfiMet [--from 2026-08-01] [--to ВЧЕРА] [--window 60] [--silence 30,60]
        [--help-days 60] [--exclude-reasons Opinia] [--callback-source Телефон] [--bought-scope ever|since-lead] [--cache путь.pkl] [--refresh]
        [--out путь.md] [--show-orders id1,id2]
`--show-orders` — касания номера по этим заказам и результат всех вариантов (файлы не пишутся).
"""
import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from sales_window_length import (LOADERS, ROOT, cell, clean_touches, leads_table, md, sales_table, sold_orders, transitions_table,
                                 window_openers)

SOURCES = ["Google Ads", "Facebook", "YouTube", "Google SEO", "Телефон", "Нет метки", "Прочее"]
DIST_BINS = [("в тот же день (0 дн)", 0, 0), ("1-30 дн", 1, 30), ("31-60 дн", 31, 60), ("61-90 дн", 61, 90), ("91-180 дн", 91, 180),
             ("больше 180 дн", 181, 10 ** 6)]


# ============================================================ правила
def exclude_reasons(rows, reasons):
    """Помечает входящие звонки с тегом из reasons (колонка «Причина»). Возвращает (копия rows, все строки-звонки с тегом до пометки)."""
    r = rows.copy()
    wanted = {x.strip().lower() for x in reasons if x.strip()}
    tagged = (r["type"] == "звонок") & r["reason"].str.strip().str.lower().isin(wanted)
    found = r[tagged].copy()
    r.loc[tagged & (r["excluded"] == ""), "excluded"] = "тег " + ", ".join(reasons)
    return r, found


def source_of(s, sources):
    s = s or "Нет метки"
    return s if s in sources else "Прочее"


def touches_of(rows):
    t = clean_touches(rows)
    t["grp"] = t["src"].map(lambda s: source_of(s, SOURCES))
    return t


def silence_openers(touches, days):
    """Для каждого касания — индекс касания, открывшего его историю: новая история, если с предыдущего касания номера прошло больше days дней."""
    opened, last, out = {}, {}, []
    for i, (key, day) in enumerate(zip(touches["key"], touches["day"])):
        if key not in last or (day - last[key]).days > days:
            opened[key] = i
        last[key] = day
        out.append(opened[key])
    return out


def purchases(rows):
    """номер → [(дата продажи, номер заказа)] по всем сайтам касаний."""
    x = rows[rows["order"] != ""]
    sale = x[x["sale_date"] != ""].groupby("order")["sale_date"].min()
    pairs = x[x["order"].isin(sale.index) & (x["key"].str.len() >= 9)][["key", "order"]].drop_duplicates()
    out = {}
    for key, order in zip(pairs["key"], pairs["order"]):
        out.setdefault(key, []).append((date.fromisoformat(sale[order][:10]), order))
    return {k: sorted(v) for k, v in out.items()}


def lead_roots(touches, openers, bought, callback_src, scope="ever", after_purchase="new"):
    """Правило перезвона поверх окон / историй. Возвращает (для каждого касания — индекс первого касания его заявки,
    множество касаний-перезвонов, открывших окно / историю без новой заявки). callback_src=None — правило выключено.
    after_purchase: "new" (по умолчанию, схема) — перезвон продолжает прежнюю историю, только если номер ещё не купил;
    "continue" (вариант «А», расчёт для себя) — продолжает всегда, условие «ещё не купил» не применяется."""
    keys, days, grp = touches["key"].to_numpy(), touches["day"].to_numpy(), touches["grp"].to_numpy()
    root_of, last_root, inherited = {}, {}, set()
    for i, j in enumerate(openers):
        if i != j:
            continue
        key, root = keys[i], i
        prev = last_root.get(key)
        if callback_src and prev is not None and grp[i] == callback_src:
            since = days[prev] if scope == "since-lead" else date.min
            if after_purchase == "continue" or not any(since <= p < days[i] for p, _ in bought.get(key, [])):
                root = prev
                inherited.add(i)
        root_of[i] = last_root[key] = root
    return [root_of[j] for j in openers], inherited


def build_variants(touches, bought, window, silence, callback_src, scope):
    """ключ варианта → (roots, inherited, openers)."""
    ops = {"W": window_openers(touches, window)}
    ops.update({f"S{n}": silence_openers(touches, n) for n in silence})
    return {v: lead_roots(touches, op, bought, callback_src, scope) + (op,) for v, op in ops.items()}


def lead_counts(touches, roots, frm, to):
    is_lead = pd.Series([i == r for i, r in enumerate(roots)], index=touches.index)
    x = touches[is_lead & (touches["day"] >= frm) & (touches["day"] <= to)]
    return x["grp"].value_counts().reindex(SOURCES, fill_value=0)


def order_table(orders, touches, variants):
    o = orders.copy()
    grp, days = touches["grp"].to_numpy(), touches["day"].to_numpy()
    for v, (roots, _, _) in variants.items():
        idx = [roots[i] for i in o["idx"]]
        o[f"root_{v}"] = idx
        o[f"src_{v}"] = grp[idx]
        o[f"open_{v}"] = days[idx]
        o[f"dist_{v}"] = [(d - days[r]).days for d, r in zip(o["day"], idx)]
    return o


def helpers(o, touches, variants, bought, help_days):
    """Для каждого заказа и способа счёта «Помог» — множество источников. Способы: W (help_days до продажи), Wb, S<N>."""
    by_key = {k: list(g.index) for k, g in touches.groupby("key", sort=False)}
    days, grp = touches["day"].to_numpy(), touches["grp"].to_numpy()
    out = {m: [] for m in ["W", "Wb"] + [v for v in variants if v != "W"]}
    for x in o.to_dict("records"):
        sold = date.fromisoformat(x["sale_date"][:10])
        prev = max((p for p, order in bought.get(x["key"], []) if p < sold and order != x["order"]), default=None)
        pool = [i for i in by_key[x["key"]] if days[i] <= sold and (prev is None or days[i] > prev)]
        for m in out:
            if m == "W":
                take, credited = [i for i in pool if (sold - days[i]).days <= help_days], x["src_W"]
            elif m == "Wb":
                take, credited = [i for i in pool if i >= x["root_W"]], x["src_W"]
            else:
                roots = variants[m][0]
                take, credited = [i for i in pool if roots[i] == x[f"root_{m}"]], x[f"src_{m}"]
            out[m].append({grp[i] for i in take} - {credited})
    return out


# ============================================================ таблицы
def dist_table(o, cols, labels):
    n = len(o)
    rows = [[name] + [cell(int(((o[f"dist_{v}"] >= a) & (o[f"dist_{v}"] <= b)).sum()), n) for v in cols] for name, a, b in DIST_BINS]
    rows.append(["максимум, дн"] + [int(o[f"dist_{v}"].max()) for v in cols])
    return md(["От начала заявки (истории) до заказа"] + [labels[v] for v in cols], rows)


def long_table(o, cols, labels, bought, limit):
    rows = []
    for v in cols:
        far = o[o[f"dist_{v}"] > limit]
        bought_before = sum(any(p < d for p, order in bought.get(k, []) if order != cur) for k, d, cur in zip(far["key"], far["day"], far["order"]))
        rows.append([labels[v], cell(len(far), len(o)), f"{bought_before} из {len(far)}", f"{int(far['earlier_sold'].sum())} из {len(far)}"])
    return md(["Вариант", f"Заказов, где от начала заявки больше {limit} дн (из {len(o)})", "из них: до появления заказа номер уже купил (по дате продажи)",
               "из них: был другой проданный заказ с более ранним обращением (как в 55_)"], rows)


def help_table(o, help_sets, cols, labels):
    n = len(o)
    rows = []
    for s in SOURCES:
        rows.append([s] + [f"{sum(s in h for h in help_sets[m])}" for m in cols])
    rows.append(["Всего единиц «помог»"] + [sum(len(h) for h in help_sets[m]) for m in cols])
    rows.append([f"Заказов хотя бы с одним «помог» (из {n})"] + [cell(sum(bool(h) for h in help_sets[m]), n) for m in cols])
    return md(["Источник, который помог"] + [labels[m] for m in cols], rows)


def after_sale(o, cols, sources):
    """Заказы, где заявка, на которую записана продажа, начата ПОЗЖЕ даты продажи: по вариантам и источникам."""
    sold = [date.fromisoformat(s[:10]) for s in o["sale_date"]]
    masks = {v: pd.Series([d > s for d, s in zip(o[f"open_{v}"], sold)], index=o.index) for v in cols}
    rows = [[src] + [int((masks[v] & (o[f"src_{v}"] == src)).sum()) for v in cols] for src in sources]
    rows.append([f"Всего (из {len(o)})"] + [int(masks[v].sum()) for v in cols])
    return md(["Источник продажи"] + cols, rows)


def show_orders(data, o, touches, variants, help_sets, labels, help_labels, wanted):
    r = data["rows"]
    for order in wanted:
        pos = [i for i, x in enumerate(o["order"]) if x == order]
        if not pos:
            print(f"\nЗаказ {order}: нет среди проданных заказов периода")
            continue
        x = o.iloc[pos[0]]
        print(f"\n=== Заказ {order}, номер ...{x['key'][-4:]}, дата продажи {x['sale_date']}, дата заказа {x['order_date']}, "
              f"самое раннее обращение с номером заказа {x['day']:%d.%m.%Y}")
        print("Все строки номера (лист, строка, время, тип, источник, номер заказа, дата продажи, причина-тег, исключение):")
        for t in r[r["key"] == x["key"]].itertuples():
            tag = t.reason if t.reason.strip().lower() == "opinia" else ""
            print(f"  {t.site} стр.{t.row} | {t.ts_raw[:16]} | {t.type} | {t.src or 'Нет метки'} | {(t.order or '—')[:13]} | {t.sale_date or '—'} | {tag} | {t.excluded}")
        for v in variants:
            print(f"  {labels[v]}: заявка от {x[f'open_{v}']:%d.%m.%Y}, источник {x[f'src_{v}']}")
        print("  Помог: " + "; ".join(f"{help_labels[m]}: {', '.join(sorted(h[pos[0]])) or '—'}" for m, h in help_sets.items()))


def main():
    ap = argparse.ArgumentParser(description="Заявки и продажи: окно от первого касания против молчания номера. Только чтение.")
    ap.add_argument("--client", choices=sorted(LOADERS), default="ProfiMet")
    ap.add_argument("--from", dest="frm", default="2026-08-01", help="начало периода (заказы — по самому раннему обращению с номером заказа, заявки — по дате открытия)")
    ap.add_argument("--to", dest="to", default=(date.today() - timedelta(days=1)).isoformat(), help="конец периода, по умолчанию вчера")
    ap.add_argument("--window", type=int, default=60, help="длина окна W, дней")
    ap.add_argument("--silence", default="30,60", help="пороги молчания S через запятую, дней")
    ap.add_argument("--help-days", type=int, default=None, help="«Помог» в W: сколько дней до продажи, по умолчанию = --window")
    ap.add_argument("--long-days", type=int, default=60, help="порог «длинной» истории в разделе 4")
    ap.add_argument("--exclude-reasons", default="Opinia", help="теги звонков (колонка «Причина»), которые не считаются касанием; пусто — не исключать")
    ap.add_argument("--callback-source", default="Телефон", help="источник перезвона; пусто — правило перезвона выключено")
    ap.add_argument("--bought-scope", choices=["ever", "since-lead"], default="ever", help="«ещё не купил»: ни одной покупки раньше / с начала предыдущей заявки")
    ap.add_argument("--cache", default=None, help="pickle выгрузки CRM: читается, если есть, иначе создаётся")
    ap.add_argument("--refresh", action="store_true", help="перечитать выгрузку, даже если кэш есть")
    ap.add_argument("--out", default=None, help="файл таблиц .md, по умолчанию Клиенты/<клиент>/Статистика/молчание_против_окон_таблицы.md")
    ap.add_argument("--show-orders", default=None, help="номера заказов через запятую: показать касания и результат")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    frm, to = date.fromisoformat(a.frm), date.fromisoformat(a.to)
    silence = sorted({int(x) for x in a.silence.split(",")})
    help_days = a.help_days if a.help_days is not None else a.window
    reasons = [x.strip() for x in a.exclude_reasons.split(",") if x.strip()]
    callback = a.callback_source or None

    data = LOADERS[a.client](a.cache, a.refresh)
    rows0 = data["rows"]
    rows, tagged = exclude_reasons(rows0, reasons)
    data = {**data, "rows": rows}
    touches = touches_of(rows)
    bought = purchases(rows)

    def orders_of(t, variants):
        orders, lost = sold_orders(rows, t, [data["main_site"]])
        x = order_table(orders, t, variants)
        first = x.groupby("key")["ts"].min().to_dict()
        x["earlier_sold"] = [first[k] < ts for k, ts in zip(x["key"], x["ts"])]
        return x[(x["day"] >= frm) & (x["day"] <= to)].reset_index(drop=True), lost

    variants = build_variants(touches, bought, a.window, silence, callback, a.bought_scope)
    cols = list(variants)
    labels = {"W": f"W (окно {a.window})", **{f"S{n}": f"S{n} (молчание {n})" for n in silence}}
    o, lost = orders_of(touches, variants)
    help_sets = helpers(o, touches, variants, bought, help_days)
    help_labels = {**labels, "W": f"W: {help_days} дн до продажи", "Wb": "W, способ Б: от касания продажи"}
    if a.show_orders:
        show_orders(data, o, touches, variants, help_sets, labels, help_labels, [x.strip() for x in a.show_orders.split(",")])
        return

    period = f"{frm:%d.%m.%Y} - {to:%d.%m.%Y}"
    n = len(o)
    src = "выгрузка CRM"
    L = [f"Клиент {a.client}, период {period}. Только чтение. Выбор «ещё не купил»: {a.bought_scope}."]
    L += [f"- {m}" for m in data["meta"]]
    exc = rows[rows["excluded"] != ""]
    L.append(f"- Исключено строк за всю историю: {len(exc)} из {len(rows)} (" + ", ".join(f"{k} {v}" for k, v in exc["excluded"].value_counts().items())
             + f"); касаний осталось {len(touches)}, номеров {touches['key'].nunique()}")
    if reasons:
        in_period = tagged[(tagged["day"] >= frm) & (tagged["day"] <= to)]
        L.append(f"- Звонки с тегом {', '.join(reasons)} (колонка «Причина»): {len(tagged)} строк за всю историю, из них в периоде {len(in_period)}; "
                 + (f"даты {tagged['day'].min():%d.%m.%Y} - {tagged['day'].max():%d.%m.%Y}; источник: " + ", ".join(f"{k or 'Нет метки'} {v}" for k, v in tagged["src"].value_counts().items())
                    + f"; с номером заказа {int((tagged['order'] != '').sum())}; уже исключены по другой причине {int((tagged['excluded'] != '').sum())}" if len(tagged) else "в выгрузке не найдено"))
    L.append(f"- Дата покупки — колонка «Дата продажи» (только дата, без времени). Проданных заказов в периоде: {n}; с двумя и более номерами (берётся номер самого "
             f"раннего обращения): {int((o['n_phones'] > 1).sum())}; дата продажи раньше самого раннего обращения с номером заказа: "
             f"{sum(date.fromisoformat(s[:10]) < d for s, d in zip(o['sale_date'], o['day']))}; проданных заказов всей истории без единой чистой строки: {len(lost)}")

    # 1. заявки
    ld = {v: lead_counts(touches, variants[v][0], frm, to) for v in cols}
    days = touches["day"].to_numpy()
    L.append(f"\n## 1. Заявки по источникам\n\nСрез: заявки с датой первого касания {period}, все номера, {src}. 100% — все заявки варианта. [] — разница с W.\n")
    L.append(leads_table(ld, cols, "W", sources=SOURCES, label="{}"))
    L.append("\nПерезвоны, открывшие окно / историю без новой заявки (дата перезвона в периоде): "
             + "; ".join(f"{v} — {sum(frm <= days[i] <= to for i in variants[v][1])}" for v in cols) + ".")

    # 2-3. продажи и переходы
    L.append(f"\n## 2. Проданные заказы по источникам\n\nСрез: {n} проданных заказов сайта {data['main_site']}, самое раннее обращение с номером заказа {period}, {src}. "
             f"100% — все {n}. [] — разница с W.\n")
    L.append(sales_table(o, cols, "W", sources=SOURCES, label="{}"))
    L.append(f"\n### 2а. Продажи, записанные на касание позже даты продажи\n\nСрез: те же {n} заказов. Все касания этой заявки позже даты продажи "
             f"(более ранние касания номера, если они есть, относятся к другой заявке).\n")
    L.append(after_sale(o, cols, SOURCES))
    L.append(f"\n## 3. Какие заказы меняют источник против W\n\nСрез: те же {n} заказов.\n")
    L.append(transitions_table(o, cols, "W", sources=SOURCES, label="{}", open_note="Заявка начата другим днём (источник тот же или другой)"))

    # 4. длина историй
    L.append(f"\n## 4. Длина историй до заказа\n\nСрез: те же {n} заказов. Дни от первого касания заявки (с учётом цепочки перезвонов) до самого раннего обращения "
             f"с номером заказа. Колонки W — для сравнения.\n")
    L.append(dist_table(o, cols, labels))
    L.append("")
    L.append(long_table(o, cols, labels, bought, a.long_days))

    # 5. помог
    hcols = ["W", "Wb"] + [v for v in cols if v != "W"]
    L.append(f"\n## 5. Помог в продажах\n\nСрез: те же {n} заказов. Число — сколько заказов, где источник помог (не больше 1 на заказ и источник; источник самой "
             f"продажи в этом варианте не считается). Касания не позже даты продажи; в день прошлой покупки и раньше не берутся.\n")
    L.append(help_table(o, help_sets, hcols, help_labels))

    # мостик от прошлого расчёта (55_) к W
    t0 = touches_of(rows0)
    steps = [("как в 55_: без исключения тегов, без правила перезвона", t0, None),
             ("+ исключены звонки с тегом", touches, None),
             ("+ правило перезвона = W", touches, callback)]
    bridge = []
    for name, t, cb in steps:
        var = build_variants(t, bought, a.window, silence, cb, a.bought_scope)
        ob, _ = orders_of(t, var)
        bridge.append([name] + [int(lead_counts(t, var[v][0], frm, to).sum()) for v in cols]
                      + [" / ".join(str(int((ob[f"src_{v}"] == s).sum())) for s in ("Google Ads", "Facebook", "Телефон")) for v in cols])
    L.append(f"\n## 6. Что дали два новых общих правила\n\nСрез: заявки и заказы периода {period}, {src}.\n")
    L.append(md(["Шаг"] + [f"заявок {v}" for v in cols] + [f"продажи Ads / Fb / Телефон {v}" for v in cols], bridge))

    # чувствительность к прочтению «ещё не купил»
    other = "since-lead" if a.bought_scope == "ever" else "ever"
    var2 = build_variants(touches, bought, a.window, silence, callback, other)
    o2, _ = orders_of(touches, var2)
    L.append(f"\n## 7. Чувствительность: другое прочтение «ещё не купил» ({other})\n\nСрез: тот же. since-lead — перезвон наследует источник, если номер не покупал "
             f"с начала предыдущей заявки (покупки до неё не мешают); ever — если номер не покупал никогда раньше.\n")
    L.append(md(["Показатель"] + cols,
                [[f"заявок, {a.bought_scope} (основной расчёт)"] + [int(ld[v].sum()) for v in cols],
                 [f"заявок, {other}"] + [int(lead_counts(touches, var2[v][0], frm, to).sum()) for v in cols],
                 [f"заказов с другим источником (из {n})"] + [int((o[f"src_{v}"].to_numpy() != o2[f"src_{v}"].to_numpy()).sum()) for v in cols]]))

    out = Path(a.out) if a.out else ROOT / "Клиенты" / a.client / "Статистика" / "молчание_против_окон_таблицы.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(L) + "\n"
    out.write_text(text, encoding="utf-8")
    csv = pd.DataFrame({"Заказ": o["order"], "Телефон (последние 4)": o["key"].str[-4:], "Самое раннее обращение с номером заказа": o["day"],
                        "Дата заказа": o["order_date"], "Дата продажи": o["sale_date"]})
    for v in cols:
        csv[f"{v}: заявка от"] = o[f"open_{v}"]
        csv[f"{v}: источник"] = o[f"src_{v}"]
    for m in hcols:
        csv[f"Помог ({help_labels[m]})"] = [", ".join(sorted(h)) for h in help_sets[m]]
    csv_path = out.with_name(out.stem.replace("_таблицы", "") + "_заказы.csv")
    csv.sort_values(["Самое раннее обращение с номером заказа", "Заказ"]).to_csv(csv_path, index=False, encoding="utf-8-sig")
    print(text)
    print(f"Таблицы: {out}\nCSV: {csv_path}")


if __name__ == "__main__":
    main()
