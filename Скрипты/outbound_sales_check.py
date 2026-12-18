#!/usr/bin/env python
# coding: utf-8
"""Продажи и заказы после ИСХОДЯЩЕГО звонка менеджера без обратного обращения клиента: сколько их и что записано в CRM. ТОЛЬКО ЧТЕНИЕ (2026-12-16).

Обращения клиента: входящие Ringostat ProfiMet и Ekspertagro (нога переадресации в ProfiMet не считается), формы CRM, Tilda и Supabase
обоих проектов, строки-звонки CRM без пары в Ringostat. Исходящий «состоявшийся» - разговор больше 0 с.
Связь с заказом - все телефоны строк заказа. «До заказа / до продажи» - по дате (у «Даты заказа» и «Даты продажи» нет времени:
берётся всё по конец этого дня).

Случаи: 1 - последним перед заказом (и отдельно перед продажей) был отвеченный исходящий; 2 - есть ли он в CRM и к какой строке
привязан заказ; 3 - до первого отвеченного исходящего нет ни одного обращения клиента; 4 - нет ни входящих, ни форм вообще;
5 - меняется ли источник по окну N дней, если исходящий считать касанием.

Режим один - чтение. `--execute` нет. Пишет в --out-dir `13_исходящие_и_продажи.md` (телефоны - 4 последние цифры) и
`numlist_outbound_sales.csv` (полные телефоны). --cache - только вне вики.
Переиспользует: phone_history (чтение всех источников и записи по номерам), ea_pm_chain_check.build_orders, profimet_our_leads
(лестница), crm_outbound_vs_ringostat (match, ladder_new_flags). Клиент - словарь CLIENT (сейчас пара ProfiMet + Ekspertagro).

Пример (из папки Скрипты):
    PYTHONUTF8=1 python outbound_sales_check.py --from 2026-08-01 --to 2026-12-15 \
        --out-dir "../Клиенты/EkspertAgro/Работы/<дата>_проверка_переадресации" --cache <файл.pkl вне вики>
"""
import argparse
import pickle
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pandas as pd

import ea_pm_chain_check as C
import phone_history as H
from crm_outbound_vs_ringostat import ladder_new_flags, match

W = "Europe/Warsaw"
CLIENT = {"pm_sheets": ["mocnaszklarnia.pl", "szklarniaprofimet.pl"], "ea_sheet": "Ekspertagro.pl"}
FIELDS = C.FIELDS + ",caller_number,connected_with,employee_fio,client_id,landing"
AD = ("Google Ads", "YouTube", "Facebook")
OUT = "исходящий"
md, cnt, pct, tail = C.md_table, C.counts, C.pct, C.tail


def day(ts):
    return ts.tz_convert(W).date()


def dmy(ts, time=True):
    return ts.tz_convert(W).strftime("%d.%m.%y %H:%M" if time else "%d.%m.%y")


# ------------------------------------------------------------------ чтение
def load(a):
    cache = Path(a.cache).resolve()
    if HERE.parent in cache.parents:
        raise SystemExit("--cache содержит телефоны: путь должен быть вне вики")
    if cache.exists():
        with open(cache, "rb") as fh:
            return pickle.load(fh)
    import profimet_our_leads as OL
    import profimet_sources_dashboard as SD
    src = H.load_all(SimpleNamespace(history_from=a.history_from, sheet_id=None), FIELDS)
    OL.WINDOW = SD.WINDOW = a.window_days
    ringo, sheet, _, _ = SD.tag_youtube(SD.fetch_ringostat_full(), src["crm"])
    ours = OL.our_leads(ringo, sheet, pd.Timestamp(a.date_to).date(), SD.GA4_KEY, SD.GA4_PROPERTY)
    src["ladder"] = ours.contacts
    with open(cache, "wb") as fh:
        pickle.dump(src, fh)
    return src


