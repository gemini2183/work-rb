#!/usr/bin/env python
# coding: utf-8
"""Дашборд «По источникам» по единой схеме и построчная сверка с клиентским дашбордом (2026-12-14).

Зачем. Посчитать таблицу «По источникам» по согласованной с клиентом «Единой схеме заявок и продаж» и объяснить по строкам,
чем она отличается от данных клиентского дашборда за тот же период.

Что делает (правила):
  касание — входящий звонок или форма из выгрузки CRM листов --sites плюс входящие звонки Ringostat на номера маркетплейсов
  (в CRM их нет; отличаются по полю pool_name). Не считаются: без номера, выдуманные номера, test / test, звонки с тегом
  --exclude-reasons (колонка «Причина»). Источник касания — колонка «Источник (как в CRM)»; utm_campaign yt_* → YouTube.
  История — новая, только если с предыдущего касания номера прошло больше --silence дней; перезвон (--callback-source после перерыва,
  номер уже обращался и ещё не купил) продолжает прежнюю историю. Заявка — первое касание истории.
  Продажа — номер заказа; самое раннее чистое обращение с этим номером → его история → источник первого касания; стоит в периоде заявки.
  «Помог» — другие источники той же истории до даты продажи (и после прошлой покупки номера), каждый 1 на заказ.
  «Продажи из прошлых периодов» — дата продажи в периоде, заявка раньше периода.
  Листы только для уникальности (CLIENTS: foreign_sites, у ProfiMet — Ekspertagro.pl): участвуют в историях, чтобы видеть, откуда она началась.
  История, начатая на таком листе, принадлежит ему: её заявка, продажи, предзаказы, прошлые продажи и «помог» не входят в строки источников
  и в «Итого», а показаны отдельной строкой под «Итого» (без расхода). Касание этого листа внутри истории ProfiMet / SEO заявку не меняет,
  в «Помог» идёт как есть (сколько таких — в выводе). Решение пользователя 14.12.2026.
  --callback-after-purchase: new (по умолчанию) — как выше; continue — вариант «А» (расчёт для себя): перезвон после перерыва продолжает
    прежнюю историю всегда, даже если номер уже покупал; в заголовок отчёта ставится пометка. Для основного расчёта и клиента не использовать.
    order (правило А, 16.12.2026) — номер покупал и есть новый заказ → новая история «Телефон»; покупал и нового заказа нет → не заявка,
    остаётся в старой истории; номер не покупал — старая история (как new).
    Новый заказ: первое касание с его номером — этот звонок или следующее за ним без перерыва > --silence дней, заказ не отменён,
    дата продажи не раньше звонка.
  --gap-after-purchase (от чего считается перерыв ПОСЛЕ покупки, пока после неё не открыта новая история; до покупки всегда от прошлого обращения):
    touch (по умолчанию) — от прошлого обращения (v1); sale — от даты последней продажи, обращения после неё срок не продлевают (v2);
    sale-or-source — от более поздней: продажа или последнее после неё обращение с источником (реклама, форма, номер на сайте);
    звонки --callback-source и обращения с причиной --service-reasons срок не продлевают (v3).
  --compare-rules — сравнение четырёх правил (как сейчас / v1 / v2 / v3; v1-v3 вместе с правилом А) за период --from..--to и за всю историю:
    заявки, продажи, прошлые периоды по источникам; номера, у которых история или источник различаются между v1, v2, v3; разрез обращений
    купивших после перерыва без нового заказа; --show-phones — хронология номеров во всех вариантах. Расходы не читает, таблицу не пишет.
    Здесь заявка — каждая история (без слияния по телефону), поэтому на длинном периоде номер может дать несколько заявок.
Статус заказа (--status-rule):
  dates (по умолчанию) — по датам выгрузки: есть «Дата отмены» не раньше даты продажи (или отмена без продажи) → отменён; есть «Дата продажи»
    → «Продажа»; иначе «предзаказ». Колонка «Статус заказа на момент обращения» (лист «О таблице») — снимок на момент звонка / формы, не текущий статус.
  column — буквально по этой колонке (для контроля; в сверку не идёт).

Режим. Только чтение источников. Пишет локальные файлы в --out-dir: `30_таблица.md` (агрегаты без телефонов), `31_расхождения.md`
(построчно с телефонами, только с --client-data; в out-dir добавляется .gitignore на `*расхождения*.md`).
Запись в Google Таблицу — только `--update-sheet --execute`, и только во вкладки «Единая схема» и «Сверка» таблицы дашборда клиента-подрядчика;
`--update-sheet` без `--execute` печатает план («было → станет») и ничего не меняет. Остальные вкладки не трогаются.

Запуск (из папки Скрипты, без -I):
    PYTHONUTF8=1 python sources_scheme_dashboard.py --client ProfiMet --from 2026-12-01 --to 2026-12-13
        [--client-data путь\\клиент_данные.txt] [--sites a,b,c] [--compare-sites a,b] [--seo-budget-month 1650] [--fb-rate 0.8244]
        [--silence 60] [--callback-source Телефон] [--callback-after-purchase new|continue] [--exclude-reasons Opinia] [--status-rule dates|column]
        [--out-dir путь] [--cache путь.pkl] [--refresh] [--update-sheet [ID] [--execute]]
        [--gap-after-purchase touch|sale|sale-or-source] [--service-reasons Сервис]
    PYTHONUTF8=1 python sources_scheme_dashboard.py --client ProfiMet --from 2026-12-01 --to 2026-12-15 --compare-rules --out-dir путь
        [--show-phones 48XXXXXXXXX] [--list-limit 30] [--empty-reasons "Не размечено"] [--cache путь.pkl]
Новый клиент — строка в CLIENTS (таблица выгрузки CRM, листы, маркетплейсы, функция расходов).
"""
import argparse
import calendar
import pickle
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from _config import SERVICE_ACCOUNT_FILE, VAULT_ROOT, client_stats_dir
from profimet_our_leads import TEST_PHONES
from profimet_sales_vs_ringostat import SHEET_ID as PM_SHEET_ID, last9, load_sheet
from profimet_season_audit import fetch_ringostat_full
from profimet_sources_dashboard import DASHBOARD_SHEET_ID as PM_DASHBOARD_ID, ads_daily_split, fb_daily
from sales_lead_rules_compare import exclude_reasons, lead_roots, purchases, silence_openers
from sales_window_length import clean_touches, md
from ringostat_stats_profimet import categorize_source

SOURCES = ["Google Ads", "Google SEO", "Facebook", "YouTube", "Нет метки", "Телефон", "Прочее", "Маркетплейс Allegro TIG",
           "Маркетплейс Allegro", "Маркетплейс OLX", "Маркетплейс Erli", "Маркетплейс Ceneo"]
ALWAYS_SHOWN = {"Google Ads", "Google SEO", "Facebook", "YouTube", "Нет метки", "Телефон"}


def profimet_costs(frm, to, fb_rate):
    """Расход / клики / показы по источникам и заметки о полноте."""
    a, b = ads_daily_split(frm, to), fb_daily(frm, to)
    out = {s: (float(g["cost"].sum()), int(g["clicks"].sum()), int(g["impr"].sum())) for s, g in a.groupby("src")}
    for s in ("Google Ads", "YouTube"):
        out.setdefault(s, (0.0, 0, 0))
    out["Facebook"] = (float(b["cost"].sum()) * fb_rate, int(b["clicks"].sum()), int(b["impr"].sum()))
    last = max(b["date"]) if len(b) else None
    note = (f"Facebook — BigQuery adwhite.fb_stats_profimet (доллары {b['cost'].sum():.2f} × курс {fb_rate}); "
            f"данные за период есть по {last:%d.%m.%Y}" if last else "Facebook — в BigQuery за период строк нет")
    if last and last < to:
        note += f", за {last + timedelta(days=1):%d.%m} - {to:%d.%m} строк нет (расход и клики Facebook занижены)"
    return out, ["Google Ads и YouTube — Google Ads API (кампании yt_* — YouTube)", note]


CLIENTS = {
    "ProfiMet": {
        "sheet_id": PM_SHEET_ID,
        "sites": ["mocnaszklarnia.pl", "szklarniaprofimet.pl", "Ekspertagro.pl"],
        "compare_sites": ["mocnaszklarnia.pl", "szklarniaprofimet.pl"],
        "site_names": {"mocnaszklarnia.pl": "mocnaszklarnia", "szklarniaprofimet.pl": "SEO-сайт", "Ekspertagro.pl": "Ekspertagro"},
        "tz": "Europe/Warsaw",
        "history_from": "2025-08-01",
        "dashboard_sheet_id": PM_DASHBOARD_ID,
        "seo_budget_month": 1650.0,
        "fb_rate": 0.8244,
        "costs": profimet_costs,
        # маркетплейсы: подстрока pool_name Ringostat (нижний регистр) → источник; порядок важен
        "marketplaces": [("allegro tig", "Маркетплейс Allegro TIG"), ("allegro", "Маркетплейс Allegro"), ("olx", "Маркетплейс OLX"),
                         ("erli", "Маркетплейс Erli"), ("ceneo", "Маркетплейс Ceneo")],
        # пулы / номера Ringostat, по которым клиент считает звонок «Телефон» и «Нет метки» (используется только для объяснения расхождений)
        "phone_pools": ["исходящие", "callback", "смс"],
        "phone_dst": {"48579773042"},
        "site_pools": ["сайт mocnaszklarnia"],
        # листы, которые клиентский дашборд не берёт (вкладка «О расчёте», прочитано 14.12.2026)
        "client_excluded_sites": {"Ekspertagro.pl"},
        # лист только для уникальности: история, начатая там, — отдельная строка под «Итого», не ProfiMet (решение пользователя 14.12.2026)
        "foreign_sites": {"Ekspertagro.pl": "Ekspertagro"},
    },
}
TABS = ("Единая схема", "Сверка")


def d8(x):
    return x.strftime("%d.%m") if x else "—"


def parse_date(s):
    return date.fromisoformat(s[:10]) if s else None


# ============================================================ данные
def load_data(cfg, cache, refresh):
    cache = Path(cache) if cache else None
    if cache and cache.exists() and not refresh:
        sheet, ringo = pickle.load(open(cache, "rb"))
        note = f"кэш {cache.name}, сохранён {datetime.fromtimestamp(cache.stat().st_mtime):%d.%m.%Y %H:%M}"
    else:
        sheet, ringo = load_sheet(cfg["sheet_id"], with_row=True), fetch_ringostat_full()
        note = f"прочитано {datetime.now():%d.%m.%Y %H:%M}"
        if cache:
            pickle.dump((sheet, ringo), open(cache, "wb"))
    return sheet, ringo, note


