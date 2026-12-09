#!/usr/bin/env python
# coding: utf-8
"""Поведение на посадочной по GA4 Data API — ТОЛЬКО ЧТЕНИЕ.

Зачем: после установки поведенческих событий в GTM (Landver, версия 6, 15.10.2026: block_view, block_time,
faq_open, click_tel + click_place, engaged_30s/90s) нужен один повторяемый срез «кто приходил, что делал»,
без тестовых заходов пользователя (Испания) — иначе доли блоков считаются по самим тестам.

Что печатает (и пишет в Статистика/ga4_behavior_<с>_<по>.txt):
  1. состав сеансов по стране и городу (чтобы увидеть тестовый трафик);
  2. сеансы по источнику/каналу и устройству после исключения стран;
  3. события по названиям (сколько сеансов дошло до block_view, faq_open, click_tel, engaged_*, form_submit);
  4. блоки: сколько сеансов увидели блок (block_view) и сколько секунд провели (block_seconds);
  5. клики по телефону по местам (click_place) и вопросы FAQ.

Исключение тестов: --exclude-countries "Spain" (по умолчанию), можно ещё --exclude-cities "Vilnius".
Ключ: путь к ключу сервисного аккаунта ga4-analytics (тот же, что у ProfiMet) берётся из переменной
окружения GA4_KEY_FILE или из значения по умолчанию ниже; в вики ключ не копировать.

Режим сегментов (2026-12-08) включается любым из --include-countries, --source-medium, --by-page, --by-device,
--exclude-campaign-prefixes. Без них поведение прежнее (--out-dir лишь меняет папку).
  --include-countries "United States"   оставить только эти страны
  --source-medium "google / cpc" "chatgpt.com / cpc" other all
                                        каждое значение — отдельный сегмент; other — всё, кроме названных; all — все
  --by-page [--page-dim pagePath|landingPage]  разрез по странице события (по умолчанию) или по посадочной сеанса
  --by-device                           разрез по устройству
  --exclude-campaign-prefixes           тестовые utm (кампания и источник). Без аргумента — как в ga4_goals_dashboard.py:
                                        claude_ | envybox_ | widget_ в любом месте и test в начале; "" — не исключать
  --event-start X                       известные даты публикации тегов: event=ГГГГ-ММ-ДД ... или слово dashboard
                                        (START из ga4_goals_dashboard.py — это даты Landver, другим клиентам не подходит)
  --min-sessions N                      подробности только для страниц с N и более сеансами (по умолчанию 5)
  --out-dir, --out-name                 куда и под каким именем писать
Пишет два файла: <имя>.txt (сводка «сегмент x страница», устройства, даты измерения, действия, сверки) и
<имя>_детали.txt (блоки, секунды, FAQ, квиз, CTA, телефон по сегментам и страницам).
В таблицах число = сеансы с событием; «n/база» — событие впервые пришло позже начала периода, база = сеансы строки
с этой даты; «—» = с этой страницы событие не приходило ни от кого (не установлено или никто не сделал).
Каталог событий — GOALS из ga4_goals_dashboard.py.

Использование:
    python ga4_behavior.py --property 549802233 --client-folder Andverpersonalinjury --from 2026-10-15 --to 2026-10-19
    PYTHONUTF8=1 python ga4_behavior.py --property 549802233 --client-folder Andverpersonalinjury --from 2026-10-15 \
        --to 2026-12-07 --include-countries "United States" --source-medium "google / cpc" "chatgpt.com / cpc" other \
        --by-page --by-device --out-dir <папка задачи> --out-name 10_поведение
"""
import argparse
import datetime as dt
import os
import re
from pathlib import Path

from google.analytics.data_v1beta import BetaAnalyticsDataClient
from google.analytics.data_v1beta.types import (
    DateRange, Dimension, Filter, FilterExpression, FilterExpressionList, GetMetadataRequest, Metric, OrderBy,
    RunReportRequest,
)
from google.oauth2 import service_account

from _config import client_stats_dir

DEFAULT_KEY = r"E:\PythonProjects\RedBird\google-cloud-jobs\adwhite\func\ga4_profimet\redbird-196813-ga4.json"