def records(src, wanted):
    recs = []
    recs += H.call_records(src["ringo_PM"], "PM", wanted, H.categories_pm)
    recs += H.call_records(src["ringo_EA"], "EA", wanted, H.categories_ea)
    recs += H.crm_records(src["crm"], wanted)
    for pr, p in H.PROJECTS.items():
        sup = H.supabase_records(src.get(f"supabase_{pr}"), pr, wanted)
        others = sup + [r for r in recs if r["project"] == pr and r["kind"] == "crm форма"]
        tables = [(tag, src.get(f"tilda_{pr}_{tag}")) for tag in ["основная"] + [t[2] for t in p["extra_tilda"]]]
        recs += sup + H.tilda_records(tables, pr, wanted, others)
    return [r for r in recs if not H.is_forward_leg(r)]


def build_events(recs):
    """p9 -> события: in (входящий), form, crm_call (строка-звонок CRM без пары в Ringostat), out (с разговором), out0 (без разговора)."""
    calls = [r for r in recs if r["kind"] in ("вх", "исх")]
    rows = [r for r in recs if r["kind"] == "crm звонок"]
    ring = pd.DataFrame({"p9x": [r["p9"] for r in calls], "ts": pd.to_datetime([r["ts"] for r in calls], utc=True),
                         "call_type": ["in" if r["kind"] == "вх" else "out" for r in calls]})
    crm = pd.DataFrame({"p9": [r["p9"] for r in rows], "ts": pd.to_datetime([r["ts"] for r in rows], utc=True)})
    pairs, _ = match(crm, ring, 120)
    out_in_crm = {ri: rows[ci] for ci, ri in pairs.items() if ring.at[ri, "call_type"] == "out"}
    ev = []
    for i, r in enumerate(calls):
        sec = H.num(r["raw"].get("billsec"))
        kind = "in" if r["kind"] == "вх" else ("out" if sec > 0 else "out0")
        ev.append({"p9": r["p9"], "ts": r["ts"], "kind": kind, "project": r["project"], "cat": r["cat"], "sec": sec, "crm_row": out_in_crm.get(i),
                   "uid": r["raw"].get("uniqueid", "")})
    ev += [{"p9": r["p9"], "ts": r["ts"], "kind": "form", "project": r["project"], "cat": r["cat"], "sec": 0} for r in recs if r["kind"] in ("форма", "crm форма")]
    ev += [{"p9": r["p9"], "ts": r["ts"], "kind": "crm_call", "project": r["project"], "cat": r["cat"], "sec": 0} for i, r in enumerate(rows) if i not in pairs]
    by = {}
    for e in sorted(ev, key=lambda e: e["ts"]):
        by.setdefault(e["p9"], []).append(e)
    return by


CLIENT_KINDS = ("in", "form", "crm_call")
NAME = {"in": "входящий", "form": "форма", "crm_call": "строка-звонок CRM без Ringostat", "out": "исходящий с разговором", "out0": "исходящий без разговора"}


def order_events(o, by, end):
    return sorted((e for p in o["phones"] for e in by.get(p, []) if day(e["ts"]) <= end), key=lambda e: e["ts"])


def first_row(o):
    r = o["rows"].iloc[0]
    return r, f"{r['type']} {dmy(r['ts'])} лист {C.SHORT.get(r['site'], r['site'])} «{r['src'] or 'Нет метки'}»"


def created(o):
    return pd.Timestamp(o["created"]).date()


def last_is_out(o, by, end):
    ev = [e for e in order_events(o, by, end) if e["kind"] != "out0"]
    return ev[-1] if ev and ev[-1]["kind"] == "out" else None


def cold_out(o, by, end):
    ev = [e for e in order_events(o, by, end) if e["kind"] != "out0"]
    return ev[0] if ev and ev[0]["kind"] == "out" else None


