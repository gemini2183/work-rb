#!/usr/bin/env python
# coding: utf-8
"""Пользовательская цель конверсий (custom_conversion_goal) с явным списком действий и привязка её к кампаниям Google Ads.

Зачем (2026-12-03, ProfiMet): ставки по категориям (campaign_conversion_goal) не позволяют выбрать отдельные действия внутри
«категория + источник». Пользовательская цель задаёт точный список действий. gads_set_campaign_goals.py меняет только категории.

ВАЖНО (официально: описание поля ConversionAction.primary_for_goal в API, developers.google.com .../conversions/goals/custom-goals):
пользовательская цель НЕ учитывает «основное / второстепенное» - второстепенное действие из её списка участвует в ставках и
попадает в «Конверсии» кампании, которая эту цель использует.

Что делает один атомарный запрос GoogleAdsService.Mutate (всё или ничего):
  1) создаёт пользовательскую цель (временный id -1) - или берёт готовую по --goal-id;
  2) ставит её в conversion_goal_campaign_config.custom_conversion_goal каждой кампании (уровень целей CAMPAIGN);
  3) выключает biddable у всех campaign_conversion_goal кампании, кроме перечисленных в --keep-goals
     (иначе кампания оптимизируется и на категории, и на список).
Стратегию, цель по CPA, бюджет, статус кампании и настройки самих действий скрипт не меняет.

Режимы: по умолчанию validate_only (Google проверяет, ничего не меняет); запись только с --execute (нужен --snapshot-dir или --client-folder).
  --api-check  дополнительно контрольные validate_only-запросы (заведомо неверные ссылки и очистка поля) - что Google реально проверяет;
  --rollback <снимок.json> [--remove-goal]  вернуть настройки кампаний из снимка «до» (тоже validate_only без --execute).

    python gads_set_campaign_custom_goal.py --customer-id 123-456-7890 --campaign-id 111 [222 ...] \\
        --goal-name "Звонки и формы" --action-ids 1001 1002 1003 --client-folder <Клиент> [--keep-goals КАТЕГОРИЯ:ИСТОЧНИК] [--days 30]
    python gads_set_campaign_custom_goal.py --customer-id 123-456-7890 --campaign-id 333 --goal-id <id готовой цели>
    python gads_set_campaign_custom_goal.py --customer-id 123-456-7890 --rollback <снимок.json> [--remove-goal] [--execute]

Запускать из папки Скрипты (ключи - secrets/google-ads.yaml, как в gads_set_campaign_goals.py).
"""
import argparse
import json
import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException
from google.protobuf import field_mask_pb2

from _config import client_stats_dir
from gads_conversion_goals_audit import (bidding_actions, campaign_conversions, read_actions, read_campaign_state,
                                         read_custom_goals, read_goal_configs)
from gads_stats import GOOGLE_ADS_YAML

TEMP_ID = -1


def config_op(c, state, goal_rn=None, level=None):
    """Обновление conversion_goal_campaign_config: goal_rn='' очищает пользовательскую цель, None - поле не трогать."""
    op = c.get_type("MutateOperation")
    u = op.conversion_goal_campaign_config_operation.update
    u.resource_name = state["config_resource_name"]
    paths = []
    if goal_rn is not None:
        u.custom_conversion_goal = goal_rn
        paths.append("custom_conversion_goal")
    if level is not None:
        u.goal_config_level = c.enums.GoalConfigLevelEnum.GoalConfigLevel.Value(level)
        paths.append("goal_config_level")
    op.conversion_goal_campaign_config_operation.update_mask.CopyFrom(field_mask_pb2.FieldMask(paths=paths))
    return op


def biddable_op(c, goal, value):
    op = c.get_type("MutateOperation")
    u = op.campaign_conversion_goal_operation.update
    u.resource_name = goal["resource_name"]
    u.biddable = value
    op.campaign_conversion_goal_operation.update_mask.CopyFrom(field_mask_pb2.FieldMask(paths=["biddable"]))
    return op


def create_goal_op(c, cid, name, action_rns):
    op = c.get_type("MutateOperation")
    g = op.custom_conversion_goal_operation.create
    g.resource_name = f"customers/{cid}/customConversionGoals/{TEMP_ID}"
    g.name = name
    g.conversion_actions.extend(action_rns)
    g.status = c.enums.CustomConversionGoalStatusEnum.CustomConversionGoalStatus.ENABLED
    return op


