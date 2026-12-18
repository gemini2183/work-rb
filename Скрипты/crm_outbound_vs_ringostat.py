#!/usr/bin/env python
# coding: utf-8
"""Исходящие звонки менеджеров: есть ли они в выгрузке CRM и по какому признаку — ТОЛЬКО ЧТЕНИЕ (2026-12-09).

Вопрос. Можно ли для правила «окно N дней» брать исходящие касания из выгрузки CRM. Скрипт сопоставляет звонки Ringostat
(исходящий: call_type = out, `caller` = менеджер, `dst` = клиент; входящий: `caller` = клиент) со строками-звонками CRM
по номеру (последние 9 цифр) и времени (по умолчанию ±2 мин) один к одному: сначала самые близкие пары.

Что считает (период --from … --to по дате Europe/Warsaw; все числа и по месяцам):
  а) исходящих менеджера в Ringostat; строк CRM по метке «исходящих» и «звонков из SMS» (метка в utm_source/medium/campaign);
  б) доля исходящих Ringostat, у которых нашлась строка CRM; строки CRM с такой меткой без пары; с КАКИМ типом звонка
     Ringostat спарена каждая строка CRM (входящий / исходящий / нет пары) и какой пул (`pool_name`) у спаренного звонка;
  в) найденные и ненайденные исходящие: дозвон, длительность, менеджер, день недели, месяц;
  г) строки CRM по полю «Причина» (список причин — аргумент): сколько, какая доля с заказом;
  д) для номеров со строкой CRM с причиной из списка: сколько имели рекламное касание раньше и сколько заказов
     сменили бы источник продажи на нерекламный, если исходящий звонок менеджера открывает окно (оценка по правилу «окно»:
     исходящий открывает окно, если окна у номера нет; повторы окно не продлевают). Нужна таблица лестницы клиента (кэш), иначе блок пропускается.

Пишет только в --out-dir (файл `таблицы_исходящие.md` и `исходящие_ringostat_пары.csv`). Во внешние системы не пишет, --execute нет.

Структура: загрузчик клиента — `LOADERS` (сейчас ProfiMet: кэш sales_ladder_attribution_compare.py / profimet_sources_dashboard.py
или свежее чтение CRM и Ringostat); расчёт от клиента не зависит. Новый клиент: загрузчик, возвращающий словарь той же формы
(см. `load_profimet`), и строка в `LOADERS`.

Запуск (из папки Скрипты, без -I):
    PYTHONUTF8=1 python crm_outbound_vs_ringostat.py --client ProfiMet [--from 2026-10-01] [--to 2026-12-08] [--tol-min 2]
        [--cache путь.pkl] [--out-dir путь] [--outbound-label Исходящие] [--sms-label "Дзвінки з СМС"] [--reasons Opinia,Сервис,Сотрудничество]
        [--window-days 60]
"""
import argparse
import pickle
import re
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

W = "Europe/Warsaw"
ROOT = Path(__file__).resolve().parent.parent
DOW = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


# ============================================================ загрузчик клиента (ProfiMet)
def load_profimet(cache, refresh):
    """Возвращает словарь: crm (строки выгрузки CRM, колонки как profimet_sales_vs_ringostat.load_sheet), ringo (звонки Ringostat, колонки как
    profimet_season_audit.fetch_ringostat_full), sites (листы клиента), main_site, ladder (контакты лестницы или None), ad_sources, meta."""
    cache = Path(cache)
    if cache.exists() and not refresh:
        crm, ringo = pickle.load(open(cache, "rb"))
        note = f"кэш {cache.name} (выгрузка CRM и Ringostat не перечитывались)"
    else:
        import profimet_sources_dashboard as SD
        crm, ringo = SD.load_sheet(SD.SHEET_ID), SD.fetch_ringostat_full()
        pickle.dump((crm, ringo), open(cache, "wb"))
        note = f"прочитано заново и сохранено в {cache.name}"
    ladder, lnote = None, "таблица лестницы не найдена, блок «д» пропущен"
    dcache = cache.with_name(cache.name + ".derived.pkl")
    if dcache.exists():
        d = pickle.load(open(dcache, "rb"))
        ladder = d["contacts"]
        lnote = f"лестница из {dcache.name} (ключ расчёта: до {d['key'][0]}, окно {d['key'][1]} дн)"
    meta = [f"Выгрузка CRM и Ringostat: {note}; строк CRM {len(crm)}, последняя {crm['ts'].max().tz_convert(W):%Y-%m-%d %H:%M}; "
            f"звонков Ringostat {len(ringo)}, последний {ringo['ts'].max().tz_convert(W):%Y-%m-%d %H:%M}",
            f"Файл кэша: {cache} (изменён {pd.Timestamp(cache.stat().st_mtime, unit='s', tz='UTC').tz_convert(W):%Y-%m-%d %H:%M})", lnote]
    return {"crm": crm, "ringo": ringo, "sites": ["mocnaszklarnia.pl", "szklarniaprofimet.pl"], "main_site": "mocnaszklarnia.pl",
            "ladder": ladder, "ad_sources": ["Google Ads", "YouTube", "Facebook"], "meta": meta}


