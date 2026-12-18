#!/usr/bin/env python
# coding: utf-8
"""Какие действия считаются конверсией у кампании Google Ads и откуда они приходят. ТОЛЬКО ЧТЕНИЕ.

Зачем (Landver, 2026-10-24 и 26): перед подключением новой страницы нужно знать, какие цели основные, считаются ли они в колонке
«Конверсии», нет ли двойного счёта формы (тег на сайте + импорт события из GA4) и что реально засчитано за месяц.
Раньше это делалось разовыми запросами (Хроника 24.10).
2026-12-03 (бриф Б4, ProfiMet): добавлены origin/окно/ценность/атрибуция действий, пользовательские цели аккаунта (custom_conversion_goal)
с составом и кампаниями, по кампании - стратегия и целевая цена, пользовательская цель, расчёт «по каким действиям идут ставки»,
режим всех кампаний и разрез по выбранным действиям (по кампаниям и по датам - видно, обработаны ли загруженные офлайн-конверсии).

Печатает: конверсионные действия (id, статус, тип, категория, origin, основное ли, входит ли в колонку «Конверсии», счёт, окно, ценность,
атрибуция, для GA4 — имя события, для WEBPAGE — send_to из сниппета), цели аккаунта, пользовательские цели; по каждой кампании - стратегия
и цель по CPA, уровень настройки целей, пользовательскую цель, цели кампании (category/origin/biddable), конверсии по действиям за период.
Теги сайта сверять отдельно: `gtm_read_container.py --find "<имя>"` (есть ли в контейнере тег с этим send_to; без него WEBPAGE-цель
на Tilda не срабатывает).

    python gads_conversion_goals_audit.py --customer-id 213-621-6123                                   # только аккаунт
    python gads_conversion_goals_audit.py --customer-id 213-621-6123 --campaign-id 24331208797 [ID ...] [--days 30 | --date-from … --date-to …]
    python gads_conversion_goals_audit.py --customer-id 213-621-6123 --all-campaigns [--enabled-only]
    python gads_conversion_goals_audit.py --customer-id 213-621-6123 --action-ids 111 222              # разрез по действиям

Период по умолчанию - 30 дней (--days) по сегодня включительно (сегодняшний день неполный).

Режим `--call-setup` (2026-12-03, кампания не нужна): звонки из объявлений - учёт звонков аккаунта (номер переадресации Google),
звонковые действия с порогом длительности и признаком «основное», звонковые ассеты (call reporting) и их привязки, звонки call_view
за период. Номера печатаются только последними 4 цифрами.

    python gads_conversion_goals_audit.py --customer-id 7552781705 --call-setup [--date-from 2026-11-01 --date-to 2026-11-30]
"""
import argparse
import io
import re
import sys
from datetime import date, timedelta

from google.ads.googleads.client import GoogleAdsClient

from gads_campaign_summary import enum_name
from gads_stats import GOOGLE_ADS_YAML