def run(client, prop, d1, d2, dims, mets, exclude, event=None, limit=100):
    exprs = []
    for field, values in exclude:
        for v in values:
            exprs.append(FilterExpression(not_expression=FilterExpression(
                filter=Filter(field_name=field, string_filter=Filter.StringFilter(value=v, match_type=Filter.StringFilter.MatchType.EXACT)))))
    if event:
        exprs.append(FilterExpression(filter=Filter(field_name="eventName", string_filter=Filter.StringFilter(value=event))))
    flt = FilterExpression(and_group=FilterExpressionList(expressions=exprs)) if exprs else None
    req = RunReportRequest(
        property=f"properties/{prop}", date_ranges=[DateRange(start_date=d1, end_date=d2)],
        dimensions=[Dimension(name=d) for d in dims], metrics=[Metric(name=m) for m in mets],
        dimension_filter=flt, limit=limit,
        order_bys=[OrderBy(metric=OrderBy.MetricOrderBy(metric_name=mets[0]), desc=True)])
    resp = client.run_report(req)
    rows = []
    for r in resp.rows:
        rows.append([x.value for x in r.dimension_values] + [x.value for x in r.metric_values])
    return rows


def show(out, title, header, rows):
    out.append(f"\n== {title}")
    out.append(" | ".join(header))
    if not rows:
        out.append("(нет данных)")
    for r in rows:
        out.append(" | ".join(str(x) for x in r))


# ---------------------------------------------------------------- режим сегментов

TEST_REGEX = r"claude_|envybox_|widget_|^test"   # то же правило, что TEST_CAMP в ga4_goals_dashboard.py
NOTSET = ("(not set)", "")
KEY_ACTIONS = ["quiz_cta", "lead_form_start", "form_submit", "click_tel", "callback_request"]
# колонки сводных таблиц: (заголовок, событие, порог прокрутки)
COLS = [("10с", "stay_10s", None), ("30с", "engaged_30s", None), ("90с", "engaged_90s", None),
        ("ск25", "scroll_depth", "25"), ("ск50", "scroll_depth", "50"), ("ск75", "scroll_depth", "75"),
        ("FAQ", "faq_open", None), ("квиз старт", "quiz_start", None), ("квиз финиш", "quiz_complete", None),
        ("квиз CTA", "quiz_cta", None), ("CTA", "cta_click", None), ("lead_form_start", "lead_form_start", None),
        ("form_start", "form_start", None), ("form_submit", "form_submit", None), ("tel", "click_tel", None),
        ("callback", "callback_request", None)]
DATE_COLS = ["block_view", "block_time", "stay_10s", "scroll_depth", "faq_open", "cta_click", "quiz_start",
             "lead_form_start", "form_submit", "click_tel", "callback_request"]


def f_str(field, value, match="EXACT", case=True):
    return FilterExpression(filter=Filter(field_name=field, string_filter=Filter.StringFilter(
        value=value, match_type=getattr(Filter.StringFilter.MatchType, match), case_sensitive=case)))


def f_in(field, values):
    return FilterExpression(filter=Filter(field_name=field, in_list_filter=Filter.InListFilter(values=list(values))))


def f_not(expr):
    return FilterExpression(not_expression=expr)


def f_or(exprs):
    return FilterExpression(or_group=FilterExpressionList(expressions=exprs))


class Query:
    """Один отчёт GA4 -> {кортеж измерений: [числа]}; копит признаки порогов, «(other)», выборки и обрезки."""

    def __init__(self, client, prop, d1, d2):
        self.client, self.prop, self.d1, self.d2 = client, prop, d1, d2
        self.flags, self.count, self.tokens, self.cache = {}, 0, 0, {}

    def __call__(self, dims, mets, flt=(), d1=None):
        flt = list(flt)
        key = (tuple(dims), tuple(mets), tuple(str(x) for x in flt), d1)
        if key in self.cache:
            return self.cache[key]
        req = RunReportRequest(
            property=f"properties/{self.prop}", date_ranges=[DateRange(start_date=d1 or self.d1, end_date=self.d2)],
            dimensions=[Dimension(name=d) for d in dims], metrics=[Metric(name=m) for m in mets],
            dimension_filter=FilterExpression(and_group=FilterExpressionList(expressions=flt)) if flt else None,
            limit=100000, return_property_quota=True)
        resp = self.client.run_report(req)
        self.count += 1
        self.tokens += resp.property_quota.tokens_per_day.consumed
        problems = []
        if resp.metadata.subject_to_thresholding:
            problems.append("пороги GA4 (thresholding): часть строк скрыта")
        if resp.metadata.data_loss_from_other_row:
            problems.append("часть данных свёрнута в строку «(other)»")
        if resp.metadata.sampling_metadatas:
            problems.append("выборка (sampling)")
        if resp.row_count > len(resp.rows):
            problems.append(f"обрезано: {len(resp.rows)} строк из {resp.row_count}")
        rows = {}
        for r in resp.rows:
            k = tuple(x.value for x in r.dimension_values)
            if "(other)" in k:
                problems.append("есть строка «(other)»")
            rows[k] = [float(x.value) for x in r.metric_values]
        for pr in set(problems):
            self.flags.setdefault(pr, set()).add(" × ".join(dims) or "итог без измерений")
        self.cache[key] = rows
        return rows


