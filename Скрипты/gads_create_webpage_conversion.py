#!/usr/bin/env python
# coding: utf-8
"""Создаёт в Google Ads новое конверсионное действие типа WEBPAGE (тег на сайте, обычно через GTM). ОБЩИЙ, любой клиент. 2026-12-11.

Зачем: под новое событие сайта (например, клик по номеру с условием) нужно своё действие, а для тега GTM - его conversion ID и
conversion label. Офлайн-действия (UPLOAD_CLICKS) создают другие скрипты: gads_offline_unique_calls.py, gads_offline_forms_gclid.py.

Режимы:
  без --execute   validate_only: Google проверяет запрос, ничего не создаётся. Печатает «было → станет».
  с --execute     создаёт действие (ENABLED) и читает обратно: id, resource name, статус, primary_for_goal, conversion ID,
                  conversion label и send_to из tag_snippets.
Действие с таким именем (в любом статусе, без учёта регистра) уже есть - не создаётся, печатается найденное с send_to. Тем же
способом можно перечитать label позже: повторить команду без --execute.
Не задаются (остаются по умолчанию Google): ценность, модель атрибуции, окно просмотра. Скрипт не меняет другие действия,
цели аккаунта и кампаний; тег в GTM не создаёт и не публикует.
Снимок «до» (все действия аккаунта и цели) - JSON в Клиенты/<клиент>/Статистика/, пишется и в сухом прогоне.

Использование (из папки Скрипты, PYTHONUTF8=1):
    python gads_create_webpage_conversion.py --customer-id 8826134558 --client-folder EkspertAgro --name "Клик по номеру 30с"
    ... --category CONTACT --counting ONE_PER_CLICK --secondary --click-window-days 30        # это значения по умолчанию
    ... --execute                                                                            # только после «да»
Откат: созданное действие удалить - gads_remove_conversion_actions.py или в интерфейсе (Цели → Конверсии).
"""
import argparse
import json
import sys
from datetime import datetime

from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException

import _runlog
from _config import VAULT_ROOT, client_stats_dir
from gads_campaign_summary import enum_name
from gads_conversion_goals_audit import action_line, read_actions
from gads_stats import GOOGLE_ADS_YAML

CATEGORIES = ("DEFAULT", "PAGE_VIEW", "PURCHASE", "SIGNUP", "DOWNLOAD", "ADD_TO_CART", "BEGIN_CHECKOUT", "SUBSCRIBE_PAID",
              "PHONE_CALL_LEAD", "IMPORTED_LEAD", "SUBMIT_LEAD_FORM", "BOOK_APPOINTMENT", "REQUEST_QUOTE", "GET_DIRECTIONS",
              "OUTBOUND_CLICK", "CONTACT", "ENGAGEMENT", "STORE_VISIT", "STORE_SALE", "QUALIFIED_LEAD", "CONVERTED_LEAD")
COUNTING = ("ONE_PER_CLICK", "MANY_PER_CLICK")


def account_info(c, q):
    x = q("SELECT customer.id, customer.descriptive_name, customer.currency_code, "
          "customer.conversion_tracking_setting.google_ads_conversion_customer, "
          "customer.conversion_tracking_setting.conversion_tracking_status FROM customer")[0].customer
    t = x.conversion_tracking_setting
    return {"name": x.descriptive_name, "currency": x.currency_code, "conversion_customer": t.google_ads_conversion_customer,
            "tracking": enum_name(c, "ConversionTrackingStatusEnum", t.conversion_tracking_status)}


def account_goals(c, q):
    out = []
    for r in q("SELECT customer_conversion_goal.category, customer_conversion_goal.origin, customer_conversion_goal.biddable "
               "FROM customer_conversion_goal"):
        g = r.customer_conversion_goal
        out.append({"category": enum_name(c, "ConversionActionCategoryEnum", g.category),
                    "origin": enum_name(c, "ConversionOriginEnum", g.origin), "biddable": g.biddable})
    return out


