#!/usr/bin/env python
# coding: utf-8
"""Цепочка EkspertAgro -> ProfiMet: проверка на данных (переадресация, метки ноги, перезвоны, строки CRM, продажи). ТОЛЬКО ЧТЕНИЕ (2026-12-16).

Зачем: проверить утверждение «звонок на EkspertAgro всегда дублируется в проекте ProfiMet, попадает в пул ekspertagro.pl, дальше
с ним работают в ProfiMet, а продажу пишут в CRM ProfiMet с источником „Телефон“».

Что делает (разделы отчёта):
  A. входящие Ringostat EkspertAgro -> есть ли нога в Ringostat ProfiMet (тот же звонящий, ±--tol-min) и обратное;
  B. пул / схема / utm ноги ProfiMet по месяцам и надёжность трёх признаков исключения (пул, схема, номер);
  C. перезвоны и повторные входящие по номерам звонивших на EA - в каком проекте;
  D. в какой лист выгрузки CRM и с каким «Источником» пишутся переадресованный звонок и перезвоны;
  E. проданные в периоде заказы с обращением на EA до продажи: лист, источник, первое обращение, дашборды клиента (--dashboard).

Режим один - чтение: Ringostat обоих проектов (API), все листы выгрузки CRM (Google-таблица, только чтение), файлы дашборда клиента
с диска. `--execute` нет. Пишет только в --out-dir: `10_данные.md` (телефоны замаскированы; перезаписывается), `numlist_ea_pm_*.csv`
(полные телефоны; маска `numlist_*` добавляется в .gitignore папки). Ключи в код и вывод не попадают.

Пример (из папки Скрипты; -I -X utf8, потому что файлы дашборда лежат в «Загрузках»):
    python -I -X utf8 ea_pm_chain_check.py --from 2026-08-01 --to 2026-12-15 \
        --out-dir "../Клиенты/EkspertAgro/Работы/<дата>_проверка_переадресации" [--cache <файл.pkl вне вики>] \
        [--dashboard "EkspertAgro=D:/Загрузки/a.xlsx" --dashboard "ProfiMet=D:/Загрузки/b.xlsx" --dashboard-from 2026-11-01 --dashboard-to 2026-12-05]
"""
import argparse
import csv
import pickle
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # при запуске с -I папка скрипта не в sys.path

import pandas as pd

from ea_ringostat_vs_sheet import fetch_ringostat as fetch_ea, last9, match_one_to_one
from profimet_ringostat_full_export import fetch as fetch_pm
from profimet_sales_vs_ringostat import SHEET_ID, load_sheet

W = "Europe/Warsaw"
TIME_ONLY_SEC = 5   # допуск пары «только по времени»
CFG = {
    "sheet_id": SHEET_ID,
    "ea_sheet": "Ekspertagro.pl",
    "pm_sheets": ["mocnaszklarnia.pl", "szklarniaprofimet.pl"],
    "forward_dst9": "579774289",     # номер проекта ProfiMet, на который переадресует EkspertAgro
    "forward_word": "agro",          # слово в пуле / схеме ProfiMet (ekspertagro / expertagro)
    "dashboard_prefix": "Ekspertagro",
}
FIELDS = ("calldate,caller,dst,call_type,disposition,billsec,duration,uniqueid,n_alias,utm_source,utm_medium,utm_campaign,"
          "pool_name,unique_call,scheme_name")
SHORT = {"mocnaszklarnia.pl": "mocna", "szklarniaprofimet.pl": "seo", "Ekspertagro.pl": "ea"}


# ------------------------------------------------------------------ общее
def local(ts):
    return ts.tz_convert(W).strftime("%d.%m.%y %H:%M:%S")


def day(ts):
    return ts.tz_convert(W).strftime("%Y-%m-%d")


def month(ts):
    return ts.tz_convert(W).strftime("%Y-%m")


def tail(p):
    return "…" + str(p)[-4:] if p else "(нет номера)"


def md_table(head, rows):
    if not rows:
        return ["(строк нет: 0)", ""]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(str(c).replace("|", "/") for c in r) + " |" for r in rows]
    return out + [""]


def counts(series, empty="(пусто)"):
    c = Counter(str(x).strip() or empty for x in series)
    return ", ".join(f"{k} {v}" for k, v in c.most_common()) or "-"


def pct(n, m):
    return f"{n} из {m}" + (f" ({100 * n / m:.0f}%)" if m else "")


# ------------------------------------------------------------------ чтение
def years(d0, d1):
    start, end = pd.Timestamp(d0), pd.Timestamp(d1)
    while start <= end:
        stop = min(pd.Timestamp(year=start.year, month=12, day=31), end)
        yield f"{start:%Y-%m-%d}", f"{stop:%Y-%m-%d}"
        start = stop + pd.Timedelta(days=1)


def prep_calls(df):
    df = df.fillna("").copy()
    for c in ("scheme_name", "pool_name", "n_alias", "utm_source", "utm_medium", "utm_campaign"):
        if c not in df:
            df[c] = ""
    for c in ("billsec", "duration"):
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype(int)
    out = df["call_type"] != "in"
    df["p9"] = df["caller"].map(last9).where(~out, df["dst"].map(last9))
    df.loc[df["p9"].str.len() < 9, "p9"] = ""
    df["dst9"] = df["dst"].map(last9)
    df["disposition"] = df["disposition"].str.upper()
    return df.sort_values("ts", kind="mergesort").reset_index(drop=True)


def load(a):
    vault = Path(__file__).resolve().parent.parent
    cache = Path(a.cache).resolve() if a.cache else None
    if cache and vault in cache.parents:
        raise SystemExit("--cache содержит телефоны: путь должен быть вне вики")
    if cache and cache.exists():
        with open(cache, "rb") as fh:
            src = pickle.load(fh)
        if (src["hist"], src["to"]) != (a.history_from, a.date_to):
            raise SystemExit(f"--cache собран для {src['hist']}…{src['to']}: укажите другой файл")
        print(f"источники из кэша от {src['loaded_at']:%d.%m.%Y %H:%M} (Варшава)")
        return src
    spans = list(years(a.history_from, a.date_to))
    ea = pd.concat([x for x in (fetch_ea(d0, fields=FIELDS, date_to=d1) for d0, d1 in spans) if len(x)], ignore_index=True)
    pm = pd.concat([x for x in (fetch_pm(d0, fields=FIELDS, d1=d1) for d0, d1 in spans) if len(x)], ignore_index=True)
    sheet = load_sheet(a.sheet_id, with_row=True)
    src = {"ea": ea, "pm": pm, "sheet": sheet, "hist": a.history_from, "to": a.date_to, "loaded_at": pd.Timestamp.now(tz=W)}
    if cache:
        with open(cache, "wb") as fh:
            pickle.dump(src, fh)
    return src