def call_setup(c, q, d_from, d_to):
    cs = q("SELECT customer.call_reporting_setting.call_reporting_enabled, customer.call_reporting_setting.call_conversion_reporting_enabled, "
           "customer.call_reporting_setting.call_conversion_action FROM customer")[0].customer.call_reporting_setting
    print("== Учёт звонков аккаунта (call reporting)")
    print(f"  номер переадресации / учёт звонков включён: {cs.call_reporting_enabled}; конверсии по звонкам: {cs.call_conversion_reporting_enabled}; "
          f"действие аккаунта: {cs.call_conversion_action or '(не задано)'}")

    print("\n== Звонковые конверсионные действия (не удалённые)")
    thresholds = {}
    fields = ("SELECT conversion_action.id, conversion_action.resource_name, conversion_action.name, conversion_action.type, conversion_action.category, "
              "conversion_action.status, conversion_action.primary_for_goal, conversion_action.include_in_conversions_metric, "
              "conversion_action.counting_type, conversion_action.phone_call_duration_seconds, conversion_action.click_through_lookback_window_days, "
              "conversion_action.owner_customer FROM conversion_action")
    actions = [r.conversion_action for r in q(fields + " WHERE conversion_action.status != 'REMOVED'")]
    # действия, на которые ссылаются настройки звонков (могут быть системными или удалёнными и не попасть в общий список)
    refs = {cs.call_conversion_action} | {r.asset.call_asset.call_conversion_action for r in
                                          q("SELECT asset.call_asset.call_conversion_action FROM asset WHERE asset.type = 'CALL'")}
    referenced = {x for x in refs if x} - {x.resource_name for x in actions}
    for name in sorted(referenced):
        found = q(fields + f" WHERE conversion_action.resource_name = '{name}'")
        if found:
            actions.append(found[0].conversion_action)
        else:
            print(f"  {name}: настройки ссылаются на это действие, но запросом conversion_action оно не отдаётся")
    for x in actions:
        kind, category = enum_name(c, "ConversionActionTypeEnum", x.type_), enum_name(c, "ConversionActionCategoryEnum", x.category)
        if "CALL" not in kind and category != "PHONE_CALL_LEAD" and x.resource_name not in refs:
            continue
        if kind == "AD_CALL":
            thresholds[f"{x.id} «{x.name}»"] = x.phone_call_duration_seconds
        print(f"  {x.id} {x.name} | {kind} | {category} | {enum_name(c, 'ConversionActionStatusEnum', x.status)} | "
              f"{'основное' if x.primary_for_goal else 'второстепенное'} (primary_for_goal={x.primary_for_goal}) | "
              f"в «Конверсиях»: {'да' if x.include_in_conversions_metric else 'НЕТ'} | счёт {enum_name(c, 'ConversionActionCountingTypeEnum', x.counting_type)} | "
              f"phone_call_duration_seconds={x.phone_call_duration_seconds} | окно {x.click_through_lookback_window_days} дн.")

    print("\n== Звонковые ассеты")
    assets = {}
    for r in q("SELECT asset.id, asset.call_asset.phone_number, asset.call_asset.country_code, asset.call_asset.call_conversion_reporting_state, "
               "asset.call_asset.call_conversion_action FROM asset WHERE asset.type = 'CALL'"):
        x = r.asset.call_asset
        assets[r.asset.id] = (f"…{x.phone_number[-4:]} ({x.country_code})",
                              enum_name(c, "CallConversionReportingStateEnum", x.call_conversion_reporting_state), x.call_conversion_action)
    links = {}
    for level, extra in (("customer_asset", ""), ("campaign_asset", ", campaign.name, campaign.status"),
                         ("ad_group_asset", ", campaign.name, campaign.status")):
        for r in q(f"SELECT {level}.status, asset.id{extra} FROM {level} WHERE {level}.field_type = 'CALL' AND {level}.status != 'REMOVED'"):
            link = getattr(r, level)
            where = level if not extra else f"{level}: {r.campaign.name} ({enum_name(c, 'CampaignStatusEnum', r.campaign.status)})"
            links.setdefault(r.asset.id, []).append(f"{where} [{enum_name(c, 'AssetLinkStatusEnum', link.status)}]")
    for aid, (phone, state, action) in assets.items():
        print(f"  ассет {aid} номер {phone} | call_conversion_reporting_state={state} | своё действие: {action or '(нет)'} | привязок: {len(links.get(aid, []))}")
        for w in links.get(aid, []):
            print(f"      {w}")
    if not assets:
        print("  звонковых ассетов нет")

    print(f"\n== Звонки из объявлений call_view {d_from}…{d_to}")
    rows = q("SELECT call_view.call_duration_seconds, call_view.call_status, call_view.type, call_view.call_tracking_display_location "
             f"FROM call_view WHERE call_view.start_call_date_time >= '{d_from} 00:00:00' AND call_view.start_call_date_time <= '{d_to} 23:59:59'")
    agg = {}
    for r in rows:
        v = r.call_view
        k = (enum_name(c, "CallTrackingDisplayLocationEnum", v.call_tracking_display_location), enum_name(c, "CallTypeEnum", v.type_))
        agg.setdefault(k, []).append(int(v.call_duration_seconds))
    print(f"  строк: {len(rows)}")
    for k, d in sorted(agg.items()):
        passed = "; ".join(f"не короче порога {t} с действия {n}: {sum(x >= t for x in d)}" for n, t in thresholds.items())
        print(f"  где показан номер {k[0]}, тип {k[1]}: {len(d)}, из них с длительностью > 0: {sum(x > 0 for x in d)}" + (f" | {passed}" if passed else ""))

    print(f"\n== Конверсии по звонковым действиям аккаунта {d_from}…{d_to} (conversions / all_conversions)")
    agg = {}
    for r in q("SELECT segments.conversion_action, segments.conversion_action_name, metrics.conversions, metrics.all_conversions FROM customer "
               f"WHERE segments.date BETWEEN '{d_from}' AND '{d_to}'"):
        if r.segments.conversion_action in {x.resource_name for x in actions if "CALL" in enum_name(c, "ConversionActionTypeEnum", x.type_)} | refs:
            v = agg.setdefault(r.segments.conversion_action_name, [0.0, 0.0])
            v[0] += r.metrics.conversions
            v[1] += r.metrics.all_conversions
    for n, v in sorted(agg.items()):
        print(f"  {n}: {v[0]} / {v[1]}")
    if not agg:
        print("  нет конверсий по этим действиям")


