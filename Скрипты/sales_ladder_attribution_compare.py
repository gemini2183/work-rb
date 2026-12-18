#!/usr/bin/env python
# coding: utf-8
"""Сравнение двух способов привязки проданных заказов к источнику и дню — ТОЛЬКО ЧТЕНИЕ (2026-12-09).

Зачем. В дашборде клиента режима «Наш (60 дней без дублей)» заявки идут по «лестнице» (на номер первое обращение «новое», следующие не дальше
N календарных дней от ПОСЛЕДНЕГО засчитанного — повторы, окно не продлевают), а продажи — по другому отсчёту (N дней НАЗАД от первой строки заказа,
самое раннее обращение в окне). Из-за этого продажа может быть приписана обращению, которое заявкой не стало. Скрипт считает обе привязки на одних
данных и показывает, насколько они расходятся.

Способы.
  A (текущий) — как в дашборде: заказ → первая строка t0 → окно N дней назад от t0 → самое раннее обращение номера в окне (оба сайта клиента);
      источник и день касания (touch_date) продажи. Готовые функции клиента (для ProfiMet: profimet_sources_dashboard.sales_with_source +
      apply_sales_form_check). Засчитываются рекламные (counted).
  B (по лестнице) — для заказа берётся первая строка (по ts) и её номер; в таблице обращений лестницы (profimet_our_leads.our_leads) ищется контакт,
      ОТКРЫВШИЙ окно, в которое попала эта строка: последнее обращение того же номера с new=True и датой ≤ даты первой строки, не дальше N дней до неё.
      Источник и день продажи = источник (final; у нерекламного — метка CRM) и день этого контакта. counted = final рекламный.
      Нет номера / у номера нет окна лестницы (звонок на маркетплейс, исходящий, обращение вне лестницы) — «не определено», считается отдельно.
  A' (справочно) — A, но в истории номера только основной сайт (без SEO-сайта клиента): отделяет влияние SEO-сайта от главного эффекта.

Что печатает и пишет (только в --out-dir, во внешние системы не пишет, --execute нет):
  сравнение_заказов.csv — построчно по заказам (A, A', B, флаги расхождений);
  таблицы.md — сводка, сдвиг дня, источники, метрики дашборда по месяцам, блок SEO, ограничения.

Структура: загрузка данных клиента — отдельные функции (`LOADERS`, сейчас только ProfiMet); сравнение (`build_comparison`, `summarize` и др.) от клиента не зависит.
Новый клиент: написать загрузчик, возвращающий словарь той же формы (см. `load_profimet`), и добавить в `LOADERS`.

Запуск (из папки Скрипты, без -I):
    PYTHONUTF8=1 python sales_ladder_attribution_compare.py --client ProfiMet [--from 2026-08-01] [--to ВЧЕРА_ГГГГ-ММ-ДД] [--window-days 60]
        [--out-dir путь] [--cache путь.pkl] [--usd-eur 0.8244] [--no-cost]
Кэш: `--cache` — pickle (sheet, ringo) как у profimet_sources_dashboard.py; рядом `<кэш>.derived.pkl` — лестница, продажи A/A', расход (GA4/Supabase/Tilda/Ads/BigQuery
повторно не читаются). По умолчанию кэш во временной папке системы. `--window-days` подменяет WINDOW в модулях клиента на время запуска (файлы не правятся).
"""
import argparse
import bisect
import pickle
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

W = "Europe/Warsaw"
ROOT = Path(__file__).resolve().parent.parent
NONAD = "нерекл."