def mutate(c, cid, ops, validate_only):
    req = c.get_type("MutateGoogleAdsRequest")
    req.customer_id = cid
    req.mutate_operations.extend(ops)
    req.validate_only = validate_only
    return c.get_service("GoogleAdsService").mutate(request=req)


def error_text(ex):
    out = []
    for e in ex.failure.errors:
        where = ".".join(f"{p.field_name}[{p.index}]" if "index" in p else p.field_name for p in e.location.field_path_elements)
        out.append(f"{str(e.error_code).strip()} | {e.message}" + (f" | где: {where}" if where else ""))
    return "\n    ".join(out)


def run_or_exit(c, cid, ops, validate_only):
    try:
        return mutate(c, cid, ops, validate_only)
    except GoogleAdsException as ex:
        print("ОШИБКА от Google Ads (ничего не записано, запрос атомарный):\n    " + error_text(ex))
        raise SystemExit(1)


def label(actions, rn):
    a = actions.get(rn)
    if not a:
        return rn
    return f"{a['id']} {a['name']} ({'основное' if a['primary'] else 'второстепенное'})"


def goal_label(custom_goals, rn):
    if not rn:
        return "нет"
    g = custom_goals.get(rn)
    return f"{g['id']} «{g['name']}»" if g else rn


def print_effect(q, state, actions, custom_goals, new_bid, d_from, d_to):
    """Что считалось бы за период в старом и новом наборе."""
    old_bid = bidding_actions(actions, state, custom_goals)
    agg, cost, clicks = campaign_conversions(q, state["campaign_id"], d_from, d_to)
    keys = sorted(set(old_bid) | set(new_bid) | {rn for rn, v in agg.items() if v[1] or v[2]},
                  key=lambda rn: (rn not in old_bid and rn not in new_bid, actions.get(rn, {}).get("category", ""), rn))
    print(f"\n  Кампания {state['campaign_id']} «{state['campaign']}», {d_from}…{d_to}: расход {round(cost, 2)}, кликов {clicks}")
    print("  | действие | категория / источник | в ставках было | в ставках станет | «Конверсии» факт | все конв. (дата клика) | все конв. (дата конверсии) | считалось бы в новом наборе |")
    print("  |---|---|---|---|---|---|---|---|")
    old_total = new_total = new_total_cd = 0.0
    for rn in keys:
        a = actions.get(rn)
        v = agg.get(rn, ["", 0.0, 0.0, 0.0])
        old_total += v[1]
        would = v[2] if rn in new_bid else 0.0
        new_total += would
        new_total_cd += v[3] if rn in new_bid else 0.0
        name = f"{a['id']} {a['name']}" if a else f"{rn.rsplit('/', 1)[-1]} {v[0]}"
        print(f"  | {name} | {a['category'] + ' / ' + a['origin'] if a else '?'} | {'да' if rn in old_bid else 'нет'} | "
              f"{'да' if rn in new_bid else 'нет'} | {round(v[1], 2)} | {round(v[2], 2)} | {round(v[3], 2)} | {round(would, 2)} |")
    print(f"  ИТОГО: «Конверсии» факт (старый набор) {round(old_total, 2)} -> новый набор {round(new_total, 2)} (по дате конверсии {round(new_total_cd, 2)})")
    if old_total and new_total:
        print(f"  расход на конверсию: {round(cost / old_total, 2)} -> {round(cost / new_total, 2)}; цель по CPA кампании: "
              f"{state['target_cpa'] or 'не задана'} (скрипт её не меняет)")
    for title, group in (("Выпадает из ставок", set(old_bid) - set(new_bid)), ("Добавляется в ставки", set(new_bid) - set(old_bid))):
        print(f"  {title}: " + ("; ".join(f"{label(actions, rn)} - {round(agg.get(rn, [0, 0, 0, 0])[2], 2)} за период"
                                          for rn in sorted(group)) or "ничего"))
    print("  Это пересчёт прошлых конверсий по дате клика, а не прогноз. Если в наборе два действия об одном событии, "
          "оно посчитано дважды.")


