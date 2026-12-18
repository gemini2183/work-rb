#!/usr/bin/env python
# coding: utf-8
"""Замена номера в звонковых (CALL) ассетах кампаний Google Ads по файлу плана. ЗАПИСЬ только с --execute.

Зачем (2026-12-16): у кампаний меняется номер (новые пулы коллтрекинга), а звонковый ассет общий для нескольких кампаний
и номер в нём задаёт и подмену, и учёт звонков. Нужна замена списком кампаний с переносом настроек и откатом.

Что делает:
  - читает кампании плана (любой статус, кроме REMOVED) и все их CALL-привязки;
  - на каждый новый номер берёт существующий CALL-ассет аккаунта с этим номером, иначе создаёт один новый и переносит
    настройки заменяемого ассета: call_conversion_reporting_state, call_conversion_action, ad_schedule_targets
    (если у заменяемых ассетов они различаются, печатает различия и берёт самый частый набор либо settings_from_asset_id);
  - привязывает новый ассет и снимает прежние CALL-привязки кампании одной транзакцией (partial_failure выключен);
  - старые ассеты не меняет и не удаляет; привязки аккаунта, групп объявлений и других кампаний не трогает,
    статусы кампаний не меняет;
  - снимок «до» (CSV) в Клиенты/<Имя>/Статистика/snapshot_before_call_asset_<время>.csv.

Режимы:
  --list        только чтение: кампании аккаунта, их CALL-привязки и все CALL-ассеты (для составления плана);
  --plan        без --execute - validate_only: «было -> станет», проверка Google, ничего не меняется;
  --plan --execute - запись, чтение обратно (привязки, approval_status / policy, primary_status), команды отката.

Формат --plan (YAML; путь от корня вики или абсолютный):
    country_code: PL                 # код страны номеров (две буквы)
    swaps:
      - new_number: "+48000000000"   # в международном формате, обязательно в кавычках
        campaign_ids: [111, 222]
        settings_from_asset_id: 333  # необязательно: с какого ассета переносить настройки при различиях

Примеры (из Скрипты/, PYTHONUTF8=1):
    python gads_call_asset_swap.py --customer-id <ID> --client-folder <Имя> --list
    python gads_call_asset_swap.py --customer-id <ID> --client-folder <Имя> --plan "Клиенты/<Имя>/Работы/<папка>/call_plan.yaml"
    ... --execute

Откат: команды gads_campaign_asset_link.py (вернуть старую привязку, снять новую) печатаются после прогона.
Дата: 2026-12-16.
"""
import argparse
import csv
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import yaml
from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException

from _config import VAULT_ROOT, client_stats_dir
from gads_campaign_asset_link import other_links, read_links
from gads_quota_ledger import record_mutate, wrap_ga
from gads_standardize_assets import link_op, unlink_op
from gads_stats import GOOGLE_ADS_YAML

SCRIPT = "gads_call_asset_swap"
PLAN_KEYS = {"country_code", "swaps"}
SWAP_KEYS = {"new_number", "campaign_ids", "settings_from_asset_id"}
CSV_FIELDS = ["campaign_id", "campaign", "campaign_status", "channel", "link", "link_status", "asset_id", "phone_number",
              "country_code", "reporting_state", "conversion_action", "schedule", "approval_status", "planned_number"]
NEW_PLACEHOLDER = "<id нового>"


def digits(number):
    return re.sub(r"\D", "", number)


def same_number(asset, country, number):
    """Номер ассета равен номеру плана: та же страна; в ассете номер может быть записан без кода страны."""
    if asset["country_code"] != country:
        return False
    have, want = digits(asset["phone_number"]), digits(number)
    if asset["phone_number"].strip().startswith(("+", "00")):
        return have.removeprefix("00") == want
    have = have.lstrip("0")
    return len(have) >= 7 and want.endswith(have) and len(want) - len(have) <= 3