def md_table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(x) for x in r) + " |" for r in rows]
    return out


def day(s):
    return f"{s[6:8]}.{s[4:6]}"


def num(x):
    return str(int(round(x)))


def wrap(items, per_line=3, indent="    "):
    if not items:
        return [indent + "нет"]
    return [indent + "; ".join(items[i:i + per_line]) for i in range(0, len(items), per_line)]


def segments_report(client, args, countries_excl, cities_excl):
    from ga4_goals_dashboard import GOALS, START   # импорт здесь: dashboard сам импортирует run из этого модуля

    q = Query(client, args.property, args.d1, args.d2)
    meta = client.get_metadata(GetMetadataRequest(name=f"properties/{args.property}/metadata"))
    have = {d.api_name for d in meta.dimensions} | {m.api_name for m in meta.metrics}
    missing = set()

    def custom(*names):
        full = [f"customEvent:{n}" for n in names]
        missing.update(n for n in full if n not in have)
        return full if all(n in have for n in full) else None

    incl = [c.strip() for c in (args.include_countries or "").split(",") if c.strip()]
    if args.exclude_campaign_prefixes is None:
        test_re, test_note = TEST_REGEX, "claude_ | envybox_ | widget_ | ^test (как в dashboard)"
    else:
        pref = [x.strip() for x in args.exclude_campaign_prefixes.split(",") if x.strip()]
        test_re = "^(" + "|".join(re.escape(x) for x in pref) + ")" if pref else ""
        test_note = "начинается с " + ", ".join(pref) if pref else "не исключались"

    base = []
    if incl:
        base.append(f_in("country", incl))
    base += [f_not(f_str("country", c)) for c in countries_excl]
    base += [f_not(f_str("city", c)) for c in cities_excl]
    no_test = list(base)
    is_test = None
    if test_re:
        parts = [f_str(f, test_re, "PARTIAL_REGEXP", False) for f in ("sessionCampaignName", "sessionSource")]
        is_test = f_or(parts)
        base += [f_not(x) for x in parts]

    listed = [v for v in (args.source_medium or []) if v not in ("all", "other")]
    segs = []
    for v in (args.source_medium or ["all"]):
        if v == "all":
            segs.append(("все источники", []))
        elif v == "other":
            segs.append(("остальные источники", [f_not(f_in("sessionSourceMedium", listed))] if listed else []))
        else:
            segs.append((v, [f_str("sessionSourceMedium", v)]))

    pdim = args.page_dim
    names = {g[0]: g[2] for g in GOALS}
    events = [g[0] for g in GOALS if g[0] != "session_start"] + ["block_time"]

    # даты, когда событие вообще приходило: весь трафик ресурса, без фильтров стран и тестов
    first, last, pfirst, plast = {}, {}, {}, {}
    # первая дата — по всей истории ресурса, иначе редкое событие занижает себе базу
    for (d, e), _ in q(["date", "eventName"], ["eventCount"], d1="2015-08-14").items():
        first[e], last[e] = min(d, first.get(e, d)), max(d, last.get(e, d))
    known = {}
    for item in args.event_start or []:
        if item == "dashboard":
            known.update(START)
        else:
            ev_name, _, date = item.partition("=")
            known[ev_name] = dt.date.fromisoformat(date).isoformat()
    for e, date in known.items():
        if e in first:   # событие, не приходившее ни разу, остаётся «—»: по дате публикации оно не подтверждено
            first[e] = min(first[e], date.replace("-", ""))
    for (d, pg, e), _ in q(["date", pdim, "eventName"], ["eventCount"]).items():
        for k in ((pg, e), (pg, "*")):
            pfirst[k], plast[k] = min(d, pfirst.get(k, d)), max(d, plast.get(k, d))

    d1_key = args.d1.replace("-", "")
    # блоки, по которым block_view хоть раз приходил (вся история, весь трафик): всего и по страницам
    viewed_any, viewed_page = set(), set()
    if "customEvent:block_name" in have:
        for (pg, b), _ in q([pdim, "customEvent:block_name"], ["eventCount"], [f_str("eventName", "block_view")],
                            d1="2015-08-14").items():
            viewed_any.add(b)
            viewed_page.add((pg, b))
    scroll_dim = custom("scroll_percent")

    def cells(flt, group):
        """Строки одного разреза: group — список измерений ([] = всего)."""
        flt = base + flt
        tot = q(group, ["sessions", "engagedSessions", "userEngagementDuration", "totalUsers"], flt)
        ev = q(group + ["eventName"], ["sessions", "eventCount", "totalUsers"], flt + [f_in("eventName", events)])
        scr = q(group + scroll_dim, ["sessions"], flt + [f_str("eventName", "scroll_depth")]) if scroll_dim else {}
        bases = {}
        for start in sorted({v for e, v in first.items() if e in events and v > d1_key}):
            iso = f"{start[:4]}-{start[4:6]}-{start[6:]}"
            bases[start] = q(group, ["sessions"], flt, d1=iso)
        return {"tot": tot, "ev": ev, "scr": scr, "bases": bases}

    def fmt_cells(c, key, page=None):
        out = []
        n_ses = c["tot"][key][0]
        for _, e, pct in COLS:
            if e not in first or (page is not None and (page, e) not in pfirst):
                out.append("—")
                continue
            if pct is None:
                n = c["ev"].get(key + (e,), [0])[0]
            elif not scroll_dim:
                out.append("нет параметра")
                continue
            else:
                n = c["scr"].get(key + (pct,), [0])[0]
            start = first[e]
            den = c["bases"][start].get(key, [0])[0] if start > d1_key else n_ses
            out.append(f"{num(n)}/{num(den)}" if den != n_ses else num(n))
        return out

    def base_cols(c, key):
        ses, eng, dur, _ = c["tot"][key]
        return [num(ses), num(eng), num(dur / ses) if ses else "—"]

    head = ["сеансы", "вовлеч.", "с вовлеч./сеанс"] + [x[0] for x in COLS]
    title = (f"GA4 {args.property} | {args.d1} → {args.d2} | страны: только {incl or 'все'}, исключены {countries_excl or '—'}; "
             f"города исключены: {cities_excl or '—'}")
    stamp = f"Снято {dt.datetime.now():%Y-%m-%d %H:%M} (локальное время машины). Только чтение."
    out = [title, stamp, f"Тестовые utm (кампания и источник): {test_note}.",
           f"Разрез страницы: {pdim}" + (" (страница, где произошло событие; сеанс с двумя страницами есть в обеих строках)"
                                         if pdim == "pagePath" else " (посадочная сеанса)"),
           "Число в колонке события = СЕАНСЫ с событием. «n/база» = событие впервые пришло позже начала периода, база = "
           "сеансы строки с этой даты (разд. «Даты измерения»). «—» = с этой страницы событие не приходило ни от кого."]

    # что отфильтровано
    cc = q(["country"], ["sessions"], [])
    top = sorted(cc.items(), key=lambda kv: -kv[1][0])
    out += ["", "== 0. Что вошло и что отброшено",
            "Страны ресурса ДО фильтров (сеансы): " + ", ".join(f"{k[0]} {num(v[0])}" for k, v in top[:8])
            + (f"; ещё {len(top) - 8} стран" if len(top) > 8 else "")]
    if is_test is not None:
        t = q(["sessionSource", "sessionCampaignName"], ["sessions"], no_test + [is_test])
        out.append("Отброшено как тесты (после фильтра стран): " + (", ".join(
            f"{k[0]} / {k[1]} {num(v[0])}" for k, v in sorted(t.items(), key=lambda kv: -kv[1][0])) if t else "0 сеансов"))
    tmpl = q(["sessionCampaignName"], ["sessions"], base + [f_str("sessionCampaignName", "{", "CONTAINS")])
    out.append(f"В выборке сеансов с неподставленным шаблоном «{{...}}» в кампании: {num(sum(v[0] for v in tmpl.values()))}")

    total = q([], ["sessions"], base).get((), [0])[0]
    seg_total, seg_data = {}, []
    for label, flt in segs:
        data = {"label": label, "flt": flt, "tot": cells(flt, [])}
        if args.by_page:
            data["page"] = cells(flt, [pdim])
        if args.by_device:
            data["dev"] = cells(flt, ["deviceCategory"])
        if args.by_page and args.by_device:
            data["pagedev"] = cells(flt, [pdim, "deviceCategory"])
        seg_total[label] = data["tot"]["tot"].get((), [0])[0]
        seg_data.append(data)
        comp = q(["sessionSourceMedium", "sessionCampaignName"], ["sessions"], base + flt)
        items = sorted(comp.items(), key=lambda kv: -kv[1][0])
        out.append(f"Сегмент «{label}»: {num(seg_total[label])} сеансов. Источник / кампания: " + ("; ".join(
            f"{k[0]} · {k[1]} {num(v[0])}" for k, v in items[:8]) or "нет")
            + (f"; ещё {len(items) - 8} сочетаний" if len(items) > 8 else ""))
        city = sorted(q(["city"], ["sessions"], base + flt).items(), key=lambda kv: -kv[1][0])
        out.append("    города (топ-6): " + (", ".join(f"{k[0]} {num(v[0])}" for k, v in city[:6]) or "нет")
                   + f"; всего городов {len(city)}")
    out.append(f"Все источники после фильтров: {num(total)} сеансов.")

    # сводка сегмент x страница
    out += ["", "== 1. Сводка «сегмент × страница»" if args.by_page else "== 1. Сводка по сегментам"]
    rows, pages_seen = [], []
    for s in seg_data:
        if () in s["tot"]["tot"]:
            rows.append([s["label"], "ВСЕ СТРАНИЦЫ"] + base_cols(s["tot"], ()) + fmt_cells(s["tot"], ()))
        else:
            rows.append([s["label"], "ВСЕ СТРАНИЦЫ", 0] + ["—"] * (len(head) - 1))
        if args.by_page:
            for key, v in sorted(s["page"]["tot"].items(), key=lambda kv: -kv[1][0]):
                if not v[0]:
                    continue
                pages_seen.append(key[0])
                rows.append([s["label"], key[0]] + base_cols(s["page"], key) + fmt_cells(s["page"], key, page=key[0]))
    out += md_table(["сегмент", "страница"] + head, rows)

    if args.by_device:
        out += ["", "== 2. Сводка «сегмент × устройство» (все страницы)"]
        rows = []
        for s in seg_data:
            for key, v in sorted(s["dev"]["tot"].items(), key=lambda kv: -kv[1][0]):
                rows.append([s["label"], key[0]] + base_cols(s["dev"], key) + fmt_cells(s["dev"], key))
        out += md_table(["сегмент", "устройство"] + head, rows)
    if args.by_page and args.by_device:
        out += ["", f"== 3. «Сегмент × страница × устройство» (страницы с {args.min_sessions}+ сеансами в сегменте)"]
        rows = []
        for s in seg_data:
            big = sorted([(k, v) for k, v in s["page"]["tot"].items() if v[0] >= args.min_sessions], key=lambda kv: -kv[1][0])
            for (pg,), _ in big:
                for key, v in sorted(s["pagedev"]["tot"].items(), key=lambda kv: -kv[1][0]):
                    if key[0] == pg and v[0]:
                        rows.append([s["label"], pg, key[1]] + base_cols(s["pagedev"], key)
                                    + fmt_cells(s["pagedev"], key, page=pg))
        out += md_table(["сегмент", "страница", "устройство"] + head, rows)

    # даты измерения
    out += ["", "== 4. Даты измерения (ВЕСЬ трафик ресурса, включая тесты): первая–последняя дата, дд.мм",
            "Первая дата = самое раннее из первого пришедшего события (вся история) и заданного --event-start; без него это не "
            "дата публикации тега. «0» раньше первой даты не означает «не дошли».",
            "Таблица по страницам — только внутри периода отчёта. Заданные даты (--event-start): "
            + ("; ".join(f"{e} {v[8:]}.{v[5:7]}" for e, v in known.items()) or "не заданы"),
            "Весь ресурс: " + "; ".join(f"{e} {day(first[e])}–{day(last[e])}" for e in events if e in first),
            "Не приходили за период ни разу: " + (", ".join(e for e in events if e not in first) or "таких нет")]
    if args.by_page:
        rows = []
        for pg in dict.fromkeys(pages_seen):
            row = [pg]
            for e in ["*"] + DATE_COLS:
                row.append(f"{day(pfirst[(pg, e)])}–{day(plast[(pg, e)])}" if (pg, e) in pfirst else "—")
            rows.append(row)
        out += md_table(["страница", "любое событие"] + DATE_COLS, rows)

    # действия поимённо по датам
    out += ["", "== 5. Действия по датам (после фильтров): " + ", ".join(KEY_ACTIONS)]
    dims = ["date", "eventName", "sessionSourceMedium", pdim, "deviceCategory", "city"]
    acts = q(dims, ["eventCount"], base + [f_in("eventName", KEY_ACTIONS)])
    items = sorted(acts.items())
    if items:
        out += md_table(["дата", "событие", "источник / канал", "страница", "устройство", "город", "событий"],
                        [[day(k[0]), k[1], k[2], k[3], k[4], k[5], num(v[0])] for k, v in items[:80]])
        if len(items) > 80:
            out.append(f"Показаны первые 80 строк из {len(items)}.")
    else:
        out.append("искал, нашёл 0")

    # детали
    det = [title, stamp, "Число «N с.» = сеансы с событием, «M соб.» = срабатывания. Блоки: увидели (block_view) | "
           "сеансы с block_time | секунд всего (block_time) | секунд на увидевший сеанс. Разрезы по параметрам — за весь период строки.",
           "У блока «—» вместо «увидели»: block_view по нему не приходил ни от кого за всю историю — это не «не дошли»; "
           "секунды такого блока разделены на сеансы с block_time (помечено *)."]
    checks = []
    spec = [("faq_open", ["faq_question"], "FAQ (вопрос)", 1),
            ("quiz_step", ["quiz_question", "quiz_answer"], "Квиз: вопрос=ответ", 4),
            ("quiz_complete", ["result_tier"], "Квиз: результат", 4),
            ("quiz_cta", ["cta_type"], "Квиз: кнопка результата", 4),
            ("cta_click", ["cta_place"], "CTA по месту", 4),
            ("click_tel", ["click_place"], "Клик по номеру по месту", 4)]

    def breakdowns(flt, group):
        flt = base + flt
        res = {}
        bn = custom("block_name")
        if bn:
            res["bv"] = q(group + bn, ["sessions", "eventCount"], flt + [f_str("eventName", "block_view")])
            sec = ["customEvent:block_seconds"] if "customEvent:block_seconds" in have else []
            if not sec:
                missing.add("customEvent:block_seconds")
            res["bt"] = q(group + bn, ["sessions"] + sec, flt + [f_str("eventName", "block_time")])
        for ev, params, _, _ in spec:
            full = custom(*params)
            if full:
                res[ev] = q(group + full, ["sessions", "eventCount"], flt + [f_str("eventName", ev)])
        return res

    def detail(cell, key, br, page=None):
        lines = []
        ses, eng, dur, users = cell["tot"][key]
        lines.append(f"  сеансы {num(ses)}, вовлечённые {num(eng)}, пользователи {num(users)}, вовлечение {num(dur)} с")
        funnel = []
        for e in events:
            if e not in first or (page is not None and (page, e) not in pfirst):
                continue
            s_n, e_n = cell["ev"].get(key + (e,), [0, 0])[:2]
            start = first[e]
            den = cell["bases"][start].get(key, [0])[0] if start > d1_key else ses
            funnel.append(f"{e} {num(s_n)}/{num(den)} ({num(e_n)} соб.)")
        lines.append("  воронка, сеансы с событием / база:")
        lines += wrap(funnel, 4)
        scr = sorted([(k[-1], v[0]) for k, v in cell["scr"].items() if k[:-1] == key])
        if scr:
            lines.append("  прокрутка, сеансы по порогам: " + ", ".join(f"{p}% {num(v)}" for p, v in scr))
        if "bv" in br:
            bv = {k[-1]: v for k, v in br["bv"].items() if k[:-1] == key}
            bt = {k[-1]: v for k, v in br["bt"].items() if k[:-1] == key}
            lines.append("  блоки (увидели: сеансы с block_view | сеансы с block_time | секунд всего | секунд на увидевший сеанс):")
            items = []
            for b in sorted(set(bv) | set(bt), key=lambda b: (-bv.get(b, [0])[0], -bt.get(b, [0])[0], b)):
                v = bv.get(b, [0])[0]
                sec = bt.get(b, [0, 0])
                timed = sec[0]
                total_s = sec[1] if len(sec) > 1 else None
                measured = b in viewed_any if page is None else (page, b) in viewed_page
                den = v if measured else timed   # без block_view делим на сеансы с block_time и помечаем *
                per = (num(total_s / den) + ("" if measured else "*")) if den and total_s is not None else "—"
                items.append(f"{b} {num(v) if measured else '—'} | {num(timed)} | "
                             f"{num(total_s) if total_s is not None else '—'} | {per}")
            lines += wrap(items, 4)
        for ev, params, label, per_line in spec:
            if ev not in br:
                continue
            got = sorted([(k[len(key):], v) for k, v in br[ev].items() if k[:len(key)] == key], key=lambda kv: (-kv[1][0], kv[0]))
            if not got:
                continue
            lines.append(f"  {label}:")
            lines += wrap([f"{'='.join(k)} {num(v[0])} с. / {num(v[1])} соб." for k, v in got], per_line)
        return lines

    for s in seg_data:
        label = s["label"]
        det += ["", f"=================== СЕГМЕНТ: {label}"]
        if () not in s["tot"]["tot"]:
            det.append("  сеансов 0")
            continue
        br = breakdowns(s["flt"], [])
        det += [f"--- {label} | ВСЕ СТРАНИЦЫ"] + detail(s["tot"], (), br)

        # сверка: сумма срабатываний по значениям параметра против счётчика события
        for br_key, ev in [("bv", "block_view")] + [(x[0], x[0]) for x in spec]:
            if br_key not in br:
                continue
            by_param = sum(v[1] for v in br[br_key].values())
            plain = s["tot"]["ev"].get((ev,), [0, 0])[1]
            unset = sum(v[1] for k, v in br[br_key].items() if any(x in NOTSET for x in k))
            if by_param != plain or unset:
                checks.append(f"{label}: {ev} — событий {num(plain)}, по значениям параметра {num(by_param)}, "
                              f"из них «(not set)» {num(unset)}")
        sum_dev = sum(v[0] for v in q(["deviceCategory"], ["sessions", "engagedSessions", "userEngagementDuration", "totalUsers"],
                                      base + s["flt"]).values())
        sum_page = sum(v[0] for v in q([pdim], ["sessions", "engagedSessions", "userEngagementDuration", "totalUsers"],
                                       base + s["flt"]).values())
        n = seg_total[label]
        checks.append(f"{label}: сеансов всего {num(n)}; сумма по устройствам {num(sum_dev)}; сумма по {pdim} {num(sum_page)}"
                      + (" (сеанс с несколькими страницами считается в каждой)" if sum_page > n and pdim == "pagePath" else "")
                      + ("; расхождение по устройствам, причина по данным не установлена" if sum_dev != n else ""))

        if args.by_page:
            brp = breakdowns(s["flt"], [pdim])
            pages = sorted(s["page"]["tot"].items(), key=lambda kv: -kv[1][0])
            for key, v in pages:
                if v[0] >= args.min_sessions:
                    det += ["", f"--- {label} | {key[0]}"] + detail(s["page"], key, brp, page=key[0])
            small = [f"{k[0]} {num(v[0])}" for k, v in pages if 0 < v[0] < args.min_sessions]
            if small:
                det += ["", f"Без подробностей (меньше {args.min_sessions} сеансов): " + ", ".join(small)]

    out += ["", "== 6. Сверки и ограничения"]
    names_seg = [s["label"] for s in seg_data if s["label"] != "все источники"]
    covers = "other" in (args.source_medium or [])
    if names_seg and covers:
        out.append(f"Сумма сегментов {num(sum(seg_total[x] for x in names_seg))} против всех источников {num(total)}.")
    out += checks
    if missing:
        out.append("Не зарегистрированы в GA4 (разрез пропущен): " + ", ".join(sorted(missing)))
    if q.flags:
        out += [f"GA4: {k} — в запросах: {'; '.join(sorted(v))}" for k, v in sorted(q.flags.items())]
    else:
        out.append("GA4 не сообщил о порогах (thresholding), строке «(other)», выборке или обрезке ни в одном запросе.")
    out.append("Параметр события попадает в разрез только с даты регистрации пользовательского определения в GA4 "
               "(раньше — «(not set)»). Время вовлечения — среднее/сумма, один долгий сеанс может задавать всю цифру.")
    out.append(f"Запросов к GA4: {q.count}, израсходовано токенов квоты: {q.tokens}.")

    out_dir = Path(args.out_dir) if args.out_dir else client_stats_dir(args.client_folder)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = args.out_name or f"ga4_behavior_segments_{args.d1}_to_{args.d2}"
    main_path, det_path = out_dir / f"{name}.txt", out_dir / f"{name}_детали.txt"
    out.insert(2, f"Подробности (блоки, секунды, FAQ, квиз, CTA, телефон): {det_path}")
    main_path.write_text("\n".join(out), encoding="utf-8")
    det_path.write_text("\n".join(det), encoding="utf-8")
    print("\n".join(out))
    print(f"\nСохранено: {main_path}\nСохранено: {det_path}")


