#!/usr/bin/env python
# coding: utf-8
"""Попадают ли переадресованные звонки EkspertAgro в подсчёты ProfiMet: прогон функций самих счётчиков «с ногами» и «без ног». ТОЛЬКО ЧТЕНИЕ (2026-12-16).

Нога = входящий ProfiMet за период: (а) имеет пару в Ringostat EkspertAgro («пара с EA») или (б) пришёл на номер переадресации /
по схеме ekspertagro без пары («прямой без EA»). Каждый счётчик запускается его же функциями дважды: на всех звонках и на звонках без ног.
  посчитано ног    = ноги в итоге счётчика;
  вернулось        = звонки не-ноги, которые счётчик засчитал только без ног (нога «съедала» уникальность номера);
  чистое изменение = итог со всеми - итог без ног.

Счётчики: leads_standard (он же сторож, сводка, темп, срезы); монитор RedBird get_calls_today; лог сторожа (что было бы без ног);
profimet_our_leads; дашборд «как у клиента»; вспомогательное участие в продажах; копия и боевой код ringostat_profimet2 и таблица
BigQuery; ringostat_stats_profimet; campaign_analyzer; офлайн-конверсии (цепочка и реестр); событие Ringostat_calls в GA4;
площадки sources_scheme_dashboard.

Режим один - чтение. `--execute` нет; боевые функции вызываются без записи (из main.py облачной функции берутся только две вложенные функции
чтения и подсчёта, выгрузка в BigQuery не выполняется). Пишет в --out-dir `11_счётчики.md` (телефоны замаскированы) и
`numlist_ea_legs_*.csv`. --cache - только вне вики (в нём телефоны).

Пример (из папки Скрипты):
    PYTHONUTF8=1 python ea_leg_counters_check.py --from 2026-08-01 --to 2026-12-15 \
        --out-dir "../Клиенты/EkspertAgro/Работы/<дата>_проверка_переадресации" --cache <файл.pkl вне вики>
"""
import argparse
import ast
import csv
import io
import contextlib
import functools
import pickle
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pandas as pd
import requests
import yaml

import ea_pm_chain_check as C
import leads_standard as L
import gads_spend_guard_cpa as G
import gads_offline_unique_calls as O
import profimet_season_audit as SA
import ringostat_stats_profimet as RS
from ea_ringostat_vs_sheet import fetch_ringostat as fetch_ea, last9
from profimet_sales_vs_ringostat import SHEET_ID, load_sheet

W = "Europe/Warsaw"
CLIENT = {
    "folder": "ProfiMet", "ea_folder": "EkspertAgro", "history_from": "2025-08-01", "forward_dst9": "579774289", "forward_word": "agro",
    "bot_dir": r"E:\PythonProjects\RedBird\google-cloud-jobs\adwhite\func\ringostat_profimet2\main.py",
    "bq_table": "redbird-196813.adwhite.ringostat_calls_profimet2",
}
FIELDS = ("calldate,caller,dst,call_type,disposition,billsec,duration,uniqueid,n_alias,utm_source,utm_medium,utm_campaign,utm_content,"
          "pool_name,unique_call,scheme_name,client_id,landing")
_real_get = requests.get


# ------------------------------------------------------------------ подмена чтения Ringostat: функции счётчиков читают готовый список
class _Resp:
    status_code, text = 200, ""

    def __init__(self, data):
        self._data = data

    def json(self):
        return [dict(x) for x in self._data]

    def raise_for_status(self):
        pass


class Feed:
    """Заменяет requests.get только для calls/list Ringostat: отдаёт записи из кэша в пределах from/to."""

    def __init__(self, records):
        self.records = records

    def __call__(self, url, *args, **kw):
        if "ringostat" not in url:
            return _real_get(url, *args, **kw)
        p = kw.get("params") or {}
        lo, hi = str(p.get("from", ""))[:19].replace("T", " "), str(p.get("to", "9999"))[:19]
        return _Resp([r for r in self.records if lo <= str(r["calldate"])[:19].replace("T", " ") <= hi])


@contextlib.contextmanager
def feed(records):
    requests.get = Feed(records)
    try:
        yield
    finally:
        requests.get = _real_get


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **kw)


# ------------------------------------------------------------------ общее
def month(d):
    return str(d)[:7]


def local(ts):
    return ts.tz_convert(W).strftime("%d.%m.%y %H:%M:%S")


def md(head, rows):
    return C.md_table(head, rows)


def cnt(values):
    c = Counter(str(v) or "(пусто)" for v in values)
    return ", ".join(f"{k} {v}" for k, v in c.most_common()) or "-"