def read_actions(c, q, include_removed=False):
    """{resource_name: dict} всех не удалённых конверсионных действий аккаунта. include_removed=True - и удалённых
    (проверка занятости имени в gads_create_webpage_conversion.py)."""
    out = {}
    for r in q("SELECT conversion_action.resource_name, conversion_action.id, conversion_action.name, conversion_action.type, conversion_action.status, "
               "conversion_action.category, conversion_action.origin, conversion_action.primary_for_goal, conversion_action.include_in_conversions_metric, "
               "conversion_action.counting_type, conversion_action.click_through_lookback_window_days, conversion_action.phone_call_duration_seconds, "
               "conversion_action.value_settings.default_value, conversion_action.value_settings.always_use_default_value, "
               "conversion_action.attribution_model_settings.attribution_model, conversion_action.owner_customer, "
               "conversion_action.google_analytics_4_settings.event_name, conversion_action.tag_snippets "
               "FROM conversion_action" + ("" if include_removed else " WHERE conversion_action.status != 'REMOVED'")):
        x = r.conversion_action
        out[x.resource_name] = {
            "resource_name": x.resource_name, "id": x.id, "name": x.name,
            "type": enum_name(c, "ConversionActionTypeEnum", x.type_),
            "status": enum_name(c, "ConversionActionStatusEnum", x.status),
            "category": enum_name(c, "ConversionActionCategoryEnum", x.category),
            "origin": enum_name(c, "ConversionOriginEnum", x.origin),
            "primary": x.primary_for_goal, "in_conversions": x.include_in_conversions_metric,
            "counting": enum_name(c, "ConversionActionCountingTypeEnum", x.counting_type),
            "window": x.click_through_lookback_window_days, "call_seconds": x.phone_call_duration_seconds,
            "value": x.value_settings.default_value, "always_default": x.value_settings.always_use_default_value,
            "attribution": enum_name(c, "AttributionModelEnum", x.attribution_model_settings.attribution_model),
            "ga4_event": x.google_analytics_4_settings.event_name,
            "send_to": sorted({m for t in x.tag_snippets for m in re.findall(r"AW-\d+/[\w-]+", t.event_snippet)}),
        }
    return out


def action_line(a):
    extra = f" | событие GA4 «{a['ga4_event']}»" if a["ga4_event"] else ""
    if a["send_to"]:
        extra += " | send_to " + ", ".join(a["send_to"])
    if a["type"] == "AD_CALL":
        extra += f" | порог звонка {a['call_seconds']} с"
    return (f"{a['id']} {a['name']} | {a['status']} | {a['type']} | {a['category']} / {a['origin']} | "
            f"{'основное' if a['primary'] else 'второстепенное'} (primary_for_goal={a['primary']}) | "
            f"в колонке «Конверсии»: {'да' if a['in_conversions'] else 'НЕТ'} | счёт {a['counting']} | окно {a['window']} дн. | "
            f"ценность {a['value']}{' всегда' if a['always_default'] else ''} | атрибуция {a['attribution']}{extra}")