LOADERS = {"ProfiMet": load_profimet}


# ============================================================ подготовка и сопоставление
def last9(x):
    d = re.sub(r"\D", "", str(x or ""))
    return d[-9:] if len(d) >= 9 else ""


def prep(data, frm, to, tol_min):
    f, t = pd.Timestamp(frm).date(), pd.Timestamp(to).date()
    crm = data["crm"]
    c = crm[(crm["type"] == "звонок") & crm["site"].isin(data["sites"])].copy()
    c["day"] = c["ts"].dt.tz_convert(W).dt.date
    c["month"] = c["ts"].dt.tz_convert(W).dt.strftime("%Y-%m")
    c = c[(c["day"] >= f) & (c["day"] <= t) & (c["p9"] != "")].reset_index(drop=True)
    r = data["ringo"].copy()
    r = r[r["call_type"].isin(["in", "out"])].copy()
    # номер клиента: у исходящего dst, у входящего caller
    r["p9x"] = [last9(d) if ct == "out" else last9(cl) for cl, d, ct in zip(r["caller"], r["dst"], r["call_type"])]
    r["day"] = r["ts"].dt.tz_convert(W).dt.date
    r["month"] = r["ts"].dt.tz_convert(W).dt.strftime("%Y-%m")
    r["dow"] = r["ts"].dt.tz_convert(W).dt.dayofweek.map(lambda i: DOW[i])
    r["manager"] = r["caller"].astype(str).str.extract(r'"([^"]+)"')[0].fillna("")
    r["billsec"] = pd.to_numeric(r["billsec"], errors="coerce").fillna(0)
    r["answered"] = r["disposition"].astype(str).str.upper().isin(["ANSWERED", "PROPER", "REPEATED"]) | (r["billsec"] > 0)
    skipped_out = int(((r["call_type"] == "out") & (r["p9x"] == "") & (r["day"] >= f) & (r["day"] <= t)).sum())
    r = r[r["p9x"] != ""].reset_index(drop=True)
    return c, r[(r["day"] >= f - timedelta(days=1)) & (r["day"] <= t + timedelta(days=1))].reset_index(drop=True), r, skipped_out


def match(crm_calls, ring, tol_sec):
    """Один к одному по номеру и времени: сначала самые близкие пары. Возвращает (dict crm_index -> ring_index, dict crm_index -> |dt| сек)."""
    a = crm_calls[["p9", "ts"]].reset_index().rename(columns={"index": "ci", "ts": "ts_c"})
    b = ring[["p9x", "ts", "call_type"]].reset_index().rename(columns={"index": "ri", "p9x": "p9", "ts": "ts_r"})
    m = a.merge(b, on="p9")
    m["dt"] = (m["ts_c"] - m["ts_r"]).dt.total_seconds().abs()
    m = m[m["dt"] <= tol_sec].copy()
    m["pref"] = (m["call_type"] != "in").astype(int)      # при равенстве входящий первым
    m = m.sort_values(["dt", "pref", "ci", "ri"], kind="mergesort")
    used_c, used_r, pairs, dts = set(), set(), {}, {}
    for ci, ri, dt in zip(m["ci"], m["ri"], m["dt"]):
        if ci in used_c or ri in used_r:
            continue
        used_c.add(ci)
        used_r.add(ri)
        pairs[ci] = ri
        dts[ci] = dt
    return pairs, dts