def market_of(pool, cfg):
    p = str(pool).lower()
    return next((name for key, name in cfg["marketplaces"] if key in p), "")


def build_rows(sheet, ringo, cfg, sites):
    """Строки-касания: выгрузка CRM (листы sites) + входящие звонки Ringostat на номера маркетплейсов. Колонка excluded — причина исключения."""
    tz = cfg["tz"]
    r = sheet[sheet["site"].isin(sites) & sheet["type"].isin(["звонок", "форма"])].copy()
    yt = r["src"].isin(["Google Ads", ""]) & r["utm_campaign"].str.lower().str.startswith("yt_")
    r.loc[yt, "src"] = "YouTube"
    r["src"] = r["src"].replace("", "Нет метки")
    m = ringo[ringo["call_type"] == "in"].copy()
    m["src"] = m["pool_name"].map(lambda p: market_of(p, cfg))
    m = m[m["src"] != ""]
    mk = pd.DataFrame({"ts": m["ts"], "phone": m["caller"], "p9": m["p9"], "src": m["src"], "site": "маркетплейс (Ringostat)",
                       "type": "звонок", "ts_raw": m["calldate"]})
    for c in r.columns:
        if c not in mk.columns:
            mk[c] = ""
    mk["row"] = 0
    r = pd.concat([r, mk[r.columns]], ignore_index=True)
    r["key"] = r["p9"]
    r["day"] = r["ts"].dt.tz_convert(tz).dt.date
    r = r[r["day"] >= date.fromisoformat(cfg["history_from"])].sort_values("ts", kind="mergesort").reset_index(drop=True)
    fake = set(TEST_PHONES) | {d * 9 for d in "0123456789"} | {"987654321"}
    r["excluded"] = ""
    r.loc[(r["utm_source"].str.lower() == "test") & (r["utm_medium"].str.lower() == "test"), "excluded"] = "метка test / test"
    r.loc[r["key"].isin(fake) | r["key"].str.match(r"^(\d\d)\1{3}\d$"), "excluded"] = "выдуманный номер"
    r.loc[r["key"].str.len() < 9, "excluded"] = "нет номера"
    return r


def order_info(rows):
    """номер заказа → даты и статусы по всем строкам этого заказа в расчётных листах."""
    out = {}
    for order, g in rows[rows["order"] != ""].groupby("order"):
        sd, cd, od = [x for x in g["sale_date"] if x], [x for x in g["cancel_date"] if x], [x for x in g["order_date"] if x]
        sale, canc = parse_date(min(sd)) if sd else None, parse_date(max(cd)) if cd else None
        out[order] = {"sale": sale, "cancel": canc, "od": parse_date(min(od)) if od else None, "statuses": list(g["status"]),
                      "sites": sorted(set(g["site"]))}
    return out


def order_state(i, rule):
    if rule == "column":
        st = i["statuses"]
        if st and st[-1] == "заказ отменён":
            return "отменён"
        return "продажа" if "Продажа" in st else "предзаказ"
    if i["cancel"] and (not i["sale"] or i["cancel"] >= i["sale"]):
        return "отменён"
    return "продажа" if i["sale"] else "предзаказ"


def split_list(s):
    return [x.strip() for x in str(s or "").split(",") if x.strip()]


def is_service(reason, service_reasons):
    r = str(reason or "").strip().lower()
    return any(r.startswith(x.lower()) for x in service_reasons)


def new_order_finder(touches, info, states, silence):
    """Функция (i) → номер нового заказа, появившегося начиная с касания i без перерыва > silence дней, иначе None.
    Новый: первое касание с этим номером заказа не раньше i, заказ не отменён, дата продажи не раньше дня касания i."""
    days, order = touches["day"].to_numpy(), touches["order"].to_numpy()
    first, by_key = {}, defaultdict(list)
    for i, (k, o) in enumerate(zip(touches["key"], order)):
        by_key[k].append(i)
        if o:
            first.setdefault(o, i)
    where = {i: (k, n) for k, v in by_key.items() for n, i in enumerate(v)}

    def find(i):
        k, n = where[i]
        prev = days[i]
        for j in by_key[k][n:]:
            if (days[j] - prev).days > silence:
                return None
            prev = days[j]
            o = order[j]
            if o and first[o] >= i and states.get(o) != "отменён" and (info[o]["sale"] is None or info[o]["sale"] >= days[i]):
                return o
        return None

    return find


def history_roots(touches, bought, info, states, silence, callback_src, after_purchase, gap_anchor, service_reasons):
    """Истории с правилом А (after_purchase="order") и отсчётом перерыва после покупки (gap_anchor: touch | sale | sale-or-source).
    Возвращает то же, что lead_roots: (индекс первого касания истории для каждого касания, касания после перерыва без новой заявки).
    При after_purchase new/continue и gap_anchor="touch" результат совпадает с silence_openers + lead_roots."""
    keys, days, grp = touches["key"].to_numpy(), touches["day"].to_numpy(), touches["grp"].to_numpy()
    kinds, reasons = touches["type"].to_numpy(), touches["reason"].to_numpy()
    find = new_order_finder(touches, info, states, silence)
    cur, last, extend, roots, inherited = {}, {}, defaultdict(list), [], set()
    for i, (key, day) in enumerate(zip(keys, days)):
        sale = max((p for p, _ in bought.get(key, []) if p < day), default=None)
        if key not in cur:
            cur[key] = i
        else:
            start = last[key]
            # после покупки: текущая история открыта не позже последней продажи
            if gap_anchor != "touch" and sale is not None and days[cur[key]] <= sale:
                start = sale
                if gap_anchor == "sale-or-source":
                    start = max([sale] + [d for d in extend[key] if d > sale])
            if (day - start).days > silence:
                if callback_src and grp[i] == callback_src and (after_purchase == "continue" or sale is None
                                                                or (after_purchase == "order" and find(i) is None)):
                    inherited.add(i)
                else:
                    cur[key] = i
        roots.append(cur[key])
        last[key] = day
        if (kinds[i] == "форма" or grp[i] != callback_src) and not is_service(reasons[i], service_reasons):
            extend[key].append(day)
    return roots, inherited


def compute(sheet, ringo, cfg, sites, a, frm, to):
    rows = build_rows(sheet, ringo, cfg, sites)
    rows, tagged = exclude_reasons(rows, [x for x in a.exclude_reasons.split(",") if x.strip()])
    touches = clean_touches(rows)
    touches["grp"] = touches["src"].where(touches["src"].isin(SOURCES), "Прочее")
    info = order_info(rows)
    states = {o: order_state(i, a.status_rule) for o, i in info.items()}
    bought = purchases(rows[~rows["order"].map(lambda o: states.get(o) == "отменён")])
    mode, anchor = getattr(a, "callback_after_purchase", "new"), getattr(a, "gap_after_purchase", "touch")
    if mode == "order" or anchor != "touch":
        roots, inherited = history_roots(touches, bought, info, states, a.silence, a.callback_source or None, mode, anchor,
                                         split_list(a.service_reasons))
    else:
        openers = silence_openers(touches, a.silence)
        roots, inherited = lead_roots(touches, openers, bought, a.callback_source or None, "ever", mode)
    days, grp, site = touches["day"].to_numpy(), touches["grp"].to_numpy(), touches["site"].to_numpy()
    foreign = cfg["foreign_sites"]
    by_key = {k: list(g.index) for k, g in touches.groupby("key", sort=False)}
    hist_n = Counter(roots)

    leads = {}
    for i, r in enumerate(roots):
        if i == r and frm <= days[i] <= to:
            t = touches.iloc[i]
            leads[t["key"]] = {"day": days[i], "type": t["type"], "src": grp[i], "n": hist_n[i], "site": t["site"], "idx": i,
                               "owner": foreign.get(t["site"], "")}

    first = touches[touches["order"] != ""].groupby("order", sort=False).head(1)
    orders, lost = {}, sorted(set(info) - set(first["order"]))
    for i, o, k in zip(first.index, first["order"], first["key"]):
        root = roots[i]
        x = info[o]
        lead_day, state = days[root], states[o]
        kind = None
        if state == "продажа" and frm <= lead_day <= to:
            kind = "продажа"
        elif state == "предзаказ" and frm <= lead_day <= to:
            kind = "предзаказ"
        elif state == "продажа" and lead_day < frm and x["sale"] and frm <= x["sale"] <= to:
            kind = "прошлые"
        helpers, helpers_foreign = [], []
        if kind == "продажа":
            sold = x["sale"] or to
            prev = max((p for p, other in bought.get(k, []) if p < sold and other != o), default=None)
            pool = [j for j in by_key[k] if roots[j] == root and days[j] <= sold and (prev is None or days[j] > prev)]
            helpers = sorted({grp[j] for j in pool} - {grp[root]}, key=SOURCES.index)
            # «помог», который есть только благодаря касанию листа уникальности, и тот, где такое касание есть наряду с другими
            helpers_foreign = [(h, all(site[j] in foreign for j in pool if grp[j] == h)) for h in helpers if any(site[j] in foreign for j in pool if grp[j] == h)]
        orders[o] = {"kind": kind, "state": state, "phone": k, "src": grp[root], "lead_day": lead_day, "root": root, "idx": i,
                     "first_day": days[i], "sale": x["sale"], "cancel": x["cancel"], "od": x["od"], "helpers": helpers,
                     "helpers_foreign": helpers_foreign, "root_site": touches.at[root, "site"], "sites": x["sites"],
                     "owner": foreign.get(touches.at[root, "site"], "")}
    return {"rows": rows, "touches": touches, "roots": roots, "inherited": inherited, "leads": leads, "orders": orders,
            "info": info, "states": states, "lost": lost, "by_key": by_key, "sites": sites, "tagged": tagged}


# ============================================================ таблица «По источникам»
def counts(leads, orders):
    return {"Заявки": len(leads),
            "Звонки": sum(x["type"] == "звонок" for x in leads),
            "Формы": sum(x["type"] == "форма" for x in leads),
            "Продажи": sum(x["kind"] == "продажа" for x in orders),
            "Предзаказы": sum(x["kind"] == "предзаказ" for x in orders),
            "Продажи из прошлых периодов": sum(x["kind"] == "прошлые" for x in orders),
            "Помог в продажах": sum(len(x["helpers"]) for x in orders)}