def campaigns_bidding_on(c, q, category):
    """Включённые кампании, у которых пара category / WEBSITE сейчас участвует в ставках."""
    out = []
    for r in q("SELECT campaign.id, campaign.name, campaign_conversion_goal.category, campaign_conversion_goal.origin, "
               "campaign_conversion_goal.biddable FROM campaign_conversion_goal WHERE campaign.status = 'ENABLED'"):
        g = r.campaign_conversion_goal
        if (g.biddable and enum_name(c, "ConversionActionCategoryEnum", g.category) == category
                and enum_name(c, "ConversionOriginEnum", g.origin) == "WEBSITE"):
            out.append(f"{r.campaign.id} {r.campaign.name}")
    return out


def show(a):
    """Всё, что нужно для проверки и для тега GTM."""
    print(f"  id: {a['id']}")
    print(f"  resource name: {a['resource_name']}")
    print(f"  название: {a['name']}")
    print(f"  статус: {a['status']}")
    print(f"  primary_for_goal: {a['primary']} (в колонке «Конверсии»: {a['in_conversions']})")
    print(f"  тип / категория / origin: {a['type']} / {a['category']} / {a['origin']}")
    print(f"  счёт: {a['counting']} | окно клика: {a['window']} дн.")
    print(f"  ценность: {a['value']} (всегда по умолчанию: {a['always_default']}) | атрибуция: {a['attribution']}")
    if not a["send_to"]:
        print("  send_to: в tag_snippets нет (для не-WEBPAGE так и должно быть; для только что созданного - повторить "
              "команду без --execute через несколько минут)")
    for s in a["send_to"]:
        conversion_id, label = s.split("/", 1)
        print(f"  send_to: {s}  ->  для тега GTM: Conversion ID {conversion_id[3:]}, Conversion Label {label}")