class Legs:
    def __init__(self, info):
        self.info = info                      # uniqueid -> {kind, ts, month, pool, utm...}
        self.ids = set(info)

    def split(self, ids):
        k = Counter(self.info[i]["kind"] for i in ids)
        return f"{len(ids)} (пара с EA {k['пара с EA']}, прямой без EA {k['прямой без EA']})"

    def rows_by_month(self, counted_all, counted_wo, month_of, label_of=lambda i: ""):
        """counted_*: множества ключей итога; month_of(key) -> 'ГГГГ-ММ'."""
        legs = [k for k in counted_all if k in self.ids]
        back = [k for k in counted_wo if k not in counted_all]
        gone = [k for k in counted_all if k not in counted_wo and k not in self.ids]
        months = sorted({month_of(k) for k in list(counted_all) + list(counted_wo)})
        rows = []
        for m in months:
            a, w = sum(month_of(k) == m for k in counted_all), sum(month_of(k) == m for k in counted_wo)
            lg = [k for k in legs if month_of(k) == m]
            rows.append([m, a, w, len(lg), sum(month_of(k) == m for k in back), sum(month_of(k) == m for k in gone), a - w,
                         cnt([label_of(k) for k in lg]) if lg else "-"])
        a, w = len(counted_all), len(counted_wo)
        rows.append(["ИТОГО", a, w, len(legs), len(back), len(gone), a - w, cnt([label_of(k) for k in legs]) if legs else "-"])
        head = ["месяц", "итог счётчика", "итог без ног", "посчитано ног", "вернулось настоящих", "пропало других", "чистое изменение", "разрез посчитанных ног"]
        return md(head, rows), legs, back


# ------------------------------------------------------------------ чтение
def load(a):
    vault = HERE.parent
    cache = Path(a.cache).resolve()
    if vault in cache.parents:
        raise SystemExit("--cache содержит телефоны: путь должен быть вне вики")
    if cache.exists():
        with open(cache, "rb") as fh:
            src = pickle.load(fh)
        print(f"источники из кэша от {src['loaded_at']:%d.%m.%Y %H:%M}")
        return src
    today = date.today().isoformat()
    spans = list(C.years(CLIENT["history_from"], today))
    pm = []
    for d0, d1 in spans:
        r = _real_get("https://api.ringostat.net/calls/list", timeout=600, headers={"Auth-key": RS.AUTH_KEY},
                      params={"export_type": "json", "from": f"{d0} 00:00:00", "to": f"{d1} 23:59:59", "fields": FIELDS})
        r.raise_for_status()
        pm += r.json()
    ea = pd.concat([x for x in (fetch_ea(d0, fields=FIELDS, date_to=d1) for d0, d1 in spans) if len(x)], ignore_index=True)
    src = {"pm": pm, "ea": ea, "sheet": load_sheet(SHEET_ID, with_row=True), "loaded_at": pd.Timestamp.now(tz=W)}
    with open(cache, "wb") as fh:
        pickle.dump(src, fh)
    return src


def find_legs(src, a):
    pm = pd.DataFrame(src["pm"]).fillna("")
    pm["ts"] = pd.to_datetime(pm["calldate"], utc=True, errors="coerce")
    pm = C.prep_calls(pm[pm["ts"].notna()])
    ea = C.prep_calls(src["ea"])
    pin, ein = pm[pm["call_type"] == "in"], ea[ea["call_type"] == "in"]
    first, _, third = C.pair_legs(ein, pin, CLIENT["forward_dst9"], 3)
    pairs = {pin.loc[j, "uniqueid"]: ein.loc[i] for i, j in {**first, **third}.items()}
    flag = (pin["dst9"] == CLIENT["forward_dst9"]) | pin["scheme_name"].str.lower().str.contains(CLIENT["forward_word"])
    info = {}
    for i, r in pin.iterrows():
        uid = r["uniqueid"]
        if uid not in pairs and not flag[i]:
            continue
        day = r["ts"].tz_convert(W).strftime("%Y-%m-%d")
        if not a.date_from <= day <= a.date_to:
            continue
        e = pairs.get(uid)
        info[uid] = {"kind": "пара с EA" if e is not None else "прямой без EA", "ts": r["ts"], "day": day, "p9": r["p9"], "caller": r["caller"],
                     "dst": r["dst"], "pool": r["pool_name"], "src": r["utm_source"], "medium": r["utm_medium"], "camp": r["utm_campaign"],
                     "content": str(r.get("utm_content", "")), "billsec": r["billsec"], "ea_uid": "" if e is None else e["uniqueid"],
                     "ea_camp": "" if e is None else e["utm_campaign"], "ea_content": "" if e is None else str(e.get("utm_content", ""))}
    return Legs(info), pm, ea


def chan(i, legs):
    x = legs.info[i]
    return f"{x['src'] or '(пусто)'}/{x['camp'] or '-'}"


# ------------------------------------------------------------------ 1. единый стандарт (leads_standard) и сторож
def guard_context(a):
    gc = yaml.safe_load((HERE.parent / "Клиенты" / CLIENT["folder"] / "guard_config.yaml").read_text(encoding="utf-8"))
    cid = str(gc["customer_id"])
    m_r, m_s, _tg, cfg = quiet(G.load_monitoring, L.MON_DIR, str(Path(L.MON_DIR) / "config" / gc["monitoring_config"]))
    client = L._gads_client()
    ga = client.get_service("GoogleAdsService")
    return {"gc": gc, "cid": cid, "m_r": m_r, "cfg": cfg, "client": client, "ga": ga, "names": G.all_campaign_names(ga, cid),
            "nets": L.parse_networks(gc)}


def run_standard(ctx, records, names, cv=None):
    with feed(records):
        calls = quiet(L.ringostat_google_calls, ctx["cfg"], ctx["m_r"], names, ctx["nets"])
    if cv is not None:
        calls, _, _ = L.attach_call_view(calls, cv)
    return calls


def leg_keys(pm):
    """(время Варшавы без пояса) -> uniqueid входящего: по этому ключу строки leads_standard связываются со звонками."""
    x = pm[pm["call_type"] == "in"]
    return dict(zip(x["ts"].dt.tz_convert(W).dt.tz_localize(None), x["uniqueid"]))