def source_table(res, costs, seo_cost, cfg):
    out = {}
    leads = [x for x in res["leads"].values() if not x["owner"]]
    orders = [x for x in res["orders"].values() if not x["owner"]]
    for s in SOURCES:
        cost, clicks, impr = costs.get(s, (None, None, None))
        if s == "Google SEO":
            cost = seo_cost
        out[s] = {"Расход": cost, "Клики": clicks, "Показы": impr,
                  **counts([x for x in leads if x["src"] == s], [x for x in orders if x["src"] == s]),
                  "Помог в продажах": sum(s in x["helpers"] for x in orders)}
    # строки под «Итого»: истории, начатые на листах только для уникальности (без расхода, в «Итого» не входят)
    out["_отдельно"] = {name: {"Расход": None, "Клики": None, "Показы": None,
                               **counts([x for x in res["leads"].values() if x["owner"] == name],
                                        [x for x in res["orders"].values() if x["owner"] == name])}
                        for sheet_name, name in cfg["foreign_sites"].items() if sheet_name in res["sites"]}
    return out


COUNT_COLS = ["Заявки", "Звонки", "Формы", "Продажи", "Предзаказы", "Продажи из прошлых периодов", "Помог в продажах"]
SHOW_COLS = ["Расход", "Клики", "Показы", "Цена клика", "CTR", "Заявки", "% конверсии", "Звонки", "Формы", "Цена заявки", "Продажи",
             "% продажи", "Цена продажи", "Предзаказы", "Продажи из прошлых периодов", "Помог в продажах"]


def ratio(a, b, k=1.0):
    return k * a / b if a is not None and b else None


def full_table(tbl):
    """Строки таблицы с производными колонками и «Итого»."""
    shown = [s for s in SOURCES if s in ALWAYS_SHOWN or any(tbl[s][c] for c in COUNT_COLS)]
    tot = {c: sum(tbl[s][c] for s in SOURCES) for c in COUNT_COLS}
    for c in ("Расход", "Клики", "Показы"):
        tot[c] = sum(tbl[s][c] or 0 for s in SOURCES)
    rows = []
    for name, x in [(s, tbl[s]) for s in shown] + [("Итого", tot)] + list(tbl["_отдельно"].items()):
        y = dict(x)
        y["Цена клика"] = ratio(y["Расход"], y["Клики"])
        y["CTR"] = ratio(y["Клики"], y["Показы"], 100)
        y["% конверсии"] = ratio(y["Заявки"], y["Клики"], 100) if y["Клики"] else None
        y["Цена заявки"] = ratio(y["Расход"], y["Заявки"])
        y["% продажи"] = ratio(y["Продажи"], y["Заявки"], 100)
        y["Цена продажи"] = ratio(y["Расход"], y["Продажи"])
        rows.append((name, y))
    return rows


def fmt(col, v):
    if v is None:
        return "—"
    if col in ("Расход", "Цена клика", "Цена заявки", "Цена продажи"):
        return f"{v:,.2f} €".replace(",", " ").replace(".", ",")
    if col in ("CTR", "% конверсии", "% продажи"):
        return f"{v:.2f}%".replace(".", ",")
    return str(int(v))


def table_values(tbl):
    return [["Источник"] + SHOW_COLS] + [[n] + [fmt(c, y[c]) for c in SHOW_COLS] for n, y in full_table(tbl)]


def md_values(v):
    return md(v[0], v[1:])


def foreign_notes(res, cfg):
    """Что дают листы только для уникальности внутри историй ProfiMet / SEO."""
    sites = [n for s, n in cfg["foreign_sites"].items() if s in res["sites"]]
    if not sites:
        return []
    t, roots, foreign = res["touches"], res["roots"], cfg["foreign_sites"]
    own = [x for x in res["orders"].values() if x["kind"] and not x["owner"]]
    only = Counter(h for x in own for h, alone in x["helpers_foreign"] if alone)
    also = Counter(h for x in own for h, alone in x["helpers_foreign"] if not alone)
    inside = sum(1 for x in res["leads"].values() if not x["owner"] and any(t.at[i, "site"] in foreign for i in res["by_key"][t.at[x["idx"], "key"]] if roots[i] == x["idx"]))
    by = lambda c: ", ".join(f"{k} {v}" for k, v in c.items()) or "нет"
    name = ", ".join(sites)
    return [f"- Истории, начатые на {name}, — отдельной строкой под «Итого», в строки источников и «Итого» не входят",
            f"- Заявок ProfiMet / SEO, в истории которых есть касание {name} (заявку оно не меняет): {inside}",
            f"- «Помог», который есть только из-за касания {name} внутри истории ProfiMet / SEO: {sum(only.values())} ({by(only)}); "
            f"«Помог», где касание {name} есть наряду с другими: {sum(also.values())} ({by(also)})"]


# ============================================================ данные клиента
def read_client(path, to):
    codes = {"GA": "Google Ads", "FB": "Facebook", "NM": "Нет метки", "SEO": "Google SEO", "TEL": "Телефон", "YT": "YouTube",
             "ALG": "Маркетплейс Allegro", "TIG": "Маркетплейс Allegro TIG", "OLX": "Маркетплейс OLX", "ERLI": "Маркетплейс Erli",
             "CEN": "Маркетплейс Ceneo"}
    sec, raw = None, defaultdict(list)
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line in ("TOTALS", "LEADS", "SALES", "PREORDERS", "PASTSALES", "HELPED"):
            sec = line
        elif line and not line.startswith("#"):
            raw[sec].append(line)

    def day(s):
        d = date(to.year, int(s[:2]), int(s[2:]))
        return d if d <= to + timedelta(days=60) else date(to.year - 1, d.month, d.day)

    totals = {}
    for line in raw["TOTALS"]:
        p = line.split("|")
        num = lambda v: float(v) if v else None
        totals[p[0]] = dict(zip(["Заявки", "Звонки", "Формы", "Продажи", "Предзаказы", "Продажи из прошлых периодов", "Помог в продажах", "Расход", "Клики"],
                                [num(v) for v in p[1:]]))
    leads = {}
    for line in raw["LEADS"]:
        p9, d, t, s, n = line.split()
        leads[p9] = {"day": day(d), "type": "звонок" if t == "з" else "форма", "src": codes[s], "n": int(n)}
    orders = {}
    for line in raw["SALES"]:
        o, p9, ld, od, sd, s, plat, _ = line.split()
        orders[o] = {"kind": "продажа", "phone": p9.strip("-"), "lead_day": day(ld), "od": day(od), "sale": day(sd), "src": codes[s], "platform": plat}
    for line in raw["PREORDERS"]:
        o, p9, ld, s = line.split()
        orders[o] = {"kind": "предзаказ", "phone": p9.strip("-"), "lead_day": day(ld), "od": None, "sale": None, "src": codes[s], "platform": ""}
    for line in raw["PASTSALES"]:
        o, p9, ld, sd, s, plat, _ = line.split()
        lead = day(ld)
        orders[o] = {"kind": "прошлые", "phone": p9.strip("-"), "lead_day": lead, "od": None, "sale": day(sd), "src": codes[s], "platform": plat}
    helped = {(codes[s], o): p9 for s, o, p9 in (line.split() for line in raw["HELPED"])}

    # проверка: построчные секции дают суммы TOTALS
    mine = defaultdict(Counter)
    for x in leads.values():
        mine[x["src"]]["Заявки"] += 1
        mine[x["src"]]["Звонки" if x["type"] == "звонок" else "Формы"] += 1
    col = {"продажа": "Продажи", "предзаказ": "Предзаказы", "прошлые": "Продажи из прошлых периодов"}
    for x in orders.values():
        mine[x["src"]][col[x["kind"]]] += 1
    for s, _ in helped:
        mine[s]["Помог в продажах"] += 1
    bad = [f"{s} / {c}: TOTALS {int(totals.get(s, {}).get(c) or 0)}, по строкам {mine[s][c]}"
           for s in sorted(set(totals) | set(mine)) for c in COUNT_COLS if int(totals.get(s, {}).get(c) or 0) != mine[s][c]]
    return {"totals": totals, "leads": leads, "orders": orders, "helped": helped, "check": bad}