# ============================================================ загрузчик клиента (ProfiMet)
def load_profimet(frm, to, window, cache, usd_eur, want_cost):
    """Возвращает словарь: orders (первая строка заказа), sales_a / sales_a2 (A и A' по заказам), ladder (контакты лестницы, DataFrame как OurLeads.contacts),
    ad_sources, count_from, costs (дата, источник, расход) или None + cost_note, seo_rows, meta (строки-пояснения: откуда данные)."""
    import profimet_our_leads as OL
    import profimet_sources_dashboard as SD
    OL.WINDOW = window      # подмена только в памяти процесса: функции читают WINDOW из модуля при вызове
    SD.WINDOW = window
    cache = Path(cache)
    if cache.exists():
        sheet, ringo = pickle.load(open(cache, "rb"))
        src_note = f"кэш {cache.name} (выгрузка CRM и Ringostat не перечитывались)"
    else:
        sheet, ringo = SD.load_sheet(SD.SHEET_ID), SD.fetch_ringostat_full()
        pickle.dump((sheet, ringo), open(cache, "wb"))
        src_note = f"прочитано заново и сохранено в {cache.name}"
    ringo, sheet, n_yt_calls, n_yt_rows = SD.tag_youtube(ringo, sheet)   # как в main дашборда: YouTube = utm_campaign yt_*
    ladder_to = max(pd.Timestamp(to).date(), date.today() - timedelta(days=1))   # лестница до вчера: открывающий контакт заказа может быть позже --to
    dcache = cache.with_name(cache.name + ".derived.pkl")
    key = (str(ladder_to), window, str(frm), str(to), bool(want_cost), usd_eur)
    derived = pickle.load(open(dcache, "rb")) if dcache.exists() else None
    if derived is not None and derived.get("key") == key:
        d_note = f"кэш {dcache.name} (лестница, продажи, расход не пересчитывались)"
    else:
        ours = OL.our_leads(ringo, sheet, ladder_to, SD.GA4_KEY, SD.GA4_PROPERTY)          # те же формы без метки: Supabase / Tilda / GA4
        sales_a = SD.apply_sales_form_check(SD.sales_with_source(sheet))                    # способ A как есть
        sheet_noseo = sheet[sheet["site"] != "szklarniaprofimet.pl"]
        sales_a2 = SD.apply_sales_form_check(SD.sales_with_source(sheet_noseo))             # A': в истории только основной сайт
        costs, cost_note = None, "не считал: запуск с --no-cost"
        if want_cost:
            try:
                ads, fb = SD.ads_daily_split(str(frm), str(to)), SD.fb_daily(str(frm), str(to))
                fb = fb.assign(src="Facebook", cost=fb["cost"] * usd_eur)[["date", "src", "cost"]]
                costs = pd.concat([ads[["date", "src", "cost"]], fb], ignore_index=True)
                cost_note = (f"расход: sources_dashboard.ads_daily_split (Google Ads API, аккаунт {SD.ADS_CUSTOMER}) и fb_daily (BigQuery, доллары × {usd_eur}) за {frm} — {to}")
            except Exception as ex:   # расход — справочно, сравнение от него не зависит
                cost_note = f"не считал: расход не прочитан ({type(ex).__name__}: {str(ex)[:150]})"
        derived = {"key": key, "contacts": ours.contacts, "sales_a": sales_a, "sales_a2": sales_a2, "costs": costs, "cost_note": cost_note}
        pickle.dump(derived, open(dcache, "wb"))
        d_note = f"посчитано заново и сохранено в {dcache.name}"
    # заказы: первая строка (по ts) основного сайта — как в sales_with_source
    s = sheet[(sheet["site"] == SD.SITE) & (sheet["order"] != "")]
    rows = []
    for order, grp in s.groupby("order"):
        if not [d for d in grp["sale_date"] if d]:
            continue
        g = grp.sort_values("ts", kind="mergesort")
        f = g.iloc[0]
        rows.append({"order": order, "first_ts": f["ts"], "first_p9": f["p9"], "first_type": f["type"], "n_phones": len({p for p in g["p9"] if p})})
    seo = sheet[sheet["site"] == "szklarniaprofimet.pl"][["ts", "p9", "type"]]
    meta = [f"Выгрузка CRM и Ringostat: {src_note}; строк CRM до {sheet['ts'].max().tz_convert(W):%Y-%m-%d %H:%M}; YouTube (utm_campaign yt_*): звонков {n_yt_calls}, строк CRM {n_yt_rows}",
            f"Лестница: profimet_our_leads.our_leads (до {ladder_to}), продажи: sources_dashboard.sales_with_source + apply_sales_form_check; {d_note}"]
    return {"orders": pd.DataFrame(rows), "sales_a": derived["sales_a"], "sales_a2": derived["sales_a2"], "ladder": derived["contacts"],
            "ad_sources": list(OL.AD), "count_from": OL.COUNT_FROM, "costs": derived["costs"], "cost_note": derived["cost_note"],
            "seo_rows": seo, "seo_site": "szklarniaprofimet.pl", "meta": meta}