def load_plan(path):
    p = Path(path)
    if not p.is_absolute():
        p = p.resolve() if p.exists() else VAULT_ROOT / p
    if not p.exists():
        raise SystemExit(f"СТОП: нет файла {p}")
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) - PLAN_KEYS:
        raise SystemExit(f"СТОП: в плане ожидаются только ключи {sorted(PLAN_KEYS)}.")
    errs, swaps, seen_camps, seen_numbers = [], [], {}, set()
    country = str(data.get("country_code") or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", country):
        errs.append("country_code: две буквы (PL, US, ...)")
    for i, raw in enumerate(data.get("swaps") or [], 1):
        if not isinstance(raw, dict) or set(raw) - SWAP_KEYS:
            errs.append(f"замена {i}: ожидаются только ключи {sorted(SWAP_KEYS)}")
            continue
        number = raw.get("new_number")
        if not isinstance(number, str) or not re.fullmatch(r"\+[\d ()-]+", number.strip()) or not 8 <= len(digits(number)) <= 15:
            errs.append(f"замена {i}: new_number - строка в кавычках вида \"+<код страны><номер>\", получено {number!r}")
            continue
        number = "+" + digits(number)
        if number in seen_numbers:
            errs.append(f"замена {i}: номер {number} уже есть в плане, объедините campaign_ids")
        seen_numbers.add(number)
        ids = raw.get("campaign_ids")
        if not isinstance(ids, list) or not ids or not all(type(c) is int for c in ids):
            errs.append(f"замена {i}: campaign_ids - непустой список чисел")
            continue
        for c in ids:
            if c in seen_camps:
                errs.append(f"замена {i}: кампания {c} уже указана в замене {seen_camps[c]}")
            seen_camps[c] = i
        swaps.append({"number": number, "campaign_ids": ids, "settings_from": raw.get("settings_from_asset_id")})
    if not data.get("swaps"):
        errs.append("swaps пуст")
    if errs:
        raise SystemExit("СТОП, ошибки плана:\n  " + "\n  ".join(errs))
    return p, country, swaps


def read_call_assets(ga, cid, E):
    """Все CALL-ассеты аккаунта с настройками и модерацией."""
    out = {}
    for r in ga.search(customer_id=cid, query=(
            "SELECT asset.id, asset.call_asset.country_code, asset.call_asset.phone_number, "
            "asset.call_asset.call_conversion_reporting_state, asset.call_asset.call_conversion_action, "
            "asset.call_asset.ad_schedule_targets, asset.policy_summary.approval_status, asset.policy_summary.review_status, "
            "asset.policy_summary.policy_topic_entries FROM asset WHERE asset.type = 'CALL'")):
        c, ps = r.asset.call_asset, r.asset.policy_summary
        schedule = list(c.ad_schedule_targets)
        key = tuple(sorted(
            (E.DayOfWeekEnum.DayOfWeek.Name(s.day_of_week), s.start_hour, E.MinuteOfHourEnum.MinuteOfHour.Name(s.start_minute),
             s.end_hour, E.MinuteOfHourEnum.MinuteOfHour.Name(s.end_minute)) for s in schedule))
        out[r.asset.id] = {
            "id": r.asset.id, "country_code": c.country_code, "phone_number": c.phone_number,
            "reporting_state": E.CallConversionReportingStateEnum.CallConversionReportingState.Name(c.call_conversion_reporting_state),
            "conversion_action": c.call_conversion_action, "schedule_raw": schedule, "schedule_key": key,
            "approval": E.PolicyApprovalStatusEnum.PolicyApprovalStatus.Name(ps.approval_status),
            "review": E.PolicyReviewStatusEnum.PolicyReviewStatus.Name(ps.review_status),
            "topics": [f"{t.topic} ({E.PolicyTopicEntryTypeEnum.PolicyTopicEntryType.Name(t.type_)})"
                       for t in ps.policy_topic_entries]}
    return out


def settings_key(a):
    return (a["reporting_state"], a["conversion_action"], a["schedule_key"])


def schedule_text(a):
    if not a["schedule_key"]:
        return "без расписания (круглосуточно)"
    minutes = {"ZERO": "00", "FIFTEEN": "15", "THIRTY": "30", "FORTY_FIVE": "45"}
    days = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]
    return ", ".join(f"{d[:3]} {h1:02d}:{minutes.get(m1, m1)}-{h2:02d}:{minutes.get(m2, m2)}"
                     for d, h1, m1, h2, m2 in sorted(a["schedule_key"], key=lambda x: (days.index(x[0]) if x[0] in days else 9, x[1:])))