# ============================================================ сверка: причины по строкам
class Explain:
    """Причины расхождений по конкретным строкам выгрузки CRM и Ringostat (не по догадке)."""

    def __init__(self, res, sheet, ringo, cfg, frm, to):
        self.res, self.cfg, self.frm, self.to = res, cfg, frm, to
        self.sheet = sheet
        self.ringo = {p: g for p, g in ringo[ringo["call_type"].isin(["in", "out", "callback"])].groupby("p9")}
        self.export_last = sheet["ts"].max().tz_convert(cfg["tz"])
        self.names = cfg["site_names"]
        self.skip = cfg["client_excluded_sites"]
        first = sheet[sheet["order"] != ""].drop_duplicates("order")      # sheet отсортирован по времени
        self.order_origin = dict(zip(first["order"].str[:8], first["site"]))

    def skip_cat(self, site, what):
        return f"Лист {self.site(site)} (клиент его не берёт): {what}"

    def site(self, s):
        return self.names.get(s, s)

    def calls(self, phone, direction=None):
        g = self.ringo.get(phone)
        if g is None:
            return []
        if direction:
            g = g[g["call_type"] == direction]
        tz = self.cfg["tz"]
        return [(t.ts.tz_convert(tz), t.call_type, t.pool_name, t.dst, t) for t in g.itertuples()]

    def client_rule_source(self, phone, ts):
        """Какой источник дало бы правило клиента звонку (по Ringostat) около времени ts: (источник, пул) или (None, "")."""
        near = [c for c in self.calls(phone, "in") if abs((c[0] - ts).total_seconds()) <= 600]
        if not near:
            return None, ""
        c = min(near, key=lambda x: abs((x[0] - ts).total_seconds()))
        _, _, pool, dst, t = c
        low = str(pool).lower()
        label = pool or f"без пула, номер {dst}"
        if any(x in low for x in self.cfg["phone_pools"]) or dst in self.cfg["phone_dst"]:
            return "Телефон", label
        if any(x in low for x in self.cfg["site_pools"]):
            return "Нет метки", label
        m = market_of(pool, self.cfg)
        if m:
            return m, label
        cat = categorize_source({"utm_source": t.utm_source, "utm_medium": t.utm_medium})
        if str(t.utm_campaign).lower().startswith("yt_"):
            cat = "YouTube"
        return ({"Other": "Нет метки", "No Source": "Нет метки"}.get(cat, cat)), label

    def history_text(self, idxs, limit=8):
        t = self.res["touches"]
        parts = [f"{t.at[i, 'day']:%d.%m.%y} {t.at[i, 'type']} {t.at[i, 'grp']} [{self.site(t.at[i, 'site'])}]" for i in idxs[:limit]]
        return "; ".join(parts) + (f"; … ещё {len(idxs) - limit}" if len(idxs) > limit else "")

    def source_reason(self, phone, idx, client_src):
        """Одна и та же история, но источник первого касания другой."""
        t = self.res["touches"]
        our, typ, ts = t.at[idx, "grp"], t.at[idx, "type"], t.at[idx, "ts"].tz_convert(self.cfg["tz"])
        where = self.site(t.at[idx, "site"])
        if typ == "звонок":
            rg, pool = self.client_rule_source(phone, ts)
            if rg == client_src:
                return (f"Источник звонка: CRM ≠ Ringostat ({our} → {client_src})",
                        f"звонок {ts:%d.%m %H:%M} [{where}]: в CRM «{our}», в Ringostat пул «{pool}» = «{client_src}»")
            return ("Причина не найдена",
                    f"звонок {ts:%d.%m %H:%M} [{where}]: в CRM «{our}», у клиента «{client_src}», по Ringostat " +
                    (f"«{rg}» (пул «{pool}»)" if rg else "звонка в ±10 мин нет"))
        u = f"{t.at[idx, 'utm_source'] or '—'} / {t.at[idx, 'utm_medium'] or '—'}"
        return ("Причина не найдена",
                f"форма {ts:%d.%m %H:%M} [{where}]: в CRM «{our}» (utm {u}, gclid {'есть' if t.at[idx, 'gclid'] else 'нет'}), у клиента «{client_src}»")

    def lead_only_client(self, phone, c):
        r, t, roots = self.res["rows"], self.res["touches"], self.res["roots"]
        idxs = self.res["by_key"].get(phone, [])
        in_period = [i for i in idxs if self.frm <= t.at[i, "day"] <= self.to]
        if not idxs:
            ex = r[r["key"] == phone]
            if len(ex):
                return "Строки исключены нашими правилами", "; ".join(sorted(set(ex["excluded"])))
            other = self.sheet[(self.sheet["p9"] == phone)]
            if len(other):
                return "Касания только на листе вне расчёта", ", ".join(sorted(set(other["site"])))
            rg = self.calls(phone)
            return ("Нет в выгрузке CRM", "в CRM строк с номером нет; Ringostat: " +
                    ("; ".join(f"{x[0]:%d.%m %H:%M} {x[1]} пул «{x[2] or x[3]}»" for x in rg[-4:]) or "звонков нет"))
        if in_period:
            root = roots[in_period[0]]
            if t.at[root, "day"] < self.frm:
                site = self.site(t.at[root, "site"])
                gap_note = ""
                if in_period[0] in self.res["inherited"] or any(j in self.res["inherited"] for j in idxs):
                    gap_note = " (сработало правило перезвона)"
                hist = [i for i in idxs if roots[i] == root]
                return (f"История начата на {self.site(t.at[root, 'site'])} (у нас отдельной строкой): раньше периода" if t.at[root, "site"] in self.cfg["foreign_sites"]
                        else f"История у нас началась раньше периода ({site})",
                        f"первое касание истории {t.at[root, 'day']:%d.%m.%Y} {t.at[root, 'grp']} [{site}]{gap_note}. История: {self.history_text(hist)}")
            return ("Причина не найдена", f"касания в периоде есть, заявка у нас не на этом номере: {self.history_text(in_period)}")
        rg = [x for x in self.calls(phone) if self.frm <= x[0].date() <= self.to]
        ex = r[(r["key"] == phone) & (r["excluded"] != "") & (r["day"] >= self.frm) & (r["day"] <= self.to)]
        if len(ex):
            return "Строки исключены нашими правилами", "; ".join(sorted(set(ex["excluded"])))
        return ("Нет в выгрузке CRM", "касаний в периоде в CRM нет (раньше: " + self.history_text(idxs, 3) + "); Ringostat в периоде: " +
                ("; ".join(f"{x[0]:%d.%m %H:%M} {x[1]} пул «{x[2] or x[3]}»" for x in rg[:4]) or "звонков нет"))

    def lead_only_ours(self, phone, o):
        t, roots = self.res["touches"], self.res["roots"]
        idx = o["idx"]
        hist = [i for i in self.res["by_key"][phone] if roots[i] == idx]
        sites = {t.at[i, "site"] for i in hist}
        r = self.res["rows"]
        test = r[(r["key"] == phone) & (r["reason"].str.strip().str.lower() == "тест")]
        if len(test):
            return "Звонок с отметкой «Тест» (клиент не считает)", self.history_text(hist, 4)
        first = t.at[idx, "ts"].tz_convert(self.cfg["tz"])
        earlier = [x for x in self.calls(phone) if timedelta(minutes=10) < first - x[0] <= timedelta(days=60)]
        note = ("; в Ringostat до этого: " + "; ".join(f"{x[0]:%d.%m.%y %H:%M} {x[1]} пул «{x[2] or x[3]}»" for x in earlier[-3:])) if earlier else "; в Ringostat более ранних звонков за 60 дней нет"
        return "Причина не найдена", "у клиента заявки по номеру нет; у нас: " + self.history_text(hist, 4) + note + f"; листы истории: {', '.join(sorted(self.site(s) for s in sites))}"

    def lead_date_note(self, phone, c, o):
        """Оба считают номер заявкой, но даты / тип первого касания расходятся."""
        rg = [x for x in self.calls(phone) if x[0].date() == c["day"]]
        return (f"у клиента {d8(c['day'])} {c['type']}, у нас {d8(o['day'])} {o['type']} [{self.site(o['site'])}]; Ringostat в день клиента: " +
                ("; ".join(f"{x[0]:%H:%M} {x[1]} пул «{x[2] or x[3]}»" for x in rg[:3]) or "звонков нет"))


KIND_COL = {"продажа": "Продажи", "предзаказ": "Предзаказы", "прошлые": "Продажи из прошлых периодов"}