def read_dashboard(spec):
    """'ПРОЕКТ=путь' (xlsx или tsv): строки заказов дашборда клиента. Колонки ищутся по именам."""
    name, _, path = spec.partition("=")
    if not path:
        raise SystemExit(f"--dashboard: нужно ПРОЕКТ=путь, получено {spec!r}")
    tables = []
    if path.lower().endswith(".xlsx"):
        import openpyxl
        for ws in openpyxl.load_workbook(path, data_only=True).worksheets:
            tables.append([["" if c is None else str(c) for c in r] for r in ws.iter_rows(values_only=True)])
    else:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            tables.append(list(csv.reader(fh, delimiter="\t" if path.lower().endswith(".tsv") else ",")))
    rows = []
    for t in tables:
        hi = next((i for i, r in enumerate(t[:10]) if "Заказ" in [c.strip() for c in r]), None)
        if hi is None:
            continue
        head = [c.strip() for c in t[hi]]
        for r in t[hi + 1:]:
            d = dict(zip(head, (str(c).strip() for c in r)))
            if not d.get("Заказ"):
                continue
            rows.append({"dash": name, "order": d["Заказ"], "p9": last9(d.get("Телефон", "")), "date": d.get("Дата", "")[:10],
                         "source": d.get("Источник", "") or "(пусто)", "place": d.get("Площадка", ""),
                         "author": d.get("Создал", "") or d.get("Автор", "") or "(колонки нет)"})
    if not rows:
        raise SystemExit(f"{name}: в файле нет строк с колонкой «Заказ»: {path}")
    return rows


def author_kind(a):
    if a.startswith("script_"):
        return a
    if "@" in a:
        return "сотрудник " + a.split("@")[0]
    return a


# ------------------------------------------------------------------ расчёт
def pair_legs(ea_in, pm_in, forward, tol_min):
    """Пара EA-звонок <-> нога ProfiMet: сначала ноги на номере переадресации, затем любые другие входящие ProfiMet."""
    has = lambda d: d[d["p9"] != ""]
    first = match_one_to_one(has(ea_in), has(pm_in[pm_in["dst9"] == forward]), tol_min)
    rest_ea = has(ea_in).drop(index=list(first))
    rest_pm = pm_in[(pm_in["dst"].astype(str).str.replace(r"\D", "", regex=True).str.len() >= 9) & (pm_in["dst9"] != forward)]
    second = match_one_to_one(rest_ea, has(rest_pm), tol_min)
    # третий проход - только по времени (номер звонящего скрыт или записан иначе): нога на номере переадресации в пределах TIME_ONLY_SEC
    left_ea = ea_in.drop(index=list(first) + list(second))
    left_pm = pm_in[(pm_in["dst9"] == forward) & ~pm_in.index.isin(list(first.values()))]
    third = match_one_to_one(left_ea.assign(p9="*"), left_pm.assign(p9="*"), TIME_ONLY_SEC / 60)
    return first, second, third


def nearest_gap(p, ts, other):
    g = other[other["p9"] == p] if p else other.iloc[0:0]
    if g.empty:
        return "звонков этого номера нет"
    best = (g["ts"] - ts).abs().idxmin()
    sec = int((g.loc[best, "ts"] - ts).total_seconds())
    txt = f"{sec:+d} с" if abs(sec) < 600 else f"{sec / 3600:+.1f} ч" if abs(sec) < 172800 else f"{sec / 86400:+.0f} дн"
    return f"ближайший {txt}"


def nearest_row(sheet, p, ts, tol_min):
    g = sheet[(sheet["p9"] == p) & (sheet["type"] == "звонок") & ((sheet["ts"] - ts).abs() <= pd.Timedelta(minutes=tol_min))]
    return g


def assign_rows(sheet, groups, tol_min):
    """Строки-звонки листов -> звонки, один к одному на каждом листе; сначала самые близкие по времени пары (по всем группам вместе)."""
    found = {name: {} for name, _ in groups}
    tol = pd.Timedelta(minutes=tol_min)
    for site, g in sheet[sheet["type"] == "звонок"].groupby("site"):
        by_p = {p: x for p, x in g.groupby("p9") if p}
        cand = []
        for name, calls in groups:
            for i, p, ts in zip(calls.index, calls["p9"], calls["ts"]):
                for j, t in zip(by_p[p].index, by_p[p]["ts"]) if p in by_p else []:
                    if abs(t - ts) <= tol:
                        cand.append((abs(t - ts), name, i, j))
        used_call, used_row = set(), set()
        for gap, name, i, j in sorted(cand):
            if (name, i) not in used_call and j not in used_row:
                used_call.add((name, i))
                used_row.add(j)
                found[name].setdefault(i, {})[site] = g.loc[j, "src"] or "Нет метки"
                found.setdefault("gaps", {}).setdefault(name, []).append(gap.total_seconds())
    return found


def where_of(sites):
    ea = CFG["ea_sheet"] in sites
    pm = any(s in sites for s in CFG["pm_sheets"])
    return "оба" if ea and pm else "только лист EA" if ea else "только листы ProfiMet" if pm else "нигде"