LOADERS = {"ProfiMet": load_profimet}


# ============================================================ сравнение (от клиента не зависит)
def _label(c, ad_sources, count_from):
    """Источник и признак «засчитан» для контакта лестницы. Для контактов до count_from final не вычислялся: берём метку CRM (формы «Нет метки» остаются нерекламными)."""
    if c["day"] >= count_from:
        if c["final"]:
            return c["final"], True, False
        lab = f"{c['crm_src']} (не засчитан)" if c["crm_src"] in ad_sources else c["crm_src"]
        return lab, False, False
    ok = c["crm_src"] in ad_sources
    if ok and c["type"] == "форма" and c["crm_src"] == "Facebook" and "cpc" not in str(c.get("medium", "")):
        ok = False
    return c["crm_src"], ok, True


def ladder_attribution(orders, ladder, window, ad_sources, count_from):
    """Способ B: по каждому заказу открывающий контакт лестницы. Возвращает DataFrame с индексом заказа."""
    ladder = ladder.copy()
    openers, by_key_all = {}, {}
    for r in ladder[ladder["new"]].sort_values("ts", kind="mergesort").itertuples():
        openers.setdefault(r.key, []).append((r.day, r.Index))
    for r in ladder[["key", "day", "type"]].itertuples():
        by_key_all.setdefault(r.key, set()).add((r.day, r.type))
    out = []
    for o in orders.itertuples():
        day0 = o.first_ts.tz_convert(W).date()
        row = {"order": o.order, "B_src": "", "B_day": None, "B_type": "", "B_cnt": False, "B_undef": True, "B_reason": "", "B_open_ts": None, "B_gap": None,
               "B_pre_count_from": False, "B_first_row_in_ladder": False}
        p9 = o.first_p9
        if not p9:
            row["B_reason"] = "нет номера в первой строке заказа"
            out.append(row)
            continue
        lst = openers.get(p9, [])
        cand = [(d, i) for d, i in lst if d <= day0]
        row["B_first_row_in_ladder"] = any(d == day0 for d, _ in by_key_all.get(p9, ()))
        if not cand:
            row["B_reason"] = "у номера нет обращений в лестнице не позже даты первой строки (звонок на маркетплейс / исходящий / иное)"
            out.append(row)
            continue
        d, i = cand[-1]
        gap = (day0 - d).days
        if gap > window:
            row["B_reason"] = f"окно лестницы закончилось раньше: ближайший открывающий контакт за {gap} дн до первой строки (> {window}), самой строки в лестнице нет"
            out.append(row)
            continue
        c = ladder.loc[i]
        lab, cnt, pre = _label(c, ad_sources, count_from)
        row.update({"B_src": lab, "B_day": d, "B_type": c["type"], "B_cnt": cnt, "B_undef": False, "B_open_ts": c["ts"], "B_gap": gap, "B_pre_count_from": pre})
        out.append(row)
    return pd.DataFrame(out).set_index("order")


def category(a_cnt, a_src, a_day, b_undef, b_cnt, b_src, b_day):
    """Взаимоисключающая категория расхождения A (или A') и B."""
    if b_undef:
        return "не определено (нет окна лестницы)"
    if a_cnt and not b_cnt:
        return "вышла из рекламных"
    if b_cnt and not a_cnt:
        return "вошла в рекламные"
    if a_cnt and b_cnt and a_src != b_src:
        return "источник изменился (реклама → другая реклама)"
    if a_day != b_day:
        return "изменился только день"
    return "совпало полностью"