def settings_text(a, actions):
    action = actions.get(a["conversion_action"], a["conversion_action"]) if a["conversion_action"] else "не задано"
    return f"reporting_state={a['reporting_state']}; conversion_action={action}; расписание: {schedule_text(a)}"


def asset_text(asset_id, assets):
    a = assets.get(asset_id)
    return f"{asset_id} {a['country_code']} {a['phone_number']}" if a else f"{asset_id} (не прочитан)"


def read_campaigns(ga, cid, E):
    out = {}
    for r in ga.search(customer_id=cid, query=(
            "SELECT campaign.id, campaign.name, campaign.status, campaign.advertising_channel_type "
            "FROM campaign WHERE campaign.status != 'REMOVED' ORDER BY campaign.name")):
        out[r.campaign.id] = {"name": r.campaign.name,
                              "status": E.CampaignStatusEnum.CampaignStatus.Name(r.campaign.status),
                              "channel": E.AdvertisingChannelTypeEnum.AdvertisingChannelType.Name(r.campaign.advertising_channel_type)}
    return out


def read_all_call_links(ga, cid):
    """CALL-привязки всех кампаний (кроме REMOVED): {campaign_id: [asset_id]}."""
    out = {}
    for r in ga.search(customer_id=cid, query=(
            "SELECT campaign.id, campaign.status, asset.id FROM campaign_asset WHERE campaign_asset.field_type = 'CALL' "
            "AND campaign_asset.status != 'REMOVED' AND campaign.status != 'REMOVED'")):
        out.setdefault(r.campaign.id, []).append(r.asset.id)
    return out


def account_call_ids(ga, cid):
    return [r.asset.id for r in ga.search(customer_id=cid, query=(
        "SELECT asset.id FROM customer_asset WHERE customer_asset.field_type = 'CALL' AND customer_asset.status != 'REMOVED'"))]


def show_list(ga, cid, E, assets, actions):
    campaigns = read_campaigns(ga, cid, E)
    links = read_all_call_links(ga, cid)
    print("CALL-ассеты аккаунта:")
    for a in assets.values():
        print(f"  {a['id']} {a['country_code']} {a['phone_number']} [{a['approval']}/{a['review']}] {settings_text(a, actions)}")
    print("Уровень аккаунта (customer_asset):", ", ".join(asset_text(i, assets) for i in account_call_ids(ga, cid)) or "нет")
    print("\nКампании (id | статус | канал | название | CALL-привязки):")
    for camp_id, c in campaigns.items():
        nums = "; ".join(asset_text(i, assets) for i in links.get(camp_id, [])) or "-"
        print(f"  {camp_id} | {c['status']} | {c['channel']} | {c['name']} | {nums}")


def write_snapshot(client_folder, plan_camps, campaigns, links, assets, target_of):
    snap = client_stats_dir(client_folder) / f"snapshot_before_call_asset_{datetime.now():%Y%m%d_%H%M%S}.csv"
    with open(snap, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, restval="")
        w.writeheader()
        for camp_id in plan_camps:
            c = campaigns[camp_id]
            base = {"campaign_id": camp_id, "campaign": c["name"], "campaign_status": c["status"], "channel": c["channel"],
                    "planned_number": target_of[camp_id]["number"]}
            if not links[camp_id]:
                w.writerow({**base, "link": "CALL-привязок не было"})
            for r in links[camp_id]:
                a = assets.get(r["asset_id"])
                row = {**base, "link": r["rn"], "link_status": r["status"], "asset_id": r["asset_id"]}
                if a:
                    row.update(phone_number=a["phone_number"], country_code=a["country_code"],
                               reporting_state=a["reporting_state"], conversion_action=a["conversion_action"],
                               schedule=schedule_text(a), approval_status=a["approval"])
                w.writerow(row)
    return snap