def reconcile(res, client, ex, frm, to):
    """Построчные расхождения. Каждая строка несёт вклад в разницу «мы − клиент»: список (метрика, источник, ±1)."""
    items, info_rows = [], []
    lead_reason = {}
    ours_leads = {p: x for p, x in res["leads"].items() if not x["owner"]}

    def lead_contrib(x, sign):
        return [("Заявки", x["src"], sign), ("Звонки" if x["type"] == "звонок" else "Формы", x["src"], sign)]

    def desc_lead(x):
        return f"{x['src']}, {x['type']} {d8(x['day'])}" if x else "нет"

    for p in sorted(set(client["leads"]) | set(ours_leads)):
        c, o = client["leads"].get(p), ours_leads.get(p)
        if c and o:
            if c["src"] != o["src"]:
                cat, det = ex.source_reason(p, o["idx"], c["src"])
                if c["day"] != o["day"]:
                    det += "; даты: " + ex.lead_date_note(p, c, o)
                contrib = lead_contrib(c, -1) + lead_contrib(o, 1)
            elif c["type"] != o["type"]:
                cat, det, contrib = "Тип первого касания другой (звонок / форма)", ex.lead_date_note(p, c, o), lead_contrib(c, -1) + lead_contrib(o, 1)
            else:
                if c["day"] != o["day"] or c["n"] != o["n"]:
                    info_rows.append([p, desc_lead(c) + f", обращений {c['n']}", desc_lead(o) + f", обращений {o['n']}",
                                      ex.lead_date_note(p, c, o) if c["day"] != o["day"] else "разное число обращений в истории"])
                continue
        elif c and p in res["leads"]:
            own = res["leads"][p]
            cat = f"История начата на {own['owner']} (у нас отдельной строкой): заявка в периоде, клиент берёт следующее касание"
            det = ex.history_text([i for i in res["by_key"][p] if res["roots"][i] == own["idx"]], 4)
            contrib = lead_contrib(c, -1)
        elif c:
            cat, det = ex.lead_only_client(p, c)
            contrib = lead_contrib(c, -1)
        else:
            cat, det = ex.lead_only_ours(p, o)
            contrib = lead_contrib(o, 1)
        lead_reason[p] = (cat, det)
        items.append({"level": "заявка", "phone": p, "order": "", "client": desc_lead(c), "ours": desc_lead(o), "cat": cat, "det": det, "contrib": contrib})

    # заказы
    ours = res["orders"]
    by8 = defaultdict(list)
    for k, v in ours.items():
        by8[k[:8]].append(v)
    counted = {k[:8]: v for k, v in ours.items() if v["kind"] and not v["owner"]}
    order_reason = {}

    def desc_order(x, client_side):
        if not x:
            return "нет"
        if x.get("owner"):
            return f"строка {x['owner']}: {x['kind'] or x['state']}, {x['src']}, заявка {d8(x['lead_day'])}"
        if x["kind"] is None:
            return f"не считается ({x['state']}, заявка {d8(x['lead_day'])} {x['src']})"
        sale = f", продажа {d8(x['sale'])}" if x["sale"] and x["kind"] != "предзаказ" else ""
        return f"{x['kind']}, {x['src']}, заявка {d8(x['lead_day'])}{sale}"

    for o8 in sorted(set(client["orders"]) | set(counted)):
        c = client["orders"].get(o8)
        o = counted.get(o8) or (by8[o8][0] if o8 in by8 else None)
        okind = o["kind"] if o and not o["owner"] else None
        if c and okind == c["kind"] and o["src"] == c["src"]:
            if c["lead_day"] != o["lead_day"]:
                info_rows.append([o["phone"], f"заказ {o8}: " + desc_order(c, True), desc_order(o, False), "даты заявки разные, в счёт не влияет"])
            continue
        phone = (o["phone"] if o else "") or (c["phone"] if c else "")
        cphone = c["phone"] if c else ""
        lr = lead_reason.get(phone) or lead_reason.get(cphone)
        if c and not o:
            rows = ex.sheet[ex.sheet["order"].str[:8] == o8]
            if len(rows):
                cat = "Заказ только на листе вне расчёта"
                det = ", ".join(sorted(set(rows["site"])))
            else:
                if c["sale"] and c["sale"] > ex.export_last.date():
                    cat = "Заказ и продажа позже выгрузки CRM (она обновляется ночью)"
                else:
                    cat = "Заказа нет в выгрузке CRM"
                ph = ex.res["by_key"].get(cphone, []) if cphone else []
                det = f"номера заказа в выгрузке нет; телефон у клиента: {'есть' if cphone else 'нет'}; " + (
                    "касания номера у нас: " + ex.history_text(ph, 4) if ph else "касаний номера в расчёте нет")
        elif c and o["owner"]:
            cat = f"История начата на {o['owner']} (у нас отдельной строкой): заказ клиента не в строках ProfiMet"
            det = f"первое касание истории {o['lead_day']:%d.%m.%Y}; " + ex.history_text([i for i in res["by_key"][o["phone"]] if res["roots"][i] == o["root"]], 4)
        elif c:
            want_sale, have_sale = c["kind"] in ("продажа", "прошлые"), o["state"] == "продажа"
            state_part = ""
            if o["state"] == "отменён":
                cat, state_part = "Статус: в CRM отменён, у клиента действует", f"в выгрузке CRM отменён {d8(o['cancel'])}"
            elif want_sale and not have_sale:
                if c["sale"] and c["sale"] > ex.export_last.date():
                    cat = "Продажа после последней выгрузки CRM: даты продажи там ещё нет"
                else:
                    cat = "Статус: у клиента продажа, в выгрузке CRM нет даты продажи"
                state_part = f"у клиента продажа {d8(c['sale'])}, в выгрузке даты продажи нет"
            elif not want_sale and have_sale:
                cat, state_part = "Статус: в выгрузке CRM есть дата продажи, у клиента предзаказ", f"в выгрузке продажа {d8(o['sale'])}"
            elif lr:
                cat = lr[0]
            elif o["src"] != c["src"]:
                cat = ex.source_reason(o["phone"], o["root"], c["src"])[0]
            elif o["lead_day"] < frm:
                cat = f"История у нас началась раньше периода ({ex.site(o['root_site'])})"
            else:
                cat = "Причина не найдена"
            det = state_part
            # если кроме статуса расходится источник или период — причина по заявке идёт в пояснение
            if o["src"] != c["src"] or o["kind"] != c["kind"]:
                why = f"заявка: {lr[0]} — {lr[1]}" if lr else (ex.source_reason(o["phone"], o["root"], c["src"])[1] if o["src"] != c["src"]
                                                                else f"первое касание истории {o['lead_day']:%d.%m.%Y} [{ex.site(o['root_site'])}]")
                det += ("; " if det else "") + why
            det = det or f"заявка {d8(o['lead_day'])} {o['src']}"
        else:
            first = o["lead_day"]
            origin = ex.order_origin.get(o8)
            if origin in ex.skip:
                cat = ex.skip_cat(origin, "заказ заведён по обращению оттуда")
                det = f"самая ранняя строка с номером заказа — на листе {ex.site(origin)}; листы заказа в расчёте: {', '.join(o['sites'])}"
            elif lr:
                cat, det = lr
            elif o["od"] and o["od"] < first:
                cat, det = "Правило клиента: заказ создан раньше первого обращения", f"дата заказа {o['od']:%d.%m.%Y}, первое обращение истории {first:%d.%m.%Y}"
            else:
                only_calls = not (ex.sheet[ex.sheet["order"].str[:8] == o8]["type"] == "форма").any()
                cat = "Причина не найдена"
                det = (f"заказа нет ни в одной секции клиента; заявка {first:%d.%m} {o['src']}, дата заказа {d8(o['od'])}"
                       + (", в заказе только звонки (без формы)" if only_calls else ", в заказе есть форма")
                       + ("; состава заказа в выгрузке CRM нет" if o["kind"] == "прошлые" else ""))
        order_reason[o8] = (cat, det)
        contrib = []
        if c:
            contrib.append((KIND_COL[c["kind"]], c["src"], -1))
        if okind:
            contrib.append((KIND_COL[okind], o["src"], 1))
        items.append({"level": "заказ", "phone": phone or cphone, "order": o8, "client": desc_order(c, True), "ours": desc_order(o, False),
                      "cat": cat, "det": det, "contrib": contrib})

    # помог в продажах
    our_help = {(s, k[:8]): v for k, v in ours.items() if not v["owner"] for s in v["helpers"]}
    for key in sorted(set(client["helped"]) | set(our_help)):
        if (key in client["helped"]) == (key in our_help):
            continue
        s, o8 = key
        o = counted.get(o8) or (by8[o8][0] if o8 in by8 else None)
        phone = o["phone"] if o else client["helped"].get(key, "")
        sign = 1 if key in our_help else -1
        if o8 in order_reason:
            cat, det = order_reason[o8]
            det = "следствие расхождения по заказу: " + det
        else:
            hist = [i for i in res["by_key"].get(o["phone"], []) if res["roots"][i] == o["root"]]
            t = res["touches"]
            if key in client["helped"]:
                found = []
                for i in hist:
                    if t.at[i, "type"] == "звонок" and t.at[i, "grp"] != s:
                        rg, pool = ex.client_rule_source(o["phone"], t.at[i, "ts"].tz_convert(ex.cfg["tz"]))
                        if rg == s:
                            found.append((i, pool))
                if found:
                    i, pool = found[0]
                    cat = f"Источник звонка: CRM ≠ Ringostat ({t.at[i, 'grp']} → {s})"
                    det = f"звонок {t.at[i, 'day']:%d.%m}: в CRM «{t.at[i, 'grp']}», пул Ringostat «{pool}»"
                else:
                    later = [i for i in res["by_key"].get(o["phone"], []) if t.at[i, "grp"] == s]
                    cat = "Причина не найдена"
                    det = "в истории до продажи такого источника нет: " + ex.history_text(hist, 6) + (f"; касания «{s}»: " + ex.history_text(later, 3) if later else "")
            elif all(t.at[i, "site"] in ex.skip for i in hist if t.at[i, "grp"] == s):
                site = next(t.at[i, "site"] for i in hist if t.at[i, "grp"] == s)
                cat, det = ex.skip_cat(site, "помогающее касание только оттуда"), ex.history_text([i for i in hist if t.at[i, "grp"] == s], 3)
            else:
                calls = [(i, *ex.client_rule_source(o["phone"], t.at[i, "ts"].tz_convert(ex.cfg["tz"]))) for i in hist
                         if t.at[i, "grp"] == s and t.at[i, "type"] == "звонок"]
                other = [c for c in calls if c[1] and c[1] != s]
                if other:
                    i, rg, pool = other[0]
                    cat = f"Источник звонка: CRM ≠ Ringostat ({s} → {rg})"
                    det = f"звонок {t.at[i, 'day']:%d.%m}: в CRM «{s}», пул Ringostat «{pool}»"
                else:
                    cat, det = "Причина не найдена", "у нас в истории: " + ex.history_text(hist, 6)
        items.append({"level": "помог", "phone": phone, "order": o8, "client": f"помог {s}" if sign < 0 else "нет",
                      "ours": f"помог {s}" if sign > 0 else "нет", "cat": cat, "det": det, "contrib": [("Помог в продажах", s, sign)]})
    return items, info_rows


def bridge_check(items, tbl, client):
    """Сумма вкладов строк должна равняться «мы − клиент» по каждой метрике и источнику."""
    acc = Counter()
    for it in items:
        for m, s, v in it["contrib"]:
            acc[(m, s)] += v
    bad = []
    for s in SOURCES:
        for m in COUNT_COLS:
            diff = tbl[s][m] - int(client["totals"].get(s, {}).get(m) or 0)
            if diff != acc[(m, s)]:
                bad.append(f"{s} / {m}: разница {diff}, по строкам {acc[(m, s)]}")
    return bad


SHORT = {"Google Ads": "GA", "Google SEO": "SEO", "Facebook": "FB", "YouTube": "YT", "Нет метки": "НМ", "Телефон": "Тел", "Прочее": "Проч",
         "Маркетплейс Allegro TIG": "TIG", "Маркетплейс Allegro": "Allegro", "Маркетплейс OLX": "OLX", "Маркетплейс Erli": "Erli",
         "Маркетплейс Ceneo": "Ceneo"}
BRIDGE_COLS = ["Заявки", "Продажи", "Предзаказы", "Продажи из прошлых периодов", "Помог в продажах"]


def reason_summary(items):
    """причина → по каждой метрике: «−n / +m» и разбивка по источникам."""
    acc = defaultdict(Counter)
    n = Counter()
    for it in items:
        n[it["cat"]] += 1
        for m, s, v in it["contrib"]:
            acc[(it["cat"], m)][(s, v)] += 1

    def cell(cat, m):
        c = acc[(cat, m)]
        if not c:
            return "—"
        net = sum(v * k for (s, v), k in c.items())
        by = Counter()
        for (s, v), k in c.items():
            by[s] += v * k
        parts = ", ".join(f"{SHORT[s]} {by[s]:+d}" for s in SOURCES if by[s])
        minus, plus = sum(k for (s, v), k in c.items() if v < 0), sum(k for (s, v), k in c.items() if v > 0)
        return f"{net:+d} (−{minus} / +{plus})" + (f": {parts}" if parts else "")

    cats = sorted(n, key=lambda c: (c == "Причина не найдена", -sum(abs(v) for it in items if it["cat"] == c for _, _, v in it["contrib"])))
    head = ["Причина", "Строк"] + BRIDGE_COLS
    body = [[c, n[c]] + [cell(c, m) for m in BRIDGE_COLS] for c in cats]
    tot = Counter()
    for it in items:
        for m, s, v in it["contrib"]:
            tot[m] += v
    body.append(["Итого (мы − клиент)", len(items)] + [f"{tot[m]:+d}" for m in BRIDGE_COLS])
    return [head] + body