CATS = ["совпало полностью", "изменился только день", "источник изменился (реклама → другая реклама)", "вышла из рекламных", "вошла в рекламные", "не определено (нет окна лестницы)"]


def build_comparison(data, frm, to):
    orders = data["orders"]
    sa, sa2 = data["sales_a"].set_index("order"), data["sales_a2"].set_index("order")
    B = ladder_attribution(orders, data["ladder"], data["window"], data["ad_sources"], data["count_from"])
    df = orders.set_index("order").join(B[["B_src", "B_day", "B_type", "B_cnt", "B_undef", "B_reason", "B_open_ts", "B_gap", "B_pre_count_from", "B_first_row_in_ladder"]])
    for pref, s in (("A", sa), ("A2", sa2)):
        df[f"{pref}_src"] = s["src2"].reindex(df.index)
        df[f"{pref}_day"] = s["touch_date"].reindex(df.index)
        df[f"{pref}_cnt"] = s["counted"].reindex(df.index)
        df[f"{pref}_type"] = s["first_type"].reindex(df.index)
        df[f"{pref}_p9"] = s["first_p9"].reindex(df.index)
        df[f"{pref}_ts"] = s["first_ts"].reindex(df.index)
    df["sale_date"] = sa["sale_date"].reindex(df.index)
    df["day0"] = [t.tz_convert(W).date() for t in df["first_ts"]]
    df = df[df["A_day"].notna()]                      # заказ без строки в sales_with_source (нет даты продажи) — вне сравнения
    f, t = pd.Timestamp(frm).date(), pd.Timestamp(to).date()
    in_a = (df["A_day"] >= f) & (df["A_day"] <= t)
    in_b = df["B_day"].notna() & (df["B_day"] >= f) & (df["B_day"] <= t)   # NaT/None -> False
    df = df[in_a | in_b].copy()                        # заказы, попавшие в период по A или по B
    df["cat"] = [category(r.A_cnt, r.A_src, r.A_day, r.B_undef, r.B_cnt, r.B_src, r.B_day) for r in df.itertuples()]
    df["cat_ladder_only"] = [category(r.A2_cnt, r.A2_src, r.A2_day, r.B_undef, r.B_cnt, r.B_src, r.B_day) for r in df.itertuples()]
    df["cat_seo"] = [category(r.A_cnt, r.A_src, r.A_day, False, r.A2_cnt, r.A2_src, r.A2_day) for r in df.itertuples()]
    df["shift"] = [(b - a).days if (not u and b is not None and a is not None) else None for a, b, u in zip(df["A_day"], df["B_day"], df["B_undef"])]
    df["ad_rel"] = df["A_cnt"].astype(bool) | (df["B_cnt"].astype(bool) & ~df["B_undef"])   # заказ, где реклама участвует в A или в B
    df["diag"] = diagnose(df, data["ladder"])
    return df


def diagnose(df, ladder):
    """Короткая причина расхождения A и B по заказу (для «совпало» и «не определено» пусто). Проверяется по порядку, первое подходящее."""
    idx = {}
    for r in ladder[["key", "ts", "type", "new"]].itertuples(index=False):
        idx.setdefault((r.key, r.type), []).append((r.ts, bool(r.new)))
    out = []
    for r in df.itertuples():
        if r.cat in ("совпало полностью", "не определено (нет окна лестницы)"):
            out.append("")
        elif r.cat_ladder_only == "совпало полностью":
            out.append("в истории A есть SEO-сайт (без него A = B)")
        elif str(r.B_src).endswith("(не засчитан)"):
            out.append("контакт лестницы не засчитан правилом заявок (Facebook не cpc), а A берёт метку CRM как есть")
        else:
            got = [n for t, n in idx.get((r.A_p9, r.A_type), []) if abs((t - r.A_ts).total_seconds()) <= 120]   # то же обращение: тот же номер и тип, время в пределах 2 минут
            if not got:
                out.append("касание A — строка CRM, которой нет в лестнице (нет обращения того же типа в пределах 2 мин: не входящий звонок Ringostat / не отслеживаемая категория / нет в Ringostat)")
            elif not any(got):
                out.append("касание A — повтор в лестнице; окно открыто более поздним контактом")
            else:
                out.append("касание A есть в лестнице как новое; источник или засчёт решены по-разному")
    return out