# ============================================================ вывод
def _fmt(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "—"
    if isinstance(v, float):
        return f"{v:.1f}"
    return str(v)


def md(df):
    cols = list(df.columns)
    out = ["| " + " | ".join(str(c) for c in cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for r in df.itertuples(index=False):
        out.append("| " + " | ".join(_fmt(v) for v in r) + " |")
    return "\n".join(out)


def pct(n, d):
    return f"{n / d * 100:.1f}%" if d else "—"


def label_mask(c, label):
    return (c["utm_source"] == label) | (c["utm_medium"] == label) | (c["utm_campaign"] == label)


def reason_class(s, reasons):
    s = str(s or "").strip()
    if s == "":
        return "пусто"
    for r in reasons + ["Не размечено"]:
        if s.lower().startswith(r.lower()):
            return r
    return "прочее (свободный текст)"


def months_of(frm, to):
    f, t = pd.Timestamp(frm).date(), pd.Timestamp(to).date()
    out, cur = [], date(f.year, f.month, 1)
    while cur <= t:
        out.append(cur.strftime("%Y-%m"))
        cur = date(cur.year + (cur.month == 12), cur.month % 12 + 1, 1)
    return out


def ladder_new_flags(items, window):
    """items: список (ts, key) отсортированный; возвращает флаги «открывает окно» по правилу: окно N календарных дней от открывшего, повторы не продлевают."""
    last, out = {}, []
    for day, key in items:
        p = last.get(key)
        if p is not None and (day - p).days <= window:
            out.append(False)
        else:
            last[key] = day
            out.append(True)
    return out


def block_reasons_orders(data, crm_period, ring_all, reasons, frm, to, window):
    """Блок «д». Возвращает (таблица номеров, таблица заказов, пояснения)."""
    ladder = data["ladder"]
    if ladder is None:
        return None, None, ["Таблицы лестницы нет — блок пропущен."]
    f, t = pd.Timestamp(frm).date(), pd.Timestamp(to).date()
    ad = set(data["ad_sources"])
    rows_notes = []
    lad = ladder.copy()
    lad["is_ad_opener"] = lad["new"].astype(bool) & lad["final"].isin(ad)
    crm_all = data["crm"]
    crm_all = crm_all[crm_all["site"].isin(data["sites"])]
    # заказы: первая строка (по ts) основного сайта, у заказа есть дата продажи
    s = crm_all[(crm_all["site"] == data["main_site"]) & (crm_all["order"] != "")]
    ords = []
    for order, g in s.groupby("order"):
        if not [d for d in g["sale_date"] if d]:
            continue
        fr = g.sort_values("ts", kind="mergesort").iloc[0]
        ords.append({"order": order, "p9": fr["p9"], "day0": fr["ts"].tz_convert(W).date(), "ts0": fr["ts"]})
    ords = pd.DataFrame(ords)
    ords = ords[(ords["p9"] != "") & (ords["day0"] >= f) & (ords["day0"] <= t)]
    out_all = ring_all[ring_all["call_type"] == "out"]
    result_n, result_o = [], []
    groups = [(reason, crm_period[crm_period["rclass"] == reason]) for reason in reasons]
    groups.append(("для сравнения: все номера заказов периода", None))
    for reason, rr in groups:
        nums = sorted(set(rr["p9"])) if rr is not None else sorted(set(ords["p9"]))
        n_ad_before, n_ord_nums = 0, 0
        shifted, newly_defined, orders_total = [], 0, 0
        for p in nums:
            first_ts = rr[rr["p9"] == p]["ts"].min() if rr is not None else pd.Timestamp("2100-01-01", tz="UTC")
            lp = lad[lad["key"] == p]
            if ((lp["is_ad_opener"]) & (lp["ts"] < first_ts)).any():
                n_ad_before += 1
            op = ords[ords["p9"] == p]
            if len(op):
                n_ord_nums += 1
            for o in op.itertuples():
                orders_total += 1
                # окна лестницы номера до даты первой строки заказа: реальные + исходящие менеджера (сценарий)
                real = [(r.day, r.ts, "real", bool(r.is_ad_opener), bool(r.new)) for r in lp.itertuples() if r.day <= o.day0]
                outs = [(r.day, r.ts, "out", False, True) for r in out_all[out_all["p9x"] == p].itertuples() if r.day <= o.day0 and r.day >= date(2025, 8, 1)]
                ev = sorted(real + outs, key=lambda x: x[1])
                # прежний открывающий: последний real new-контакт не дальше window дней
                prev = [e for e in real if e[4] and (o.day0 - e[0]).days <= window]
                # сценарий: пересчёт лестницы по всем касаниям
                flags = ladder_new_flags([(e[0], p) for e in ev], window)
                openers = [e for e, fl in zip(ev, flags) if fl and (o.day0 - e[0]).days <= window]
                before = prev[-1] if prev else None
                after = openers[-1] if openers else None
                b_ad = bool(before[3]) if before else False
                a_ad = bool(after[3]) if after else False
                a_type = after[2] if after else None
                if before is None and after is not None:
                    newly_defined += 1
                if b_ad and not a_ad:
                    shifted.append(o.order)
        result_n.append({"Причина": reason, "Номеров (со строкой CRM с этой причиной)": len(nums), "из них раньше было рекламное касание (окно лестницы открыто рекламой)": n_ad_before,
                         "из них есть заказ с первой строкой в периоде": n_ord_nums})
        result_o.append({"Причина": reason, "Заказов у этих номеров (первая строка в периоде)": orders_total,
                         "Источник заказа ушёл бы с рекламы на нерекламный («Телефон»)": len(shifted),
                         "Заказ без окна лестницы сегодня, получил бы окно от исходящего": newly_defined})
    notes = ["Сценарий: все исходящие звонки менеджера Ringostat к номеру (с 2025-08-01 до даты первой строки заказа) считаются касаниями; лестница пересчитывается по правилу окна.",
             "«Рекламное касание раньше» — контакт лестницы клиента, открывший окно, с источником из рекламных, до первой строки CRM с этой причиной.",
             "Заказы — первая строка заказа на основном сайте с датой продажи, дата первой строки в периоде; связь по номеру первой строки."]
    return pd.DataFrame(result_n), pd.DataFrame(result_o), notes


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0] + " (подробно — в шапке файла)")
    ap.add_argument("--client", choices=sorted(LOADERS), default="ProfiMet")
    ap.add_argument("--from", dest="frm", default="2026-10-01")
    ap.add_argument("--to", dest="to", default=(date.today() - timedelta(days=1)).isoformat())
    ap.add_argument("--tol-min", type=float, default=2.0, help="допуск по времени, минут")
    ap.add_argument("--cache", default=None, help="pickle (crm, ringo); по умолчанию sales_ladder_compare_<клиент>.pkl во временной папке")
    ap.add_argument("--refresh", action="store_true", help="перечитать CRM и Ringostat, перезаписать кэш")
    ap.add_argument("--out-dir", default=None, help="по умолчанию Клиенты/<клиент>/Статистика")
    ap.add_argument("--outbound-label", default="Исходящие", help="метка CRM (utm_*) у строк «исходящих»")
    ap.add_argument("--sms-label", default="Дзвінки з СМС", help="метка CRM у строк «звонков из SMS»")
    ap.add_argument("--reasons", default="Opinia,Сервис,Сотрудничество", help="причины через запятую (поле «Причина» CRM)")
    ap.add_argument("--window-days", type=int, default=60)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    reasons = [x.strip() for x in a.reasons.split(",") if x.strip()]
    out_dir = Path(a.out_dir) if a.out_dir else ROOT / "Клиенты" / a.client / "Статистика"
    out_dir.mkdir(parents=True, exist_ok=True)
    cache = a.cache or str(Path(tempfile.gettempdir()) / f"sales_ladder_compare_{a.client}.pkl")
    data = LOADERS[a.client](cache, a.refresh)
    tol = a.tol_min * 60
    crm, ring, ring_all, skipped_out = prep(data, a.frm, a.to, tol)
    f, t = pd.Timestamp(a.frm).date(), pd.Timestamp(a.to).date()
    months = months_of(a.frm, a.to)
    pairs, dts = match(crm, ring, tol)
    crm["ri"] = crm.index.map(lambda i: pairs.get(i, -1))
    crm["pair_type"] = [ring.at[ri, "call_type"] if ri >= 0 else "нет пары" for ri in crm["ri"]]
    crm["pair_pool"] = [ring.at[ri, "pool_name"] if ri >= 0 else "" for ri in crm["ri"]]
    crm["is_out_label"] = label_mask(crm, a.outbound_label)
    crm["is_sms_label"] = label_mask(crm, a.sms_label)
    crm["rclass"] = crm["reason"].map(lambda s: reason_class(s, reasons))
    crm["has_order"] = crm["order"] != ""
    crm_last = data["crm"]["ts"].max()    # звонки Ringostat позже последней строки выгрузки CRM в сравнение не берём
    ro = ring[(ring["call_type"] == "out") & (ring["day"] >= f) & (ring["day"] <= t) & (ring["ts"] <= crm_last)].copy()
    matched_ri = set(pairs.values())
    ro["found"] = ro.index.map(lambda i: i in matched_ri)
    ro["bs"] = pd.cut(ro["billsec"], [-1, 0, 30, 120, 10 ** 6], labels=["0 с (не дозвонились)", "1-30 с", "31-120 с", "больше 120 с"]).astype(str)

    L = [f"Клиент {a.client}, период {a.frm} — {a.to} (дата по Варшаве), допуск по времени ±{a.tol_min:g} мин, окно {a.window_days} дн. Источники:"]
    L += [f"- {m}" for m in data["meta"]]
    L.append(f"- Строки CRM: звонки листов {', '.join(data['sites'])}; Ringostat: звонки типа in и out, номер клиента — `caller` у входящего и `dst` у исходящего (последние 9 цифр); "
             f"исходящих без нормального номера (внутренние и короткие) за период отброшено {skipped_out}.")

    # ---- проверка допуска
    wide, _ = match(crm, ring, 600)
    d2 = [d for d in match(crm, ring, 600)[1].values()]
    ser = pd.Series(d2)
    L.append("\n## 0. Выбор допуска по времени\n")
    L.append(md(pd.DataFrame([{"Допуск": "±10 мин (для проверки)", "Пар": len(ser), "до 5 сек": int((ser <= 5).sum()), "до 2 мин": int((ser <= 120).sum()),
                               "от 2 до 10 мин": int((ser > 120).sum())}])))
    L.append(f"\nПары есть у {len(pairs)} из {len(crm)} строк-звонков CRM при допуске ±{a.tol_min:g} мин; при ±10 мин — у {len(wide)}.")

    # ---- а
    L.append("\n## а. Исходящие менеджера в Ringostat и строки CRM с меткой «исходящих» по месяцам\n")
    rows = []
    for m in months + ["Весь период"]:
        sel = (lambda d: d["month"] == m) if m != "Весь период" else (lambda d: d["month"].notna())
        o, c = sel(ro), sel(crm)
        ro_m, c_m = ro[o], crm[c]
        rows.append({"Месяц": m, "Исходящих менеджера в Ringostat": len(ro_m), "из них дозвонились (ответ или разговор > 0 с)": int(ro_m["answered"].sum()),
                     "Строк-звонков CRM": len(c_m), f"из них метка «{a.outbound_label}»": int(c_m["is_out_label"].sum()),
                     f"из них метка «{a.sms_label}»": int(c_m["is_sms_label"].sum()),
                     "Строк CRM, спаренных с исходящим Ringostat": int((c_m["pair_type"] == "out").sum())})
    L.append(md(pd.DataFrame(rows)))
    if a.client:
        first = crm[crm["is_out_label"]]["day"].min() if crm["is_out_label"].any() else None
        L.append(f"\nПервая строка CRM с меткой «{a.outbound_label}» в периоде: {first if first else 'нет'}.")

    # ---- б
    L.append("\n## б. Доля исходящих Ringostat, нашедшихся в CRM, и пары строк CRM\n")
    n_found = int(ro["found"].sum())
    rows = []
    for m in months + ["Весь период"]:
        x = ro if m == "Весь период" else ro[ro["month"] == m]
        rows.append({"Месяц": m, "Исходящих Ringostat": len(x), "нашлась строка CRM": int(x["found"].sum()), "доля": pct(int(x["found"].sum()), len(x))})
    L.append(md(pd.DataFrame(rows)))
    L.append("\nС каким звонком Ringostat спарена строка-звонок CRM (одна пара на звонок):\n")
    crm["lab"] = ["метка «" + a.outbound_label + "»" if o else ("метка «" + a.sms_label + "»" if s else "другая метка / без метки") for o, s in zip(crm["is_out_label"], crm["is_sms_label"])]
    ct = pd.crosstab(crm["lab"], crm["pair_type"]).reindex(columns=["in", "out", "нет пары"], fill_value=0)
    ct["Всего"] = ct.sum(axis=1)
    ct.loc["Всего строк"] = ct.sum(axis=0)
    ct.columns = ["пара: входящий Ringostat", "пара: исходящий Ringostat", "нет пары", "Всего"]
    L.append(md(ct.reset_index().rename(columns={"lab": "Строки CRM"})))
    pool = crm[crm["is_out_label"] & (crm["pair_type"] != "нет пары")]["pair_pool"].replace("", "(пусто)").value_counts().rename_axis("pool_name у звонка Ringostat").reset_index(name=f"строк «{a.outbound_label}»")
    L.append(f"\nПул (`pool_name`) спаренного звонка Ringostat у строк с меткой «{a.outbound_label}»:\n")
    L.append(md(pool))
    rp = ring[(ring["day"] >= f) & (ring["day"] <= t) & (ring["ts"] <= crm_last)].copy()
    rp["found"] = rp.index.map(lambda i: i in matched_ri)
    rows = []
    for lab in (a.outbound_label, a.sms_label):
        x = rp[rp["pool_name"] == lab]
        for ans, nm in ((True, "дозвонились (ответ или разговор > 0 с)"), (False, "не дозвонились")):
            y = x[x["answered"] == ans]
            rows.append({"Звонки Ringostat с пулом": lab, "Дозвон": nm, "Звонков": len(y), "нашлась строка CRM": int(y["found"].sum()), "доля": pct(int(y["found"].sum()), len(y))})
    L.append(f"\nОбратно: звонки Ringostat с пулом (`pool_name`) = метке CRM и доля с найденной строкой CRM (период {a.frm} — {a.to}, звонки позже последней строки CRM не берём):\n")
    L.append(md(pd.DataFrame(rows)))
    rev = {ri: ci for ci, ri in pairs.items()}
    rows = []
    for lab in (a.outbound_label, a.sms_label):
        vc = pd.Series(["нет строки CRM" if rev.get(ri) is None else (crm.at[rev[ri], "utm_source"] or "(utm_source пуст)") for ri in rp[rp["pool_name"] == lab].index]).value_counts()
        rows += [{"Звонки Ringostat с пулом": lab, "utm_source строки CRM (или нет строки)": k, "Звонков": int(v)} for k, v in vc.items()]
    L.append("\nКакая метка стоит в CRM у звонков Ringostat с этим пулом:\n")
    L.append(md(pd.DataFrame(rows)))
    no_pair =crm[crm["is_out_label"] & (crm["pair_type"] == "нет пары")]
    L.append(f"\nСтрок CRM с меткой «{a.outbound_label}» без пары в Ringostat (±{a.tol_min:g} мин): {len(no_pair)} из {int(crm['is_out_label'].sum())}. "
             f"Строк со спаренным ИСХОДЯЩИМ звонком менеджера среди всех строк-звонков CRM: {int((crm['pair_type'] == 'out').sum())} из {len(crm)}.")
    ex = crm[crm["pair_type"] == "out"][["day", "p9", "utm_source", "src", "reason"]].copy()
    ex["p9"] = ex["p9"].str[:3] + "***" + ex["p9"].str[-3:]
    if len(ex):
        L.append("\nСтроки CRM, спаренные с исходящим звонком менеджера (номер скрыт):\n")
        L.append(md(ex.rename(columns={"day": "Дата", "p9": "Номер", "utm_source": "utm_source", "src": "Источник", "reason": "Причина"}).assign(Причина=lambda d: d["Причина"].str[:25])))

    # ---- в
    L.append("\n## в. Найденные и ненайденные исходящие менеджера\n")
    parts = []
    for name, col in (("Дозвон", ro["answered"].map({True: "дозвонились", False: "не дозвонились"})), ("Длительность разговора", ro["bs"]),
                      ("Менеджер", ro["manager"].replace("", "(пусто)")), ("День недели", ro["dow"]), ("Месяц", ro["month"])):
        g = pd.DataFrame({"v": col, "found": ro["found"]}).groupby("v")["found"].agg(["size", "sum"])
        for v, r in g.iterrows():
            parts.append({"Признак": name, "Значение": v, "Исходящих": int(r["size"]), "нашлись в CRM": int(r["sum"]), "ненайденных": int(r["size"] - r["sum"]), "доля найденных": pct(int(r["sum"]), int(r["size"]))})
    L.append(md(pd.DataFrame(parts)))
    fm = crm[crm["pair_type"] == "out"]
    L.append(f"\nУ найденных ({len(fm)} строк CRM): статусы заказа — " + (", ".join(f"{k} {v}" for k, v in fm['status'].value_counts().items()) or "—")
             + "; причины — " + (", ".join(f"{k} {v}" for k, v in fm['rclass'].value_counts().items()) or "—") + ". У ненайденных строки CRM нет, статуса и причины в данных нет.")

    # ---- г
    L.append("\n## г. Строки-звонки CRM по причинам\n")
    order = reasons + ["Не размечено", "прочее (свободный текст)", "пусто"]
    rows = []
    for name, sel in (("все строки-звонки", crm), (f"метка «{a.outbound_label}»", crm[crm["is_out_label"]]), (f"метка «{a.sms_label}»", crm[crm["is_sms_label"]])):
        for rc in order:
            x = sel[sel["rclass"] == rc]
            rows.append({"Выборка": name, "Причина": rc, "Строк": len(x), "с заказом (колонка «Заказ» не пуста)": int(x["has_order"].sum()), "доля с заказом": pct(int(x["has_order"].sum()), len(x)),
                         "статус «Продажа»": int((x["status"] == "Продажа").sum())})
    L.append(md(pd.DataFrame(rows)))
    L.append("\nС каким звонком Ringostat спарены строки по причинам:\n")
    cr = pd.crosstab(crm["rclass"], crm["pair_type"]).reindex(index=order, columns=["in", "out", "нет пары"], fill_value=0)
    cr.columns = ["пара: входящий Ringostat", "пара: исходящий Ringostat", "нет пары"]
    L.append(md(cr.reset_index().rename(columns={"rclass": "Причина"})))
    L.append("\nПо месяцам, причины из списка (строк-звонков CRM):\n")
    mt = pd.crosstab(crm["rclass"], crm["month"]).reindex(index=reasons, columns=months, fill_value=0)
    L.append(md(mt.reset_index().rename(columns={"rclass": "Причина"})))

    # ---- д
    L.append("\n## д. Зачем исключать исходящие с причинами из списка: рекламное касание раньше и сдвиг источника заказа\n")
    tn, to, notes = block_reasons_orders(data, crm, ring_all, reasons, a.frm, a.to, a.window_days)
    if tn is None:
        L += [f"- {n}" for n in notes]
    else:
        L.append(md(tn))
        L.append("")
        L.append(md(to))
        L += ["", *[f"- {n}" for n in notes]]

    text = "\n".join(L)
    (out_dir / "таблицы_исходящие.md").write_text(text, encoding="utf-8")
    keep = ro[["ts", "manager", "p9x", "disposition", "billsec", "month", "dow", "found"]].copy()
    keep["p9x"] = keep["p9x"].str[:3] + "***" + keep["p9x"].str[-3:]
    keep.to_csv(out_dir / "исходящие_ringostat_пары.csv", index=False, encoding="utf-8-sig")
    print(text)
    print(f"\nФайлы: {out_dir / 'таблицы_исходящие.md'}, {out_dir / 'исходящие_ringostat_пары.csv'}")


if __name__ == "__main__":
    main()