def before_out(o, by, e, window):
    """Последнее обращение клиента перед этим исходящим: (как давно, что это было)."""
    prev = [x for x in order_events(o, by, day(e["ts"])) if x["kind"] in CLIENT_KINDS and x["ts"] < e["ts"]]
    if not prev:
        return "обращений клиента до него нет", "-"
    x = prev[-1]
    d = (day(e["ts"]) - day(x["ts"])).days
    gap = ("до 1 часа" if e["ts"] - x["ts"] <= pd.Timedelta(hours=1) else "в тот же день" if d == 0 else "1-7 дн" if d <= 7
           else f"8-{window} дн" if d <= window else f"больше {window} дн")
    what = "форма" if x["kind"] == "form" else "строка-звонок CRM" if x["kind"] == "crm_call" else "входящий с разговором" if x["sec"] > 0 else "входящий без разговора"
    return gap, what


def no_client(o, by):
    return not any(e["kind"] in ("in", "form") for p in o["phones"] for e in by.get(p, []))


# ------------------------------------------------------------------ лестница
def has_recent(o, by, end, window):
    return any(x["kind"] in CLIENT_KINDS and 0 <= (end - day(x["ts"])).days <= window for x in order_events(o, by, end))


def ladder_touches(src, o, by, end):
    """Касания номеров заказа до конца дня end: контакты лестницы клиента (ProfiMet) + входящие и формы проекта Ekspertagro."""
    lad = src["ladder"]
    x = lad[lad["key"].isin(o["phones"]) & (lad["day"] <= end)]
    t = []
    for r in x.itertuples():
        final = r.final if isinstance(r.final, str) and r.final else (r.crm_src or "нет метки")
        t.append((r.day, r.ts, str(final)))
    t += [(day(e["ts"]), e["ts"], e["cat"] or "нет метки") for e in order_events(o, by, end) if e["project"] == "EA" and e["kind"] in ("in", "form")]
    return sorted(t, key=lambda v: v[1])


def opener(touches, end, window):
    flags = ladder_new_flags([(d, "k") for d, _, _ in touches], window)
    live = [t for t, f in zip(touches, flags) if f and (end - t[0]).days <= window]
    return live[-1] if live else None


def source_change(src, o, by, end, window):
    base = ladder_touches(src, o, by, end)
    outs = [(day(e["ts"]), e["ts"], OUT) for e in order_events(o, by, end) if e["kind"] == "out"]
    b, s = opener(base, end, window), opener(sorted(base + outs, key=lambda v: v[1]), end, window)
    bs, ss = (b[2] if b else None), (s[2] if s else None)
    if ss != OUT:
        kind = "не меняется" if bs == ss else "меняется день или источник рекламного/нерекламного касания"
    elif bs is None:
        kind = "окна не было - открывает исходящий"
    elif bs in AD:
        kind = "рекламный источник -> исходящий"
    else:
        kind = "нерекламный источник -> исходящий"
    return kind, bs or "окна нет", ss or "окна нет"