def compare_values(client, tables, names):
    """Таблица «источник × метрика: клиент / мы (…) / разница»."""
    metrics = COUNT_COLS + ["Расход", "Клики"]
    head = ["Источник", "Метрика", "Клиент"] + [f"Мы ({n})" for n in names] + [f"Разница ({n}) − клиент" for n in names]
    body = []

    def val(tbl, s, m):
        if s == "Итого":
            return sum((tbl[x][m] or 0) for x in SOURCES)
        return tbl[s][m]

    def cval(s, m):
        if s == "Итого":
            return sum((v.get(m) or 0) for v in client["totals"].values())
        return client["totals"].get(s, {}).get(m) or 0

    for s in SOURCES + ["Итого"]:
        for m in metrics:
            c = cval(s, m)
            ours = [val(t, s, m) for t in tables]
            if not c and not any(ours):
                continue
            money = m == "Расход"
            f = (lambda v: "—" if v is None else (f"{v:.2f}".replace(".", ",") if money else str(int(v))))
            diff = [("—" if v is None else (f"{v - c:+.2f}".replace(".", ",") if money else f"{int(v - c):+d}")) for v in ours]
            body.append([s, m, f(c)] + [f(v) for v in ours] + diff)
    for name in sorted({n for t in tables for n in t["_отдельно"]}):
        for m in COUNT_COLS:
            ours = [t["_отдельно"].get(name, {}).get(m) for t in tables]
            body.append([f"{name} (под «Итого», в него не входит)", m, "—"] + ["—" if v is None else str(v) for v in ours] + ["—"] * len(tables))
    return [head] + body


def detail_values(items, info_rows):
    head = ["Что", "Телефон", "Заказ", "У клиента", "У нас", "Причина", "Что в строках"]
    body = [[it["level"], "+48" + it["phone"] if len(it["phone"]) == 9 else it["phone"], it["order"], it["client"], it["ours"], it["cat"], it["det"]]
            for it in items]
    info = [["совпадает в счёте", "+48" + p if len(p) == 9 else p, "", c, o, "—", n] for p, c, o, n in info_rows]
    return [head] + body + info


# ============================================================ сравнение правил отсчёта (--compare-rules)
RULES = [("как сейчас", "new", "touch"), ("v1", "order", "touch"), ("v2", "order", "sale"), ("v3", "order", "sale-or-source")]
RULE_METRICS = ["Заявки", "Продажи", "Продажи из прошлых периодов"]


def rule_counts(res, cfg, frm, to):
    """(источник или строка листа уникальности, метрика) → число. Заявка — каждая история (без слияния по телефону)."""
    t, roots = res["touches"], res["roots"]
    grp, days, site = t["grp"].to_numpy(), t["day"].to_numpy(), t["site"].to_numpy()
    out = Counter()
    for i, r in enumerate(roots):
        if i == r and frm <= days[i] <= to:
            out[(cfg["foreign_sites"].get(site[i]) or grp[i], "Заявки")] += 1
    for x in res["orders"].values():
        if x["kind"] in ("продажа", "прошлые"):
            out[(x["owner"] or x["src"], KIND_COL[x["kind"]])] += 1
    return out


def rule_table(counts, cfg, sites):
    names = [r[0] for r in RULES]
    foreign = [n for s, n in cfg["foreign_sites"].items() if s in sites]
    head = ["Источник"] + [f"{m.replace('Продажи из прошлых периодов', 'Прошлых')}: {n}" for m in RULE_METRICS for n in names]
    body = []
    for s in SOURCES:
        if s in ALWAYS_SHOWN or any(c[(s, m)] for c in counts for m in RULE_METRICS):
            body.append([s] + [c[(s, m)] for m in RULE_METRICS for c in counts])
    body.append(["Итого"] + [sum(c[(s, m)] for s in SOURCES) for m in RULE_METRICS for c in counts])
    body += [[f"{n} (под «Итого», в него не входит)"] + [c[(n, m)] for m in RULE_METRICS for c in counts] for n in foreign]
    return md(head, body)


def order_brief(o, info, states):
    x = info[o]
    state = states[o]
    if state == "продажа" and x["sale"]:
        return f"{o[:8]} продажа {x['sale']:%d.%m.%y}"
    return f"{o[:8]} {state}"


def chronology(res, idxs, service_reasons, limit=12):
    t = res["touches"]
    parts = []
    for i in idxs:
        x = f"{t.at[i, 'day']:%d.%m.%y} {t.at[i, 'type']} {t.at[i, 'grp']}"
        if t.at[i, "order"]:
            x += f" [{order_brief(t.at[i, 'order'], res['info'], res['states'])}]"
        if is_service(t.at[i, "reason"], service_reasons):
            x += " (Сервис)"
        parts.append(x)
    if len(parts) > limit:
        parts = parts[:3] + [f"… ещё {len(parts) - limit + 1} …"] + parts[-(limit - 4):]
    return "; ".join(parts)


def number_result(res, idxs):
    """Заявки номера и куда записаны его заказы в одном варианте."""
    t, roots = res["touches"], res["roots"]
    leads = [f"{t.at[i, 'day']:%d.%m.%y} {t.at[i, 'grp']}" for i in idxs if roots[i] == i]
    orders = [f"{o[:8]} → {x['src']} {x['lead_day']:%d.%m.%y}" for o, x in res["orders"].items() if x["idx"] in idxs]
    return "заявки: " + ", ".join(leads) + ("; заказы: " + ", ".join(orders) if orders else "")


def differing_numbers(full, frm, to):
    """Номера, у которых разбиение на истории различается между v1, v2, v3 (отсортированы: период, заказы, свежесть)."""
    base = full["v1"]
    t = base["touches"]
    days = t["day"].to_numpy()
    out = []
    for key, idxs in base["by_key"].items():
        diff = [i for i in idxs if len({full[v]["roots"][i] for v in ("v1", "v2", "v3")}) > 1]
        if not diff:
            continue
        orders = [o for o, x in base["orders"].items() if x["idx"] in idxs]
        src_diff = [o for o in orders if len({full[v]["orders"][o]["src"] for v in ("v1", "v2", "v3")}) > 1]
        date_diff = [o for o in orders if len({full[v]["orders"][o]["lead_day"] for v in ("v1", "v2", "v3")}) > 1]
        in_period = any(frm <= days[i] <= to for i in diff) or any(
            (x := base["info"][o]["sale"]) and frm <= x <= to for o in src_diff + date_diff)
        lead_src = {v: sorted(t.at[i, "grp"] for i in idxs if full[v]["roots"][i] == i) for v in ("v1", "v2", "v3")}
        out.append({"key": key, "idxs": idxs, "diff": diff, "src_diff": src_diff, "date_diff": date_diff, "in_period": in_period,
                    "last": max(days[i] for i in diff), "leads_differ": len({tuple(v) for v in lead_src.values()}) > 1})
    return sorted(out, key=lambda x: (not x["in_period"], not x["src_diff"], not x["date_diff"], -x["last"].toordinal(), x["key"]))


def repeat_cut(res, cfg, frm, to, silence, service_reasons, empty_reasons):
    """Уже купившие: обращения после перерыва > silence дней без нового заказа, по источникам (не правило, только цифры)."""
    t = res["touches"]
    find = new_order_finder(t, res["info"], res["states"], silence)
    bought = res["bought"]
    acc, by_sale, skipped = defaultdict(Counter), Counter(), 0
    for key, idxs in res["by_key"].items():
        prev = None
        for i in idxs:
            day, before = t.at[i, "day"], prev
            prev = day
            sale = max((p for p, _ in bought.get(key, []) if p < day), default=None)
            if sale is None or not frm <= day <= to or find(i) is not None:
                continue
            gap_touch = before is not None and (day - before).days > silence
            gap_sale = (day - sale).days > silence
            if t.at[i, "site"] in cfg["foreign_sites"]:
                skipped += gap_touch
                continue
            s = t.at[i, "grp"]
            if gap_sale:
                by_sale[s] += 1
            if gap_touch:
                acc[s]["всего"] += 1
                acc[s]["звонки" if t.at[i, "type"] == "звонок" else "формы"] += 1
                reason = str(t.at[i, "reason"]).strip()
                empty = not reason or reason.lower() in {x.lower() for x in empty_reasons}
                acc[s]["сервис" if is_service(reason, service_reasons) else "без причины" if empty else "другая"] += 1
    cols = ["всего", "звонки", "формы", "сервис", "без причины", "другая"]
    shown = [s for s in SOURCES if acc[s]["всего"] or by_sale[s] or s == "Нет метки"]
    body = [[s] + [acc[s][c] for c in cols] + [by_sale[s]] for s in shown]
    body.append(["Итого"] + [sum(acc[s][c] for s in SOURCES) for c in cols] + [sum(by_sale.values())])
    head = ["Источник", "Обращений", "из них звонки", "формы", "причина «Сервис»", "без причины", "другая причина",
            "для справки: все обращения позже продажи на > N дн"]
    head[-1] = head[-1].replace("N", str(silence))
    return md(head, body), skipped


