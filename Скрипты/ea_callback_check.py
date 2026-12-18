#!/usr/bin/env python
# coding: utf-8
"""Перезвоны клиентов, звонивших на EkspertAgro: куда перезванивают, с какого номера им звонят, что фиксируется. ТОЛЬКО ЧТЕНИЕ (2026-12-16).

Популяция - номера, звонившие на EkspertAgro за период; всё считается после первого такого звонка и до --to.
  1. Куда попадает повторный входящий: проект, набранный номер, пул, схема, метки, кто принял (ProfiMet напрямую и номера EA отдельно).
  2. С какого номера менеджеры звонят этим клиентам (поле `caller_number` Ringostat у исходящего) и матрица
     «номер, с которого звонили -> номер, на который перезвонили» с интервалом.
  3. Отвеченные исходящие без последующего входящего, есть ли они в выгрузке CRM; признаки общения мимо Ringostat
     (заказы и продажи после звонка на EA без исходящих и повторных входящих).

Режим один - чтение: Ringostat обоих проектов (API) и выгрузка CRM. `--execute` нет. Пишет в --out-dir `12_перезвоны.md`
(телефоны клиентов замаскированы) и `numlist_ea_callback_*.csv`. --cache - только вне вики (в нём телефоны).
Пары «EA-звонок <-> нога ProfiMet» и отбор заказов - функции `ea_pm_chain_check.py`; сопоставление с CRM - `crm_outbound_vs_ringostat.match`.

Пример (из папки Скрипты):
    PYTHONUTF8=1 python ea_callback_check.py --from 2026-08-01 --to 2026-12-15 \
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
from crm_outbound_vs_ringostat import match
from ea_ringostat_vs_sheet import fetch_ringostat as fetch_ea
from profimet_ringostat_full_export import fetch as fetch_pm
from profimet_sales_vs_ringostat import SHEET_ID, load_sheet

W = "Europe/Warsaw"
FIELDS = C.FIELDS + ",caller_number,connected_with,employee_fio,employee_number"
local, md, cnt, tail = C.local, C.md_table, C.counts, C.tail


def pct(n, d):
    return C.pct(n, d)


def load(a):
    cache = Path(a.cache).resolve()
    if HERE.parent in cache.parents:
        raise SystemExit("--cache содержит телефоны: путь должен быть вне вики")
    if cache.exists():
        with open(cache, "rb") as fh:
            return pickle.load(fh)
    spans = list(C.years(a.history_from, a.date_to))
    ea = pd.concat([x for x in (fetch_ea(d0, fields=FIELDS, date_to=d1) for d0, d1 in spans) if len(x)], ignore_index=True)
    pm = pd.concat([x for x in (fetch_pm(d0, fields=FIELDS, d1=d1) for d0, d1 in spans) if len(x)], ignore_index=True)
    src = {"ea": ea, "pm": pm, "sheet": load_sheet(SHEET_ID, with_row=True), "loaded_at": pd.Timestamp.now(tz=W)}
    with open(cache, "wb") as fh:
        pickle.dump(src, fh)
    return src


def who(r):
    """Кто принял входящий: сотрудник / то, с чем соединили; без разговора - «не ответили»."""
    if r["billsec"] <= 0:
        return "разговора нет"
    con = str(r.get("connected_with", "")).strip()
    w = str(r.get("employee_fio", "")).strip() or (short_no(con) if con.lstrip("+").isdigit() else con)
    return w or "(в данных нет)"


def short_no(x):
    d = "".join(ch for ch in str(x) if ch.isdigit())
    return "…" + d[-6:] if len(d) >= 9 else (str(x) or "(пусто)")


def gap_txt(sec):
    if sec < 3600:
        return f"{sec / 60:.0f} мин"
    return f"{sec / 3600:.1f} ч" if sec < 172800 else f"{sec / 86400:.0f} дн"


def build(a, src):
    ea_all, pm_all = C.prep_calls(src["ea"]), C.prep_calls(src["pm"])
    for d in (ea_all, pm_all):
        for col in ("caller_number", "connected_with", "employee_fio"):
            if col not in d:
                d[col] = ""
    ein, pin = ea_all[ea_all["call_type"] == "in"], pm_all[pm_all["call_type"] == "in"]
    h1, h2, h3 = C.pair_legs(ein, pin, C.CFG["forward_dst9"], a.tol_min)
    legs = {**h1, **h2, **h3}                                                    # EA idx -> PM idx
    in_period = ein[[a.date_from <= C.day(t) <= a.date_to for t in ein["ts"]]]
    first = in_period[in_period["p9"] != ""].drop_duplicates("p9").set_index("p9")["ts"]
    short = pm_all["dst"].astype(str).str.replace(r"\D", "", regex=True).str.len() < 9
    pm_direct = pm_all[(pm_all["call_type"] == "in") & ~short & ~pm_all.index.isin(set(legs.values()))]
    c = {"ea_all": ea_all, "pm_all": pm_all, "sheet": src["sheet"], "legs": legs, "first": first,
         "pm_direct": pm_direct, "pm_out": pm_all[pm_all["call_type"] == "out"], "ea_out": ea_all[ea_all["call_type"] != "in"], "ea_in": ein,
         "leg_idx_full": set(legs.values()) | set(pin[pin["dst9"] == C.CFG["forward_dst9"]].index), "a": a, "loaded_at": src["loaded_at"]}

    def after(d):
        x = d[d["p9"].isin(first.index)]
        x = x[x["ts"] > x["p9"].map(first)]
        return x[[C.day(t) <= a.date_to for t in x["ts"]]]

    # единая лента обращений клиента после первого звонка на EA
    ev = []
    for i, r in after(ein).iterrows():
        leg = pm_all.loc[legs[i]] if i in legs else None
        ev.append({"p9": r["p9"], "ts": r["ts"], "kind": "in", "project": "номер EA", "dst": r["dst"], "pool": r["pool_name"], "scheme": r["scheme_name"],
                   "utm": f"{r['utm_source'] or '-'}/{r['utm_medium'] or '-'}/{r['utm_campaign'] or '-'}", "who": who(r if leg is None else leg),
                   "billsec": r["billsec"], "duration": r["duration"], "status": r["disposition"], "leg": leg, "connected": r["connected_with"]})
    for i, r in after(pm_direct).iterrows():
        ev.append({"p9": r["p9"], "ts": r["ts"], "kind": "in", "project": "ProfiMet напрямую", "dst": r["dst"], "pool": r["pool_name"], "scheme": r["scheme_name"],
                   "utm": f"{r['utm_source'] or '-'}/{r['utm_medium'] or '-'}/{r['utm_campaign'] or '-'}", "who": who(r), "billsec": r["billsec"],
                   "duration": r["duration"], "status": r["disposition"], "leg": None, "connected": r["connected_with"]})
    for proj, d in (("ProfiMet", c["pm_out"]), ("EA", c["ea_out"])):
        for i, r in after(d).iterrows():
            ev.append({"p9": r["p9"], "ts": r["ts"], "kind": "out", "project": proj, "from": str(r["caller_number"]), "billsec": r["billsec"],
                       "manager": r["employee_fio"], "idx": i})
    ev.sort(key=lambda x: (x["p9"], x["ts"]))
    had_out, pairs, last_out = {}, [], {}
    for e in ev:
        if e["kind"] == "out":
            had_out[e["p9"]] = True
            last_out[e["p9"]] = e
        else:
            e["after_out"] = had_out.get(e["p9"], False)
            o = last_out.pop(e["p9"], None)          # пара: последний исходящий перед этим входящим (после предыдущего входящего)
            if o is not None:
                pairs.append((o, e))
    c["ev"], c["pairs"] = ev, pairs
    return c


def sec1(L, c):
    n = len(c["first"])
    inc = [e for e in c["ev"] if e["kind"] == "in"]
    L += ["## 1. Куда попадает повторный входящий", "",
          f"Разных номеров звонивших на EA за период: {n}. Повторных входящих после первого звонка: {len(inc)}. Нога переадресации в ProfiMet не считается "
          "отдельным звонком: это тот же звонок на номер EA.", ""]
    for proj in ("ProfiMet напрямую", "номер EA"):
        g = [e for e in inc if e["project"] == proj]
        L += [f"### {proj}: {len(g)} звонков, {len({e['p9'] for e in g})} номеров; после нашего исходящего {sum(e['after_out'] for e in g)}", ""]
        rows = []
        for dst, k in Counter(e["dst"] for e in g).most_common():
            x = [e for e in g if e["dst"] == dst]
            rows.append([short_no(dst), k, len({e["p9"] for e in x}), sum(e["billsec"] > 0 for e in x), cnt([e["pool"] for e in x]), cnt([e["scheme"] for e in x]),
                         cnt([e["utm"] for e in x]) if len(Counter(e["utm"] for e in x)) <= 6 else
                         ", ".join(f"{u} {v}" for u, v in Counter(e["utm"] for e in x).most_common(6)) + ", прочее",
                         cnt([e["who"] for e in x])])
        L += md(["набран номер", "звонков", "номеров", "с разговором", "пул", "схема", "source/medium/campaign", "кто принял"], rows)
    ea = [e for e in inc if e["project"] == "номер EA"]
    seen = [e for e in ea if e["leg"] is not None]
    lost = [e for e in ea if e["leg"] is None]
    L += [f"**Повторы на номера EA: видны в ProfiMet (есть нога) {pct(len(seen), len(ea))}; не видны {len(lost)}.** Куда попала нога у видимых:", ""]
    L += md(["номер ноги в ProfiMet", "звонков", "пул ноги", "кто принял"],
            [[short_no(d), len(x := [e for e in seen if e["leg"]["dst"] == d]), cnt([e["leg"]["pool_name"] for e in x]), cnt([e["who"] for e in x])]
             for d in dict.fromkeys(e["leg"]["dst"] for e in seen)])
    L += ["**Не видны в ProfiMet:**", ""]
    pm = c["pm_all"]
    L += md(["время", "клиент", "номер EA", "статус", "разговор/всего, с", "схема EA", "с кем соединён по EA", "есть в ProfiMet звонок этого номера ±30 мин"],
            [[local(e["ts"]), tail(e["p9"]), short_no(e["dst"]), e["status"], f"{e['billsec']}/{e['duration']}", e["scheme"], e["connected"] or "-",
              cnt([f"{r['call_type']} {int((r['ts'] - e['ts']).total_seconds()):+d} с" for _, r in
                   pm[(pm["p9"] == e["p9"]) & ((pm["ts"] - e["ts"]).abs() <= pd.Timedelta(minutes=30))].iterrows()])] for e in lost])
    c["inc"], c["lost_ea"] = inc, lost


def sec2(L, c):
    a = c["a"]
    out_all = c["pm_out"]
    out_period = out_all[[a.date_from <= C.day(t) <= a.date_to for t in out_all["ts"]]]
    outs = [e for e in c["ev"] if e["kind"] == "out"]
    ours = [e for e in outs if e["project"] == "ProfiMet"]
    L += ["## 2. С какого номера звонят и на какой перезванивают", "",
          "Номер, с которого ушёл исходящий, - поле `caller_number` calls/list (у исходящего это наш номер, у входящего - номер клиента). Поля "
          "`n_alias` у исходящих пустое. Что именно этот номер видит клиент на экране - по названию поля и `П-069`, на телефоне клиента не проверялось.", "",
          f"Исходящих ProfiMet этим клиентам после первого звонка на EA: **{len(ours)}** ({len({e['p9'] for e in ours})} номеров); исходящих в проекте EA: "
          f"**{len(outs) - len(ours)}** (во всём журнале EA не входящих: {len(c['ea_out'])}).", ""]
    L += md(["с какого номера (caller_number)", "исходящих этим клиентам", "с разговором", "всех исходящих ProfiMet за период"],
            [[short_no(k), v, sum(e["billsec"] > 0 for e in ours if e["from"] == k), int((out_period["caller_number"].astype(str) == k).sum())]
             for k, v in Counter(e["from"] for e in ours).most_common()])
    L += ["**Все исходящие ProfiMet по месяцам и номерам**", ""]
    L += md(["месяц", "исходящих", "caller_number"], [[m, len(g), cnt([short_no(x) for x in g["caller_number"]])] for m, g in out_period.groupby(out_period["ts"].map(C.month))])
    pairs = c["pairs"]
    L += [f"### Матрица «исходящий -> следующий входящий того же клиента»: {len(pairs)} пар ({len({o['p9'] for o, _ in pairs})} номеров)", "",
          "На каждый входящий берётся последний исходящий перед ним (после предыдущего входящего), так что один перезвон не считается дважды. "
          "Совпадение по порядку не доказывает, что клиент перезвонил именно из-за этого исходящего.", ""]
    rows = []
    key = lambda o, e: (short_no(o["from"]), e["project"], short_no(e["dst"]))
    for k, v in Counter(key(o, e) for o, e in pairs).most_common():
        x = [(o, e) for o, e in pairs if key(o, e) == k]
        g = sorted((e["ts"] - o["ts"]).total_seconds() for o, e in x)
        rows.append([*k, v, gap_txt(g[len(g) // 2]), sum(t <= 3600 for t in g), sum(t <= 172800 for t in g), sum(t > 172800 for t in g),
                     sum(o["billsec"] == 0 for o, _ in x)])
    L += md(["звонили с", "перезвонили в", "на номер", "пар", "интервал (медиана)", "из них до 1 ч", "до 48 ч", "позже 48 ч", "исходящий был без разговора"], rows)
    for label, sel in (("до 48 ч", lambda t: t <= 172800), ("до 1 ч", lambda t: t <= 3600)):
        x = [(o, e) for o, e in pairs if sel((e["ts"] - o["ts"]).total_seconds())]
        L += [f"Пары {label}: {len(x)}; перезвонили на тот же номер, с которого звонили: {sum(short_no(o['from']) == short_no(e['dst']) for o, e in x)}; "
              f"в проект EA: {sum(e['project'] == 'номер EA' for _, e in x)}."]
    L += [""]
    back = [e for e in c["inc"] if e["project"] == "ProfiMet напрямую" and e["dst"].endswith("579773042")]
    L += ["**Входящие этих клиентов на номер исходящих …773042: какой пул и метки им ставил Ringostat**", ""]
    L += md(["пул", "схема", "source/medium", "звонков", "первый", "последний"],
            [[k[0] or "(пусто)", k[1], k[2], len(x := [e for e in back if (e["pool"], e["scheme"], e["utm"].rsplit("/", 1)[0]) == k]), local(min(e["ts"] for e in x)),
              local(max(e["ts"] for e in x))] for k in dict.fromkeys((e["pool"], e["scheme"], e["utm"].rsplit("/", 1)[0]) for e in sorted(back, key=lambda e: e["ts"]))])
    c["ours"] = ours


def sec3(L, c):
    a, sheet = c["a"], c["sheet"]
    ours = c["ours"]
    last_in = {}
    for e in c["ev"]:
        if e["kind"] == "in":
            last_in[e["p9"]] = max(e["ts"], last_in.get(e["p9"], e["ts"]))
    talk = [o for o in ours if o["billsec"] > 0]
    no_back = [o for o in talk if o["p9"] not in last_in or last_in[o["p9"]] <= o["ts"]]
    ring = c["pm_all"].assign(p9x=c["pm_all"]["p9"])
    ring = ring[ring["p9x"] != ""]
    rows_ = sheet[(sheet["type"] == "звонок") & sheet["p9"].isin(c["first"].index)].reset_index(drop=True)
    pairs, _ = match(rows_, ring, 120)
    matched = set(pairs.values())
    nb_in_crm = [o for o in no_back if o["idx"] in matched]
    all_in_crm = [o for o in talk if o["idx"] in matched]
    anyrow = [o for o in no_back if ((sheet["p9"] == o["p9"]) & (sheet["ts"] > o["ts"])).any()]
    ordered = [o for o in no_back if ((sheet["p9"] == o["p9"]) & (sheet["order"] != "")).any()]
    L += ["## 3. Фиксируется ли состоявшийся исходящий; что может не фиксироваться", "",
          f"Отвеченных исходящих (разговор > 0 с) этим клиентам: {len(talk)} ({len({o['p9'] for o in talk})} номеров). Все они есть в журнале Ringostat ProfiMet "
          f"(номер менеджера, клиент, длительность). **Без последующего входящего этого клиента: {len(no_back)}** ({len({o['p9'] for o in no_back})} номеров; "
          f"разговор: медиана {pd.Series([o['billsec'] for o in no_back]).median() if no_back else 0:.0f} с).",
          "",
          f"Из них есть строкой в выгрузке CRM (тот же номер, ±2 мин): **{len(nb_in_crm)}** (по всем отвеченным исходящим: {len(all_in_crm)}). "
          f"У {len(anyrow)} после исходящего есть любая более поздняя строка CRM этого номера (форма или звонок); у {len(ordered)} номер клиента стоит в заказе.", ""]
    L += md(["разговор, с", "отвеченных исходящих без обратного входящего"],
            [[k, sum(lo <= o["billsec"] <= hi for o in no_back)] for k, lo, hi in (("1-30", 1, 30), ("31-120", 31, 120), ("больше 120", 121, 10 ** 6))])

    # кто фактически принимает звонки EA
    ein = c["ea_in"]
    ein = ein[[a.date_from <= C.day(t) <= a.date_to for t in ein["ts"]]]
    ans = ein[ein["billsec"] > 0]
    L += ["### Признак 1: куда соединяются отвеченные звонки EA (по журналу EA)", ""]
    L += md(["месяц", "отвеченных", "с кем соединён (connected_with)"], [[m, len(g), cnt([short_no(x) for x in g["connected_with"]])] for m, g in ans.groupby(ans["ts"].map(C.month))])

    pm = c["pm_all"]
    pa = pm[(pm["call_type"] == "in") & (pm["billsec"] > 0)]
    pa = pa[[a.date_from <= C.day(t) <= a.date_to for t in pa["ts"]]]
    ext = pa[pa["connected_with"].astype(str).str.fullmatch(r"\+?\d{9,15}")]
    L += [f"**Отвеченные входящие ProfiMet, соединённые не с логином менеджера, а с телефонным номером: {len(ext)} из {len(pa)}** "
          f"(из них от номеров этой популяции: {int(ext['p9'].isin(c['first'].index).sum())}). Это разговоры на внешнем телефоне: в журнале есть сам входящий, "
          "но исходящие с такого телефона в Ringostat не попадут.", ""]
    L += md(["номер, с которым соединён", "звонков", "из них этой популяции", "первый", "последний", "схема"],
            [[short_no(k), len(g), int(g["p9"].isin(c["first"].index).sum()), local(g["ts"].min()), local(g["ts"].max()), cnt(g["scheme_name"])]
             for k, g in ext.groupby("connected_with")])

    # заказы и продажи после звонка на EA
    orders_c = {"a": a, "sheet": sheet}
    sold = [o for o in C.build_orders(orders_c) if not o["cancelled"]]
    sold_ids = {o["order"] for o in sold}
    all_orders = []
    for oid, g in sheet[sheet["order"] != ""].groupby("order", sort=False):
        created = sorted(x[:10] for x in g["order_date"] if x)
        d = created[0] if created else C.day(g["ts"].min())
        if a.date_from <= d <= a.date_to:
            all_orders.append({"order": oid, "created": d, "phones": set(g["p9"][g["p9"].str.len() == 9]), "sites": set(g["site"])})

    def classify(o, end):
        ph = o["phones"] & set(c["first"].index)
        if not ph:
            return None
        t0 = min(c["first"][p] for p in ph)
        if C.day(t0) > end:
            return None
        ev = [e for e in c["ev"] if e["p9"] in o["phones"] and e["ts"] > t0 and C.day(e["ts"]) <= end]
        first_call = c["ea_in"][c["ea_in"]["p9"].isin(o["phones"]) & (c["ea_in"]["ts"] == t0)]
        # вся история этих номеров в обоих проектах до конца дня
        hist = pd.concat([d[d["p9"].isin(o["phones"])] for d in (c["pm_all"], c["ea_all"])])
        hist = hist[[C.day(t) <= end for t in hist["ts"]]]
        outs = [e for e in ev if e["kind"] == "out"]
        ins = [e for e in ev if e["kind"] == "in"]
        ever_out = ((hist["call_type"] != "in")).any()
        if outs:
            k = "есть исходящий менеджера"
        elif ins:
            k = "исходящих нет, есть повторный входящий"
        elif int(first_call["billsec"].max() or 0) > 0:
            k = "только первый звонок EA, разговор был"
        elif (hist["billsec"] > 0).any():
            k = "только первый звонок EA без разговора; разговор с этим номером был раньше"
        else:
            k = "разговора в Ringostat не было ни одного, исходящих и повторов нет"
        i = first_call.index[0] if len(first_call) else None
        accepted = who(pm.loc[c["legs"][i]]) if i in c["legs"] else "ноги в ProfiMet нет"
        return {"k": k, "o": o, "t0": t0, "ever_out": ever_out, "talk": int(first_call["billsec"].max() or 0), "ph": ph, "who": accepted}

    L += ["### Признак 2: заказы и продажи после звонка на EA без следов дальнейшей связи в Ringostat", "",
          "Берутся заказы, у телефона которых первый звонок EA (в периоде) был не позже даты заказа (для продаж - даты продажи). Смотрим оба проекта "
          "от первого звонка EA до конца этого дня.", ""]
    res = {}
    for name, items, endkey in (("продажи (дата продажи в периоде)", sold, "sale"), ("заказы (дата заказа в периоде)", all_orders, "created")):
        x = [r for r in (classify(o, o[endkey]) for o in items) if r]
        res[name] = x
        L += [f"**{name}: {len(x)}**", ""]
        L += md(["что есть в Ringostat после первого звонка EA", "заказов", "из них продано", "разговор первого звонка EA, с (медиана)"],
                [[k, v, sum(r["o"]["order"] in sold_ids for r in x if r["k"] == k), f"{pd.Series([r['talk'] for r in x if r['k'] == k]).median():.0f}"]
                 for k, v in Counter(r["k"] for r in x).most_common()])
    x = res["продажи (дата продажи в периоде)"]
    no_trace = [r for r in x if r["k"] not in ("есть исходящий менеджера", "исходящих нет, есть повторный входящий")]
    L += [f"**Продажи без исходящего и повторного входящего: {pct(len(no_trace), len(x))}**; из них за всю прочитанную историю нет ни одного исходящего этому номеру: "
          f"{sum(not r['ever_out'] for r in no_trace)}.", ""]
    L += [f"Кто принял первый звонок у этих продаж: {cnt([r['who'] for r in no_trace])}. Переписка, почта, мессенджеры, визит и звонки с телефонов вне Ringostat "
          "этими данными не видны - их отсутствие в журнале ничего не доказывает.", ""]
    L += md(["заказ", "клиент", "первый звонок EA", "разговор, с", "кто принял", "продажа", "что есть"],
            [[r["o"]["order"][:10], tail(sorted(r["ph"])[0]), local(r["t0"]), r["talk"], r["who"], r["o"]["sale"], r["k"]] for r in sorted(no_trace, key=lambda r: r["t0"])])
    c["no_trace"], c["no_back"] = no_trace, no_back


def main():
    ap = argparse.ArgumentParser(description="Перезвоны клиентов, звонивших на EkspertAgro. Только чтение.")
    ap.add_argument("--from", dest="date_from", required=True)
    ap.add_argument("--to", dest="date_to", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--cache", required=True, help="pickle источников, только вне вики")
    ap.add_argument("--history-from", default="2025-08-01")
    ap.add_argument("--tol-min", type=float, default=3)
    a = ap.parse_args()
    src = load(a)
    c = build(a, src)
    L = ["---", "status: данные (формирует ea_callback_check.py, при повторном запуске перезаписывается)", f"updated: {src['loaded_at']:%Y-%m-%d}", "---", "",
         f"# Перезвоны клиентов, звонивших на EkspertAgro, {a.date_from}…{a.date_to}", "",
         f"Ringostat обоих проектов (с {a.history_from}) и выгрузка CRM прочитаны {src['loaded_at']:%d.%m.%Y %H:%M} (Варшава). Телефоны клиентов - последние 4 цифры, "
         "наши номера - последние 6.", ""]
    sec1(L, c)
    sec2(L, c)
    sec3(L, c)
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "12_перезвоны.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    pd.DataFrame([{"заказ": r["o"]["order"], "телефоны": " ".join(sorted(r["ph"])), "первый звонок EA": local(r["t0"]), "продажа": r["o"]["sale"], "что есть": r["k"]}
                  for r in c["no_trace"]]).to_csv(out / "numlist_ea_callback_продажи_без_следов.csv", index=False, encoding="utf-8-sig", sep=";")
    ignore = out / ".gitignore"
    have = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    if "numlist_*" not in have:
        ignore.write_text("".join(x + "\n" for x in have + ["numlist_*"]), encoding="utf-8")
    print("\n".join(L))
    print("Файл:", (out / "12_перезвоны.md").resolve())


if __name__ == "__main__":
    main()