def warnings(actions, action_rns):
    out = []
    pairs = {}
    for rn in action_rns:
        a = actions.get(rn)
        if not a:
            continue
        pairs.setdefault((a["category"], a["origin"]), []).append(a["name"])
        if not a["primary"]:
            out.append(f"{a['name']}: второстепенное, но в пользовательской цели будет участвовать в ставках и войдёт в «Конверсии» кампании")
        if a["counting"] == "MANY_PER_CLICK":
            out.append(f"{a['name']}: счёт «много на клик» - повторы одного человека считаются каждый раз")
        if a["type"] == "UPLOAD_CLICKS":
            out.append(f"{a['name']}: офлайн-загрузка - без регулярной выгрузки новые события не появятся и ставки останутся без этого сигнала")
        if a["type"] == "AD_CALL" and not a["call_seconds"]:
            out.append(f"{a['name']}: порог длительности звонка 0 с - засчитывается звонок любой длины")
    for k, names in pairs.items():
        if len(names) > 1:
            out.append(f"в наборе несколько действий {k[0]} / {k[1]} ({', '.join(names)}) - проверить, не считают ли они одно событие дважды")
    return out


def print_state(c, q, campaign_id, actions, custom_goals):
    s = read_campaign_state(c, q, campaign_id)
    print(f"  {s['campaign_id']} «{s['campaign']}»: уровень {s['level']}, пользовательская цель {goal_label(custom_goals, s['custom_goal'])}, "
          f"стратегия {s['strategy']}, цель по CPA {s['target_cpa'] or 'не задана'}")
    for g in s["goals"]:
        print(f"      {g['category']} / {g['origin']} biddable={g['biddable']}")
    print("      действия в ставках (расчёт): " + ("; ".join(label(actions, rn) for rn in bidding_actions(actions, s, custom_goals)) or "нет"))
    return s


def api_check(c, cid, states, name, action_rns, plan_ops):
    """Только validate_only: проверяет, что именно Google отлавливает до записи."""
    fake_goal = f"customers/{cid}/customConversionGoals/-999"
    fake_action = f"customers/{cid}/conversionActions/1"
    probes = [("рабочий план (цель с временным id + привязка + категории)", plan_ops, "принято"),
              ("привязка к временной цели -999, которой в запросе нет", [config_op(c, states[0], goal_rn=fake_goal)], "ошибка"),
              ("цель с несуществующим действием id=1", [create_goal_op(c, cid, name + " probe", [fake_action])], "ошибка"),
              ("только создание цели, без привязки", [create_goal_op(c, cid, name, action_rns)], "принято"),
              ("очистка поля custom_conversion_goal у кампании (шаг отката)", [config_op(c, states[0], goal_rn="")], "принято")]
    print("\n== Контрольные запросы validate_only (ничего не пишется)")
    for title, ops, expect in probes:
        try:
            mutate(c, cid, ops, True)
            print(f"  {title}: ПРИНЯТО (ожидание: {expect})")
        except GoogleAdsException as ex:
            print(f"  {title}: ОШИБКА (ожидание: {expect})\n    {error_text(ex)}")