def shift_bin(x):
    if x is None or pd.isna(x):
        return None
    x = abs(int(x))
    return "0" if x == 0 else "1–7" if x <= 7 else "8–30" if x <= 30 else "31–60" if x <= 60 else ">60"


BINS = ["0", "1–7", "8–30", "31–60", ">60"]


def summarize(df, col="cat"):
    """Таблица: категория × (все заказы, рекламные по A или B)."""
    rows = []
    ad = df[df["ad_rel"]]
    for c in CATS:
        rows.append({"Категория": c, "Все заказы": int((df[col] == c).sum()), "Заказы с рекламой в A или B": int((ad[col] == c).sum())})
    rows.append({"Категория": "ИТОГО заказов", "Все заказы": len(df), "Заказы с рекламой в A или B": len(ad)})
    return pd.DataFrame(rows)


def shift_table(df):
    d = df[~df["B_undef"]].copy()
    d["bin"] = d["shift"].map(shift_bin)
    rows = []
    for b in BINS:
        x = d[d["bin"] == b]
        rows.append({"Сдвиг дня, модуль (B − A), дней": b, "Все определённые": len(x), "из них с рекламой": int(x["ad_rel"].sum()),
                     "B позже A": int((x["shift"] > 0).sum()), "B раньше A": int((x["shift"] < 0).sum())})
    rows.append({"Сдвиг дня, модуль (B − A), дней": "ИТОГО", "Все определённые": len(d), "из них с рекламой": int(d["ad_rel"].sum()),
                 "B позже A": int((d["shift"] > 0).sum()), "B раньше A": int((d["shift"] < 0).sum())})
    return pd.DataFrame(rows)


def source_cross(df, ad_sources):
    """A-источник (строки) × B-источник (столбцы) для заказов, где реклама есть в A или B. Нерекламное сведено в «нерекл.», нет окна — «не определено»."""
    d = df[df["ad_rel"]]
    ra = d.apply(lambda r: r["A_src"] if r["A_cnt"] else NONAD, axis=1)
    rb = d.apply(lambda r: "не определено" if r["B_undef"] else (r["B_src"] if r["B_cnt"] else NONAD), axis=1)
    cols = list(ad_sources) + [NONAD, "не определено"]
    ct = pd.crosstab(ra, rb).reindex(index=list(ad_sources) + [NONAD], columns=cols, fill_value=0)
    ct["ИТОГО (A)"] = ct.sum(axis=1)
    ct.loc["ИТОГО (B)"] = ct.sum(axis=0)
    ct.index.name = "A ↓ / B →"
    return ct.reset_index()