def read_custom_goals(c, q):
    """{resource_name: dict} пользовательских целей аккаунта (все статусы)."""
    out = {}
    for r in q("SELECT custom_conversion_goal.resource_name, custom_conversion_goal.id, custom_conversion_goal.name, "
               "custom_conversion_goal.status, custom_conversion_goal.conversion_actions FROM custom_conversion_goal"):
        g = r.custom_conversion_goal
        out[g.resource_name] = {"resource_name": g.resource_name, "id": g.id, "name": g.name,
                                "status": enum_name(c, "CustomConversionGoalStatusEnum", g.status),
                                "actions": list(g.conversion_actions)}
    return out


def read_goal_configs(c, q):
    """Настройка целей по всем не удалённым кампаниям: [dict]."""
    out = []
    for r in q("SELECT campaign.id, campaign.name, campaign.status, conversion_goal_campaign_config.resource_name, "
               "conversion_goal_campaign_config.goal_config_level, conversion_goal_campaign_config.custom_conversion_goal "
               "FROM conversion_goal_campaign_config WHERE campaign.status != 'REMOVED'"):
        k = r.conversion_goal_campaign_config
        out.append({"campaign_id": r.campaign.id, "campaign": r.campaign.name,
                    "campaign_status": enum_name(c, "CampaignStatusEnum", r.campaign.status), "resource_name": k.resource_name,
                    "level": enum_name(c, "GoalConfigLevelEnum", k.goal_config_level), "custom_goal": k.custom_conversion_goal})
    return out


def read_campaign_state(c, q, campaign_id):
    """Стратегия, целевая цена, бюджет, настройка целей и цели кампании."""
    rows = q("SELECT campaign.id, campaign.name, campaign.status, campaign.advertising_channel_type, campaign.bidding_strategy_type, "
             "campaign.bidding_strategy, campaign.maximize_conversions.target_cpa_micros, campaign.target_cpa.target_cpa_micros, "
             "campaign.maximize_conversion_value.target_roas, campaign_budget.amount_micros FROM campaign "
             f"WHERE campaign.id = {int(campaign_id)}")
    if not rows:
        raise SystemExit(f"Кампании {campaign_id} в аккаунте нет")
    x = rows[0].campaign
    tcpa = (x.maximize_conversions.target_cpa_micros or x.target_cpa.target_cpa_micros) / 1e6
    portfolio = ""
    if x.bidding_strategy:
        for r in q("SELECT bidding_strategy.name, bidding_strategy.maximize_conversions.target_cpa_micros, "
                   f"bidding_strategy.target_cpa.target_cpa_micros FROM bidding_strategy WHERE bidding_strategy.resource_name = '{x.bidding_strategy}'"):
            b = r.bidding_strategy
            portfolio = b.name
            tcpa = (b.maximize_conversions.target_cpa_micros or b.target_cpa.target_cpa_micros) / 1e6
    state = {"campaign_id": x.id, "campaign": x.name, "status": enum_name(c, "CampaignStatusEnum", x.status),
             "channel": enum_name(c, "AdvertisingChannelTypeEnum", x.advertising_channel_type),
             "strategy": enum_name(c, "BiddingStrategyTypeEnum", x.bidding_strategy_type), "portfolio": portfolio,
             "target_cpa": tcpa or None, "target_roas": x.maximize_conversion_value.target_roas or None,
             "budget": rows[0].campaign_budget.amount_micros / 1e6,
             "config_resource_name": "", "level": "", "custom_goal": "", "goals": []}
    for r in q("SELECT conversion_goal_campaign_config.resource_name, conversion_goal_campaign_config.goal_config_level, "
               f"conversion_goal_campaign_config.custom_conversion_goal FROM conversion_goal_campaign_config WHERE campaign.id = {x.id}"):
        k = r.conversion_goal_campaign_config
        state.update(config_resource_name=k.resource_name, level=enum_name(c, "GoalConfigLevelEnum", k.goal_config_level),
                     custom_goal=k.custom_conversion_goal)
    for r in q("SELECT campaign_conversion_goal.resource_name, campaign_conversion_goal.category, campaign_conversion_goal.origin, "
               f"campaign_conversion_goal.biddable FROM campaign_conversion_goal WHERE campaign.id = {x.id}"):
        g = r.campaign_conversion_goal
        state["goals"].append({"resource_name": g.resource_name, "category": enum_name(c, "ConversionActionCategoryEnum", g.category),
                               "origin": enum_name(c, "ConversionOriginEnum", g.origin), "biddable": g.biddable})
    return state