def main():
    ap = argparse.ArgumentParser(description="Поведение на посадочной по GA4 Data API (только чтение).")
    ap.add_argument("--property", required=True)
    ap.add_argument("--client-folder", required=True)
    ap.add_argument("--from", dest="d1", required=True)
    ap.add_argument("--to", dest="d2", required=True)
    ap.add_argument("--exclude-countries", default="Spain")
    ap.add_argument("--exclude-cities", default="")
    ap.add_argument("--include-countries", help="только эти страны, через запятую (режим сегментов)")
    ap.add_argument("--source-medium", nargs="+", help='сегменты «источник / канал»; ещё other и all (режим сегментов)')
    ap.add_argument("--by-page", action="store_true", help="разрез по странице (режим сегментов)")
    ap.add_argument("--page-dim", choices=["pagePath", "landingPage"], default="pagePath",
                    help="что считать страницей: где произошло событие или посадочная сеанса")
    ap.add_argument("--by-device", action="store_true", help="разрез по устройству (режим сегментов)")
    ap.add_argument("--exclude-campaign-prefixes",
                    help='префиксы тестовых utm через запятую; не задано — правило dashboard; "" — не исключать')
    ap.add_argument("--event-start", nargs="+", metavar="EVENT=ДАТА|dashboard",
                    help="известные даты публикации тегов (режим сегментов); dashboard = START из ga4_goals_dashboard.py")
    ap.add_argument("--min-sessions", type=int, default=5, help="подробности для страниц с N+ сеансами (режим сегментов)")
    ap.add_argument("--out-dir", help="папка отчёта (по умолчанию Клиенты/<клиент>/Статистика)")
    ap.add_argument("--out-name", help="имя файла без расширения (режим сегментов)")
    args = ap.parse_args()

    key = os.environ.get("GA4_KEY_FILE", DEFAULT_KEY)
    creds = service_account.Credentials.from_service_account_file(key)
    client = BetaAnalyticsDataClient(credentials=creds)
    countries = [c.strip() for c in args.exclude_countries.split(",") if c.strip()]
    cities = [c.strip() for c in args.exclude_cities.split(",") if c.strip()]
    if (args.include_countries or args.source_medium or args.by_page or args.by_device
            or args.exclude_campaign_prefixes is not None):
        segments_report(client, args, countries, cities)
        return
    excl = [("country", countries), ("city", cities)]
    excl = [(f, v) for f, v in excl if v]
    out = [f"GA4 {args.property} | {args.d1} → {args.d2} | исключено: страны {countries or '—'}, города {cities or '—'}"]

    show(out, "1. Состав сеансов по стране и городу (БЕЗ исключений) — тестовый трафик виден здесь",
         ["страна", "город", "сеансы", "вовлечённые"],
         run(client, args.property, args.d1, args.d2, ["country", "city"], ["sessions", "engagedSessions"], [], limit=25))
    show(out, "2. Источник/канал и устройство (после исключений)",
         ["источник / канал", "устройство", "сеансы", "вовлечённые", "ср. время вовлечения, с"],
         run(client, args.property, args.d1, args.d2, ["sessionSourceMedium", "deviceCategory"],
             ["sessions", "engagedSessions", "userEngagementDuration"], excl))
    show(out, "3. События (после исключений): число событий и сеансов с событием",
         ["событие", "событий", "пользователей"],
         run(client, args.property, args.d1, args.d2, ["eventName"], ["eventCount", "totalUsers"], excl, limit=60))
    show(out, "4. Блоки: показ блока (block_view) и секунды (block_time)",
         ["блок", "block_view событий", "block_view пользователей"],
         run(client, args.property, args.d1, args.d2, ["customEvent:block_name"], ["eventCount", "totalUsers"], excl, event="block_view", limit=30))
    show(out, "4b. Секунды по блокам (block_time)",
         ["блок", "событий", "секунд всего"],
         run(client, args.property, args.d1, args.d2, ["customEvent:block_name"], ["eventCount", "customEvent:block_seconds"], excl, event="block_time", limit=30))
    show(out, "5. Клики по телефону по местам",
         ["место", "кликов", "пользователей"],
         run(client, args.property, args.d1, args.d2, ["customEvent:click_place"], ["eventCount", "totalUsers"], excl, event="click_tel"))
    show(out, "5b. Вопросы FAQ, которые открывали",
         ["вопрос", "раз", "пользователей"],
         run(client, args.property, args.d1, args.d2, ["customEvent:faq_question"], ["eventCount", "totalUsers"], excl, event="faq_open", limit=20))

    text = "\n".join(out)
    print(text)
    out_dir = Path(args.out_dir) if args.out_dir else client_stats_dir(args.client_folder)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"ga4_behavior_{args.d1}_to_{args.d2}.txt"
    Path(path).write_text(text, encoding="utf-8")
    print(f"\nСохранено: {path}")


if __name__ == "__main__":
    main()