# ------------------------------------------------------------------ разделы
def section(L, a, src, by, orders, title, rows_out):
    n, w = len(orders), a.window_days
    L += [f"## {title}: {n} проданных заказов", ""]
    c1o = [(o, e) for o in orders if (e := last_is_out(o, by, created(o)))]
    c1s = [(o, e) for o in orders if (e := last_is_out(o, by, pd.Timestamp(o["sale"]).date()))]
    L += [f"### 1. Последним был отвеченный исходящий без обращения клиента после него", "",
          f"Перед заказом (по конец «Даты заказа»): **{pct(len(c1o), n)}**. Перед продажей (по конец «Даты продажи»): **{pct(len(c1s), n)}**.", ""]
    for label, items in (("перед заказом", c1o), ("перед продажей", c1s)):
        L += [f"**{label}:** разговор медиана {pd.Series([e['sec'] for _, e in items]).median() if items else 0:.0f} с, дольше 30 с - "
              f"{sum(e['sec'] > 30 for _, e in items)}; проект исходящего: {cnt([e['project'] for _, e in items])}; исходящий в тот же день, что и граница: "
              f"{sum(day(e['ts']) == (created(o) if label == 'перед заказом' else pd.Timestamp(o['sale']).date()) for o, e in items)}.", ""]
        prev = [before_out(o, by, e, w) for o, e in items]
        L += [f"Что было у клиента перед этим исходящим ({label}):", ""]
        L += md(["когда до исходящего", "заказов", "что это было"],
                [[g, sum(x == g for x, _ in prev), cnt([y for x, y in prev if x == g])] for g in
                 ("до 1 часа", "в тот же день", "1-7 дн", f"8-{w} дн", f"больше {w} дн", "обращений клиента до него нет")])
        in_crm = [(o, e) for o, e in items if e.get("crm_row")]
        rest = [(o, e) for o, e in items if not e.get("crm_row")]
        gaps = pd.Series([(day(e["ts"]) - day(first_row(o)[0]["ts"])).days for o, e in rest])
        L += [f"### 2 ({label}). Есть ли этот исходящий в CRM: строка есть у **{pct(len(in_crm), len(items))}**", "",
              f"Без строки: {len(rest)}. Заказ привязан к первой строке: тип {cnt([first_row(o)[0]['type'] for o, _ in rest])}; «Источник» "
              f"{cnt([first_row(o)[0]['src'] or 'Нет метки' for o, _ in rest])}.", ""]
        if len(rest):
            L += md(["дней от строки CRM до исходящего", "заказов"],
                    [[k, int(((gaps >= lo) & (gaps <= hi)).sum())] for k, lo, hi in
                     (("строка позже исходящего", -10 ** 6, -1), ("тот же день", 0, 0), ("1-7", 1, 7), ("8-30", 8, 30), ("31-60", 31, 60), ("больше 60", 61, 10 ** 6))])
            L += [f"Медиана: {gaps.median():.0f} дн.", ""]
    L += ["**Примеры (перед заказом)**", ""]
    L += md(["заказ", "клиент", "заказ создан", "продажа", "исходящий", "разговор, с", "строка CRM заказа", "исходящий в CRM"],
            [[o["order"][:10], tail(e["p9"]), str(o["created"]), o["sale"], dmy(e["ts"]), int(e["sec"]), first_row(o)[1], "да" if e.get("crm_row") else "нет"]
             for o, e in c1o[:: max(len(c1o) // a.examples, 1)][:a.examples]])

    cold = [(o, e) for o in orders if (e := cold_out(o, by, pd.Timestamp(o["sale"]).date()))]
    later = [(o, e) for o, e in cold if any(x["kind"] in CLIENT_KINDS for p in o["phones"] for x in by.get(p, []))]
    L += [f"### 3. Первым был наш исходящий (до него ни входящего, ни формы, с {a.history_from}): **{pct(len(cold), n)}**", "",
          f"Из них клиент потом всё же звонил или заполнял форму: {len(later)}; не обращался вовсе: {len(cold) - len(later)}. «Источник» первой строки CRM заказа: "
          f"{cnt([first_row(o)[0]['src'] or 'Нет метки' for o, _ in cold])}. Тип первой строки: {cnt([first_row(o)[0]['type'] for o, _ in cold])}.", ""]
    pure = [(o, e) for o, e in cold if day(e["ts"]) <= created(o) and not any(x["kind"] in CLIENT_KINDS for x in order_events(o, by, created(o)))]
    near = [(o, e) for o, e in cold if 0 <= (created(o) - day(e["ts"])).days <= w]
    L += [f"Из них холодный исходящий в пределах {w} дн до «Даты заказа»: {len(near)}; разговор дольше 30 с: {sum(e['sec'] > 30 for _, e in cold)}; "
          f"**к «Дате заказа» клиент ещё ни разу не обращался: {len(pure)}** («Источник» первой строки: {cnt([first_row(o)[0]['src'] or 'Нет метки' for o, _ in pure])}).", ""]
    L += md(["заказ", "клиент", "первый исходящий", "разговор, с", "заказ создан", "продажа", "первая строка CRM", "первое обращение клиента"],
            [[o["order"][:10], tail(e["p9"]), dmy(e["ts"]), int(e["sec"]), str(o["created"]), o["sale"], first_row(o)[1],
              next((f"{NAME[x['kind']]} {dmy(x['ts'])}" for x in order_events(o, by, pd.Timestamp('2100-01-01').date()) if x["kind"] in CLIENT_KINDS), "нет")]
             for o, e in cold[:: max(len(cold) // a.examples, 1)][:a.examples]])

    none = [o for o in orders if no_client(o, by)]
    has = lambda o, k: any(x["kind"] in k for p in o["phones"] for x in by.get(p, []))
    L += [f"### 4. Нет ни входящих в Ringostat, ни форм вообще: **{pct(len(none), n)}**", "",
          f"Из них есть исходящий с разговором: {sum(has(o, ('out',)) for o in none)}; только без разговора: {sum(has(o, ('out0',)) and not has(o, ('out',)) for o in none)}; "
          f"никаких звонков и форм: {sum(not has(o, ('out', 'out0')) for o in none)}; есть строка-звонок CRM без Ringostat: {sum(has(o, ('crm_call',)) for o in none)}; "
          f"в заказе нет телефона из 9 цифр: {sum(not o['phones'] for o in none)}. «Источник» первой строки CRM: {cnt([first_row(o)[0]['src'] or 'Нет метки' for o in none])}.", ""]
    L += md(["заказ", "клиент", "заказ создан", "продажа", "первая строка CRM"],
            [[o["order"][:10], tail(sorted(o["phones"])[0]) if o["phones"] else "-", str(o["created"]), o["sale"], first_row(o)[1]]
             for o in none[:: max(len(none) // a.examples, 1)][:a.examples]])

    L += [f"### 5. Источник по окну {w} дней, если исходящий с разговором считать касанием (на «Дату заказа»)", "",
          "База - касания лестницы клиента (`profimet_our_leads`) плюс входящие и формы Ekspertagro по всем телефонам заказа; сценарий - то же плюс "
          "отвеченные исходящие. Окно открывает первое касание, повторы его не продлевают.", ""]
    res = {o["order"]: source_change(src, o, by, created(o), w) for o in orders}
    ids1 = {o["order"] for o, _ in c1o}
    ids3 = {o["order"] for o, _ in cold}
    for o in orders:
        k, b, x = res[o["order"]]
        if k == "окна не было - открывает исходящий":
            k = (f"лестница окна не видела, но клиент обращался за {w} дн (источник не лестничный)" if has_recent(o, by, created(o), w)
                 else f"обращений клиента за {w} дн нет - источником становится исходящий")
            res[o["order"]] = (k, b, x)
    kinds = list(dict.fromkeys(k for k, _, _ in res.values()))
    L += md(["что происходит с источником", "случай 1 (перед заказом)", "случай 3", "все проданные"],
            [[k, sum(res[i][0] == k for i in ids1), sum(res[i][0] == k for i in ids3), sum(v[0] == k for v in res.values())] for k in kinds])
    lost = [(o, res[o["order"]]) for o in orders if res[o["order"]][0] != "не меняется" and o["order"] in ids1 | ids3]
    L += md(["заказ", "клиент", "заказ создан", "источник сейчас", "с исходящим"],
            [[o["order"][:10], tail(sorted(o["phones"])[0]), str(o["created"]), b, s] for o, (_, b, s) in lost[:: max(len(lost) // a.examples, 1)][:a.examples]])
    for o in orders:
        e1, e3 = last_is_out(o, by, created(o)), cold_out(o, by, pd.Timestamp(o["sale"]).date())
        rows_out.append({"популяция": title, "заказ": o["order"], "телефоны": " ".join(sorted(o["phones"])), "создан": o["created"], "продажа": o["sale"],
                         "случай1_перед_заказом": "да" if e1 else "", "случай1_перед_продажей": "да" if last_is_out(o, by, pd.Timestamp(o["sale"]).date()) else "",
                         "случай3": "да" if e3 else "", "случай4": "да" if no_client(o, by) else "", "источник_CRM": first_row(o)[0]["src"],
                         "источник_окна": res[o["order"]][1], "с_исходящим": res[o["order"]][2]})


# ------------------------------------------------------------------ строгий отбор: исходящий открыл новую историю
def strict(o, by, until, window):
    """Первый отвеченный исходящий цепочки: не позже даты заказа, клиент молчал больше window дней до него (или никогда не обращался)
    и не обращался после него по конец дня until. Возвращает (исходящий, последнее обращение до, первое обращение после) или None."""
    ev = sorted((x for p in o["phones"] for x in by.get(p, [])), key=lambda x: x["ts"])
    client = [x for x in ev if x["kind"] in CLIENT_KINDS]
    for e in ev:
        if e["kind"] != "out" or day(e["ts"]) > created(o):
            continue
        prev = [x for x in client if x["ts"] < e["ts"]]
        if prev and (day(e["ts"]) - day(prev[-1]["ts"])).days <= window:
            continue
        after = [x for x in client if x["ts"] >= e["ts"]]
        if after and day(after[0]["ts"]) <= until:
            continue
        longest = max((x for x in ev if x["kind"] == "out" and day(x["ts"]) == day(e["ts"])), key=lambda x: x["sec"])
        return e, (prev[-1] if prev else None), (after[0] if after else None), longest
    return None


def strict_section(a, orders, by, loaded_at):
    n, w = len(orders), a.window_days
    by_order = [(o, r) for o in orders if (r := strict(o, by, created(o), w))]
    by_sale = [(o, r) for o in orders if (r := strict(o, by, pd.Timestamp(o["sale"]).date(), w))]
    in_sale = {o["order"] for o, _ in by_sale}
    L = ["## 6. Строгий отбор: исходящий открыл новую историю и привёл к заказу и продаже", "",
         f"Источники прочитаны {loaded_at:%d.%m.%Y %H:%M}. Все условия сразу, по всем телефонам заказа и обоим проектам: отвеченный исходящий (любой в цепочке) "
         f"не позже «Даты заказа»; до него клиент не обращался больше {w} дней или никогда (в имеющихся данных); после него ни входящего, ни формы по конец "
         "«Даты заказа» (отдельно - «Даты продажи»); заказ продан.", "",
         f"До «Даты заказа»: **{pct(len(by_order), n)}**. До «Даты продажи»: **{pct(len(by_sale), n)}**.", ""]
    contact = lambda x: f"{NAME[x['kind']]} {dmy(x['ts'])}" if x else "никогда"
    L += md(["заказ", "клиент", "исходящий", "разговор, с", "обращение клиента до", "дата заказа", "дата продажи", "«Источник» CRM (первая строка)",
             "первое обращение после", "молчал и до даты продажи", "самый долгий разговор того же дня"],
            [[o["order"][:10], tail(e["p9"]), dmy(e["ts"]) + f":{e['ts'].second:02d}", int(e["sec"]), contact(prev), str(o["created"]), o["sale"],
              first_row(o)[1], contact(after) if after else "не было", "да" if o["order"] in in_sale else "нет", f"{dmy(far['ts'])}, {int(far['sec'])} с"]
             for o, (e, prev, after, far) in by_order])
    # почему другие разделы дают другие числа: клиент молчал всю историю до исходящего, но заказ датирован раньше самого исходящего
    early = []
    for o in orders:
        c = cold_out(o, by, pd.Timestamp(o["sale"]).date())
        if c and day(c["ts"]) > created(o) and not any(x["kind"] in CLIENT_KINDS for x in order_events(o, by, created(o))):
            early.append([o["order"][:10], tail(c["p9"]), str(o["created"]), dmy(c["ts"]), o["sale"], first_row(o)[1]])
    L += [f"**Не входят: заказ датирован раньше первого исходящего, а до даты заказа клиент не обращался ({len(early)}).** Исходящий не мог создать такой заказ.", ""]
    L += md(["заказ", "клиент", "дата заказа", "первый исходящий", "дата продажи", "первая строка CRM"], early)
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="Продажи после исходящего звонка без обращения клиента. Только чтение.")
    ap.add_argument("--from", dest="date_from", required=True)
    ap.add_argument("--to", dest="date_to", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--cache", required=True, help="pickle источников, только вне вики")
    ap.add_argument("--history-from", default="2023-08-31")
    ap.add_argument("--window-days", type=int, default=60)
    ap.add_argument("--examples", type=int, default=5)
    ap.add_argument("--strict-only", action="store_true", help="только раздел 6: заменить / дописать его в существующем 13_...md, остальное не трогать")
    a = ap.parse_args()
    src = load(a)
    sheet = src["crm"]
    orders = [o for o in C.build_orders({"a": a, "sheet": sheet}) if not o["cancelled"]]
    wanted = set().union(*(o["phones"] for o in orders))
    by = build_events(records(src, wanted))
    pm = [o for o in orders if o["sites"] & set(CLIENT["pm_sheets"])]
    out = Path(a.out_dir)
    if a.strict_only:
        path = out / "13_исходящие_и_продажи.md"
        text = strict_section(a, pm, by, src["loaded_at"])
        old = path.read_text(encoding="utf-8").split("\n## 6. ")[0].rstrip("\n")
        path.write_text(old + "\n\n" + text + "\n", encoding="utf-8")
        print(text)
        return
    after_ea = []
    for o in orders:
        firsts = [e["ts"] for p in o["phones"] for e in by.get(p, []) if e["project"] == "EA" and e["kind"] == "in" and a.date_from <= str(day(e["ts"])) <= a.date_to]
        if firsts and str(day(min(firsts))) <= o["sale"]:
            after_ea.append(o)
    L = ["---", "status: данные (формирует outbound_sales_check.py, при повторном запуске перезаписывается)", f"updated: {src['loaded_at']:%Y-%m-%d}", "---", "",
         f"# Продажи после исходящего звонка без обращения клиента, {a.date_from}…{a.date_to}", "",
         f"Источники прочитаны {src['loaded_at']:%d.%m.%Y %H:%M} (Варшава), история с {a.history_from}. Проданные = «Дата продажи» в периоде, не отменены после "
         "продажи. «Дата заказа» и «Дата продажи» без времени. Телефоны - последние 4 цифры.", ""]
    L += md(["источник", "строк", "данные с", "по"], [[s["источник"], s["строк"], s["данные с"], s["по"]] for s in src["stats"]])
    if src["errors"]:
        L += ["**НЕ ПРОЧИТАНО:** " + "; ".join(f"{k}: {v}" for k, v in src["errors"].items()), ""]
    rows = []
    section(L, a, src, by, pm, "Заказы с листами ProfiMet", rows)
    section(L, a, src, by, after_ea, "Заказы после звонка на EkspertAgro (все листы)", rows)
    L += [strict_section(a, pm, by, src["loaded_at"])]
    out.mkdir(parents=True, exist_ok=True)
    (out / "13_исходящие_и_продажи.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    pd.DataFrame(rows).to_csv(out / "numlist_outbound_sales.csv", index=False, encoding="utf-8-sig", sep=";")
    ignore = out / ".gitignore"
    have = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    if "numlist_*" not in have:
        ignore.write_text("".join(x + "\n" for x in have + ["numlist_*"]), encoding="utf-8")
    print("\n".join(L))
    print("Файл:", (out / "13_исходящие_и_продажи.md").resolve())


if __name__ == "__main__":
    main()