def bidding_actions(actions, state, custom_goals):
    """Расчёт: по каким действиям идут ставки. Основные действия в biddable-парах категория/origin плюс всё из пользовательской цели."""
    pairs = {(g["category"], g["origin"]) for g in state["goals"] if g["biddable"]}
    out = {rn: "категория/origin" for rn, a in actions.items()
           if a["status"] == "ENABLED" and a["primary"] and (a["category"], a["origin"]) in pairs}
    for rn in custom_goals.get(state["custom_goal"], {}).get("actions", []):
        out[rn] = "пользовательская цель"
    return out


def campaign_conversions(q, campaign_id, d_from, d_to):
    """({resource_name: [имя, conversions, all_conversions, all_conversions по дате конверсии]}, расход, клики)."""
    agg = {}
    for r in q("SELECT segments.conversion_action, segments.conversion_action_name, metrics.conversions, metrics.all_conversions, "
               "metrics.all_conversions_by_conversion_date FROM campaign "
               f"WHERE campaign.id = {int(campaign_id)} AND segments.date BETWEEN '{d_from}' AND '{d_to}'"):
        v = agg.setdefault(r.segments.conversion_action, [r.segments.conversion_action_name, 0.0, 0.0, 0.0])
        v[1] += r.metrics.conversions
        v[2] += r.metrics.all_conversions
        v[3] += r.metrics.all_conversions_by_conversion_date
    cost, clicks = 0.0, 0
    for r in q("SELECT metrics.cost_micros, metrics.clicks FROM campaign "
               f"WHERE campaign.id = {int(campaign_id)} AND segments.date BETWEEN '{d_from}' AND '{d_to}'"):
        cost += r.metrics.cost_micros / 1e6
        clicks += r.metrics.clicks
    return agg, cost, clicks


def print_campaign(c, q, campaign_id, actions, custom_goals, d_from, d_to):
    st = read_campaign_state(c, q, campaign_id)
    print(f"\n===== Кампания {st['campaign_id']} «{st['campaign']}» | {st['status']} | {st['channel']}")
    print("== Настройка целей кампании")
    print(f"  стратегия {st['strategy']}" + (f" (портфельная «{st['portfolio']}»)" if st["portfolio"] else "")
          + f" | цель по CPA: {st['target_cpa'] if st['target_cpa'] else 'не задана'}"
          + (f" | цель ROAS: {st['target_roas']}" if st["target_roas"] else "") + f" | бюджет в день {st['budget']}")
    g = custom_goals.get(st["custom_goal"])
    print(f"  уровень целей {st['level']} | пользовательская цель в настройке: "
          + (f"{g['id']} «{g['name']}» ({g['status']})" if g else (st["custom_goal"] or "нет")))
    for x in sorted(st["goals"], key=lambda x: (not x["biddable"], x["category"], x["origin"])):
        print(f"  {x['category']} / {x['origin']} / для ставок: {x['biddable']}")
    bid = bidding_actions(actions, st, custom_goals)
    print("  Действия, по которым идут ставки (расчёт по настройкам, не поле API):")
    for rn, why in bid.items():
        a = actions.get(rn)
        print(f"    {a['id'] if a else rn} {a['name'] if a else ''} ({why}{'' if not a or a['primary'] else ', второстепенное'})")
    if not bid:
        print("    нет ни одного")

    agg, cost, clicks = campaign_conversions(q, campaign_id, d_from, d_to)
    print(f"\n== Конверсии кампании по действиям {d_from}…{d_to} (conversions / all_conversions по дате клика; в скобках all_conversions по дате конверсии)")
    for rn, v in sorted(agg.items(), key=lambda kv: kv[1][0]):
        a = actions.get(rn)
        print(f"  {a['id'] if a else rn.rsplit('/', 1)[-1]} {v[0]}: {round(v[1], 2)} / {round(v[2], 2)} ({round(v[3], 2)})"
              + (" | в ставках" if rn in bid else ""))
    if not any(v[1] or v[2] or v[3] for v in agg.values()):
        print("  нет конверсий ни по одному действию")
    total = sum(v[1] for v in agg.values())
    print(f"  Расход {round(cost, 2)}, кликов {clicks}, «Конверсии» всего {round(total, 2)}"
          + (f", расход на конверсию {round(cost / total, 2)}" if total else ""))