def pick_target(swap, country, links, assets, actions):
    """Выбирает ассет для нового номера: существующий или параметры нового. Печатает различия настроек."""
    old_ids = [r["asset_id"] for c in swap["campaign_ids"] for r in links[c]]
    usage = Counter(i for i in old_ids if i in assets and not same_number(assets[i], country, swap["number"]))
    groups = {}
    for i in usage:
        groups.setdefault(settings_key(assets[i]), []).append(i)
    print(f"\n=== Номер {swap['number']}: кампаний {len(swap['campaign_ids'])} ===")
    template = None
    if swap["settings_from"] is not None:
        template = assets.get(swap["settings_from"])
        if not template:
            raise SystemExit(f"СТОП: settings_from_asset_id {swap['settings_from']}: такого CALL-ассета в аккаунте нет.")
    elif groups:
        best = max(groups.values(), key=lambda ids: sum(usage[i] for i in ids))
        template = assets[max(best, key=lambda i: usage[i])]
    for i in usage:
        print(f"  заменяемый ассет {asset_text(i, assets)} (привязок в плане {usage[i]}): {settings_text(assets[i], actions)}")
    if len(groups) > 1:
        print(f"  ПРЕДУПРЕЖДЕНИЕ: настройки заменяемых ассетов РАЗЛИЧАЮТСЯ ({len(groups)} варианта); "
              f"берутся настройки ассета {template['id']}. Другой выбор: settings_from_asset_id в плане.")
    elif groups:
        print("  настройки заменяемых ассетов одинаковы")

    found = [a for a in assets.values() if same_number(a, country, swap["number"])]
    if found:
        exact = [a for a in found if template and settings_key(a) == settings_key(template)]
        linked_now = Counter(old_ids)   # из равных берём уже привязанный, чтобы не перепривязывать без нужды
        asset = max(exact or found, key=lambda a: linked_now[a["id"]])
        print(f"  СТАНЕТ: существующий ассет {asset['id']} (не создаётся) [{asset['approval']}/{asset['review']}]: "
              f"{settings_text(asset, actions)}")
        if len(found) > 1:
            print(f"  в аккаунте несколько CALL-ассетов с этим номером: {[a['id'] for a in found]}; взят {asset['id']}")
        if template and settings_key(asset) != settings_key(template):
            print(f"  ПРЕДУПРЕЖДЕНИЕ: настройки существующего ассета отличаются от настроек заменяемого {template['id']}; "
                  "скрипт существующий ассет не меняет")
        return {"number": swap["number"], "asset_id": asset["id"], "template": None, "settings": asset}
    if template:
        print(f"  СТАНЕТ: НОВЫЙ ассет {country} {swap['number']} с настройками ассета {template['id']}: "
              f"{settings_text(template, actions)}")
    else:
        print(f"  ПРЕДУПРЕЖДЕНИЕ: переносить настройки не с чего (у кампаний нет CALL-привязок); "
              f"НОВЫЙ ассет {country} {swap['number']} с настройками Google по умолчанию")
    return {"number": swap["number"], "asset_id": None, "template": template, "settings": template}


def create_op(client, resource_name, country, number, template):
    op = client.get_type("MutateOperation")
    a = op.asset_operation.create
    a.resource_name = resource_name
    a.call_asset.country_code = country
    a.call_asset.phone_number = number
    if template:
        if template["reporting_state"] not in ("UNSPECIFIED", "UNKNOWN"):
            a.call_asset.call_conversion_reporting_state = getattr(
                client.enums.CallConversionReportingStateEnum, template["reporting_state"])
        if template["conversion_action"]:
            a.call_asset.call_conversion_action = template["conversion_action"]
        for s in template["schedule_raw"]:
            a.call_asset.ad_schedule_targets.append(s)
    return op