def monthly_metrics(df, ladder, frm, to, ad_sources, count_from, costs):
    """Эффект на метрики дашборда: продажи по источникам (A — по дню касания, B — по дню открывающего контакта), конверсии из лестницы (counted), % продажи, цена продажи."""
    f, t = pd.Timestamp(frm).date(), pd.Timestamp(to).date()
    months, cur = [], date(f.year, f.month, 1)
    while cur <= t:
        nxt = date(cur.year + (cur.month == 12), cur.month % 12 + 1, 1)
        months.append((cur.strftime("%Y-%m"), max(cur, f), min(nxt - timedelta(days=1), t)))
        cur = nxt
    months.append(("Весь период", f, t))
    lc = ladder[ladder["counted"] & (ladder["day"] >= count_from)]
    ok_b = df[~df["B_undef"]]
    und = df[df["B_undef"]]
    rows = []
    for name, m0, m1 in months:
        for src in list(ad_sources) + ["Итого"]:
            sel = (lambda s: s == src) if src != "Итого" else (lambda s: s.isin(ad_sources))
            conv = int(((lc["day"] >= m0) & (lc["day"] <= m1) & sel(lc["final"])).sum())
            a = int(((df["A_day"] >= m0) & (df["A_day"] <= m1) & df["A_cnt"] & sel(df["A_src"])).sum())
            b = int(((ok_b["B_day"] >= m0) & (ok_b["B_day"] <= m1) & ok_b["B_cnt"] & sel(ok_b["B_src"])).sum())
            # B с откатом на A: у заказов без окна лестницы берётся A
            fb = int(((und["A_day"] >= m0) & (und["A_day"] <= m1) & und["A_cnt"] & sel(und["A_src"])).sum())
            r = {"Месяц": name, "Источник": src, "Конверсии (лестница)": conv, "Продажи A": a, "Продажи B": b, "Продажи B + A у «не определено»": b + fb,
                 "% продажи A": a / conv * 100 if conv else None, "% продажи B": b / conv * 100 if conv else None,
                 "% продажи B + откат": (b + fb) / conv * 100 if conv else None}
            if costs is not None:
                c = costs[(costs["date"] >= m0) & (costs["date"] <= m1)]
                cost = float(c["cost"].sum() if src == "Итого" else c[c["src"] == src]["cost"].sum())
                r["Расход, €"] = cost
                r["Цена продажи A, €"] = cost / a if a else None
                r["Цена продажи B, €"] = cost / b if b else None
                r["Цена продажи B + откат, €"] = cost / (b + fb) if (b + fb) else None
            rows.append(r)
    return pd.DataFrame(rows)


