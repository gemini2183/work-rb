#!/usr/bin/env python
# coding: utf-8
"""GA4 Data API: события, разрезанные по пользовательскому измерению области «событие» (ТОЛЬКО ЧТЕНИЕ).

Зачем: параметр события (например, `situation` у `situation_select`) виден в отчётах только после регистрации как
пользовательское измерение (скрипт `ga4_custom_definitions.py`); этот скрипт показывает, сколько событий пришло с каждым
значением параметра по дням. В API измерение называется `customEvent:<имя параметра>`.

Что делает: отчёт по дням (`date`) x значение параметра x `eventCount`, с необязательными фильтрами по названиям событий
и по подстроке `pagePath`. Значения без параметра GA4 отдаёт как «(not set)» — строка остаётся в выводе отдельно.
Если измерение не зарегистрировано или API вернул ошибку: сообщение и список зарегистрированных измерений ресурса
(`customEvent:*`, из метаданных Data API).
Realtime-режим с разрезом по пользовательскому параметру Data API не поддерживает (в realtime нет `customEvent:`-измерений
для произвольных параметров), поэтому режима --realtime здесь нет.

Режим: только чтение (run_report и get_metadata). Ключ: GA4_KEY_FILE или путь по умолчанию как в ga4_realtime_events.py.
Даты считаются в поясе ресурса (Landver 549802233 — America/Los_Angeles). Данные в измерении идут только с момента его
регистрации, за более ранние дни будет 0 строк или (not set).

Пример:
    python ga4_event_param_report.py --property 549802233 --events situation_select --param situation --from 2026-12-17 --to 2026-12-18
    python ga4_event_param_report.py --property <id> --events a b --param <имя> --from 2026-12-01 --to 2026-12-18 --page-contains abogado

Дата создания: 2026-12-18.
"""
import argparse
import os
import sys

from google.analytics.data_v1beta import BetaAnalyticsDataClient
from google.analytics.data_v1beta.types import (
    DateRange, Dimension, Filter, FilterExpression, FilterExpressionList, GetMetadataRequest, Metric,
    OrderBy, RunReportRequest,
)
from google.oauth2 import service_account

DEFAULT_KEY = r"E:\PythonProjects\RedBird\google-cloud-jobs\adwhite\func\ga4_profimet\redbird-196813-ga4.json"


def registered_dims(client, prop):
    md = client.get_metadata(GetMetadataRequest(name=f"{prop}/metadata"))
    return [(d.api_name, d.ui_name) for d in md.dimensions if d.api_name.startswith("customEvent:")]


def main():
    ap = argparse.ArgumentParser(description="GA4: события по значению пользовательского параметра (только чтение)")
    ap.add_argument("--property", required=True, help="числовой id ресурса GA4")
    ap.add_argument("--from", dest="d1", help="начало, ГГГГ-ММ-ДД")
    ap.add_argument("--to", dest="d2", help="конец, ГГГГ-ММ-ДД")
    ap.add_argument("--events", nargs="*", default=[], help="названия событий (пусто = все)")
    ap.add_argument("--param", help="имя параметра события (в API customEvent:<имя>)")
    ap.add_argument("--page-contains", default="", help="подстрока pagePath (необязательно)")
    ap.add_argument("--realtime", action="store_true", help="не поддерживается: сообщит и выйдет")
    ap.add_argument("--list-dims", action="store_true", help="только вывести зарегистрированные customEvent:-измерения")
    a = ap.parse_args()

    if a.realtime:
        raise SystemExit("Realtime-режим с разрезом по пользовательскому параметру Data API не поддерживает. "
                         "Используйте дневной режим (--from/--to) или ga4_realtime_events.py без разреза.")

    key = os.environ.get("GA4_KEY_FILE", DEFAULT_KEY)
    client = BetaAnalyticsDataClient(credentials=service_account.Credentials.from_service_account_file(key))
    prop = f"properties/{a.property}"

    def show_dims():
        try:
            dims = registered_dims(client, prop)
        except Exception as e:  # noqa: BLE001
            print(f"Не удалось получить список измерений: {str(e)[:300]}")
            return
        print(f"Зарегистрированные измерения области «событие» (customEvent:*): {len(dims)}")
        for api, ui in dims:
            print(f"  {api} | {ui}")

    if a.list_dims:
        show_dims()
        return
    if not (a.param and a.d1 and a.d2):
        raise SystemExit("нужны --param, --from и --to (или --list-dims)")

    dim_name = f"customEvent:{a.param}"
    filters = []
    if a.events:
        filters.append(FilterExpression(filter=Filter(
            field_name="eventName", in_list_filter=Filter.InListFilter(values=a.events))))
    if a.page_contains:
        filters.append(FilterExpression(filter=Filter(
            field_name="pagePath",
            string_filter=Filter.StringFilter(match_type=Filter.StringFilter.MatchType.CONTAINS, value=a.page_contains))))
    req = RunReportRequest(
        property=prop, date_ranges=[DateRange(start_date=a.d1, end_date=a.d2)],
        dimensions=[Dimension(name="date"), Dimension(name=dim_name)],
        metrics=[Metric(name="eventCount")], limit=10000,
        order_bys=[OrderBy(dimension=OrderBy.DimensionOrderBy(dimension_name="date"))])
    if len(filters) == 1:
        req.dimension_filter = filters[0]
    elif filters:
        req.dimension_filter = FilterExpression(and_group=FilterExpressionList(expressions=filters))

    try:
        r = client.run_report(req)
    except Exception as e:  # noqa: BLE001
        print(f"Ошибка GA4 Data API для измерения {dim_name}: {str(e)[:500]}", file=sys.stderr)
        print("Возможно, измерение не зарегистрировано (регистрация: ga4_custom_definitions.py --dim <имя> \"Название\").")
        show_dims()
        raise SystemExit(1)

    print(f"Ресурс {a.property}, {a.d1}..{a.d2}, события: {', '.join(a.events) or 'все'}, "
          f"параметр: {a.param}" + (f", pagePath содержит «{a.page_contains}»" if a.page_contains else ""))
    print("дата | значение параметра | событий")
    n_set = n_notset = 0
    for row in r.rows:
        d, v = (x.value for x in row.dimension_values)
        c = int(row.metric_values[0].value)
        if v == "(not set)":
            n_notset += c
        else:
            n_set += c
        print(f"{d} | {v} | {c}")
    print(f"строк: {len(r.rows)}; событий со значением: {n_set}; (not set): {n_notset}")
    if not r.rows:
        print("Строк нет. Если измерение зарегистрировано недавно, данные идут только после регистрации.")
        show_dims()


if __name__ == "__main__":
    main()