def print_rollback(cid, client_folder, plan_camps, links, target_of):
    base = f"--customer-id {cid} --client-folder {client_folder}"
    print("\nОткат (сначала вернуть старый номер, потом снять новый; без --execute - проверка):")
    for camp_id in plan_camps:
        new_id = target_of[camp_id]["asset_id"] or NEW_PLACEHOLDER
        old = [r["asset_id"] for r in links[camp_id] if r["asset_id"] != new_id]
        had_new = any(r["asset_id"] == new_id for r in links[camp_id])
        if old:
            print(f"  python gads_campaign_asset_link.py {base} --campaign-id {camp_id} --field-type CALL "
                  f"--link-assets {' '.join(map(str, old))} --execute")
        if not had_new:
            print(f"  python gads_campaign_asset_link.py {base} --campaign-id {camp_id} --field-type CALL "
                  f"--unlink-assets {new_id} --execute")
    if any(r["status"] == "PAUSED" for c in plan_camps for r in links[c]):
        print("  внимание: были привязки PAUSED, откат вернёт их как ENABLED (статус поставить в интерфейсе)")


def read_back(ga, cid, plan_camps, target_of, E, actions):
    assets = read_call_assets(ga, cid, E)
    status = {}
    for r in ga.search(customer_id=cid, query=(
            "SELECT campaign.id, asset.id, campaign_asset.status, campaign_asset.primary_status, "
            "campaign_asset.primary_status_reasons FROM campaign_asset WHERE campaign_asset.field_type = 'CALL' "
            f"AND campaign_asset.status != 'REMOVED' AND campaign.id IN ({', '.join(map(str, plan_camps))})")):
        ca = r.campaign_asset
        status.setdefault(r.campaign.id, []).append({
            "asset_id": r.asset.id,
            "status": E.AssetLinkStatusEnum.AssetLinkStatus.Name(ca.status),
            "primary": E.AssetLinkPrimaryStatusEnum.AssetLinkPrimaryStatus.Name(ca.primary_status),
            "reasons": [E.AssetLinkPrimaryStatusReasonEnum.AssetLinkPrimaryStatusReason.Name(x) for x in ca.primary_status_reasons]})
    ok = True
    for camp_id in plan_camps:
        t = target_of[camp_id]
        rows = status.get(camp_id, [])
        good = [r["asset_id"] for r in rows] == [t["asset_id"]]
        ok = ok and good
        print(f"  кампания {camp_id}: {'как в плане' if good else 'НЕ как в плане'}")
        for r in rows:
            print(f"    {asset_text(r['asset_id'], assets)} [{r['status']}] primary_status={r['primary']} {r['reasons'] or ''}")
    for asset_id in dict.fromkeys(target_of[c]["asset_id"] for c in plan_camps):
        a = assets.get(asset_id)
        if not a:
            ok = False
            print(f"  ассет {asset_id}: не прочитан")
            continue
        print(f"  ассет {asset_id} {a['phone_number']}: approval_status={a['approval']}, review_status={a['review']}, "
              f"policy: {', '.join(a['topics']) or 'замечаний нет'}")
        print(f"    {settings_text(a, actions)}")
        want = next(target_of[c] for c in plan_camps if target_of[c]["asset_id"] == asset_id)["settings"]
        if want and settings_key(a) != settings_key(want):
            ok = False
            print("    ВНИМАНИЕ: настройки после записи отличаются от ожидаемых")
    print("Результат совпадает с планом." if ok else "ВНИМАНИЕ: результат НЕ совпал с планом, проверить вручную.")