def compare_rules(sheet, ringo, cfg, site_sets, names, a, frm, to, read_note, out_dir):
    start = date.fromisoformat(cfg["history_from"])
    periods = [(frm, to), (start, to)]
    service = split_list(a.service_reasons)

    def run(sites, mode, anchor, f, t_):
        ns = argparse.Namespace(**{**vars(a), "callback_after_purchase": mode, "gap_after_purchase": anchor})
        res = compute(sheet, ringo, cfg, sites, ns, f, t_)
        res["bought"] = purchases(res["rows"][~res["rows"]["order"].map(lambda o: res["states"].get(o) == "отменён")])
        return res

    last = sheet["ts"].max().tz_convert(cfg["tz"])
    lines = [f"# Отсчёт перерыва после покупки: {a.client}, {frm:%d.%m} - {to:%d.%m.%Y} и вся история с {start:%d.%m.%Y}", "",
             f"- Выгрузка CRM {cfg['sheet_id']}: {read_note}, последняя строка {last:%d.%m.%Y %H:%M}; звонки маркетплейсов — Ringostat",
             f"- Порог перерыва {a.silence} дн; перезвон «{a.callback_source or 'выкл'}»; не продлевают срок в v3: «{a.callback_source}» и причина «{', '.join(service)}»; "
             f"статус заказа: {a.status_rule}; исключены теги: {a.exclude_reasons or 'нет'}",
             "- «как сейчас» — правило скрипта по умолчанию; v1 — правило А + перерыв от прошлого обращения; v2 — А + от даты последней продажи; "
             "v3 — А + от более поздней из продажи и обращения с источником",
             "- Заявка — каждая история: номер с двумя историями в периоде даёт две заявки"]
    full = {}
    for sites, n in zip(site_sets, names):
        for (f, t_), label in zip(periods, [f"период {frm:%d.%m} - {to:%d.%m.%Y}", f"вся история {start:%d.%m.%Y} - {to:%d.%m.%Y}"]):
            results = {r[0]: run(sites, r[1], r[2], f, t_) for r in RULES}
            counts = [rule_counts(results[r[0]], cfg, f, t_) for r in RULES]
            lines += ["", f"## Вариант «{n}» ({', '.join(sites)}), {label}", "", rule_table(counts, cfg, sites)]
            if f == start and sites == site_sets[0]:
                full = results

    opened = []
    for f, t_ in periods:
        row_ = [f"{f:%d.%m.%Y} - {t_:%d.%m.%Y}"]
        for rule, _, _ in RULES:
            tt, rr = full[rule]["touches"], full[rule]["roots"]
            row_.append(sum(i == r and f <= tt.at[i, "day"] <= t_ and tt.at[i, "site"] not in cfg["foreign_sites"]
                            and is_service(tt.at[i, "reason"], service) for i, r in enumerate(rr)))
        opened.append(row_)

    # контроль: общий проход при прежних параметрах даёт те же истории, что прежний код
    base = full["как сейчас"]
    control, _ = history_roots(base["touches"], base["bought"], base["info"], base["states"], a.silence, a.callback_source or None,
                               "new", "touch", service)
    mismatch = sum(x != y for x, y in zip(control, base["roots"]))

    nums = differing_numbers(full, frm, to)
    t = base["touches"]
    pairs = []
    for x, y in (("как сейчас", "v1"), ("v1", "v2"), ("v1", "v3"), ("v2", "v3")):
        keys = [k for k, idxs in base["by_key"].items() if any(full[x]["roots"][i] != full[y]["roots"][i] for i in idxs)]
        orders = [o for o, v in full[x]["orders"].items() if v["src"] != full[y]["orders"][o]["src"]]
        dates = [o for o, v in full[x]["orders"].items() if v["lead_day"] != full[y]["orders"][o]["lead_day"]]
        pairs.append([f"{x} / {y}", len(keys), len(orders), len(dates)])
    lines += ["", f"## Сколько различий (вариант «{names[0]}», вся история)", "",
              md(["Пара правил", "Номеров с другим разбиением на истории", "Заказов с другим источником", "Заказов с другой датой заявки"], pairs),
              "", f"Контроль: общий проход при прежних параметрах против прежнего кода — касаний с другой историей: {mismatch} из {len(t)}.",
              "", f"Заявки, открытые касанием с причиной «{', '.join(service)}» (вариант «{names[0]}», без листов только для уникальности):", "",
              md(["Период"] + [r[0] for r in RULES], opened)]

    def row(x, mask):
        p = x["key"]
        phone = mask(p)
        return [phone, chronology(base, x["idxs"], service)] + [number_result(full[v], x["idxs"]) for v in ("v1", "v2", "v3")]

    head = ["Номер", "Хронология касаний", "v1", "v2", "v3"]
    esc = lambda rows: md(head, [[str(c).replace("|", "/") for c in r] for r in rows])
    lines += ["", f"## Номера, где v1, v2, v3 расходятся (вариант «{names[0]}», вся история)", "",
              f"Всего номеров: {len(nums)}; из них расхождение затрагивает период {frm:%d.%m} - {to:%d.%m}: {sum(x['in_period'] for x in nums)}; "
              f"меняется источник заказа: {sum(bool(x['src_diff']) for x in nums)}; меняется набор источников заявок номера: "
              f"{sum(x['leads_differ'] for x in nums)}. Ниже не больше {a.list_limit}: сначала затрагивающие период, затем со сменой источника заказа, "
              "затем самые свежие. Полный список с телефонами — `31_расхождения_номера.md` (в git не входит).", "",
              esc([row(x, lambda p: "…" + p[-4:]) for x in nums[:a.list_limit]])]

    for f, t_ in periods:
        table, skipped = repeat_cut(base, cfg, f, t_, a.silence, service, split_list(a.empty_reasons))
        lines += ["", f"## Разрез: купившие, обращения после перерыва > {a.silence} дн без нового заказа, {f:%d.%m.%Y} - {t_:%d.%m.%Y}", "",
                  table, "", f"Перерыв — от прошлого обращения; не зависит от v1-v3. «Без причины» — пусто или «{a.empty_reasons}». Не вошли обращения на листе только для уникальности: {skipped}."]

    for phone in split_list(a.show_phones):
        key = last9(phone)
        idxs = base["by_key"].get(key, [])
        lines += ["", f"## Номер …{key[-4:]}", ""]
        if not idxs:
            lines.append("Чистых касаний в расчёте нет.")
            continue
        lines += [chronology(base, idxs, service, limit=40), ""]
        orders = [o for o, x in base["orders"].items() if x["idx"] in idxs]
        for rule, _, _ in RULES:
            res = full[rule]
            calls = [f"{res['touches'].at[i, 'day']:%d.%m.%y} {res['touches'].at[i, 'type']} в истории от "
                     f"{res['touches'].at[res['roots'][i], 'day']:%d.%m.%y} {res['touches'].at[res['roots'][i], 'grp']}"
                     + (" (сам открывает заявку)" if res["roots"][i] == i else "") for i in idxs if frm <= res["touches"].at[i, "day"] <= to]
            lines.append(f"- {rule}: {number_result(res, idxs)}; касания периода: {'; '.join(calls) or 'нет'}")
        lines.append(f"- Заказы номера: {', '.join(order_brief(o, base['info'], base['states']) for o in orders) or 'нет'}")

    out_dir.mkdir(parents=True, exist_ok=True)
    ensure_ignored(out_dir)
    text = "\n".join(lines) + "\n"
    (out_dir / "30_таблица.md").write_text(text, encoding="utf-8")
    detail = ["# Номера, где v1, v2, v3 расходятся (с телефонами, в git не входит)", "",
              esc([row(x, lambda p: "+48" + p if len(p) == 9 else p) for x in nums])]
    (out_dir / "31_расхождения_номера.md").write_text("\n".join(detail) + "\n", encoding="utf-8")
    print(text)
    print(f"Таблица: {out_dir / '30_таблица.md'}\nПолный список (с телефонами, в .gitignore): {out_dir / '31_расхождения_номера.md'}")


# ============================================================ Google Таблица
def sheet_tabs_values(variants, tables, names, meta, compare, summaries, details, cfg):
    first = [["Единая схема: таблица «По источникам» (расчёт подрядчика)"]] + [[m] for m in meta]
    for res, tbl, n in zip(variants, tables, names):
        first += [[], [f"Вариант «{n}»: " + ", ".join(res["sites"]) + " + звонки маркетплейсов"]] + table_values(tbl)
        first += [[x.lstrip("- ")] for x in foreign_notes(res, cfg)]
    out = {TABS[0]: first}
    if compare:
        second = [["Сверка с клиентским дашбордом"]] + [[m] for m in meta[:2]] + [[]] + compare
        for n, s, d in zip(names, summaries, details):
            second += [[], [f"Свод причин, вариант «{n}»"]] + s + [[], [f"Построчные расхождения, вариант «{n}»"]] + d
        out[TABS[1]] = second
    return out


def update_sheet(file_id, tabs, execute, session=None):
    """Пишет только вкладки TABS. Без execute — только чтение списка вкладок и печать плана."""
    if session is None:
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2.service_account import Credentials
        scope = "https://www.googleapis.com/auth/spreadsheets" + ("" if execute else ".readonly")
        session = AuthorizedSession(Credentials.from_service_account_file(str(SERVICE_ACCOUNT_FILE), scopes=[scope]))
    base = f"https://sheets.googleapis.com/v4/spreadsheets/{file_id}"

    def state():
        r = session.get(base + "?fields=properties(title),sheets(properties(sheetId,title,gridProperties))", timeout=60)
        r.raise_for_status()
        j = r.json()
        return j["properties"]["title"], {x["properties"]["title"]: x["properties"] for x in j["sheets"]}

    def filled(name):
        r = session.get(base + f"/values/'{name}'", timeout=60)
        r.raise_for_status()
        return len(r.json().get("values", []))

    title, before = state()
    print(f"\nGoogle Таблица «{title}» ({file_id}). Вкладки сейчас: {', '.join(before)}")
    for name, values in tabs.items():
        was = f"есть, заполнено строк {filled(name)}" if name in before else "нет"
        print(f"  «{name}»: было — {was} → станет — строк {len(values)}, колонок {max(len(r) for r in values)}")
    print("  Остальные вкладки не меняются.")
    if not execute:
        print("Это план: ничего не записано. Запись — с --execute.")
        return
    need = [n for n in tabs if n not in before]
    if need:
        session.post(base + ":batchUpdate", json={"requests": [{"addSheet": {"properties": {"title": n}}} for n in need]}, timeout=60).raise_for_status()
    _, now = state()
    for name, values in tabs.items():
        width = max(len(r) for r in values)
        session.post(base + ":batchUpdate", json={"requests": [{"updateSheetProperties": {
            "properties": {"sheetId": now[name]["sheetId"], "gridProperties": {"rowCount": len(values) + 20, "columnCount": max(width, 26)}},
            "fields": "gridProperties(rowCount,columnCount)"}}]}, timeout=60).raise_for_status()
        session.post(base + f"/values/'{name}':clear", json={}, timeout=60).raise_for_status()
        session.put(base + f"/values/'{name}'!A1?valueInputOption=RAW", json={"values": values}, timeout=120).raise_for_status()
        print(f"  «{name}»: записано; прочитано обратно строк {filled(name)} из {len(values)}")