def sec_standard(L_, c, legs, a):
    ctx = c["ctx"]
    cv = L.call_view_rows(ctx["ga"], ctx["cid"], a.date_from)
    keys = leg_keys(c["pm"])
    res = {}
    for name, recs in (("all", c["all"]), ("wo", c["wo"])):
        d = run_standard(ctx, recs, ctx["names"], cv)
        d = d[(d["day"].astype(str) >= a.date_from) & (d["day"].astype(str) <= a.date_to)]
        res[name] = {keys.get(t, f"?{t}"): (str(day), camp) for t, day, camp in zip(d["ts"], d["day"], d["camp"])}
    t, counted, back = legs.rows_by_month(set(res["all"]), set(res["wo"]), lambda k: month(res["all"].get(k, res["wo"].get(k))[0]),
                                          lambda k: res["all"][k][1])
    L_ += ["## 1. `leads_standard.py` (единый стандарт: сторож, сводка `state_digest`, темп, срезы, цена продажи)", "",
           "Правила, отсекающего ноги по номеру, схеме или пулу, в коде нет. Нога проходит, когда Ringostat ставит ей источник с google "
           "(или кампания попадает в категорию Google Ads). Разрез - кампания, которую назначил сам счётчик (по сегодняшним именам кампаний).", ""] + t
    L_ += md(["время", "клиент", "вид ноги", "источник / метка ноги", "пул", "кампания по счётчику", "кампания EA-ноги"],
             [[local(legs.info[k]["ts"]), C.tail(legs.info[k]["p9"]), legs.info[k]["kind"], chan(k, legs), legs.info[k]["pool"] or "(пусто)",
               res["all"][k][1], legs.info[k]["ea_camp"] or "-"] for k in sorted(counted, key=lambda k: legs.info[k]["ts"])])
    if back:
        L_ += ["**Настоящие звонки, которые стандарт не засчитал из-за ног:**", ""]
        L_ += md(["день", "кампания", "клиент"], [[res["wo"][k][0], res["wo"][k][1], C.tail(c["p9_of"].get(k, ""))] for k in back])
    c["std"], c["std_legs"] = res, counted


def sec_monitor(L_, c, legs, a):
    """Монитор RedBird sources.ringostat.get_calls_today (Telegram 10:00 / 18:00), по дням с ногами."""
    ctx, m = c["ctx"], c["ctx"]["m_r"]
    days = {x["day"] for x in legs.info.values() if "google" in x["src"].lower()}
    for k in set(c["std"]["all"]) ^ set(c["std"]["wo"]):          # и дни, где стандарт видит разницу
        days.add((c["std"]["all"].get(k) or c["std"]["wo"].get(k))[0])
    days = sorted(days)
    # разбор даты и категории - чистые функции монитора; кэш только ускоряет повторные прогоны, результат тот же
    real_parse, real_cat = m._parse_local_date, m.categorize_source
    m._parse_local_date = functools.lru_cache(maxsize=None)(real_parse)
    m.categorize_source = lambda s, md_, kw, _f=functools.lru_cache(maxsize=None)(lambda s, md_, kw: real_cat(s, md_, list(kw))): _f(s, md_, tuple(kw))
    real = m.date
    pmax = next((n for n in ctx["names"].values() if "pmax" in n.lower()), L.UNRESOLVED)
    tot = {"all": Counter(), "wo": Counter()}
    try:
        for d in days:
            fake = type("D", (date,), {"today": classmethod(lambda cls, v=date.fromisoformat(d): v)})
            m.date = fake
            for name, recs in (("all", c["all"]), ("wo", c["wo"])):
                with feed(recs):
                    r = quiet(m.get_calls_today, ctx["cfg"], ctx["names"], pmax)
                tot[name][d[:7]] += sum(v["unique"] for v in r.values())
    finally:
        m.date, m._parse_local_date, m.categorize_source = real, real_parse, real_cat
    L_ +=["## 2. Монитор RedBird `sources.ringostat.get_calls_today` (сообщения в Telegram)", "",
           f"Правила отсева ног нет. Прогнаны {len(days)} дней: дни с ногами с меткой google и дни, где разницу видит стандарт; сумма «unique» Google Ads по этим дням.", ""]
    L_ += md(["месяц", "со всеми", "без ног", "разница"], [[m_, tot["all"][m_], tot["wo"][m_], tot["all"][m_] - tot["wo"][m_]] for m_ in sorted(tot["all"])]
             + [["ИТОГО", sum(tot["all"].values()), sum(tot["wo"].values()), sum(tot["all"].values()) - sum(tot["wo"].values())]])


