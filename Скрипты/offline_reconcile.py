#!/usr/bin/env python
# coding: utf-8
"""Сверка «отправлено офлайн-выгрузкой → засчитано в кабинете Google Ads». ТОЛЬКО ЧТЕНИЕ.

Зачем (2026-12-10): в Google Ads конверсий по действию меньше, чем строк в реестре отправок gads_offline_unique_calls.py.
Скрипт раскладывает разницу по частям и показывает, что осталось без объяснения. Запуск - режим основного скрипта:

    python gads_offline_unique_calls.py --customer-id 7552781705 --client-folder ProfiMet --reconcile --recover visits
    python gads_offline_unique_calls.py --customer-id 8826134558 --client-folder EkspertAgro --reconcile --streams calls,static
    ... [--date-from ГГГГ-ММ-ДД] [--date-to ГГГГ-ММ-ДД] [--fresh-hours 24] [--no-click-check]

По каждому потоку (реестр → действие):
  1. разные события реестра (по uniqueid; действующая отправка - последняя успешная строка), период - по дате звонка в поясе аккаунта
     (без --date-from/--date-to - весь реестр);
  2. отклонения Google по действующим пачкам (requestStatus:retrieve; recordIndices = номер строки пачки в реестре);
  3. повторы клика: полный идентификатор восстанавливается из Ringostat / визитов / форм / нажатий теми же функциями, что при отправке
     (в реестре только 12 знаков); у действия «одна на клик» повторы одного клика засчитываются один раз;
  4. кабинет: all_conversions_by_conversion_date действия (функция action_rows из gads_conversion_goals_audit.py);
  5. отправлено − отклонено − повторы = ожидаемо; кабинет; остаток. Остаток разбирается сопоставлением по дате и часу конверсии
     (клик с несколькими событиями может сесть на час любого из них), таблица расходящихся дней, проверка кликов в click_view.
Телефоны, имена и полные идентификаторы клика не печатаются. В кабинет, реестры и Supabase ничего не пишется.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests

import gads_offline_unique_calls as G
import offline_streams as S
from _config import client_stats_dir
from gads_conversion_goals_audit import action_line, action_rows, read_actions
from gads_offline_forms_gclid import click_lookup

SENT = "отправлено"


# ---------------------------------------------------------------- реестр и статусы пачек
def ledger_events(rows, acc_tz):
    """→ (события по uniqueid, пачки {requestId: [строки в порядке реестра]}, счётчики строк).
    Действующая отправка события - последняя по uploaded_at строка «отправлено <requestId>»."""
    batches, events, st = defaultdict(list), {}, Counter(rows=len(rows))
    for row in rows:
        parts = str(row.get("result", "")).split()
        u = row.get("uniqueid", "")
        if len(parts) != 2 or parts[0] != SENT:
            st["rows_not_sent"] += 1
            continue
        rid = parts[1]
        pos = len(batches[rid])
        batches[rid].append(row)
        prev = events.get(u)
        st["rows_repeat"] += prev is not None
        if prev is None or row["uploaded_at"] >= prev["row"]["uploaded_at"]:
            when = datetime.fromisoformat(row["call_time"]).astimezone(acc_tz)
            events[u] = {"id": u, "row": row, "rid": rid, "pos": pos, "when": when, "day": when.date(), "reject": "", "value": "",
                         "found": "нет", "campaign": row.get("utm_campaign") or "(пусто)", "uploaded": row["uploaded_at"],
                         "source": row.get("click_source") or "call", "type": row.get("click_type") or "gclid"}
    st["unique_not_sent"] = len({r.get("uniqueid", "") for r in rows} - set(events))
    return events, batches, st


def batch_status(headers, rid):
    """→ {status, errors: {причина: (число, [номера строк])}, warnings: {...}, records} или {status: 'недоступен (…)'}."""
    r = requests.get(G.DM_STATUS_URL, headers=headers, params={"requestId": rid}, timeout=60)
    out = {"status": f"недоступен (HTTP {r.status_code})", "errors": {}, "warnings": {}, "records": None}
    if r.status_code != 200:
        return out
    for d in r.json().get("requestStatusPerDestination", []):
        out["status"] = d.get("requestStatus", "?")
        out["records"] = int(d.get("eventsIngestionStatus", {}).get("recordCount", 0)) or None
        for e in d.get("errorInfo", {}).get("errorCounts", []):
            out["errors"][e.get("reason", "?").replace("PROCESSING_ERROR_REASON_", "")] = (
                int(e.get("recordCount", 0)), [int(i) for i in e.get("recordIndices", [])])
        for e in d.get("warningInfo", {}).get("warningCounts", []):
            out["warnings"][e.get("reason", "?").replace("PROCESSING_WARNING_REASON_", "")] = int(e.get("recordCount", 0))
    return out


def apply_statuses(events, batches, statuses):
    """Помечает у событий причину отклонения. → (строки таблицы пачек, отклонений без номера строки в действующих пачках)."""
    table, unplaced = [], Counter()
    for rid, rows in sorted(batches.items(), key=lambda kv: kv[1][0]["uploaded_at"]):
        st = statuses[rid]
        active = {e["pos"]: e for e in events.values() if e["rid"] == rid}
        aligned = st["records"] in (None, len(rows))
        for reason, (n, idx) in st["errors"].items():
            if aligned and len(idx) == n and all(i < len(rows) for i in idx):
                for i in idx:
                    if i in active:
                        active[i]["reject"] = reason
            elif active and len(active) == len(rows) and n == len(rows):
                for e in active.values():
                    e["reject"] = reason
            elif active:
                unplaced[reason] += min(n, len(active))
        if st["status"] == "FAILED" and not st["errors"]:
            for e in active.values():
                e["reject"] = "FAILED"
        if st["status"] == "PROCESSING":
            for e in active.values():
                e["pending"] = True
        table.append({"отправлена": rows[0]["uploaded_at"], "строк": len(rows), "действующих": len(active), "статус": st["status"],
                      "ошибки (вся пачка)": ", ".join(f"{k} {v[0]}" for k, v in st["errors"].items()),
                      "отклонено из действующих": sum(bool(e["reject"]) for e in active.values()),
                      "предупреждения": ", ".join(f"{k} {v}" for k, v in st["warnings"].items())})
    return table, unplaced


# ---------------------------------------------------------------- полный идентификатор клика
def recovery_data(a, cfg, m_r, m_s, all_events):
    """Те же таблицы, что при отправке: звонки Ringostat (и формы), источники визитов/форм, пары нажатий статики.
    → ({uniqueid: однострочный DataFrame}, src)."""
    first = min(e["day"] for e in all_events) - timedelta(days=1)
    today = datetime.now(G.TZ).date()
    df = G.fetch_calls(cfg["ringostat"]["auth_key"], first.isoformat(), today.isoformat())
    frames = {u: g for u, g in df.groupby("uniqueid")}
    print(f"звонков Ringostat за {first} … {today}: {len(df)}")
    if any(e["source"] == "row" for e in all_events):
        rows = G.sb_rows(cfg["supabase"], cfg["supabase"]["table"], (first - timedelta(days=1)).isoformat())
        forms, _ = S.form_events(rows, m_s, G.TZ)
        frames.update({u: g for u, g in forms.groupby("uniqueid")})
    need = sorted(({e["source"] for e in all_events} | set(a.recover)) & {"visits", "forms"})
    src = {"visits": {}, "forms": {}, "visits_start": None}
    if need:
        src = G.load_sources(cfg, need, first, a.visits_table or G.sibling_table(cfg, "visits"))
    if any(e["source"] == "tap" for e in all_events):
        table = a.tel_clicks_table or G.sibling_table(cfg, "tel_clicks")
        raw = pd.DataFrame(G.sb_rows(cfg["supabase"], table))
        if len(raw):
            # serial_min заведомо большой, ad_ids пустой: нужен идентификатор уже отправленной пары, а не повторный отбор
            pairs = S.static_pairs(raw, cfg["ringostat"]["auth_key"], first.isoformat(), today.isoformat(), a.tz, set(), set(),
                                   first, today, 10 ** 9, a.pair_campaign, a.static_numbers)
            src["tap"] = pairs["clicks"]
    return frames, src


def recover_values(events, frames, src):
    st = Counter()
    for e in events.values():
        frame = frames.get(e["id"])
        values = set()
        if frame is not None:
            values, _ = G.sent_click_values([{**e["row"], "gclid_prefix": ""}], frame, src)   # префикс сверяется здесь же ниже
        value = next(iter(values), "")
        if not value:
            e["found"] = "нет"
            st["не восстановлен" + ("" if frame is not None else " (события нет в источнике)")] += 1
        elif not value.startswith(e["row"].get("gclid_prefix", "")):
            e["found"] = "префикс другой"
            st["восстановлен, но префикс не совпал с реестром"] += 1
        else:
            e["found"], e["value"] = "да", value
            st["восстановлен, префикс совпал"] += 1
    return st


def mark_repeats(events, one_per_click):
    """Группы событий по клику (только принятые Google). У «одна на клик» засчитывается одно, в расчёт по дням - самое раннее.
    → список групп [события по времени]; у не засчитываемых e['repeat']=True."""
    groups = defaultdict(list)
    for e in events.values():
        e["repeat"] = False
        if not e["reject"]:
            groups[(e["type"], e["value"]) if one_per_click and e["value"] else ("id", e["id"])].append(e)
    out = []
    for g in groups.values():
        g.sort(key=lambda e: (e["when"], e["uploaded"]))
        for e in g[1:]:
            e["repeat"] = True
        out.append(g)
    return out


# ---------------------------------------------------------------- сопоставление по часу конверсии
def match_hours(units, capacity):
    """Каждой группе клика - один засчитанный в кабинете час (дата, час) из часов её событий (поиск увеличивающих путей).
    → (номера групп без пары, остаток кабинета {час: сколько не разобрано})."""
    holders = defaultdict(list)

    def place(i, seen):
        for e in units[i]:
            cell = (e["day"], e["when"].hour)
            if cell in seen or cell not in capacity:
                continue
            seen.add(cell)
            if len(holders[cell]) < capacity[cell]:
                holders[cell].append(i)
                return True
            for k, j in enumerate(holders[cell]):
                if place(j, seen):
                    holders[cell][k] = i
                    return True
        return False

    lost = [i for i in range(len(units)) if not place(i, set())]
    left = {cell: n - len(holders[cell]) for cell, n in capacity.items() if n > len(holders[cell])}
    return lost, left


def week(stamp):
    d = date.fromisoformat(str(stamp)[:10])
    return (d - timedelta(days=d.weekday())).isoformat()


def counts(values):
    return ", ".join(f"{k} {v}" for k, v in sorted(Counter(values).items())) or "-"


def show(title, rows):
    print(f"\n{title}")
    print(pd.DataFrame(rows).to_string(index=False) if rows else "  (пусто)")


def breakdown(title, lost_events, base_events):
    """Остаток по разрезам: сколько без пары из скольких засчитываемых."""
    cuts = (("неделя отправки (понедельник)", lambda e: week(e["uploaded"])), ("отправка (пачка)", lambda e: e["uploaded"][:16]),
            ("месяц звонка", lambda e: e["day"].strftime("%Y-%m")), ("источник идентификатора", lambda e: f"{e['source']}:{e['type']}"),
            ("клик в click_view", lambda e: e.get("click_state", "не проверялся")), ("utm_campaign", lambda e: e["campaign"]))
    print(f"\n{title}")
    for name, key in cuts:
        total, lost = Counter(map(key, base_events)), Counter(map(key, lost_events))
        print(f"  {name}: " + "; ".join(f"{k}: {lost.get(k, 0)} из {total[k]}" for k in sorted(total) if lost.get(k)))


# ---------------------------------------------------------------- click_view
def check_clicks(ga, cid, events, today):
    """Помечает каждое событие: найден ли клик этого аккаунта в click_view (доступны только последние 90 дней)."""
    floor = today - timedelta(days=89)
    ids = {e["value"] for e in events if e["value"] and e["type"] == "gclid"}
    found, errors, days = click_lookup(ga, cid, ids, floor, today) if ids else ({}, [], 0)
    for e in events:
        c = found.get(e["value"])
        e["click"] = c
        if not e["value"]:
            e["click_state"] = "id не восстановлен"
        elif e["type"] != "gclid":
            e["click_state"] = "braid не проверяется"
        elif c:
            e["click_state"] = "найден"
        else:
            e["click_state"] = "не найден, звонок в окне 90 дн." if e["day"] >= floor else "не найден, звонок старше 90 дн."
    return found, errors, days, floor, ids


# ---------------------------------------------------------------- поток
def stream_report(client, q, ga, cid, a, stream, data, actions, d_from, d_to, now, today):
    events, batches, ledger_st, statuses = data["events"], data["batches"], data["st"], data["statuses"]
    name = a.action_names[stream]
    action = next((x for x in actions.values() if x["name"] == name), None)
    print(f"\n\n################ ПОТОК {stream} → действие «{name}», реестр {data['path'].name}")
    if not events:
        print("в реестре нет отправленных строк - сверять нечего")
        return
    if action:
        print("действие: " + action_line(action))
    else:
        print("ДЕЙСТВИЯ с таким именем среди не удалённых нет: кабинет не читается")
    one = not action or action["counting"] == "ONE_PER_CLICK"

    table, unplaced = apply_statuses(events, batches, statuses)
    show("Пачки реестра (статус - requestStatus:retrieve сейчас; «действующих» = события, у которых это последняя отправка):", table)

    found = recover_values(events, data["frames"], data["src"])
    units = mark_repeats(events, one)
    inside = [e for e in events.values() if d_from <= e["day"] <= d_to]
    rejected = [e for e in inside if e["reject"]]
    repeats = [e for e in inside if e["repeat"]]
    expected = [e for e in inside if not e["reject"] and not e["repeat"]]
    n_expected = len(expected) - sum(unplaced.values())

    repeat_groups = [g for g in units if any(e["repeat"] and d_from <= e["day"] <= d_to for e in g)]

    def numbers(group):
        return {str(data["frames"][e["id"]].iloc[0].caller)[-9:] for e in group if e["id"] in data["frames"]}

    clicks = None
    if not a.no_click_check:
        clicks = check_clicks(ga, cid, inside, today)

    cab, total_customer = [], None
    if action:
        rn = action["resource_name"]
        lo = min(min(e["day"] for e in events.values()), d_from) - timedelta(days=100)
        cab = action_rows(q, rn, lo.isoformat(), today.isoformat(), hourly=True)
        total_customer = sum(r.metrics.all_conversions_by_conversion_date for r in q(
            "SELECT segments.conversion_action, metrics.all_conversions_by_conversion_date FROM customer "
            f"WHERE segments.date BETWEEN '{d_from}' AND '{d_to}' AND segments.conversion_action = '{rn}'"))
    capacity, by_day, outside = defaultdict(float), defaultdict(float), 0.0
    for r in cab:
        day = date.fromisoformat(r["date"])
        if d_from <= day <= d_to:
            capacity[(day, r["hour"])] += r["by_conv_date"]
            by_day[day] += r["by_conv_date"]
        else:
            outside += r["by_conv_date"]
    cabinet = sum(by_day.values())
    fractional = [v for v in capacity.values() if abs(v - round(v)) > 1e-6]
    capacity = {k: int(round(v)) for k, v in capacity.items() if round(v)}

    fresh_from = (now - timedelta(hours=a.fresh_hours)).strftime("%Y-%m-%d %H:%M:%S")
    print(f"\nИдентификаторы клика по всем событиям реестра ({len(events)}): " + counts_text(found))
    print(f"\n=== РАЗЛОЖЕНИЕ, поток {stream}, звонки {d_from} … {d_to} (дата звонка в поясе аккаунта), запуск {now:%Y-%m-%d %H:%M}")
    print(f"  строк реестра всего {ledger_st['rows']} (повторных строк переотправки {ledger_st['rows_repeat']}, без «отправлено» "
          f"{ledger_st['rows_not_sent']}, событий только с отказом формата {ledger_st['unique_not_sent']})")
    print(f"  1. отправлено разных событий в периоде:            {len(inside)}")
    print(f"  2. отклонено Google (действующие пачки):          −{len(rejected) + sum(unplaced.values())}  "
          f"({counts(e['reject'] for e in rejected)}" + (f"; без номера строки: {dict(unplaced)}" if unplaced else "") + ")")
    print(f"  3. повторы клика (действие «{'одна на клик' if one else 'каждая'}»):       −{len(repeats)}  "
          f"(клики с несколькими событиями: {len(repeat_groups)})")
    print(f"     событий без восстановленного идентификатора или с другим префиксом (повтор у них не виден): {sum(not e['value'] for e in inside)}")
    if repeats:
        print(f"     повторы: источник id - {counts(e['source'] for e in repeats)}; месяц звонка - {counts(e['day'].strftime('%Y-%m') for e in repeats)}")
        print("     повторы по правилу отбора из реестра: "
              + counts(e["row"].get("unique_rule") or "не записано (отправки до колонки unique_rule)" for e in repeats))
        print(f"     клики с повторами: все события с одного номера - {sum(len(numbers(g)) == 1 for g in repeat_groups)}, "
              f"с разных номеров - {sum(len(numbers(g)) > 1 for g in repeat_groups)}; дней от первого до последнего события, максимум "
              f"{max((g[-1]['day'] - g[0]['day']).days for g in repeat_groups)}")
    if rejected:
        print(f"     отклонённые: звонки {min(e['day'] for e in rejected)} … {max(e['day'] for e in rejected)}; по отправке - "
              f"{counts(e['uploaded'][:10] for e in rejected)}; источник id - {counts(e['source'] for e in rejected)}")
    print(f"  4. ОЖИДАЕМО:                                       {n_expected}")
    if not action:
        return
    print(f"  5. КАБИНЕТ (all_conversions_by_conversion_date):   {round(cabinet, 2)}  (контроль FROM customer: {round(total_customer, 2)}; "
          f"вне периода: {round(outside, 2)}; часов с дробным числом: {len(fractional)}"
          + (f" (значения {', '.join(f'{v:.6f}' for v in fractional[:5])})" if fractional else "") + ")")
    print(f"  6. НЕОБЪЯСНЁННЫЙ остаток (ожидаемо − кабинет):     {round(n_expected - cabinet, 2)}")
    print(f"     среди ожидаемых отправлено за последние {a.fresh_hours} ч (с {fresh_from}): {sum(e['uploaded'] >= fresh_from for e in expected)}; "
          f"в пачках со статусом PROCESSING: {sum(bool(e.get('pending')) for e in expected)}")

    # по часу конверсии
    period_units = [g for g in units if any(d_from <= e["day"] <= d_to and not e["repeat"] for e in g)]
    lost_i, left = match_hours(period_units, capacity)
    lost = [period_units[i][0] for i in lost_i]
    print(f"\n=== СОПОСТАВЛЕНИЕ по дате и часу конверсии: ожидаемых {len(period_units)}, нашли пару {len(period_units) - len(lost)}, "
          f"без пары в кабинете {len(lost)}, конверсий кабинета без пары в реестре {sum(left.values())}")
    show("Ожидаемые без конверсии в кабинете (час - пояс аккаунта):", [
        {"звонок": f"{e['day']} {e['when']:%H}ч", "uniqueid": e["id"], "отправлено": e["uploaded"][:16], "источник id": f"{e['source']}:{e['type']}",
         "событий на клик": len(period_units[i]), "utm_campaign": e["campaign"], "click_view": e.get("click_state", "-"),
         "клик": str(e["click"]["date"]) if e.get("click") else "-", "дней клик→звонок": (e["day"] - e["click"]["date"]).days if e.get("click") else "-",
         "отправлено недавно": "да" if e["uploaded"] >= fresh_from else ""}
        for i, e in sorted(zip(lost_i, lost), key=lambda x: x[1]["when"])])
    campaigns = defaultdict(list)
    for r in cab:
        if r["by_conv_date"]:
            campaigns[(date.fromisoformat(r["date"]), r["hour"])].append(r["campaign"])
    all_hours = defaultdict(list)
    for e in events.values():
        all_hours[(e["day"], e["when"].hour)].append("отклонён " + e["reject"] if e["reject"] else "повтор клика" if e["repeat"] else "ожидаемый")
    show("Конверсии кабинета без пары в реестре:", [
        {"дата": str(d), "час": h, "сколько": n, "кампании часа в кабинете": counts(campaigns[(d, h)]),
         "события реестра в этот час": counts(all_hours.get((d, h), []))} for (d, h), n in sorted(left.items())])
    shifted = [(c, e) for e in lost for c in left
               if abs((datetime(c[0].year, c[0].month, c[0].day, c[1]) - datetime(e["day"].year, e["day"].month, e["day"].day, e["when"].hour)).total_seconds()) <= 86400]
    print(f"\nсдвиг времени: пар «событие без конверсии ↔ конверсия без события» в пределах ±24 ч: {len(shifted)}")
    if lost:
        breakdown("Остаток по разрезам («без пары из всех ожидаемых группы»; группы без остатка не печатаются):", lost,
                  [g[0] for g in period_units])

    # таблица по дням
    days = sorted(set(by_day) | {e["day"] for e in inside})
    diff_rows = []
    for d in days:
        ev = [e for e in inside if e["day"] == d]
        n_exp = sum(not e["reject"] and not e["repeat"] for e in ev)
        if n_exp != round(by_day.get(d, 0)):
            diff_rows.append({"дата": str(d), "отправлено": len(ev), "отклонено": sum(bool(e["reject"]) for e in ev),
                              "повтор клика": sum(e["repeat"] for e in ev), "ожидаемо": n_exp, "кабинет": round(by_day.get(d, 0), 2),
                              "разница": round(n_exp - by_day.get(d, 0), 2), "недели отправки": counts(week(e["uploaded"])[5:] for e in ev),
                              "источник id": counts(f"{e['source']}:{e['type']}" for e in ev)})
    show(f"Дни, где ожидаемо ≠ кабинет: {len(diff_rows)} из {len(days)} (разница > 0 - в кабинете меньше)", diff_rows)

    if clicks:
        found_c, errors, n_days, floor, ids = clicks
        print(f"\n=== click_view: разных gclid событий периода {len(ids)}, найдено в аккаунте {len(found_c)}; просмотрено дней {n_days} "
              f"(не раньше {floor}); ошибок запросов {len(errors)}")
        print("  события периода по состоянию клика: " + counts(e["click_state"] for e in inside))
        print("  из них отклонённые Google: " + counts(e["click_state"] for e in inside if e["reject"]))
        print(f"  значений целиком в нижнем регистре (искажение, П-078): {sum(v == v.lower() for v in ids)}")
        print(f"  клик позже звонка (по датам): {sum(bool(e['click']) and e['click']['date'] > e['day'] for e in inside)}")
        accepted = {e["value"] for e in events.values() if e["value"] and not e["reject"]}
        by_click = sum(r["all"] for r in cab if date.fromisoformat(r["date"]) >= floor)
        n_clicks = len({v for v in found_c if v in accepted})
        print(f"  контроль по дате КЛИКА с {floor}: конверсий действия в кабинете {round(by_click, 2)}, "
              f"найденных кликов с принятым событием {n_clicks} (только события периода; разница {round(n_clicks - by_click, 2)})")


def counts_text(counter):
    return ", ".join(f"{k}: {v}" for k, v in counter.items()) or "-"


def run(client, ga, cid, a):
    """Точка входа из gads_offline_unique_calls.py --reconcile."""
    G.TZ = ZoneInfo(a.tz)   # при запуске основного файла как __main__ это отдельный экземпляр модуля
    m_r, m_s, cfg = G.client_context(a.client_folder, cid, a.monitoring_config)

    def q(s):
        return list(ga.search(customer_id=cid, query=s))

    acc_tz_name = q("SELECT customer.time_zone FROM customer")[0].customer.time_zone
    acc_tz = ZoneInfo(acc_tz_name)
    now = datetime.now(G.TZ)
    today = datetime.now(acc_tz).date()
    print(f"СВЕРКА офлайн-отправок с кабинетом (только чтение): аккаунт {cid}, клиент {a.client_folder}, пояс аккаунта {acc_tz_name}, "
          f"потоки {','.join(a.streams)}, {now:%Y-%m-%d %H:%M}")
    stats = client_stats_dir(a.client_folder)
    data = {}
    for s in a.streams:
        path = stats / G.STREAM_DEFAULTS[s]["ledger"]
        events, batches, st = ledger_events(G.read_ledger(path), acc_tz)
        data[s] = {"path": path, "events": events, "batches": batches, "st": st}
    all_events = [e for d in data.values() for e in d["events"].values()]
    if not all_events:
        print("в реестрах выбранных потоков нет отправленных строк")
        return
    frames, src = recovery_data(a, cfg, m_r, m_s, all_events)
    headers = G.dm_headers()
    d_from = date.fromisoformat(a.date_from) if a.date_from else min(e["day"] for e in all_events)
    d_to = date.fromisoformat(a.date_to) if a.date_to else today
    actions = read_actions(client, q)
    for s in a.streams:
        d = data[s]
        d.update(frames=frames, src=src, statuses={rid: batch_status(headers, rid) for rid in d["batches"]})
        stream_report(client, q, ga, cid, a, s, d, actions, d_from, d_to, now, today)
    print("\nНИЧЕГО не записано (только чтение).")