# ============================================================ запуск
def ensure_ignored(out_dir):
    p = out_dir / ".gitignore"
    text = p.read_text(encoding="utf-8") if p.exists() else ""
    if "*расхождения*.md" not in text:
        p.write_text(text + ("\n" if text and not text.endswith("\n") else "") + "# телефоны клиентов в git не попадают\n*расхождения*.md\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="«По источникам» по единой схеме и сверка с клиентским дашбордом. Только чтение; запись вкладок — --update-sheet --execute.")
    ap.add_argument("--client", choices=sorted(CLIENTS), default="ProfiMet")
    ap.add_argument("--from", dest="frm", default=None, help="начало периода заявок (по умолчанию 1-е число месяца --to)")
    ap.add_argument("--to", dest="to", default=(date.today() - timedelta(days=1)).isoformat(), help="конец периода, по умолчанию вчера")
    ap.add_argument("--sites", default=None, help="листы выгрузки CRM через запятую (основной вариант), по умолчанию все из CLIENTS")
    ap.add_argument("--compare-sites", default=None, help="листы второго варианта; «-» — без второго варианта")
    ap.add_argument("--client-data", default=None, help="файл с данными клиентского дашборда (TOTALS/LEADS/SALES/PREORDERS/PASTSALES/HELPED) — включает сверку")
    ap.add_argument("--seo-budget-month", type=float, default=None, help="плановый бюджет SEO в месяц, €")
    ap.add_argument("--fb-rate", type=float, default=None, help="курс USD→EUR для расхода Facebook из BigQuery (допущение)")
    ap.add_argument("--silence", type=int, default=60, help="новая история — если с предыдущего касания прошло больше N дней")
    ap.add_argument("--callback-source", default="Телефон", help="источник перезвона; пусто — правило перезвона выключено")
    ap.add_argument("--callback-after-purchase", choices=["new", "continue", "order"], default="new",
                    help="перезвон после перерыва, когда номер уже покупал: new (по умолчанию, схема) — новая заявка; "
                         "continue — вариант «А», продолжает прежнюю историю (расчёт для себя, не основной); "
                         "order — новая заявка только при новом заказе, иначе прежняя история (правило А 16.12)")
    ap.add_argument("--gap-after-purchase", choices=["touch", "sale", "sale-or-source"], default="touch",
                    help="от чего считать перерыв после покупки: touch (по умолчанию) — прошлое обращение; sale — дата последней продажи; "
                         "sale-or-source — более поздняя из продажи и обращения с источником")
    ap.add_argument("--service-reasons", default="Сервис", help="причины звонков, не продлевающие срок при sale-or-source (и графа разреза)")
    ap.add_argument("--empty-reasons", default="Не размечено", help="значения «Причины», равные пустой (графа «без причины» разреза)")
    ap.add_argument("--compare-rules", action="store_true", help="сравнить «как сейчас» / v1 / v2 / v3; только чтение, нужен --out-dir")
    ap.add_argument("--show-phones", default="", help="с --compare-rules: хронология этих номеров во всех вариантах (через запятую)")
    ap.add_argument("--list-limit", type=int, default=30, help="с --compare-rules: сколько расходящихся номеров в 30_таблица.md")
    ap.add_argument("--exclude-reasons", default="Opinia", help="теги звонков (колонка «Причина»), которые не считаются")
    ap.add_argument("--status-rule", choices=["dates", "column"], default="dates", help="статус заказа: по датам продажи / отмены или по колонке статуса")
    ap.add_argument("--out-dir", default=None, help="куда писать 30_таблица.md и 31_расхождения.md, по умолчанию Клиенты/<клиент>/Статистика")
    ap.add_argument("--cache", default=None, help="pickle (выгрузка CRM, звонки Ringostat): читается, если есть, иначе создаётся")
    ap.add_argument("--refresh", action="store_true", help="перечитать данные, даже если кэш есть")
    ap.add_argument("--update-sheet", nargs="?", const="default", default=None, metavar="ID",
                    help="вкладки «Единая схема» и «Сверка» в таблице дашборда; без --execute только план")
    ap.add_argument("--execute", action="store_true", help="действительно записать (только вместе с --update-sheet)")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if a.compare_rules and (a.update_sheet or a.execute or a.client_data or not a.out_dir):
        ap.error("--compare-rules: нужен --out-dir; с --update-sheet, --execute и --client-data не сочетается")

    cfg = CLIENTS[a.client]
    to = date.fromisoformat(a.to)
    frm = date.fromisoformat(a.frm) if a.frm else to.replace(day=1)
    split = lambda s: [x.strip() for x in s.split(",") if x.strip()]
    site_sets = [split(a.sites) if a.sites else cfg["sites"]]
    second = None if a.compare_sites == "-" else (split(a.compare_sites) if a.compare_sites else cfg["compare_sites"])
    if second and set(second) != set(site_sets[0]):
        site_sets.append(second)
    names = [f"{len(s)} листа" if 1 < len(s) < 5 else f"{len(s)} лист" for s in site_sets]

    sheet, ringo, read_note = load_data(cfg, a.cache, a.refresh)
    if a.compare_rules:
        compare_rules(sheet, ringo, cfg, site_sets, names, a, frm, to, read_note, Path(a.out_dir))
        return
    variants = [compute(sheet, ringo, cfg, s, a, frm, to) for s in site_sets]
    costs, cost_notes = cfg["costs"](frm, to, a.fb_rate or cfg["fb_rate"])
    budget = a.seo_budget_month if a.seo_budget_month is not None else cfg["seo_budget_month"]
    seo_cost = sum(budget / calendar.monthrange(d.year, d.month)[1] for d in (frm + timedelta(days=i) for i in range((to - frm).days + 1)))
    tables = [source_table(v, costs, seo_cost, cfg) for v in variants]

    last = sheet["ts"].max().tz_convert(cfg["tz"])
    meta = [f"Период заявок {frm:%d.%m.%Y} - {to:%d.%m.%Y}; выгрузка CRM {cfg['sheet_id']}: {read_note}, последняя строка {last:%d.%m.%Y %H:%M}",
            ("ВАРИАНТ «А», РАСЧЁТ ДЛЯ СЕБЯ, НЕ ОСНОВНОЙ: " if a.callback_after_purchase == "continue" else "")
            + f"Заявка — первое касание истории (молчание {a.silence} дн, перезвон «{a.callback_source or 'выкл'}»"
            + ("; перезвон продолжает прежнюю историю и после покупки номера" if a.callback_after_purchase == "continue" else "")
            + ("; после покупки перезвон даёт заявку только при новом заказе" if a.callback_after_purchase == "order" else "")
            + {"touch": "", "sale": "; после покупки перерыв от даты последней продажи",
               "sale-or-source": "; после покупки перерыв от продажи или более позднего обращения с источником"}[a.gap_after_purchase]
            + "); статус заказа: "
            + ("по «Дате продажи» / «Дате отмены»" if a.status_rule == "dates" else "по колонке статуса на момент обращения")
            + f"; исключены теги: {a.exclude_reasons or 'нет'}",
            f"Google SEO — плановый бюджет {budget:.0f} €/мес, за период {seo_cost:.2f} €; кликов и показов SEO в источниках нет"] + cost_notes

    lines = [f"# «По источникам» по единой схеме: {a.client}, {frm:%d.%m} - {to:%d.%m.%Y}", ""] + [f"- {m}" for m in meta]
    for v, t, n in zip(variants, tables, names):
        lines += ["", f"## Вариант «{n}»: {', '.join(v['sites'])} + звонки маркетплейсов", "", md_values(table_values(t)), ""]
        lines += foreign_notes(v, cfg)
        mk = sum(x["site"] == "маркетплейс (Ringostat)" and not x["owner"] for x in v["leads"].values())
        states = Counter(x["state"] for x in v["orders"].values() if frm <= x["lead_day"] <= to and not x["owner"])
        lines.append(f"- Заявок от звонка маркетплейса: {mk}; заказы с заявкой в периоде по статусу: {dict(states)}; перезвонов без новой заявки в периоде: "
                     f"{sum(frm <= v['touches'].at[i, 'day'] <= to for i in v['inherited'])}; заказов всей истории без чистого касания: {len(v['lost'])}")

    # контроль правила статуса: буквальное чтение колонки
    if a.status_rule == "dates":
        lit = compute(sheet, ringo, cfg, site_sets[0], argparse.Namespace(**{**vars(a), "status_rule": "column"}), frm, to)
        lc = Counter(x["kind"] for x in lit["orders"].values() if x["kind"] and not x["owner"])
        mc = Counter(x["kind"] for x in variants[0]["orders"].values() if x["kind"] and not x["owner"])
        lines += ["", "## Контроль правила статуса (вариант «" + names[0] + "»)", "",
                  md(["Как читать статус", "Продажи", "Предзаказы", "Прошлых периодов"],
                     [["по датам продажи / отмены (основной расчёт)", mc["продажа"], mc["предзаказ"], mc["прошлые"]],
                      ["по колонке «Статус заказа на момент обращения»", lc["продажа"], lc["предзаказ"], lc["прошлые"]]])]

    compare, summaries, details = None, [], []
    detail_lines = []
    if a.client_data:
        client = read_client(a.client_data, to)
        lines += ["", "## Проверка данных клиента", "",
                  ("Построчные секции дают суммы TOTALS по всем источникам и метрикам." if not client["check"] else "Не сходится: " + "; ".join(client["check"]))]
        compare = compare_values(client, tables, names)
        lines += ["", "## Клиент против нашего расчёта", "", md_values(compare)]
        detail_lines = [f"# Построчные расхождения: {a.client}, {frm:%d.%m} - {to:%d.%m.%Y}", "", "Файл с телефонами, в git не входит.", ""] + [f"- {m}" for m in meta[:2]]
        for v, t, n in zip(variants, tables, names):
            ex = Explain(v, sheet, ringo, cfg, frm, to)
            items, info_rows = reconcile(v, client, ex, frm, to)
            bad = bridge_check(items, t, client)
            summ = reason_summary(items)
            det = detail_values(items, info_rows)
            summaries.append(summ)
            details.append(det)
            check = "Сумма вкладов строк равна разнице «мы − клиент» по всем источникам и метрикам." if not bad else "НЕ СХОДИТСЯ: " + "; ".join(bad)
            lines += ["", f"## Свод причин, вариант «{n}»", "", md_values(summ), "", check,
                      f"Строк расхождений {len(items)}; строк, где в счёт не влияет, но даты / число обращений разные: {len(info_rows)}."]
            esc = [[str(c).replace("|", "/") for c in row] for row in det]
            detail_lines += ["", f"## Вариант «{n}»", "", md_values(esc)]

    out_dir = Path(a.out_dir) if a.out_dir else client_stats_dir(a.client)
    out_dir.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    (out_dir / "30_таблица.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"Таблица: {out_dir / '30_таблица.md'}")
    if detail_lines:
        ensure_ignored(out_dir)
        (out_dir / "31_расхождения.md").write_text("\n".join(detail_lines) + "\n", encoding="utf-8")
        print(f"Построчно (с телефонами, в .gitignore): {out_dir / '31_расхождения.md'}")

    if a.update_sheet:
        fid = cfg["dashboard_sheet_id"] if a.update_sheet == "default" else a.update_sheet
        update_sheet(fid, sheet_tabs_values(variants, tables, names, meta, compare, summaries, details, cfg), a.execute)
    elif a.execute:
        print("--execute без --update-sheet ничего не делает.")


if __name__ == "__main__":
    main()