def sec_guard_log(L_, c, legs, a):
    """Что сторож реально записал: на каждый день с ногой в итоге - имена кампаний того дня из лога и пересчёт допустимого расхода без ног."""
    ctx = c["ctx"]
    path = HERE.parent / "Клиенты" / CLIENT["folder"] / "Статистика" / "gads_spend_guard_cpa_log.csv"
    with open(path, encoding="utf-8-sig", newline="") as fh:
        log = [r for r in csv.DictReader(fh)]
    by_day = {}
    for r in log:
        by_day.setdefault(r["time"][:10], []).append(r)
    keys = leg_keys(c["pm"])
    guard_cfg = {str(x["id"]): x for x in ctx["gc"].get("campaigns", [])}
    days = sorted({x["day"] for x in legs.info.values() if x["src"] and "google" in x["src"].lower()})
    rows, events = [], []
    for d in days:
        names = dict(ctx["names"])
        names.update({r["campaign_id"]: r["name"] for r in by_day.get(d, []) if r["name"]})
        calls = run_standard(ctx, c["all"], names)
        calls = calls[calls["day"].astype(str) == d]
        per = {}
        for t, camp in zip(calls["ts"], calls["camp"]):
            k = keys.get(t)
            if k in legs.ids:
                per.setdefault(camp, []).append(t)
        for camp, times in per.items():
            cid = next((i for i, n in names.items() if n == camp), "")
            lr = [r for r in by_day.get(d, []) if r["campaign_id"] == cid]
            if not lr:
                rows.append([d, camp, len(times), "-", "-", "-", "-", "-", "кампании нет в логе сторожа за этот день (не охранялась или сторож не работал)"])
                continue
            num = lambda v: float(v) if str(v).replace(".", "", 1).replace("-", "", 1).isdigit() else 0.0
            would, last_over = "", False
            for r in lr:
                t = pd.Timestamp(r["time"])
                k = sum(x <= t for x in times)
                n, T, allow = num(r["n"]), num(r["target_cpa"]), num(r["allowance"])
                if not (k and T and allow):
                    continue
                grace = allow / T - n
                allow2 = (grace + max(n - k, 0)) * T
                if str(r["status"]) == "2" and num(r["cost_today"]) > allow2 and num(r["cost_today"]) <= allow and not would:
                    would = f"с {r['time'][11:16]} расход {r['cost_today']} > {allow2:.0f} (без ног), а с ногой предел {allow:.0f}"
            n_max, calls_max = max(num(r["n"]) for r in lr), max(num(r["calls"]) for r in lr)
            cost_max = max(num(r["cost_today"]) for r in lr)
            ev = list(dict.fromkeys(r["event"] for r in lr if r["event"]))
            zero = "да" if n_max - len(times) <= 0 else "нет"
            rows.append([d, camp, len(times), int(calls_max), int(n_max), cost_max, zero, "; ".join(ev)[:120] or "-", would or "предел цены заявки не менялся бы по расходу"])
    L_ += ["## 3. Сторож (`gads_spend_guard_cpa.py`): что было в его логе в дни, когда нога засчитана", "",
           "С 05.11 сторож берёт заявки из `leads_standard.live_maps` (та же функция звонков, что в разделе 1). Здесь кампания ноги определена по именам "
           "кампаний из лога того дня. «Без ног» - пересчёт: допустимый расход = (аванс + заявки) × цель по строкам лога; это расчёт, а не запуск сторожа. "
           "Правило «расход без заявок подряд» и решения по бюджету не переигрывались.", ""]
    L_ += md(["день", "кампания", "ног засчитано", "звонков в логе (макс)", "заявок в логе (макс)", "расход дня (макс)", "без ног заявок было бы 0",
              "события сторожа за день", "была бы пауза по цене заявки без ног"], rows)
    c["guard_rows"] = rows


# ------------------------------------------------------------------ 4-6. дашборды
def ringo_full(recs):
    with feed(recs):
        return quiet(SA.fetch_ringostat_full)


def sec_dashboards(L_, c, legs, a):
    import profimet_our_leads as OL
    import profimet_sources_dashboard as D
    out = {}
    for name, recs in (("all", c["all"]), ("wo", c["wo"])):
        ringo, sheet, _, _ = D.tag_youtube(ringo_full(recs), c["sheet"])
        ol = quiet(OL.our_leads, ringo, sheet, a.date_to, D.GA4_KEY, D.GA4_PROPERTY, resolve=False)
        w = ol.window(a.date_from, a.date_to)
        w = w[w["counted"] & (w["type"] == "звонок")]
        quiet(D.client_like_daily, ringo, pd.DataFrame(columns=["day", "src2", "forms_c"]))
        cl = D.CLIENT_CALLS
        cl = cl[(cl["ts"].dt.tz_convert(W).dt.strftime("%Y-%m-%d") >= a.date_from) & (cl["ts"].dt.tz_convert(W).dt.strftime("%Y-%m-%d") <= a.date_to)]
        sales = D.sales_with_source(sheet)
        sales = sales[(sales["sale_date"].astype(str) >= a.date_from) & (sales["sale_date"].astype(str) <= a.date_to)]
        sales = quiet(D.assist_sources, quiet(D.apply_sales_form_check, sales), sheet, ringo)
        out[name] = {"our": {i: (str(d), f) for i, d, f in zip(w["id"], w["day"], w["final"])},
                     "cli": {str(i): (t.tz_convert(W).strftime("%Y-%m-%d"), k) for i, t, k in zip(cl["uniqueid"], cl["ts"], cl["category"])},
                     "sales": {o: (s, tuple(x)) for o, s, x in zip(sales["order"], sales["src2"], sales["assist"])}}
    for key, title, note in (("our", "## 4. `profimet_our_leads.py` / дашборд режим «Наш (60 дней)», звонки",
                              "Отсева ног нет. Пулы и номера не проверяются: в лестницу и заявки нога попадает по категории источника."),
                             ("cli", "## 5. `profimet_sources_dashboard.py`, режим «Как у клиента» (`client_like_daily`), звонки",
                              "Отсева ног нет. Первый звонок номера с 01.08.2025 среди отслеживаемых категорий.")):
        A, B = out["all"][key], out["wo"][key]
        t, counted, back = legs.rows_by_month(set(A), set(B), lambda k: month((A.get(k) or B.get(k))[0]), lambda k: A[k][1])
        L_ += [title, "", note, ""] + t
        L_ += md(["время", "клиент", "вид ноги", "метка ноги", "засчитан как"],
                 [[local(legs.info[k]["ts"]), C.tail(legs.info[k]["p9"]), legs.info[k]["kind"], chan(k, legs), A[k][1]]
                  for k in sorted(counted, key=lambda k: legs.info[k]["ts"])][:60])
        c[key] = (counted, back)
    A, B = out["all"]["sales"], out["wo"]["sales"]
    diff = [(o, A.get(o), B.get(o)) for o in set(A) | set(B) if A.get(o) != B.get(o)]
    L_ += ["## 6. Продажи дашборда (`sales_with_source`, `assist_sources`)", "",
           f"Источник продажи берётся только из строк CRM (листы ProfiMet и SEO), Ringostat участвует во «вспомогательном участии». Проданных заказов "
           f"за период: {len(A)}; у скольких без ног меняется источник или участие: {len(diff)}.", ""]
    L_ += md(["заказ", "с ногами (источник, участие)", "без ног"], [[o[:10], x, y] for o, x, y in diff])
    c["sales_diff"] = diff