def print_account(c, q, actions, custom_goals):
    print("== Конверсионные действия (не удалённые)")
    for a in sorted(actions.values(), key=lambda a: (a["status"] != "ENABLED", not a["primary"], a["category"], a["name"])):
        print("  " + action_line(a))

    print("\n== Цели аккаунта (category / origin / используется для ставок)")
    for r in q("SELECT customer_conversion_goal.category,customer_conversion_goal.origin,customer_conversion_goal.biddable FROM customer_conversion_goal"):
        g = r.customer_conversion_goal
        print(f"  {enum_name(c, 'ConversionActionCategoryEnum', g.category)} / {enum_name(c, 'ConversionOriginEnum', g.origin)} / {g.biddable}")

    configs = read_goal_configs(c, q)
    print("\n== Пользовательские цели аккаунта (custom_conversion_goal)")
    if not custom_goals:
        print("  нет ни одной")
    for rn, g in custom_goals.items():
        print(f"  {g['id']} «{g['name']}» | {g['status']}")
        for x in g["actions"]:
            a = actions.get(x)
            print(f"      действие: {a['id']} {a['name']} ({'основное' if a['primary'] else 'второстепенное'})" if a else f"      действие: {x}")
        used = [k for k in configs if k["custom_goal"] == rn]
        for k in used:
            print(f"      кампания: {k['campaign_id']} {k['campaign']} ({k['campaign_status']}, уровень {k['level']})")
        if not used:
            print("      кампаний с этой целью нет")
    n_custom = sum(1 for k in configs if k["custom_goal"])
    print(f"\nКампаний (не удалённых): {len(configs)}, из них уровень CAMPAIGN: {sum(k['level'] == 'CAMPAIGN' for k in configs)}, "
          f"с пользовательской целью: {n_custom}")
    return configs


def action_rows(q, rn, d_from, d_to, hourly=False):
    """Строки одного действия за период по кампаниям и датам (hourly - ещё по часу): [dict campaign_id, campaign, date, hour,
    conversions, all, by_conv_date]. Для by_conv_date дата и час - момент конверсии, для остальных - клика. Переиспользует
    offline_reconcile.py."""
    out = []
    hour = "segments.hour, " if hourly else ""
    for r in q(f"SELECT campaign.id, campaign.name, segments.date, {hour}segments.conversion_action, metrics.conversions, metrics.all_conversions, "
               f"metrics.all_conversions_by_conversion_date FROM campaign WHERE segments.date BETWEEN '{d_from}' AND '{d_to}' "
               f"AND segments.conversion_action = '{rn}'"):
        out.append({"campaign_id": r.campaign.id, "campaign": r.campaign.name, "date": r.segments.date,
                    "hour": r.segments.hour if hourly else None, "conversions": r.metrics.conversions,
                    "all": r.metrics.all_conversions, "by_conv_date": r.metrics.all_conversions_by_conversion_date})
    return out