def run(client, cid, a):
    ga = client.get_service("GoogleAdsService")

    def q(s):
        return list(ga.search(customer_id=cid, query=s))

    info = account_info(client, q)
    print(f"аккаунт {cid} «{info['name']}», валюта {info['currency']}, отслеживание конверсий: {info['tracking']}; "
          f"клиент {a.client_folder}")
    owner = info["conversion_customer"]
    if owner and owner != f"customers/{cid}":
        raise SystemExit(f"СТОП: конверсии этого аккаунта ведутся в {owner} (кросс-аккаунтное отслеживание). "
                         "Действие создаётся там: повторить с --customer-id этого аккаунта.")

    actions = read_actions(client, q, include_removed=True)
    goals = account_goals(client, q)
    snap = client_stats_dir(a.client_folder) / f"snapshot_before_webpage_conversion_{datetime.now():%Y%m%d_%H%M%S}.json"
    snap.write_text(json.dumps({"customer_id": cid, "requested_name": a.name, "execute": a.execute,
                                "conversion_actions": list(actions.values()), "account_goals": goals},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    alive = [x for x in actions.values() if x["status"] != "REMOVED"]
    print(f"действий в аккаунте: не удалённых {len(alive)}, удалённых {len(actions) - len(alive)}")
    print("Снимок «до»:", snap)

    taken = [x for x in actions.values() if x["name"].strip().casefold() == a.name.casefold()]
    if taken:
        print(f"\nДействие с именем «{a.name}» уже есть ({len(taken)}) - НЕ создаю:")
        for x in taken:
            show(x)
        return

    mates = [x for x in alive if x["status"] == "ENABLED" and x["category"] == a.category and x["origin"] == "WEBSITE"]
    goal = [g["biddable"] for g in goals if g["category"] == a.category and g["origin"] == "WEBSITE"]
    biddable = campaigns_bidding_on(client, q, a.category)
    print(f"\nбыло: действия «{a.name}» в аккаунте нет ни в одном статусе")
    print(f"станет: «{a.name}» | WEBPAGE | {a.category} | ENABLED | {'ОСНОВНОЕ' if a.primary else 'ВТОРИЧНОЕ'} "
          f"(primary_for_goal={a.primary}) | {a.counting} | окно клика {a.click_window_days} дн.")
    print(f"другие включённые действия сайта в категории {a.category}: " + (str(len(mates)) if mates else "нет"))
    for x in mates:
        print("  " + action_line(x))
    print(f"цель аккаунта {a.category} / WEBSITE для ставок: {goal[0] if goal else 'такой цели сейчас нет'}; "
          f"включённых кампаний, где она в ставках: {len(biddable)}" + (f" ({'; '.join(biddable)})" if biddable else ""))
    if a.primary and (biddable or (goal and goal[0])):
        print("ВНИМАНИЕ: основное действие в цели, участвующей в ставках, сразу начнёт влиять на ставки.")

    E = client.enums
    op = client.get_type("ConversionActionOperation")
    x = op.create
    x.name = a.name
    x.type_ = E.ConversionActionTypeEnum.WEBPAGE
    x.category = getattr(E.ConversionActionCategoryEnum, a.category)
    x.status = E.ConversionActionStatusEnum.ENABLED
    x.counting_type = getattr(E.ConversionActionCountingTypeEnum, a.counting)
    x.click_through_lookback_window_days = a.click_window_days
    x.primary_for_goal = a.primary
    req = client.get_type("MutateConversionActionsRequest")
    req.customer_id = cid
    req.operations.append(op)
    req.validate_only = not a.execute
    resp = client.get_service("ConversionActionService").mutate_conversion_actions(request=req)
    if not a.execute:
        print("\nvalidate_only пройден. НИЧЕГО не создано. Conversion label появится только после создания (--execute).")
        return

    rn = resp.results[0].resource_name
    print("\nСоздано:", rn)
    got = read_actions(client, q, include_removed=True).get(rn)
    if not got:
        raise SystemExit("ТРЕВОГА: созданное действие не прочиталось обратно - повторить команду без --execute")
    print("Прочитано обратно:")
    show(got)
    want = {"status": "ENABLED", "type": "WEBPAGE", "category": a.category, "counting": a.counting,
            "window": a.click_window_days, "primary": a.primary}
    diff = {k: (v, got[k]) for k, v in want.items() if got[k] != v}
    if diff:
        raise SystemExit("ТРЕВОГА: в аккаунте не то, что просили (поле: (просили, в аккаунте)): " + str(diff))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Новое конверсионное действие Google Ads типа WEBPAGE. Без --execute - validate_only.")
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--client-folder", required=True, help="существующая папка в Клиенты/ (туда снимок «до»)")
    ap.add_argument("--name", required=True, help="название действия")
    ap.add_argument("--category", choices=CATEGORIES, default="CONTACT", help="категория (CONTACT)")
    ap.add_argument("--counting", choices=COUNTING, default="ONE_PER_CLICK", help="счёт (ONE_PER_CLICK)")
    level = ap.add_mutually_exclusive_group()
    level.add_argument("--primary", action="store_true", help="основное действие (primary_for_goal=true)")
    level.add_argument("--secondary", action="store_true", help="вторичное (по умолчанию, primary_for_goal=false)")
    ap.add_argument("--click-window-days", type=int, default=30, help="окно конверсии после клика, дней (30)")
    ap.add_argument("--execute", action="store_true", help="реально создать. Без флага - validate_only")
    _runlog.add_arg(ap)
    a = ap.parse_args()
    a.name = a.name.strip()
    if not a.name:
        ap.error("--name пустой")
    if not 1 <= a.click_window_days <= 90:
        ap.error("--click-window-days от 1 до 90")
    if not (VAULT_ROOT / "Клиенты" / a.client_folder).is_dir():
        ap.error(f"папки клиента нет: {VAULT_ROOT / 'Клиенты' / a.client_folder}")
    cid = a.customer_id.replace("-", "").strip()
    _runlog.start(a)
    print(datetime.now().strftime("[%Y-%m-%d %H:%M:%S]"), "ЗАПИСЬ" if a.execute else "без записи (validate_only)")
    try:
        run(GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML), cid, a)
    except GoogleAdsException as ex:
        print("ОШИБКА от Google Ads:")
        for err in ex.failure.errors[:5]:
            print("  -", err.message)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