# ============================================================ вывод
def _fmt(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "—"
    if isinstance(v, float):
        return f"{v:.1f}"
    return str(v)


def md_table(df):
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for r in df.itertuples(index=False):
        lines.append("| " + " | ".join(_fmt(v) for v in r) + " |")
    return "\n".join(lines)


def csv_frame(df):
    def yn(x):
        return "да" if bool(x) else "нет"
    o = pd.DataFrame(index=df.index)
    o["Заказ"] = df.index
    o["Телефон (последние 9)"] = df["first_p9"]
    o["Дата первой строки"] = df["day0"]
    o["Дата продажи"] = df["sale_date"]
    o["A: источник"] = df["A_src"]
    o["A: touch_date"] = df["A_day"]
    o["A: тип касания"] = df["A_type"]
    o["A: засчитана"] = df["A_cnt"].map(yn)
    o["A без SEO-сайта: источник"] = df["A2_src"]
    o["A без SEO-сайта: touch_date"] = df["A2_day"]
    o["A без SEO-сайта: засчитана"] = df["A2_cnt"].map(yn)
    o["B: источник"] = df["B_src"]
    o["B: день открывающего контакта"] = df["B_day"]
    o["B: тип (звонок/форма)"] = df["B_type"]
    o["B: засчитана"] = df["B_cnt"].map(yn)
    o["B: не определено"] = df["B_undef"].map(yn)
    o["B: причина «не определено»"] = df["B_reason"]
    o["B: дней от открывающего контакта до первой строки"] = df["B_gap"]
    o["B: открывающий контакт до 01.08 (источник по метке CRM)"] = df["B_pre_count_from"].map(yn)
    o["B: первая строка есть в лестнице в тот же день"] = df["B_first_row_in_ladder"].map(yn)
    o["Сдвиг дня B−A, дней"] = df["shift"]
    A_c, B_c, undef = df["A_cnt"].astype(bool), df["B_cnt"].astype(bool), df["B_undef"]
    o["Флаг: источник изменился (реклама→другая реклама)"] = ((A_c & B_c & (df["A_src"] != df["B_src"])) & ~undef).map(yn)
    o["Флаг: день изменился"] = (df["shift"].fillna(0) != 0).map(yn)
    o["Флаг: рекламная→нерекламная"] = (A_c & ~B_c & ~undef).map(yn)
    o["Флаг: нерекламная→рекламная"] = (~A_c & B_c & ~undef).map(yn)
    o["Флаг: не определено"] = undef.map(yn)
    o["Категория (A vs B)"] = df["cat"]
    o["Категория (A без SEO vs B)"] = df["cat_ladder_only"]
    o["SEO-сайт влияет на A (класс или день A ≠ A без SEO)"] = (df["cat_seo"] != "совпало полностью").map(yn)
    o["Причина расхождения (диагностика)"] = df["diag"]
    o["Расхождение A vs B пропадает без SEO"] = ((df["cat"] != "совпало полностью") & (df["cat_ladder_only"] == "совпало полностью")).map(yn)
    return o.sort_values(["Дата первой строки", "Заказ"])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0] + " (подробно — в шапке файла)")
    ap.add_argument("--client", choices=sorted(LOADERS), default="ProfiMet")
    ap.add_argument("--from", dest="frm", default="2026-08-01")
    ap.add_argument("--to", dest="to", default=(date.today() - timedelta(days=1)).isoformat(), help="по умолчанию вчера")
    ap.add_argument("--window-days", type=int, default=60)
    ap.add_argument("--out-dir", default=None, help="по умолчанию Клиенты/<клиент>/Статистика")
    ap.add_argument("--cache", default=None, help="pickle (sheet, ringo) как у profimet_sources_dashboard.py; по умолчанию во временной папке")
    ap.add_argument("--usd-eur", type=float, default=0.8244, help="курс для расхода Facebook (как в дашборде клиента)")
    ap.add_argument("--no-cost", action="store_true", help="не читать расход (Google Ads API / BigQuery) и не считать цену продажи")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    out_dir = Path(a.out_dir) if a.out_dir else ROOT / "Клиенты" / a.client / "Статистика"
    out_dir.mkdir(parents=True, exist_ok=True)
    cache = a.cache or str(Path(tempfile.gettempdir()) / f"sales_ladder_compare_{a.client}.pkl")
    data = LOADERS[a.client](a.frm, a.to, a.window_days, cache, a.usd_eur, not a.no_cost)
    data["window"] = a.window_days
    df = build_comparison(data, a.frm, a.to)
    csv_path = out_dir / "сравнение_заказов.csv"
    csv_frame(df).to_csv(csv_path, index=False, encoding="utf-8-sig")

    ad_src = data["ad_sources"]
    L = []
    L.append(f"Клиент {a.client}, период {a.frm} — {a.to}, окно {a.window_days} дн. Источники данных:")
    L += [f"- {m}" for m in data["meta"]]
    L.append(f"- Заказов в сравнении (попали в период по A или по B): {len(df)}; с рекламой в A или B: {int(df['ad_rel'].sum())}. Способ A: {a.frm} ≤ touch_date ≤ {a.to}; способ B: то же по дню открывающего контакта.")
    L.append("\n## 1. Сводка A против B\n")
    L.append(md_table(summarize(df)))
    d = df[~df["B_undef"]]
    L.append(f"\nСправочно: из {len(d)} определённых заказов у {int((~d['B_first_row_in_ladder']).sum())} в лестнице нет контакта того же номера в тот же день, что первая строка заказа "
             f"(окно найдено по времени, самой строки в лестнице нет; при строгом чтении «первую строку надо найти в лестнице» они были бы «не определено»).")
    L.append("\nПричины «не определено»:\n")
    L.append(md_table(df[df["B_undef"]]["B_reason"].str.replace(r"за \d+ дн", "за N дн", regex=True).value_counts().rename_axis("Причина").reset_index(name="Заказов")))
    L.append("\n## 2. Распределение сдвига дня (B − A), определённые заказы\n")
    L.append(md_table(shift_table(df)))
    L.append("\n## 3. Разбивка по источникам (заказы с рекламой в A или B)\n")
    L.append(md_table(source_cross(df, ad_src)))
    dg = df[df["diag"] != ""]
    L.append(f"\nПричины расхождений A и B (диагностика по {len(dg)} заказам, у которых A и B определены и не совпали):\n")
    L.append(md_table(dg["diag"].value_counts().rename_axis("Причина").reset_index(name="Заказов")))
    mm = monthly_metrics(df, data["ladder"], a.frm, a.to, ad_src, data["count_from"], data["costs"])
    L.append("\n## 4. Эффект на метрики дашборда по месяцам\n")
    L.append("Конверсии — `profimet_our_leads.our_leads` (counted, по дню обращения). Продажи A — по touch_date, B — по дню открывающего контакта, только рекламные. «B + A у не определено» — "
             "у заказов без окна лестницы берётся A. % продажи = продажи ÷ конверсии. " + data["cost_note"] + "\n")
    L.append(md_table(mm))
    # SEO
    L.append("\n## 5. Влияние SEO-сайта в истории A (отдельно от главного эффекта)\n")
    seo = data["seo_rows"]
    L.append(f"Строк SEO-сайта ({data['seo_site']}) в выгрузке CRM: {len(seo)} (по типам: {', '.join(f'{k} {v}' for k, v in seo['type'].value_counts().items())}). В лестнице формы только основного сайта; "
             f"звонки Ringostat на SEO-номер в лестнице есть (категория «Google SEO»).\n")
    L.append("A против A' (A, но без SEO-сайта в истории): \n")
    L.append(md_table(summarize(df, "cat_seo").drop(index=5)))
    und = "не определено (нет окна лестницы)"
    is_d = ~df["cat"].isin(["совпало полностью", und])
    n_diff = int(is_d.sum())
    n_gone = int((is_d & (df["cat_ladder_only"] == "совпало полностью")).sum())
    n_seo = int((df["cat_seo"] != "совпало полностью").sum())
    n_seo_ad = int(((df["cat_seo"] != "совпало полностью") & df["ad_rel"]).sum())
    L.append(f"\nИз {n_diff} заказов с определённым B, где A и B расходятся (ещё {int((df['cat'] == und).sum())} заказов без окна лестницы в этот счёт не входят), расхождение пропадает, "
             f"если из истории A убрать SEO-сайт: **{n_gone}**; остаётся (не из-за SEO-сайта): {n_diff - n_gone}. "
             f"Заказов, где SEO-сайт меняет сам A (класс или день): {n_seo}, из них с рекламой в A или B: {n_seo_ad}.")
    L.append("\nЧистый эффект лестницы: A' (без SEO-сайта) против B:\n")
    L.append(md_table(summarize(df, "cat_ladder_only")))
    x = df[df["cat_seo"] != "совпало полностью"]
    L.append(f"\nТип касания A у этих {len(x)} заказов: " + (", ".join(f"{k} {v}" for k, v in x["A_type"].value_counts().items()) or "—") + ".")
    L.append("\n## 6. Ограничения\n")
    L += ["- Связь заказ → обращения только по номеру (последние 9 цифр) первой строки заказа; у заказа с несколькими номерами B смотрит один, A — все (`n_phones` > 1 у "
          f"{int((data['orders'].set_index('order').reindex(df.index)['n_phones'] > 1).sum())} заказов сравнения).",
          "- Заказ без окна лестницы (звонок на маркетплейс, исходящий, SEO-сайт без звонка в Ringostat, номер без обращений) — «не определено», в B не входит; колонка «B + A у не определено» показывает потолок.",
          "- Открывающий контакт до 01.08 (граница учёта заявок) не имеет вычисленного `final`: источник по метке CRM (формы «Нет метки» остаются нерекламными); помечено в CSV.",
          "- Продажи — заказы, не штуки; дата продажи в B — день открывающего контакта (то же понятие, что touch_date в A), к дате самой продажи не привязана.",
          "- Конверсии месяца взяты по дню обращения, продажи — по дню касания; продажи свежих касаний ещё дозреют (когорта), обе привязки одинаково."]
    text = "\n".join(L)
    (out_dir / "таблицы.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"\nCSV: {csv_path}\nТаблицы: {out_dir / 'таблицы.md'}")


if __name__ == "__main__":
    main()