# ------------------------------------------------------------------ 7. боевая выгрузка в BigQuery
def bot_functions(records, path):
    """Две вложенные функции боевого main.py (чтение и подсчёт) без запуска main: выгрузка в BigQuery не выполняется."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    keep = [n for n in tree.body if isinstance(n, ast.Assign)]
    keep += [n for n in main.body if isinstance(n, ast.FunctionDef) and n.name in ("get_ringostat_calls", "process_calls_data")]
    fake = type("R", (), {"get": staticmethod(Feed(records)), "exceptions": requests.exceptions})
    ns = {"pd": pd, "requests": fake, "datetime": datetime, "timedelta": timedelta}
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(path), "exec"), ns)
    return ns


def sec_bot(L_, c, legs, a):
    res, flag = {}, None
    for name, recs in (("all", c["all"]), ("wo", c["wo"])):
        ns = bot_functions(recs, CLIENT["bot_dir"])
        flag = ns["COUNT_OTHER_CHANNELS"]
        d = quiet(lambda: ns["process_calls_data"](ns["get_ringostat_calls"]("x")))
        res[name] = d[(d["Date"] >= a.date_from) & (d["Date"] <= a.date_to)]
    ids = {}
    for name, recs in (("all", c["all"]), ("wo", c["wo"])):
        u = SA.prod_unique(ringo_full(recs), count_other=flag, date_to=a.date_to)
        u = u[u["date"].astype(str) >= a.date_from]
        ids[name] = {i: (str(d), k) for i, d, k in zip(u["uniqueid"], u["date"], u["category"])}
    check = int(res["all"]["Calls"].sum()), len(ids["all"]), int(res["wo"]["Calls"].sum()), len(ids["wo"])
    A, B = ids["all"], ids["wo"]
    t, counted, back = legs.rows_by_month(set(A), set(B), lambda k: month((A.get(k) or B.get(k))[0]),
                                          lambda k: "YouTube Ads" if legs.info[k]["camp"].lower().startswith("yt_") and A[k][1] == "Google Ads" else A[k][1])
    L_ += ["## 7. Боевая выгрузка `ringostat_profimet2` (общий дашборд, Google-таблица, месячный отчёт)", "",
           f"Отсева ног нет. Прогнаны функции `get_ringostat_calls` и `process_calls_data` из {CLIENT['bot_dir']} (COUNT_OTHER_CHANNELS = {flag}). "
           f"Поимённо ноги найдены копией `profimet_season_audit.prod_unique(count_other={flag})`; суммы совпадают: боевой код {check[0]} и {check[2]} "
           f"(без ног), копия {check[1]} и {check[3]}.", ""] + t
    L_ += md(["время", "клиент", "вид ноги", "метка ноги", "засчитан как"],
             [[local(legs.info[k]["ts"]), C.tail(legs.info[k]["p9"]), legs.info[k]["kind"], chan(k, legs), A[k][1]]
              for k in sorted(counted, key=lambda k: legs.info[k]["ts"])])
    c["bot"] = (counted, back, check)
    L_ += [f"**Настоящие звонки, которые боевая выгрузка не засчитала из-за ног: {len(back)}** (по источнику: {cnt([B[k][1] for k in back])}). "
           "При COUNT_OTHER_CHANNELS = True ногу держит в цепочке и пустая метка (до 19.11), поэтому они есть и в сентябре-октябре.", ""]
    L_ += md(["день", "клиент", "источник", "нога того же номера"],
             [[B[k][0], C.tail(c["p9_of"].get(k, "")), B[k][1], ", ".join(local(x["ts"]) for x in legs.info.values() if x["p9"] == c["p9_of"].get(k)) or "-"]
              for k in sorted(back, key=lambda k: B[k][0])])
    # монитор и стандарт держат count_other_channels=false, боевая функция - COUNT_OTHER_CHANNELS
    other = {}
    for v in (False, True):
        u = SA.prod_unique(ringo_full(c["all"]), count_other=v, date_to=a.date_to)
        other[v] = int((u["date"].astype(str) >= a.date_from).sum())
    L_ += [f"Копия `prod_unique` при count_other=False даёт {other[False]} звонков за период, при True - {other[True]}. Наши дашбордные скрипты "
           f"вызывают её с False, боевой код сейчас {flag}.", ""]
    try:
        from google.cloud import bigquery
        from google.oauth2.service_account import Credentials
        from _config import SERVICE_ACCOUNT_FILE
        creds = Credentials.from_service_account_file(str(SERVICE_ACCOUNT_FILE), scopes=["https://www.googleapis.com/auth/bigquery"])
        bq = bigquery.Client(project="redbird-196813", credentials=creds)
        q = f"SELECT Date, Source, Client, SUM(Calls) n FROM `{CLIENT['bq_table']}` WHERE Date BETWEEN '{a.date_from}' AND '{a.date_to}' GROUP BY 1,2,3"
        b = pd.DataFrame([dict(r.items()) for r in bq.query(q).result()])
        x = res["all"].groupby(["Date", "Source", "Client"])["Calls"].sum()
        y = b.groupby(["Date", "Source", "Client"])["n"].sum()
        both = pd.concat([x.rename("код"), y.rename("таблица")], axis=1).fillna(0)
        bad = both[both["код"] != both["таблица"]]
        L_ += [f"Таблица BigQuery `{CLIENT['bq_table']}` за период (только SELECT): звонков {int(y.sum())}, по коду на тех же данных {int(x.sum())}, "
               f"расходятся строк (день, источник, клиент): {len(bad)}.", ""]
        L_ += md(["день / источник / клиент", "по коду", "в таблице"], [[" / ".join(map(str, i)), int(r["код"]), int(r["таблица"])] for i, r in bad.head(10).iterrows()])
    except Exception as ex:
        L_ += [f"Таблицу BigQuery прочитать не удалось: {type(ex).__name__}: {str(ex)[:150]}", ""]


# ------------------------------------------------------------------ 8-9. ringostat_stats и анализатор
def sec_stats(L_, c, legs, a):
    res = {}
    for name, recs in (("all", c["all"]), ("wo", c["wo"])):
        with feed(recs):
            raw = quiet(RS.fetch_ringostat_calls, f"{a.date_to} 23:59:59")
        r = RS.compute_unique_calls_by_campaign(raw, a.date_from)
        res[name] = {(x.Date, x.Caller): x.Category for x in r.itertuples()}
    def counted(n, recs):
        first = {}
        for r in sorted(recs, key=lambda r: str(r["calldate"])):
            x = {k: (r.get(k) or "") for k in ("utm_source", "utm_medium")}
            if RS.categorize_source(x) != "Other":
                first.setdefault(str(r.get("caller")), r["uniqueid"])
        return {(first[k[1]] if first.get(k[1]) in legs.ids else k): (k[0], v) for k, v in res[n].items()}

    A, B = counted("all", c["all"]), counted("wo", c["wo"])
    t, counted, back = legs.rows_by_month(set(A), set(B), lambda k: month((A.get(k) or B.get(k))[0]), lambda k: A[k][1])
    L_ += ["## 8. `ringostat_stats_profimet.py` (выгрузка по кампаниям; она же сырые звонки `campaign_analyzer`)", "",
           "Отсева ног нет. Уникальность - по номеру за всю историю с 01.08.2025 (без окна 60 дней). День берётся по UTC.", ""] + t
    c["stats"] = (counted, back)


# ------------------------------------------------------------------ 10. офлайн-конверсии
def same_click(x, row):
    """Полный gclid из метки PM-ноги против полного gclid из метки EA-звонка (12 знаков префикса реестра не различают клики)."""
    pm, ea = (O.GCLID_RE.search(x[k]) for k in ("content", "ea_content"))
    if (row.get("click_source") or "call") != "call" or not pm:
        return "не проверить (клик взят не из метки звонка)"
    return "да" if ea and ea.group(1) == pm.group(1) else "нет"


def ledger(folder):
    p = HERE.parent / "Клиенты" / folder / "Статистика" / O.LEDGER_NAME
    return O.read_ledger(p)


def sec_offline(L_, c, legs, a):
    ctx, m_r = c["ctx"], c["ctx"]["m_r"]
    with feed(c["all"]):
        df = O.fetch_calls("x", CLIENT["history_from"], date.today().isoformat())
    df["category"] = O.classify(df, ctx["cfg"], m_r)
    d0, d1 = date.fromisoformat(a.date_from), date.fromisoformat(a.date_to)
    hist = d0 - timedelta(days=60)
    anchors = {}
    for name, frame in (("all", df), ("wo", df[~df["uniqueid"].isin(legs.ids)])):
        ch = O.build_chain(frame, ctx["cfg"], m_r, 60, hist)
        an = ch[(ch["call_type_unique"] == "unique") & (ch["date_only"] >= d0) & (ch["date_only"] <= d1)]
        anchors[name] = {r.uniqueid: (str(r.date_only), r.own_gclid) for r in an.itertuples()}
    A, B = anchors["all"], anchors["wo"]
    led = ledger(CLIENT["folder"])
    sent = [r for r in led if r["uniqueid"] in legs.ids]
    ok = [r for r in sent if str(r.get("result", "")).startswith("отправлено")]
    ea_led = {r["uniqueid"]: r for r in ledger(CLIENT["ea_folder"]) if str(r.get("result", "")).startswith("отправлено")}
    action = O.find_action(ctx["client"], ctx["ga"], ctx["cid"])
    state = (f"действие «{O.ACTION_NAME}», id {action.id}, основная цель: {'да' if action.primary_for_goal else 'нет'}" if action
             else f"действие «{O.ACTION_NAME}» не найдено")
    t, counted, back = legs.rows_by_month(set(A), set(B), lambda k: month((A.get(k) or B.get(k))[0]), lambda k: legs.info[k]["camp"] or "(пусто)")
    L_ += ["## 9. Офлайн-конверсии в Google Ads (`gads_offline_unique_calls.py`, ежедневный запуск 10:30, --recover visits --repeat-fallback --execute)", "",
           f"Отсева ног нет. Аккаунт ProfiMet {ctx['cid']}: {state}. Реестр: строк {len(led)}; из них ноги: {len(sent)}, отправленных {len(ok)} "
           f"({legs.split({r['uniqueid'] for r in ok})}). Отправка не проверена на стороне Google (засчитана ли конверсия).", ""]
    L_ += md(["отправлен", "время звонка", "клиент", "вид ноги", "метка ноги (utm_campaign в реестре)", "пул", "откуда клик", "тип", "правило",
              "клик совпадает с кликом EA-ноги", "этот же звонок отправлен и в аккаунт EA"],
             [[r["uploaded_at"][:10], local(legs.info[r["uniqueid"]]["ts"]), C.tail(legs.info[r["uniqueid"]]["p9"]), legs.info[r["uniqueid"]]["kind"],
               r["utm_campaign"] or "-", r["pool_name"] or "(пусто)", r.get("click_source") or "call", r.get("click_type") or "gclid",
               r.get("unique_rule") or "ringostat",
               same_click(legs.info[r["uniqueid"]], r),
               "да" if legs.info[r["uniqueid"]]["ea_uid"] in ea_led else "нет"] for r in sorted(ok, key=lambda r: r["call_time"])])
    L_ += ["**Цепочка «первый звонок Google Ads за 60 дн» (кандидаты на отправку):**", ""] + t
    done = {r["uniqueid"] for r in led}
    lost = [k for k in back if k in B]
    L_ += [f"Настоящих звонков, потерявших статус первого из-за ноги: {len(lost)}; из них с gclid в метке: {sum(bool(B[k][1]) for k in lost)}; "
           f"из них всё же есть в реестре: {sum(k in done for k in lost)}.", ""]
    L_ += md(["день", "клиент", "gclid в метке", "есть в реестре"], [[B[k][0], C.tail(c["p9_of"].get(k, "")), "да" if B[k][1] else "нет",
                                                                   "да" if k in done else "нет"] for k in lost])
    c["offline"] = (ok, counted, back)


# ------------------------------------------------------------------ 11. событие Ringostat_calls в GA4 -> конверсия Ads
def sec_ga4(L_, c, legs, a):
    import ringostat_ga4_delivery_profimet as R
    ctx = c["ctx"]
    ad = [x for x in legs.info.values() if x["src"] and RS.categorize_source({"utm_source": x["src"], "utm_medium": x["medium"]}) != "Other"]
    if not ad:
        L_ += ["## 10. GA4 / Ringostat_calls", "", "Ног с рекламной меткой нет.", ""]
        return
    d0 = min(x["day"] for x in ad)
    d1 = min(a.date_to, (date.today() - timedelta(days=2)).isoformat())
    with feed(c["all"]):
        calls = R.fetch_ringostat(d0, d1)
    calls = calls[(calls["call_type"] == "in") & (calls["category"] != "Other")]
    ev = R.ga4_events(R.ga4_client(), "Ringostat_calls", d0, d1, ["dateHourMinute", "sessionCampaignName"])
    matched, unused = R.match_calls_to_events(calls, ev, 2.0)
    m = matched[matched["uniqueid"].isin(legs.ids)]
    found = m[m["found"]]
    q = ("SELECT conversion_action.name, conversion_action.primary_for_goal, conversion_action.status FROM conversion_action "
         "WHERE conversion_action.name LIKE '%Ringostat%' AND conversion_action.status = 'ENABLED'")
    acts = [[r.conversion_action.name, "да" if r.conversion_action.primary_for_goal else "нет"] for r in ctx["ga"].search(customer_id=ctx["cid"], query=q)]
    L_ += ["## 10. Штатная передача Ringostat -> GA4 -> Google Ads (событие `Ringostat_calls`)", "",
           f"Правила отсева ног в нашем коде нет (интеграция на стороне Ringostat). Функциями `ringostat_ga4_delivery_profimet.py` за {d0}…{d1}: "
           f"ног с рекламной категорией {len(m)}, рядом с окончанием {len(found)} из них есть событие в GA4 ProfiMet (±2 мин, сопоставление по времени "
           f"приблизительное). Событий без звонка: {unused}.", ""]
    L_ += md(["время", "клиент", "метка ноги", "событие GA4 найдено", "кампания события", "конверсия GA4"],
             [[local(legs.info[r.uniqueid]["ts"]), C.tail(legs.info[r.uniqueid]["p9"]), chan(r.uniqueid, legs), "да" if r.found else "нет",
               r.ga4_campaign or "-", "-" if not r.found else r.ga4_conversions] for r in m.sort_values("start").itertuples()])
    L_ += ["**Включённые конверсии Ads с «Ringostat» в названии:**", ""] + md(["действие", "основная цель"], acts)
    c["ga4"] = (len(m), len(found))


# ------------------------------------------------------------------ 12. прочее
def sec_other(L_, c, legs, a):
    import sources_scheme_dashboard as S
    cfg = S.CLIENTS[CLIENT["folder"]]
    market = [i for i, x in legs.info.items() if S.market_of(x["pool"], cfg)]
    yt = {i: x for i, x in legs.info.items() if x["camp"].lower().startswith("yt_")}
    L_ += ["## 11. Прочее", "",
           f"- `sources_scheme_dashboard.py`: из Ringostat берёт только звонки на пулы маркетплейсов; ног с таким пулом {len(market)}.",
           "- Расчёты по строкам CRM: куда пишутся переадресованные звонки, посчитано в `10_данные.md`, раздел D (318 переадресованных: только лист EA "
           "312, листы EA и ProfiMet 4, нигде 2) - в CRM-подсчёты ProfiMet попадают не больше 4.",
           f"- Ног с utm_campaign `yt_*`: {legs.split(set(yt))}; разных номеров {len({x['p9'] for x in yt.values()})}. `crm_utm_cohort.py` и "
           "`phone_list_dashboard_check.py` берут такие звонки как обращения с меткой (номер переадресации у них только не берётся точкой отсчёта, "
           "если есть другое обращение с меткой); это по коду, отдельным прогоном не проверено.", ""]


def write_lists(c, legs, out):
    rows = []
    sent = {r["uniqueid"] for r in c.get("offline", ([], [], []))[0]}
    sets = {"стандарт": set(c.get("std_legs", [])), "наш60": set(c.get("our", ([], []))[0]), "как_у_клиента": set(c.get("cli", ([], []))[0]),
            "боевая_BQ": set(c.get("bot", ([], [], None))[0]), "stats": set(c.get("stats", ([], []))[0]), "офлайн_отправлено": sent}
    for i, x in sorted(legs.info.items(), key=lambda kv: kv[1]["ts"]):
        rows.append({"uniqueid": i, "время": local(x["ts"]), "телефон": x["caller"], "вид": x["kind"], "пул": x["pool"], "utm_source": x["src"],
                     "utm_campaign": x["camp"], **{k: ("да" if i in v else "") for k, v in sets.items()}})
    pd.DataFrame(rows).to_csv(out / "numlist_ea_legs_по_счётчикам.csv", index=False, encoding="utf-8-sig", sep=";")
    ignore = out / ".gitignore"
    have = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    if "numlist_*" not in have:
        ignore.write_text("".join(x + "\n" for x in have + ["numlist_*"]), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="Переадресованные ноги EkspertAgro в счётчиках звонков ProfiMet. Только чтение.")
    ap.add_argument("--from", dest="date_from", required=True)
    ap.add_argument("--to", dest="date_to", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--cache", required=True, help="pickle источников, только вне вики")
    ap.add_argument("--only", default="", help="номера разделов через запятую для отладки (файл не пишется)")
    a = ap.parse_args()
    C.CFG.update(forward_dst9=CLIENT["forward_dst9"])

    src = load(a)
    legs, pm, ea = find_legs(src, a)
    wo = [r for r in src["pm"] if r["uniqueid"] not in legs.ids]
    c = {"all": src["pm"], "wo": wo, "sheet": src["sheet"], "pm": pm, "ea": ea, "p9_of": dict(zip(pm["uniqueid"], pm["p9"])),
         "ctx": guard_context(a)}
    kinds = Counter(x["kind"] for x in legs.info.values())
    L_ = ["---", "status: данные (формирует ea_leg_counters_check.py, при повторном запуске перезаписывается)", f"updated: {src['loaded_at']:%Y-%m-%d}", "---", "",
          f"# Переадресованные звонки EkspertAgro в подсчётах ProfiMet, {a.date_from}…{a.date_to}", "",
          f"Ringostat и CRM прочитаны {src['loaded_at']:%d.%m.%Y %H:%M} (Варшава); Google Ads, GA4, BigQuery и реестры - в момент запуска. "
          "Телефоны - последние 4 цифры.", "",
          f"Ног за период: **{len(legs.ids)}** (пара с EA {kinds['пара с EA']}, прямой без EA {kinds['прямой без EA']}). Из них с источником google в метке ProfiMet: "
          f"{sum('google' in x['src'].lower() for x in legs.info.values())}. «Без ног» - тот же счётчик, из входа которого эти звонки убраны.", ""]
    sections = [sec_standard, sec_monitor, sec_guard_log, sec_dashboards, sec_bot, sec_stats, sec_offline, sec_ga4, sec_other]
    only = {int(x) for x in a.only.split(",") if x}
    for n, fn in enumerate(sections, 1):
        if only and n not in only:
            continue
        print(f"раздел {n}: {fn.__name__}", flush=True)
        fn(L_, c, legs, a)
    print("\n".join(L_))
    if not only:
        out = Path(a.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "11_счётчики.md").write_text("\n".join(L_) + "\n", encoding="utf-8")
        write_lists(c, legs, out)
        print("Файл:", (out / "11_счётчики.md").resolve())


if __name__ == "__main__":
    main()