def rollback(c, cid, q, args):
    path = Path(args.rollback)
    snap = json.loads(path.read_text(encoding="utf-8"))
    if snap["customer_id"] != cid:
        raise SystemExit(f"Снимок от аккаунта {snap['customer_id']}, а --customer-id {cid}")
    actions, custom_goals = read_actions(c, q), read_custom_goals(c, q)
    print(f"Откат по снимку {path} (снят {snap['created_at']}, запись по нему: {'была' if snap.get('executed') else 'не отмечена'})")
    ops = []
    for before in snap["campaigns"]:
        now = read_campaign_state(c, q, before["campaign_id"])
        print(f"\n  {now['campaign_id']} «{now['campaign']}» (сейчас -> вернётся)")
        goal_ops = []
        if before["level"] == "CUSTOMER":
            if now["level"] != "CUSTOMER" or now["custom_goal"]:
                goal_ops.append(config_op(c, now, goal_rn="", level="CUSTOMER"))
                print(f"    уровень целей {now['level']} -> CUSTOMER; пользовательская цель {goal_label(custom_goals, now['custom_goal'])} -> нет")
        else:
            current = {(g["category"], g["origin"]): g for g in now["goals"]}
            for g in before["goals"]:
                cur = current.get((g["category"], g["origin"]))
                if cur and cur["biddable"] != g["biddable"]:
                    goal_ops.append(biddable_op(c, cur, g["biddable"]))
                    print(f"    {g['category']} / {g['origin']} biddable {cur['biddable']} -> {g['biddable']}")
            if now["custom_goal"] != before["custom_goal"]:
                goal_ops.append(config_op(c, now, goal_rn=before["custom_goal"]))
                print(f"    пользовательская цель {goal_label(custom_goals, now['custom_goal'])} -> {goal_label(custom_goals, before['custom_goal'])}")
        if not goal_ops:
            print("    отличий от снимка нет")
        ops += goal_ops
    if ops:
        run_or_exit(c, cid, ops, not args.execute)
        print(f"\nОпераций: {len(ops)} " + ("записано" if args.execute else "проверено validate_only, ничего не записано"))
    else:
        print("\nКампании совпадают со снимком, менять нечего.")

    if args.remove_goal:
        rn = snap.get("goal_resource_name")
        if not (snap.get("goal_created_by_this_run") and rn):
            print("--remove-goal: в снимке нет цели, созданной записью по нему; удалять нечего")
        elif rn not in custom_goals or custom_goals[rn]["status"] == "REMOVED":
            print("--remove-goal: цели в аккаунте уже нет")
        else:
            restored = {b["campaign_id"] for b in snap["campaigns"]}
            others = [k for k in read_goal_configs(c, q) if k["custom_goal"] == rn and k["campaign_id"] not in restored]
            if others:
                print("--remove-goal: цель используют другие кампании, не удаляю: " + ", ".join(f"{k['campaign_id']} {k['campaign']}" for k in others))
            elif not args.execute:
                print(f"--remove-goal: будет удалена {goal_label(custom_goals, rn)} вторым запросом после отвязки "
                      "(validate_only удаления до отвязки невозможен)")
            else:
                op = c.get_type("MutateOperation")
                op.custom_conversion_goal_operation.remove = rn
                run_or_exit(c, cid, [op], False)
                g = read_custom_goals(c, q).get(rn)
                print(f"--remove-goal: удалена; прочитано обратно: {g['status'] if g else 'цели нет в списке'}")
    if args.execute:
        print("\nПрочитано обратно:")
        custom_goals = read_custom_goals(c, q)
        for before in snap["campaigns"]:
            print_state(c, q, before["campaign_id"], actions, custom_goals)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Пользовательская цель конверсий и привязка к кампаниям. По умолчанию validate_only.")
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--campaign-id", nargs="+")
    ap.add_argument("--goal-name", help="имя новой пользовательской цели")
    ap.add_argument("--action-ids", nargs="+", help="id конверсионных действий новой цели")
    ap.add_argument("--goal-id", help="привязать уже существующую пользовательскую цель (вместо --goal-name/--action-ids)")
    ap.add_argument("--keep-goals", nargs="*", default=[], help="КАТЕГОРИЯ:ИСТОЧНИК - оставить biddable=true помимо списка цели")
    ap.add_argument("--days", type=int, default=30, help="период сравнения наборов: дней по --date-to включительно (30)")
    ap.add_argument("--date-from")
    ap.add_argument("--date-to", help="по умолчанию сегодня (день неполный)")
    ap.add_argument("--client-folder", help="папка в Клиенты/: снимок «до» в её Статистика/")
    ap.add_argument("--snapshot-dir", help="куда положить снимок «до» (вместо Статистика/ клиента)")
    ap.add_argument("--api-check", action="store_true", help="контрольные validate_only-запросы (несовместимо с --execute)")
    ap.add_argument("--rollback", help="снимок .json: вернуть настройки кампаний «до»")
    ap.add_argument("--remove-goal", action="store_true", help="с --rollback: удалить цель, созданную записью по этому снимку")
    ap.add_argument("--execute", action="store_true", help="реально записать; без флага - validate_only")
    args = ap.parse_args()

    if args.api_check and (args.execute or args.rollback or args.goal_id):
        ap.error("--api-check - только для сухого прогона создания новой цели")
    if args.remove_goal and not args.rollback:
        ap.error("--remove-goal только вместе с --rollback")
    if not args.rollback:
        if not args.campaign_id:
            ap.error("нужен --campaign-id")
        if bool(args.goal_id) == bool(args.goal_name or args.action_ids):
            ap.error("нужно либо --goal-id, либо --goal-name вместе с --action-ids")
        if not args.goal_id and not (args.goal_name and args.action_ids):
            ap.error("--goal-name и --action-ids задаются вместе")
        if args.execute and not (args.snapshot_dir or args.client_folder):
            ap.error("запись без снимка «до» запрещена: задайте --client-folder или --snapshot-dir")

    logging.getLogger("google.ads.googleads.client").setLevel(logging.CRITICAL)
    cid = args.customer_id.replace("-", "").strip()
    c = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    svc = c.get_service("GoogleAdsService")

    def q(s):
        return list(svc.search(customer_id=cid, query=s))

    print(("ЗАПИСЬ (--execute)" if args.execute else "СУХОЙ ПРОГОН (validate_only, ничего не меняется)")
          + f" | аккаунт {cid} | {datetime.now():%Y-%m-%d %H:%M}")
    if args.rollback:
        rollback(c, cid, q, args)
        return

    owner = q("SELECT customer.conversion_tracking_setting.google_ads_conversion_customer FROM customer")[0] \
        .customer.conversion_tracking_setting.google_ads_conversion_customer
    if owner and owner.rsplit("/", 1)[-1] != cid:
        raise SystemExit(f"Конверсии аккаунта ведутся в {owner}: пользовательскую цель надо создавать там, этот скрипт кросс-аккаунт не поддерживает")

    actions, custom_goals = read_actions(c, q), read_custom_goals(c, q)
    by_id = {str(a["id"]): rn for rn, a in actions.items()}
    if args.goal_id:
        found = [g for g in custom_goals.values() if str(g["id"]) == str(args.goal_id) and g["status"] == "ENABLED"]
        if not found:
            raise SystemExit(f"Включённой пользовательской цели {args.goal_id} в аккаунте нет")
        goal_rn, goal_name, action_rns = found[0]["resource_name"], found[0]["name"], found[0]["actions"]
    else:
        if len(set(args.action_ids)) != len(args.action_ids):
            raise SystemExit("В --action-ids есть повторы")
        missing = [i for i in args.action_ids if i not in by_id]
        if missing:
            raise SystemExit(f"Нет таких действий среди не удалённых: {missing}")
        action_rns = [by_id[i] for i in args.action_ids]
        off = [label(actions, rn) for rn in action_rns if actions[rn]["status"] != "ENABLED"]
        if off:
            raise SystemExit(f"Действия не ENABLED, в пользовательскую цель не берутся: {off}")
        for g in custom_goals.values():
            if g["status"] != "ENABLED":
                continue
            if g["name"] == args.goal_name:
                raise SystemExit(f"Цель с именем «{args.goal_name}» уже есть (id {g['id']}): привязывать через --goal-id или взять другое имя")
            if set(g["actions"]) == set(action_rns):
                raise SystemExit(f"Цель с таким же списком действий уже есть: id {g['id']} «{g['name']}» - использовать --goal-id")
        goal_rn, goal_name = f"customers/{cid}/customConversionGoals/{TEMP_ID}", args.goal_name

    states = [read_campaign_state(c, q, i) for i in args.campaign_id]
    keep = set(args.keep_goals)
    for s in states:
        if s["status"] == "REMOVED":
            raise SystemExit(f"Кампания {s['campaign_id']} удалена")
        unknown = keep - {f"{g['category']}:{g['origin']}" for g in s["goals"]}
        if unknown:
            raise SystemExit(f"--keep-goals: у кампании {s['campaign_id']} нет целей {sorted(unknown)}")

    ops = [] if args.goal_id else [create_goal_op(c, cid, goal_name, action_rns)]
    rows = []
    if not args.goal_id:
        rows.append((f"Пользовательская цель «{goal_name}»", "создать", "нет -> " + "; ".join(label(actions, rn) for rn in action_rns)))
    goal_changes = []
    for s in states:
        obj = f"Кампания {s['campaign_id']} «{s['campaign']}»"
        if s["custom_goal"] != goal_rn or s["level"] != "CAMPAIGN":
            ops.append(config_op(c, s, goal_rn=goal_rn, level=None if s["level"] == "CAMPAIGN" else "CAMPAIGN"))
            rows.append((obj, "custom_conversion_goal", f"{goal_label(custom_goals, s['custom_goal'])} -> «{goal_name}»"))
            rows.append((obj, "goal_config_level", f"{s['level']} -> CAMPAIGN" + (" (без изменения)" if s["level"] == "CAMPAIGN" else "")))
        for g in s["goals"]:
            want = f"{g['category']}:{g['origin']}" in keep
            if g["biddable"] != want:
                goal_changes.append(biddable_op(c, g, want))
                rows.append((obj, f"{g['category']} / {g['origin']} biddable", f"{g['biddable']} -> {want}"))
    ops += goal_changes
    if not ops:
        print("Всё уже в нужном состоянии, менять нечего.")
        return

    print("\n== Было -> станет\n  | Объект | Что | Было -> Станет |\n  |---|---|---|")
    for r in rows:
        print("  | " + " | ".join(r) + " |")
    print("  Не меняется: стратегия, цель по CPA, бюджет, статус кампании, настройки действий, цели аккаунта, другие кампании.")

    d_to = args.date_to or date.today().isoformat()
    d_from = args.date_from or (date.fromisoformat(d_to) - timedelta(days=args.days - 1)).isoformat()
    print("\n== Что считалось бы за период")
    for s in states:
        kept = {(g["category"], g["origin"]) for g in s["goals"] if f"{g['category']}:{g['origin']}" in keep}
        new_bid = {rn: "пользовательская цель" for rn in action_rns}
        new_bid.update({rn: "категория/origin" for rn, a in actions.items()
                        if a["status"] == "ENABLED" and a["primary"] and (a["category"], a["origin"]) in kept})
        print(f"\n  стратегия {s['strategy']}, цель по CPA {s['target_cpa'] or 'не задана'}, бюджет в день {s['budget']}, статус {s['status']}")
        print_effect(q, s, actions, custom_goals, new_bid, d_from, d_to)

    notes = warnings(actions, action_rns)
    if notes:
        print("\n== Внимание")
        for n in notes:
            print("  - " + n)

    snap_dir = Path(args.snapshot_dir) if args.snapshot_dir else (client_stats_dir(args.client_folder) if args.client_folder else None)
    snap_path, snap = None, None
    if snap_dir:
        snap_dir.mkdir(parents=True, exist_ok=True)
        ids = "-".join(str(s["campaign_id"]) for s in states)
        snap_path = snap_dir / f"gads_custom_goal_before_{ids}_{datetime.now():%Y%m%d_%H%M%S}.json"
        snap = {"customer_id": cid, "created_at": f"{datetime.now():%Y-%m-%d %H:%M:%S}", "executed": False,
                "goal_name": goal_name, "goal_resource_name": goal_rn if args.goal_id else "",
                "goal_created_by_this_run": False, "action_resource_names": list(action_rns), "keep_goals": sorted(keep),
                "campaigns": states}
        snap_path.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nСнимок «до»: {snap_path}")

    response = run_or_exit(c, cid, ops, not args.execute)
    if not args.execute:
        print(f"\nvalidate_only: Google принял атомарный запрос из {len(ops)} операций. Ничего не записано.")
        if args.api_check:
            api_check(c, cid, states, goal_name, action_rns, ops)
        return

    if not args.goal_id:
        goal_rn = response.mutate_operation_responses[0].custom_conversion_goal_result.resource_name
    snap.update(executed=True, goal_resource_name=goal_rn, goal_created_by_this_run=not args.goal_id)
    snap_path.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nЗаписано: {len(ops)} операций. Цель: {goal_rn}")

    print("\n== Прочитано обратно")
    custom_goals = read_custom_goals(c, q)
    g = custom_goals.get(goal_rn)
    print(f"  цель {goal_label(custom_goals, goal_rn)} ({g['status'] if g else 'не найдена'}): "
          + ("; ".join(label(actions, rn) for rn in g["actions"]) if g else ""))
    problems = [] if g and set(g["actions"]) == set(action_rns) else ["состав цели не совпал с планом"]
    for before in states:
        s = print_state(c, q, before["campaign_id"], actions, custom_goals)
        if s["custom_goal"] != goal_rn:
            problems.append(f"{s['campaign_id']}: пользовательская цель не привязана")
        problems += [f"{s['campaign_id']}: {x['category']}/{x['origin']} biddable={x['biddable']}" for x in s["goals"]
                     if x["biddable"] != (f"{x['category']}:{x['origin']}" in keep)]
        if (s["target_cpa"], s["budget"], s["strategy"]) != (before["target_cpa"], before["budget"], before["strategy"]):
            problems.append(f"{s['campaign_id']}: изменились стратегия/цель по CPA/бюджет (скрипт их не менял)")
    print("  Сверка с планом: " + ("СОВПАЛО" if not problems else "РАСХОЖДЕНИЯ: " + "; ".join(problems)))
    print(f"\nОткат: python gads_set_campaign_custom_goal.py --customer-id {cid} --rollback \"{snap_path}\""
          + ("" if args.goal_id else " --remove-goal") + "   (сначала без --execute, затем с ним)")


if __name__ == "__main__":
    main()