# ------------------------------------------------------------------ разделы
def section_a(L, c):
    ea_in, pm_in, other = c["ea_in"], c["pm_in"], c["second"]
    by_time = c["third"]
    fw = {**c["first"], **by_time}
    n, m = len(fw), len(ea_in)
    L += ["## A. Звонок на EkspertAgro -> нога в ProfiMet", "",
          f"Входящих в Ringostat EA за период: {m}. Пара на номере …{CFG['forward_dst9']} (±{c['a'].tol_min:g} мин, тот же звонящий): "
          f"**{pct(n, m)}**. Пара есть, но на другом номере ProfiMet (не переадресация или совпадение): {len(other)}. Без пары вообще: "
          f"**{m - n - len(other)}**.", "",
          f"Из пар на номере переадресации найдены только по времени (±{TIME_ONLY_SEC} с; номер звонящего скрыт или записан иначе): {len(by_time)}.", ""]
    if by_time:
        L += md_table(["время EA", "клиент EA", "номер EA", "статус", "разговор, с", "клиент в ноге PM"],
                      [[local(ea_in.loc[i, "ts"]), tail(ea_in.loc[i, "p9"]), ea_in.loc[i, "dst"], ea_in.loc[i, "disposition"], ea_in.loc[i, "billsec"],
                        tail(pm_in.loc[j, "p9"])] for i, j in by_time.items()])
    gaps = [(pm_in.loc[j, "ts"] - ea_in.loc[i, "ts"]).total_seconds() for i, j in fw.items()]
    if gaps:
        s = pd.Series(gaps)
        L += [f"Сдвиг ноги ProfiMet относительно звонка EA, с: медиана {s.median():.0f}, мин {s.min():.0f}, макс {s.max():.0f}.", ""]
    L += ["Для сравнения, пара на номере переадресации при других допусках: " + ", ".join(
        f"±{t} мин - {len(match_one_to_one(ea_in[ea_in['p9'] != ''], pm_in[(pm_in['dst9'] == CFG['forward_dst9'])], t))}" for t in (1, 3, 10, 30)) + f" из {m}.", ""]
    paired = set(fw) | set(other)
    x = ea_in.assign(пара=[("на номере переадресации" if i in fw else "на другом номере" if i in other else "нет") for i in ea_in.index],
                     мес=ea_in["ts"].map(month))
    for title, col in (("По месяцам", "мес"), ("По набранному номеру EA", "dst"), ("По статусу звонка EA", "disposition")):
        rows = []
        for k, g in x.groupby(col):
            v = Counter(g["пара"])
            rows.append([k, len(g), v["на номере переадресации"], v["на другом номере"], v["нет"]])
        L += [f"**{title}**", ""] + md_table([col, "входящих EA", "пара на номере переадресации", "пара на другом номере", "без пары"], rows)
    miss = ea_in[~ea_in.index.isin(paired)]
    fwd_all = c["pm"][(c["pm"]["dst9"] == CFG["forward_dst9"]) & (c["pm"]["call_type"] == "in")]
    reasons = []
    for i, r in miss.iterrows():
        if not r["p9"]:
            why = "номер звонящего скрыт"
        elif ((fwd_all["p9"] == r["p9"]) & ((fwd_all["ts"] - r["ts"]).abs() <= pd.Timedelta(minutes=30))).any():
            why = f"нога того же номера есть, но дальше {c['a'].tol_min:g} мин или занята соседним звонком"
        elif ((fwd_all["ts"] - r["ts"]).abs() <= pd.Timedelta(seconds=20)).any():
            why = "в те же ±20 с есть нога с другим номером звонящего"
        elif r["billsec"] == 0 and r["duration"] <= 10:
            why = "без разговора, звонок длился <=10 с (сброшен)"
        elif r["billsec"] == 0:
            why = "без разговора, дольше 10 с"
        else:
            why = "разговор был, ноги нет - причина в данных не видна"
        reasons.append(why)
    miss = miss.assign(причина=reasons)
    L += ["**Звонки EA без пары: по признакам, видным в данных** (это не доказанные причины)", ""]
    L += md_table(["признак", "звонков", "из них с разговором", "разные номера"],
                  [[k, len(g), int((g["billsec"] > 0).sum()), g["p9"].nunique()] for k, g in miss.groupby("причина")])
    L += ["**Примеры без пары** (сначала с разговором)", ""]
    ex = miss.sort_values(["billsec", "ts"], ascending=[False, True]).groupby("причина").head(3)
    L += md_table(["время EA (Варшава)", "клиент", "набран номер EA", "статус", "разговор/всего, с", "признак", "звонок того же номера в ProfiMet (любой)"],
                  [[local(r["ts"]), tail(r["p9"]), r["dst"], r["disposition"], f"{r['billsec']}/{r['duration']}", r["причина"],
                    nearest_gap(r["p9"], r["ts"], c["pm"])] for _, r in ex.sort_values("ts").iterrows()])
    L += ["**Примеры с парой** (подтверждают)", ""]
    ids = list(fw)
    pick = ids[:: max(len(ids) // 5, 1)][:5]
    L += md_table(["время EA", "клиент", "номер EA", "пул EA", "время ноги PM", "пул ноги PM", "разговор EA/PM, с"],
                  [[local(ea_in.loc[i, "ts"]), tail(ea_in.loc[i, "p9"]), ea_in.loc[i, "dst"], ea_in.loc[i, "pool_name"] or "-", local(pm_in.loc[fw[i], "ts"]),
                    pm_in.loc[fw[i], "pool_name"] or "(пусто)", f"{ea_in.loc[i, 'billsec']}/{pm_in.loc[fw[i], 'billsec']}"] for i in pick])
    if other:
        L += ["**Пара только на другом номере ProfiMet**", ""]
        L += md_table(["время EA", "клиент", "номер EA", "нога PM", "номер PM", "пул PM", "схема PM"],
                      [[local(ea_in.loc[i, "ts"]), tail(ea_in.loc[i, "p9"]), ea_in.loc[i, "dst"], local(pm_in.loc[j, "ts"]), pm_in.loc[j, "dst"],
                        pm_in.loc[j, "pool_name"] or "(пусто)", pm_in.loc[j, "scheme_name"]] for i, j in list(other.items())[:5]])
    c["miss"] = miss


def section_b(L, c):
    pm, pm_in, ea_in, fw = c["pm"], c["pm_in"], c["ea_in"], c["first"]
    word, dst = CFG["forward_word"], CFG["forward_dst9"]
    truth = set(fw.values()) | set(c["second"].values()) | set(c["third"].values())
    flags = {
        f"пул содержит «{word}»": pm_in["pool_name"].str.lower().str.contains(word),
        f"схема содержит «{word}»": pm_in["scheme_name"].str.lower().str.contains(word),
        f"набран номер …{dst}": pm_in["dst9"] == dst,
    }
    any_flag = pd.concat(list(flags.values()), axis=1).any(axis=1)
    legs = pm_in[any_flag | pm_in.index.isin(truth)]
    L += ["## B. Нога ProfiMet: пул, схема, utm", "",
          f"Разбираются входящие ProfiMet за период, у которых есть пара в EA или сработал любой из трёх признаков: {len(legs)}.", ""]
    rows = []
    for m, g in legs.groupby(legs["ts"].map(month)):
        rows.append([m, len(g), counts(g["pool_name"]), counts(g["scheme_name"]), counts(g["utm_source"]), counts(g["utm_medium"]), counts(g["utm_campaign"])])
    L += md_table(["месяц", "ног", "pool_name", "scheme_name", "utm_source", "utm_medium", "utm_campaign"], rows)
    paired = pm_in.loc[sorted(truth)]
    L += ["**Значения пула у ног с парой в EA: с какой по какую дату**", ""]
    L += md_table(["pool_name", "ног", "первая", "последняя"],
                  [[k or "(пусто)", len(g), local(g["ts"].min()), local(g["ts"].max())] for k, g in sorted(paired.groupby("pool_name"), key=lambda x: x[1]["ts"].min())])
    pairs = [(ea_in.loc[i], pm_in.loc[j]) for i, j in {**c["first"], **c["second"], **c["third"]}.items()]
    ad = [(e, q) for e, q in pairs if q["pool_name"] and q["pool_name"].lower().find(word) < 0]
    diff = [(e, q) for e, q in ad if e["utm_campaign"] != q["utm_campaign"]]
    ea_camps = set(c["ea_all"]["utm_campaign"]) - {""}
    only_pm = sum(bool(q["utm_campaign"]) and q["utm_campaign"] not in ea_camps for _, q in ad)
    L += [f"**Ноги с парой в EA, получившие в ProfiMet пул другого сайта: {len(ad)}.** utm_campaign ноги не совпадает с utm_campaign той же пары в EA: "
          f"{len(diff)} из {len(ad)}; кампания ноги ни разу не встречается в журнале EA за всю историю: {only_pm} из {len(ad)}.", ""]
    L += md_table(["время", "клиент", "EA: пул / кампания", "нога ProfiMet: пул / кампания"],
                  [[local(e["ts"]), tail(e["p9"]), f"{e['pool_name'] or '-'} / {e['utm_campaign'] or '-'}", f"{q['pool_name']} / {q['utm_campaign'] or '-'}"]
                   for e, q in diff[:: max(len(diff) // 5, 1)][:5]])
    hist = c["pm_all"]
    named = hist[hist["pool_name"].str.lower().str.contains(word)]
    L += [f"**Пулы с «{word}» за всю прочитанную историю ProfiMet (с {c['a'].history_from})**", ""]
    L += md_table(["точное написание пула", "направление", "звонков", "первый", "последний", "набранные номера (входящие)"],
                  [[k[0], k[1], len(g), local(g["ts"].min()), local(g["ts"].max()), counts(g["dst"]) if k[1] == "in" else "-"]
                   for k, g in named.groupby(["pool_name", "call_type"])])
    old = hist[(hist["call_type"] == "in") & (hist["dst9"] == dst)]
    L += [f"**Что было на номере …{dst} по месяцам (вся история, входящие)**", ""]
    L += md_table(["месяц", "звонков", "pool_name", "scheme_name"],
                  [[m, len(g), counts(g["pool_name"]), counts(g["scheme_name"])] for m, g in old.groupby(old["ts"].map(month))])
    L += ["**Надёжность признаков** (эталон: нога имеет пару в Ringostat EA; всего таких ног " + str(len(truth)) + ")", ""]
    rows = []
    for name, f in flags.items():
        sel = set(pm_in[f].index)
        rows.append([name, len(sel), len(sel & truth), len(truth - sel), len(sel - truth)])
    sel = set(pm_in[flags[f"пул содержит «{word}»"] | flags[f"набран номер …{dst}"]].index)
    rows.append(["пул ИЛИ номер", len(sel), len(sel & truth), len(truth - sel), len(sel - truth)])
    L += md_table(["признак", "помечено ног", "из них с парой в EA", "пропущено ног с парой", "помечено без пары в EA"], rows)
    L += ["**Те же признаки по месяцам: поймано ног с парой / всего ног с парой (+помечено без пары)**", ""]
    mm = pm_in["ts"].map(month)
    rows = []
    for m in sorted(set(mm[pm_in.index.isin(truth) | any_flag])):
        t = set(mm[(mm == m) & pm_in.index.isin(truth)].index)
        row = [m]
        for f in flags.values():
            sel = set(pm_in[f & (mm == m)].index)
            row.append(f"{len(sel & t)}/{len(t)} (+{len(sel - t)})")
        rows.append(row)
    L += md_table(["месяц", *flags], rows)
    extra = pm_in[any_flag & ~pm_in.index.isin(truth)]
    L += [f"**Обратное: входящие ProfiMet с признаком переадресации, но без пары в EA: {len(extra)}** (исключение по признаку уберёт и их). "
          f"С разговором {int((extra['billsec'] > 0).sum())}, разных номеров {extra['p9'].nunique()}, из этих номеров хоть раз звонили в EA: "
          f"{len(set(extra['p9']) - {''} & set(c['ea_all']['p9']))}.", ""]
    def crm_at(r):
        g = nearest_row(c["sheet"], r["p9"], r["ts"], c["a"].sheet_tol_min) if r["p9"] else c["sheet"].iloc[0:0]
        return "; ".join(dict.fromkeys(f"{SHORT.get(s, s)}: {v or 'Нет метки'}" + (f" (campaign {k})" if k else "")
                                       for s, v, k in zip(g["site"], g["src"], g["utm_campaign"]))) or "-"
    L += md_table(["время PM", "клиент", "номер PM", "пул", "схема", "статус", "разговор, с", "в журнале EA этого номера", "строка CRM ±10 мин"],
                  [[local(r["ts"]), tail(r["p9"]), r["dst"], r["pool_name"] or "(пусто)", r["scheme_name"], r["disposition"], r["billsec"],
                    nearest_gap(r["p9"], r["ts"], c["ea_all"]), crm_at(r)] for _, r in extra.head(20).iterrows()])
    lost = pm_in.loc[sorted(truth)]
    lost = lost[~lost["pool_name"].str.lower().str.contains(word)]
    L += [f"**Переадресованные ноги с другим или пустым пулом: {len(lost)}**", ""]
    L += md_table(["время PM", "клиент", "номер PM", "пул", "схема", "utm_source/medium"],
                  [[local(r["ts"]), tail(r["p9"]), r["dst"], r["pool_name"] or "(пусто)", r["scheme_name"], f"{r['utm_source'] or '-'}/{r['utm_medium'] or '-'}"]
                   for _, r in lost.head(10).iterrows()])
    c["leg_idx"] = set(pm_in[any_flag].index) | truth


def section_c(L, c):
    ea_in, pm = c["ea_in"], c["pm"]
    first = ea_in[ea_in["p9"] != ""].drop_duplicates("p9").set_index("p9")["ts"]
    short = (pm["call_type"] == "in") & (pm["dst"].astype(str).str.replace(r"\D", "", regex=True).str.len() < 9)   # плечи на внутренний номер
    own = pm[~pm.index.isin(c["leg_idx_full"]) & ~short]
    after = lambda d: d[d["p9"].isin(first.index) & (d["ts"] > d["p9"].map(first))]
    pm_out, pm_rep = after(own[own["call_type"] != "in"]), after(own[own["call_type"] == "in"])
    ea_out, ea_rep = after(c["ea_all"][c["ea_all"]["call_type"] != "in"]), after(c["ea_all"][c["ea_all"]["call_type"] == "in"])
    out_all = c["ea_all"][c["ea_all"]["call_type"] != "in"]
    n = len(first)
    L += ["## C. Что происходит после первого звонка на EA", "",
          f"Разных номеров звонивших на EA за период: {n}. Всё считается после первого такого звонка и до {c['a'].date_to}. "
          f"Из ProfiMet убраны переадресованные ноги, все входящие на номер переадресации и плечи на внутренние номера.", "",
          f"Типы звонков в журнале EA за всю историю: {counts(c['ea_all']['call_type'])}. Не входящих в EA: **{len(out_all)}**. "
          f"Типы в ProfiMet за период: {counts(pm['call_type'])}.", ""]
    rows = []
    for name, d in (("исходящие менеджеров, ProfiMet", pm_out), ("повторные входящие клиента на номера ProfiMet (без ног)", pm_rep),
                    ("исходящие в проекте EA", ea_out), ("повторные входящие на номера EA", ea_rep)):
        rows.append([name, len(d), int((d["billsec"] > 0).sum()), pct(d["p9"].nunique(), n)])
    L += md_table(["что", "звонков", "из них с разговором", "у скольких номеров"], rows)
    legs_of = {**c["first"], **c["third"]}
    L += [f"Из повторных входящих на номера EA имеют ногу на номере переадресации в ProfiMet: {pct(sum(i in legs_of for i in ea_rep.index), len(ea_rep))} "
          "(то есть тоже видны в ProfiMet, но только как переадресованные ноги).", ""]
    so, sr, se = set(pm_out["p9"]), set(pm_rep["p9"]), set(ea_rep["p9"])
    all_ = set(first.index)
    L += [f"Номеров с любым продолжением в ProfiMet: **{pct(len(so | sr), n)}**; только повторы на EA, без ProfiMet: {len(se - so - sr)}; "
          f"никакого продолжения нигде: {len(all_ - so - sr - se - set(ea_out['p9']))}.", ""]
    talk = set(ea_in[ea_in["billsec"] > 0]["p9"]) - {""}
    lost = all_ - talk - so - sr - se
    L += [f"Из них не было ни одного разговора на EA: {len(all_ - talk)} номеров; из этих без разговора и без какого-либо продолжения: {len(lost)}.", ""]
    ret = 0
    for p in so & sr:
        ret += bool(((pm_rep["p9"] == p) & (pm_rep["ts"] > pm_out[pm_out["p9"] == p]["ts"].min())).any())
    L += [f"Входящий в ProfiMet после нашего исходящего (клиент перезвонил): {ret} номеров из {len(so)}, кому звонили.", "",
          f"Куда перезванивает клиент в ProfiMet (набранный номер): {counts(pm_rep['dst'])}", "",
          f"Пулы этих повторных входящих: {counts(pm_rep['pool_name'])}", "", "**Примеры цепочек**", ""]
    rows = []
    for p in sorted(so & sr, key=lambda p: first[p])[:: max(len(so & sr) // 5, 1)][:5]:
        o = pm_out[pm_out["p9"] == p].iloc[0]
        back = pm_rep[pm_rep["p9"] == p].iloc[0]
        rows.append([tail(p), local(first[p]), f"{local(o['ts'])}, {o['billsec']} с", f"{local(back['ts'])}, номер {back['dst']}, пул {back['pool_name'] or '(пусто)'}"])
    L += md_table(["клиент", "первый звонок EA", "первый исходящий PM", "первый повторный входящий PM"], rows)
    L += ["**Примеры без продолжения в ProfiMet**", ""]
    rest = sorted(all_ - so - sr, key=lambda p: first[p])
    L += md_table(["клиент", "первый звонок EA", "разговор, с", "повторы на EA"],
                  [[tail(p), local(first[p]), int(ea_in[ea_in["p9"] == p]["billsec"].iloc[0]), int((ea_rep["p9"] == p).sum())]
                   for p in rest[:: max(len(rest) // 5, 1)][:5]])
    c["first_call"], c["pm_out"], c["pm_rep"], c["ea_rep"] = first, pm_out, pm_rep, ea_rep


def section_d(L, c):
    ea_in, fw = c["ea_in"], {**c["first"], **c["third"]}
    fwd = ea_in.loc[list(fw)]
    nofwd = ea_in[~ea_in.index.isin(fw)]
    found = assign_rows(c["sheet"], [("fwd", fwd), ("ea_other", nofwd), ("rep", c["pm_rep"]), ("out", c["pm_out"])], c["a"].sheet_tol_min)
    L += ["## D. Строки звонков в выгрузке CRM", "",
          f"Строка-звонок того же номера в пределах ±{c['a'].sheet_tol_min:g} мин, на каждом листе один к одному; строка достаётся самому близкому "
          "по времени звонку. Расхождение времени строки и звонка, с (медиана / макс / доля до 5 с): " +
          "; ".join(f"{k}: {pd.Series(v).median():.0f} / {max(v):.0f} / {sum(x <= 5 for x in v)} из {len(v)}" for k, v in found.get("gaps", {}).items()) + ".", ""]
    for key, title, calls in (("fwd", "Переадресованный звонок (EA + нога ProfiMet)", fwd), ("ea_other", "Звонок EA без ноги на номере переадресации", nofwd),
                              ("rep", "Повторный входящий на номер ProfiMet", c["pm_rep"]), ("out", "Исходящий менеджера ProfiMet", c["pm_out"])):
        calls = calls[calls["p9"] != ""]
        tally, srcs, ex = Counter(), {}, {}
        for i, r in calls.iterrows():
            f = found[key].get(i, {})
            w = where_of(f)
            tally[w] += 1
            for site, s in f.items():
                srcs.setdefault((w, SHORT.get(site, site)), Counter())[s] += 1
            ex.setdefault(w, []).append((r, f))
        L += [f"**{title}: {len(calls)}**", ""]
        L += md_table(["где строка", "звонков", "«Источник» по листам"],
                      [[w, v, "; ".join(f"{s}: " + ", ".join(f"{k} {n}" for k, n in cnt.most_common()) for (ww, s), cnt in sorted(srcs.items()) if ww == w) or "-"]
                       for w, v in tally.most_common()])
        rows = []
        for w, items in ex.items():
            for r, f in items[:: max(len(items) // 3, 1)][:3]:
                rows.append([w, local(r["ts"]), tail(r["p9"]), r["billsec"], "; ".join(f"{SHORT.get(s, s)}: {v}" for s, v in f.items()) or "-"])
        L += md_table(["где", "время звонка", "клиент", "разговор, с", "строка CRM"], rows)


def build_orders(c):
    a, sheet = c["a"], c["sheet"]
    d0, d1 = a.date_from, a.date_to
    orders = []
    for oid, g in sheet[sheet["order"] != ""].groupby("order", sort=False):
        sales = sorted(x[:10] for x in g["sale_date"] if x)
        if not sales or not (d0 <= sales[0] <= d1):
            continue
        cancels = sorted(x[:10] for x in g["cancel_date"] if x)
        created = sorted(x[:10] for x in g["order_date"] if x)
        orders.append({"order": oid, "rows": g.sort_values("ts", kind="mergesort"), "sale": sales[0], "sale_dates": sorted(set(sales)),
                       "cancelled": bool(cancels and cancels[-1] >= sales[0]), "phones": set(g["p9"][g["p9"].str.len() == 9]),
                       "sites": set(g["site"]), "created": created[0] if created else day(g["ts"].min())})
    return orders


def first_contact(c, phones, sale):
    """Самое раннее обращение номеров заказа (всё прочитанное, не позже дня продажи): (вид, время)."""
    cand = []
    e = c["ea_all"][(c["ea_all"]["call_type"] == "in") & c["ea_all"]["p9"].isin(phones)]
    if len(e):
        cand.append(("звонок EA", e["ts"].min()))
    p = c["pm_all"][(c["pm_all"]["call_type"] == "in") & c["pm_all"]["p9"].isin(phones) & ~c["pm_all"].index.isin(c["leg_idx_full"])]
    if len(p):
        cand.append(("звонок ProfiMet", p["ts"].min()))
    s = c["sheet"][c["sheet"]["p9"].isin(phones)]
    for (site, typ), g in s.groupby(["site", "type"]):
        cand.append((f"{typ} {'EA' if site == CFG['ea_sheet'] else 'ProfiMet'} (строка CRM)", g["ts"].min()))
    cand = [x for x in cand if day(x[1]) <= sale]
    if not cand:
        return "обращений не найдено", None
    t = min(x[1] for x in cand)
    near = [x for x in cand if x[1] - t <= pd.Timedelta(minutes=c["a"].sheet_tol_min)]
    for kind in ("звонок EA", "звонок EA (строка CRM)", "форма EA (строка CRM)", "звонок ProfiMet"):
        if any(x[0] == kind for x in near):
            return ("строка звонка листа EA без звонка в Ringostat EA" if kind == "звонок EA (строка CRM)" else kind), t
    return near[0][0], t


def site_sources(o, pm):
    g = o["rows"][o["rows"]["site"].isin(CFG["pm_sheets"]) if pm else o["rows"]["site"] == CFG["ea_sheet"]]
    if g.empty:
        return "-", "-", g
    return g["src"].iloc[0] or "Нет метки", counts(g["src"], "Нет метки"), g


def loc_label(o):
    return where_of(o["sites"])


def order_row(c, o):
    ef, ea_, _ = site_sources(o, False)
    pf, pa, _ = site_sources(o, True)
    ph = sorted(o["phones"])
    return [o["order"][:10], o["sale"], tail(ph[0]) if ph else "-", f"{o['first_kind']} {local(o['first_ts']) if o['first_ts'] is not None else ''}",
            loc_label(o), f"{ef} [{ea_}]" if ef != "-" else "-", f"{pf} [{pa}]" if pf != "-" else "-"]


ORDER_HEAD = ["заказ", "продажа", "клиент", "первое обращение", "где заказ", "лист EA: первая строка [все]", "листы PM: первая строка [все]"]


def breakdown(L, orders, title):
    n = len(orders)
    L += [f"### {title}: {n}", ""]
    rows = []
    for w in ("только лист EA", "только листы ProfiMet", "оба"):
        g = [o for o in orders if loc_label(o) == w]
        rows.append([w, pct(len(g), n), counts([site_sources(o, False)[0] for o in g if CFG["ea_sheet"] in o["sites"]]),
                     counts([site_sources(o, True)[0] for o in g if o["sites"] & set(CFG["pm_sheets"])])])
    L += md_table(["где заказ", "заказов", "лист EA: источник первой строки", "листы PM: источник первой строки"], rows)
    pm = [o for o in orders if o["sites"] & set(CFG["pm_sheets"])]
    any_tel = [o for o in pm if "Телефон" in set(site_sources(o, True)[2]["src"])]
    first_tel = [o for o in pm if site_sources(o, True)[0] == "Телефон"]
    L += [f"Есть в листах ProfiMet: {pct(len(pm), n)}. Из всех {n}: первая строка в ProfiMet «Телефон» - {pct(len(first_tel), n)}; "
          f"хотя бы одна строка «Телефон» в ProfiMet - {pct(len(any_tel), n)}.", ""]


def section_e(L, c, dash):
    a = c["a"]
    orders = build_orders(c)
    live = [o for o in orders if not o["cancelled"]]
    linked = []
    for o in live:
        calls = c["ea_all"][(c["ea_all"]["call_type"] == "in") & c["ea_all"]["p9"].isin(o["phones"])]
        rows = c["sheet"][(c["sheet"]["site"] == CFG["ea_sheet"]) & c["sheet"]["p9"].isin(o["phones"])]
        dates = [day(t) for t in calls["ts"]] + [day(t) for t in rows["ts"]]
        before = [d for d in dates if d <= o["sale"]]
        if not before:
            continue
        o["ea_recent"] = max(before) >= (pd.Timestamp(o["sale"]) - pd.Timedelta(days=60)).strftime("%Y-%m-%d")
        o["ea_call"] = any(day(t) <= o["sale"] for t in calls["ts"]) or any(day(t) <= o["sale"] for t in rows[rows["type"] == "звонок"]["ts"])
        o["first_kind"], o["first_ts"] = first_contact(c, o["phones"], o["sale"])
        linked.append(o)
    first_call = [o for o in linked if o["first_kind"] == "звонок EA"]
    L += ["## E. Продажи", "",
          f"Заказов с «Датой продажи» {a.date_from}…{a.date_to} во всех листах: {len(orders)}; из них отменены после продажи: {len(orders) - len(live)}; "
          f"действующих: {len(live)}. С обращением на EA не позже дня продажи (звонок в Ringostat EA или строка листа EA): **{len(linked)}** "
          f"(из них обращение EA в последние 60 дн до продажи: {sum(o['ea_recent'] for o in linked)}; среди обращений есть звонок: "
          f"{sum(o['ea_call'] for o in linked)}). Первое обращение номера - звонок на EA: **{len(first_call)}**.", "",
          f"Разные даты продажи одного заказа на разных листах: {sum(len(o['sale_dates']) > 1 for o in linked)}.", "",
          f"Первое обращение у этих {len(linked)} заказов: {counts([o['first_kind'] for o in linked])}.", ""]
    act = Counter()
    for o in first_call:
        def between(d):
            x = d[d["p9"].isin(o["phones"]) & (d["ts"] > o["first_ts"])]
            return len(x[x["ts"].map(day) <= o["sale"]])
        out_, rep_ = between(c["pm_out_all"]), between(c["pm_rep_all"])
        act["есть исходящий менеджера в ProfiMet"] += bool(out_)
        act["есть повторный входящий клиента в ProfiMet"] += bool(rep_)
        act["есть хоть что-то из двух"] += bool(out_ or rep_)
    L += [f"Работа в ProfiMet между первым звонком EA и днём продажи (из {len(first_call)}): " + ", ".join(f"{k} - {v}" for k, v in act.items()) + ".", ""]
    breakdown(L, linked, "Все проданные заказы с обращением на EA до продажи")
    breakdown(L, first_call, "Первое обращение - звонок на EA")
    breakdown(L, [o for o in first_call if o["ea_recent"]], "Первое обращение - звонок на EA, и обращение EA не старше 60 дн до продажи")

    # по телефону: разные заказы одного клиента на разных листах
    sold_ids = {o["order"] for o in live}
    person, ex = Counter(), {}
    for o in first_call:
        rows = c["sheet"][c["sheet"]["p9"].isin(o["phones"]) & (c["sheet"]["order"] != "") & (c["sheet"]["order"] != o["order"])]
        other = {(SHORT.get(s, s), i, "продан" if i in sold_ids else "не продан в периоде") for s, i in zip(rows["site"], rows["order"])
                 if (s == CFG["ea_sheet"]) != (CFG["ea_sheet"] in o["sites"]) or loc_label(o) == "оба"}
        if other:
            person[loc_label(o)] += 1
            ex[o["order"]] = (o, sorted(other)[:3])
    L += ["### Тот же телефон, но другой номер заказа на листе другого проекта (по заказам с первым звонком EA)", "",
          f"Таких заказов: {sum(person.values())} из {len(first_call)} ({', '.join(f'{k} {v}' for k, v in person.items()) or '-'}).", ""]
    L += md_table(["заказ (продан)", "где он", "продажа", "клиент", "другие заказы этого телефона"],
                  [[o["order"][:10], loc_label(o), o["sale"], tail(sorted(o["phones"])[0]), "; ".join(f"{i[:10]} ({s}, {st})" for s, i, st in oth)]
                   for o, oth in list(ex.values())[:8]])

    L += ["### Примеры по группам (первое обращение - звонок EA)", ""]
    rows = []
    for key in (lambda o: loc_label(o) == "только лист EA",
                lambda o: loc_label(o) == "только листы ProfiMet" and site_sources(o, True)[0] == "Телефон",
                lambda o: loc_label(o) == "только листы ProfiMet" and site_sources(o, True)[0] != "Телефон",
                lambda o: loc_label(o) == "оба"):
        rows += [order_row(c, o) for o in [o for o in first_call if key(o)][:5]]
    L += md_table(ORDER_HEAD, rows)

    # дашборды клиента
    c["linked"], c["first_call_orders"] = linked, first_call
    if not dash:
        L += ["### Дашборды клиента", "", "Файлы дашборда не переданы (--dashboard): не сверялось.", ""]
        return
    lo, hi = a.dashboard_from, a.dashboard_to
    names = list(dict.fromkeys(r["dash"] for r in dash))
    L += [f"### Дашборды клиента, продажи {lo}…{hi}", "",
          "Заказ ищется по первым 8 знакам номера; не нашёлся - по телефону (другой номер заказа). Дашборд клиента отбирает по дате заказа, "
          f"поэтому заказы, созданные до {lo}, в этих файлах отсутствовать обязаны и считаются отдельно.", ""]
    L += md_table(["файл дашборда", "строк", "даты заказов", "кто создал (колонка «Создал»/«Автор»)"],
                  [[n, len(g := [r for r in dash if r["dash"] == n]), f"{min(r['date'] for r in g)}…{max(r['date'] for r in g)}",
                    counts([author_kind(r["author"]) for r in g])] for n in names])
    for title, group in (("Все с обращением на EA до продажи", linked), ("Первое обращение - звонок EA", first_call)):
        g = [o for o in group if lo <= o["sale"] <= hi]
        old = [o for o in g if o["created"] < lo]
        g = [o for o in g if o["created"] >= lo]
        tally, detail = Counter(), []
        for o in g:
            hit = [r for r in dash if r["order"][:8] == o["order"][:8]]
            how = "по номеру"
            if not hit:
                hit, how = [r for r in dash if r["p9"] in o["phones"]], "по телефону (другой номер)"
            where = " + ".join(sorted({r["dash"] for r in hit})) or "ни в одном"
            src = counts([f"{r['dash']}: {r['source']}" for r in {(x['dash'], x['source']): x for x in hit}.values()]) if hit else "-"
            src = src.replace(" 1", "")
            who = ", ".join(sorted({author_kind(r["author"]) for r in hit})) or "-"
            key = (where, ", ".join(sorted({f"{r['dash']}: {r['source']}" for r in hit})) or "-", who)
            tally[key] += 1
            detail.append([o["order"][:10], o["created"], o["sale"], tail(sorted(o["phones"])[0]) if o["phones"] else "-", loc_label(o),
                           where + (f" ({how})" if hit and how != "по номеру" else ""), key[1], who])
        L += [f"**{title}: проданы в окне и созданы с {lo} - {len(g)}** (ещё {len(old)} проданы в окне, но созданы раньше: в файлы не попадают).", ""]
        agg = Counter((k[0], k[1].split(": ", 1)[-1]) for k in tally.elements())
        kinds = Counter("сотрудник" if k[2].startswith("сотрудник") else k[2] for k in tally.elements())
        L += md_table(["в каком дашборде", "источник в дашборде", "заказов"], [[*k, v] for k, v in agg.most_common()])
        L += [f"Кто создал заказ: {', '.join(f'{k} {v}' for k, v in kinds.most_common())}.", ""]
        L += md_table(["заказ", "создан", "продан", "клиент", "листы CRM", "дашборд", "источник", "создал"], detail if len(g) <= 60 else detail[:60])


def write_lists(c, out):
    rows = []
    for o in c["linked"]:
        ef, ea_, _ = site_sources(o, False)
        pf, pa, _ = site_sources(o, True)
        rows.append({"заказ": o["order"], "телефоны": " ".join(sorted(o["phones"])), "создан": o["created"], "продажа": o["sale"],
                     "первое обращение": o["first_kind"], "время первого": local(o["first_ts"]) if o["first_ts"] is not None else "",
                     "где": loc_label(o), "EA первая": ef, "EA все": ea_, "PM первая": pf, "PM все": pa})
    pd.DataFrame(rows).to_csv(out / "numlist_ea_pm_продажи.csv", index=False, encoding="utf-8-sig", sep=";")
    miss = c["miss"][["ts", "caller", "dst", "disposition", "billsec", "duration", "pool_name", "причина"]].copy()
    miss["ts"] = miss["ts"].map(local)
    miss.to_csv(out / "numlist_ea_pm_без_пары.csv", index=False, encoding="utf-8-sig", sep=";")
    ignore = out / ".gitignore"
    have = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    if "numlist_*" not in have:
        ignore.write_text("".join(x + "\n" for x in have + ["numlist_*"]), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="Цепочка EkspertAgro -> ProfiMet: проверка на данных Ringostat и выгрузки CRM. Только чтение.")
    ap.add_argument("--from", dest="date_from", required=True, help="начало периода ГГГГ-ММ-ДД")
    ap.add_argument("--to", dest="date_to", required=True, help="конец периода включительно")
    ap.add_argument("--out-dir", required=True, help="куда писать 10_данные.md и numlist_*.csv")
    ap.add_argument("--cache", default=None, help="pickle источников, только вне вики (в нём телефоны)")
    ap.add_argument("--history-from", default="2025-08-01", help="с какой даты читать историю Ringostat (первое обращение)")
    ap.add_argument("--tol-min", type=float, default=3, help="допуск пары EA <-> ProfiMet, мин")
    ap.add_argument("--sheet-tol-min", type=float, default=10, help="допуск звонок <-> строка CRM, мин")
    ap.add_argument("--sheet-id", default=CFG["sheet_id"])
    ap.add_argument("--ea-sheet", default=CFG["ea_sheet"])
    ap.add_argument("--pm-sheets", nargs="+", default=CFG["pm_sheets"])
    ap.add_argument("--forward-number", default=CFG["forward_dst9"], help="номер ProfiMet, куда переадресует EA")
    ap.add_argument("--forward-word", default=CFG["forward_word"], help="слово в пуле/схеме ProfiMet")
    ap.add_argument("--dashboard", action="append", default=[], metavar="ПРОЕКТ=ФАЙЛ", help="выгрузка дашборда клиента (xlsx/tsv), повторяемый")
    ap.add_argument("--dashboard-from", default=None, help="окно сверки с дашбордом (по дате продажи)")
    ap.add_argument("--dashboard-to", default=None)
    a = ap.parse_args()
    if a.dashboard and not (a.dashboard_from and a.dashboard_to):
        ap.error("с --dashboard нужны --dashboard-from и --dashboard-to")
    CFG.update(ea_sheet=a.ea_sheet, pm_sheets=a.pm_sheets, forward_dst9=last9(a.forward_number), forward_word=a.forward_word.lower())
    dash = [r for spec in a.dashboard for r in read_dashboard(spec)]

    src = load(a)
    ea_all, pm_all, sheet = prep_calls(src["ea"]), prep_calls(src["pm"]), src["sheet"]
    in_period = lambda d: d[(d["ts"].map(day) >= a.date_from) & (d["ts"].map(day) <= a.date_to)]
    ea, pm = in_period(ea_all), in_period(pm_all)
    c = {"a": a, "ea_all": ea_all, "pm_all": pm_all, "sheet": sheet, "ea": ea, "pm": pm,
         "ea_in": ea[ea["call_type"] == "in"], "pm_in": pm[pm["call_type"] == "in"]}
    c["first"], c["second"], c["third"] = pair_legs(c["ea_in"], c["pm_in"], CFG["forward_dst9"], a.tol_min)
    # ноги переадресации по всей истории ProfiMet: пара с EA либо номер переадресации
    pin = pm_all[pm_all["call_type"] == "in"]
    h1, h2, h3 = pair_legs(ea_all[ea_all["call_type"] == "in"], pin, CFG["forward_dst9"], a.tol_min)
    c["leg_idx_full"] = set(h1.values()) | set(h2.values()) | set(h3.values()) | set(pin[pin["dst9"] == CFG["forward_dst9"]].index)
    short = pm_all["dst"].astype(str).str.replace(r"\D", "", regex=True).str.len() < 9
    c["pm_out_all"] = pm_all[pm_all["call_type"] == "out"]
    c["pm_rep_all"] = pm_all[(pm_all["call_type"] == "in") & ~short & ~pm_all.index.isin(c["leg_idx_full"])]

    last_row = sheet.groupby("site")["ts"].max()
    L = ["---", "status: данные (формирует ea_pm_chain_check.py, при повторном запуске перезаписывается)", f"updated: {src['loaded_at']:%Y-%m-%d}", "---", "",
         f"# EkspertAgro -> ProfiMet: проверка цепочки, {a.date_from}…{a.date_to}", "",
         f"Источники прочитаны {src['loaded_at']:%d.%m.%Y %H:%M} (Варшава). Время - Варшава. Телефоны - последние 4 цифры; полные - в `numlist_*.csv` (в git не идут).", ""]
    L += md_table(["источник", "строк всего", "с", "по"], [
        ["Ringostat EkspertAgro (calls/list)", len(ea_all), local(ea_all["ts"].min()), local(ea_all["ts"].max())],
        ["Ringostat ProfiMet (calls/list)", len(pm_all), local(pm_all["ts"].min()), local(pm_all["ts"].max())]] + [
        [f"выгрузка CRM, лист {s}", len(g), local(g["ts"].min()), local(last_row[s])] for s, g in sheet.groupby("site")])
    L += ["Команда: `ea_pm_chain_check.py " + " ".join(f'"{x}"' if " " in x or "=" in x else x for x in sys.argv[1:] if "cache" not in x and not x.endswith(".pkl")) + "`", ""]
    section_a(L, c)
    section_b(L, c)
    section_c(L, c)
    section_d(L, c)
    section_e(L, c, dash)
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    write_lists(c, out)
    (out / "10_данные.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))
    print("Файл:", (out / "10_данные.md").resolve())


if __name__ == "__main__":
    main()