def action_breakdown(c, q, ids, actions, d_from, d_to):
    """Разрез по выбранным действиям: по кампаниям, по датам, диагностика офлайн-загрузок."""
    by_id = {str(a["id"]): rn for rn, a in actions.items()}
    for i in ids:
        rn = by_id.get(str(i))
        if not rn:
            print(f"\n===== Действие {i}: среди не удалённых действий аккаунта нет")
            continue
        print(f"\n===== Действие {action_line(actions[rn])}")
        camp, days = {}, {}
        for r in action_rows(q, rn, d_from, d_to):
            for v in (camp.setdefault((r["campaign_id"], r["campaign"]), [0.0, 0.0, 0.0]), days.setdefault(r["date"], [0.0, 0.0, 0.0])):
                v[0] += r["conversions"]
                v[1] += r["all"]
                v[2] += r["by_conv_date"]
        print(f"  по кампаниям {d_from}…{d_to}: conversions / all_conversions (по дате клика) / all_conversions по дате конверсии")
        for k, v in sorted(camp.items(), key=lambda kv: -kv[1][1]):
            print(f"    {k[0]} {k[1]}: " + " / ".join(str(round(x, 2)) for x in v))
        print("    ИТОГО: " + (" / ".join(str(round(sum(v[n] for v in camp.values()), 2)) for n in range(3)) if camp else "0 (строк нет)"))
        print("  по датам (дата: all_conversions по дате клика / по дате конверсии)")
        for k, v in sorted(days.items()):
            print(f"    {k}: {round(v[1], 2)} / {round(v[2], 2)}")
    print("\n== Диагностика офлайн-загрузок (offline_conversion_upload_conversion_action_summary)")
    try:
        rows = q("SELECT offline_conversion_upload_conversion_action_summary.conversion_action_name, offline_conversion_upload_conversion_action_summary.client, "
                 "offline_conversion_upload_conversion_action_summary.status, offline_conversion_upload_conversion_action_summary.total_event_count, "
                 "offline_conversion_upload_conversion_action_summary.successful_event_count, offline_conversion_upload_conversion_action_summary.pending_event_count, "
                 "offline_conversion_upload_conversion_action_summary.last_upload_date_time FROM offline_conversion_upload_conversion_action_summary")
    except Exception as ex:
        print(f"  запрос не выполнен: {str(ex)[:300]}")
        return
    names = {actions[by_id[str(i)]]["name"] for i in ids if str(i) in by_id}
    shown = 0
    for r in rows:
        x = r.offline_conversion_upload_conversion_action_summary
        if x.conversion_action_name in names:
            shown += 1
            print(f"  {x.conversion_action_name} | клиент {enum_name(c, 'OfflineEventUploadClientEnum', x.client)} | "
                  f"{enum_name(c, 'OfflineConversionDiagnosticStatusEnum', x.status)} | всего {x.total_event_count}, успешно {x.successful_event_count}, "
                  f"в очереди {x.pending_event_count} | последняя загрузка {x.last_upload_date_time}")
    if not shown:
        print("  строк по этим действиям нет (загрузки через Data Manager API могут сюда не попадать - смотреть requestStatus скрипта загрузки)")


def main():
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    ap = argparse.ArgumentParser(description="Конверсионные действия, цели и пользовательские цели Google Ads. Только чтение.")
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--campaign-id", nargs="+", help="одна или несколько кампаний")
    ap.add_argument("--all-campaigns", action="store_true", help="все не удалённые кампании")
    ap.add_argument("--enabled-only", action="store_true", help="с --all-campaigns: только ENABLED")
    ap.add_argument("--action-ids", nargs="+", help="разрез по этим действиям: по кампаниям и датам, диагностика офлайн-загрузок")
    ap.add_argument("--days", type=int, default=30, help="период: столько дней по --date-to включительно (по умолчанию 30)")
    ap.add_argument("--date-from", help="начало периода ГГГГ-ММ-ДД (вместо --days)")
    ap.add_argument("--date-to", help="конец периода ГГГГ-ММ-ДД (по умолчанию сегодня, день неполный)")
    ap.add_argument("--no-account", action="store_true", help="не печатать список действий, целей аккаунта и пользовательских целей")
    ap.add_argument("--call-setup", action="store_true", help="только чтение настроек звонков из объявлений (без --campaign-id)")
    a = ap.parse_args()
    cid = a.customer_id.replace("-", "")
    c = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    svc = c.get_service("GoogleAdsService")

    def q(s):
        return list(svc.search(customer_id=cid, query=s))

    d_to = a.date_to or date.today().isoformat()
    d_from = a.date_from or (date.fromisoformat(d_to) - timedelta(days=a.days - 1)).isoformat()
    if a.call_setup:
        call_setup(c, q, d_from, d_to)
        return

    actions, custom_goals = read_actions(c, q), read_custom_goals(c, q)
    configs = None if a.no_account else print_account(c, q, actions, custom_goals)
    campaign_ids = list(a.campaign_id or [])
    if a.all_campaigns:
        configs = configs or read_goal_configs(c, q)
        campaign_ids += [str(k["campaign_id"]) for k in sorted(configs, key=lambda k: (k["campaign_status"] != "ENABLED", k["campaign"]))
                         if (not a.enabled_only or k["campaign_status"] == "ENABLED") and str(k["campaign_id"]) not in campaign_ids]
    for campaign_id in campaign_ids:
        print_campaign(c, q, campaign_id, actions, custom_goals, d_from, d_to)
    if a.action_ids:
        action_breakdown(c, q, a.action_ids, actions, d_from, d_to)


if __name__ == "__main__":
    main()