def main():
    for stream in (sys.stdout, sys.stderr):   # польские буквы в консоли cp1251 не должны ронять скрипт после записи
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--client-folder", required=True, help="папка клиента для снимка «до» (Клиенты/<Имя>/Статистика)")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", help="YAML плана замен")
    mode.add_argument("--list", action="store_true", help="только чтение: кампании и CALL-ассеты аккаунта")
    ap.add_argument("--execute", action="store_true", help="записать (по умолчанию validate_only)")
    args = ap.parse_args()
    if args.list and args.execute:
        ap.error("--execute не сочетается с --list")

    cid = args.customer_id.replace("-", "").strip()
    if not (VAULT_ROOT / "Клиенты" / args.client_folder).is_dir():
        raise SystemExit(f"СТОП: нет папки Клиенты/{args.client_folder}")
    plan_path = country = swaps = None
    if args.plan:
        plan_path, country, swaps = load_plan(args.plan)
    client = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    E = client.enums
    ga = wrap_ga(client.get_service("GoogleAdsService"), SCRIPT)
    assets = read_call_assets(ga, cid, E)
    actions = {r.conversion_action.resource_name: f"«{r.conversion_action.name}» ({r.conversion_action.id})"
               for r in ga.search(customer_id=cid, query="SELECT conversion_action.id, conversion_action.name FROM conversion_action")}
    if args.list:
        show_list(ga, cid, E, assets, actions)
        return

    # ---------- состояние «до» ----------
    campaigns = read_campaigns(ga, cid, E)
    plan_camps = [c for s in swaps for c in s["campaign_ids"]]
    missing = [c for c in plan_camps if c not in campaigns]
    if missing:
        raise SystemExit(f"СТОП: кампаний нет в аккаунте {cid} (или удалены): {missing}")
    links = {c: read_links(ga, cid, c, "CALL", E) for c in plan_camps}
    print(f"План: {plan_path}; страна номеров {country}; режим: {'ЗАПИСЬ' if args.execute else 'validate_only'}")

    ops, create_index, target_of, temp = [], {}, {}, 0
    for swap in swaps:
        t = pick_target(swap, country, links, assets, actions)
        if t["asset_id"]:
            t["rn"] = f"customers/{cid}/assets/{t['asset_id']}"
        else:
            temp -= 1
            t["rn"] = f"customers/{cid}/assets/{temp}"
            create_index[swap["number"]] = len(ops)
            ops.append(create_op(client, t["rn"], country, swap["number"], t["template"]))
        for c in swap["campaign_ids"]:
            target_of[c] = t

    print("\nБЫЛО -> СТАНЕТ по кампаниям:")
    n_remove = n_link = 0
    for camp_id in plan_camps:
        c, t = campaigns[camp_id], target_of[camp_id]
        rows = links[camp_id]
        was = "; ".join(f"{asset_text(r['asset_id'], assets)} [{r['status']}]" for r in rows) or "CALL-привязок у кампании нет"
        new_label = f"{t['asset_id'] or 'новый'} {country} {t['number']}"
        linked = any(r["asset_id"] == t["asset_id"] for r in rows)
        print(f"  {camp_id} «{c['name']}» ({c['status']}, {c['channel']})")
        print(f"      было:   {was}")
        for r in rows:
            if r["asset_id"] != t["asset_id"]:
                ops.append(unlink_op(client, r["rn"]))
                n_remove += 1
        if not linked:
            op = link_op(client, cid, camp_id, t["rn"], "CALL")
            paused = bool(rows) and all(r["status"] == "PAUSED" for r in rows)
            if paused:
                op.campaign_asset_operation.create.status = E.AssetLinkStatusEnum.PAUSED
            ops.append(op)
            n_link += 1
            print(f"      станет: {new_label}" + (" [PAUSED, как было]" if paused else ""))
        else:
            kept = [r for r in rows if r["asset_id"] == t["asset_id"]]
            print(f"      станет: {new_label}" + (" (уже привязан" + (", остальные снимаются)" if len(rows) > 1 else ", без изменений)")))
            if kept[0]["status"] != "ENABLED":
                print(f"      ПРЕДУПРЕЖДЕНИЕ: существующая привязка в статусе {kept[0]['status']}, скрипт его не меняет")

    # ---------- предупреждения ----------
    idl = ", ".join(map(str, plan_camps))
    for r in ga.search(customer_id=cid, query=(
            "SELECT campaign.id, ad_group.name, asset.id FROM ad_group_asset WHERE ad_group_asset.field_type = 'CALL' "
            f"AND ad_group_asset.status != 'REMOVED' AND campaign.id IN ({idl})")):
        print(f"ПРЕДУПРЕЖДЕНИЕ: у группы «{r.ad_group.name}» (кампания {r.campaign.id}) свой CALL "
              f"{asset_text(r.asset.id, assets)}: он перекрывает кампанийный, скрипт его не трогает")
    acc = account_call_ids(ga, cid)
    print("\nCALL уровня аккаунта (не меняется):", ", ".join(asset_text(i, assets) for i in acc) or "нет")
    old_ids = sorted({r["asset_id"] for c in plan_camps for r in links[c] if r["asset_id"] != target_of[c]["asset_id"]})
    if old_ids:
        outside = [(a, where) for a, where in other_links(ga, cid, plan_camps[0], old_ids)
                   if not any(f"кампания {c} " in where for c in plan_camps)]
        if outside:
            print("Заменяемые ассеты привязаны ещё и здесь (не меняется):")
            for a, where in outside:
                print(f"  {asset_text(a, assets)}: {where}")
    others = {c: ids for c, ids in read_all_call_links(ga, cid).items() if c not in plan_camps}
    if others:
        print("Кампании с CALL-привязкой вне плана (не меняются):")
        for camp_id, ids in others.items():
            c = campaigns[camp_id]
            print(f"  {camp_id} «{c['name']}» ({c['status']}): {'; '.join(asset_text(i, assets) for i in ids)}")

    snap = write_snapshot(args.client_folder, plan_camps, campaigns, links, assets, target_of)
    print(f"\nСнимок «до»: {snap}")
    if not ops:
        print("Изменений нет: у всех кампаний плана уже привязаны нужные ассеты.")
        return
    print(f"Операций: {len(ops)} (создать ассет {len(create_index)}, отвязать {n_remove}, привязать {n_link})")

    # ---------- пакет ----------
    req = client.get_type("MutateGoogleAdsRequest")
    req.customer_id = cid
    req.mutate_operations.extend(ops)
    req.partial_failure = False
    req.validate_only = not args.execute
    record_mutate(SCRIPT, len(ops), validate_only=not args.execute)
    try:
        resp = ga.mutate(request=req)
    except GoogleAdsException as ex:
        print("ОШИБКА от Google Ads:")
        for err in ex.failure.errors:
            loc = " > ".join(f"{e.field_name}[{e.index}]" if "index" in e else str(e.field_name)
                             for e in err.location.field_path_elements)
            topics = ", ".join(t.topic for t in err.details.policy_finding_details.policy_topic_entries)
            print(f"  - {err.message} [{loc}]" + (f" policy: {topics}" if topics else ""))
        raise SystemExit(1)

    if not args.execute:
        print("Проверка Google пройдена. НИЧЕГО не изменено (validate_only). Запись - с --execute.")
        print_rollback(cid, args.client_folder, plan_camps, links, target_of)
        return

    # ---------- чтение обратно ----------
    for number, idx in create_index.items():
        new_id = int(resp.mutate_operation_responses[idx].asset_result.resource_name.split("/")[-1])
        next(t for t in target_of.values() if t["number"] == number)["asset_id"] = new_id
        print(f"\nЗАПИСАНО: создан ассет {new_id} ({number}).")
    print("\nСТАЛО (чтение обратно):")
    print_rollback(cid, args.client_folder, plan_camps, links, target_of)   # сначала откат: он нужен, даже если чтение упадёт
    print()
    read_back(ga, cid, plan_camps, target_of, E, actions)


if __name__ == "__main__":
    main()
