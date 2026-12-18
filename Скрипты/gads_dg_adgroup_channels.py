#!/usr/bin/env python
# coding: utf-8
"""Каналы показа у групп СУЩЕСТВУЮЩЕЙ кампании Demand Gen (channel_controls.selected_channels), любой клиент.

Зачем: включать/выключать Discover, Gmail, YouTube (in-feed, in-stream, Shorts), Display у готовых групп, не пересоздавая кампанию.

Режимы:
  без --set или --read-only : только чтение, печатает текущие каналы всех групп кампании (ничего не пишет и не проверяет);
  --set канал=true|false ... : сначала чтение, таблица «группа | id | статус | канал: сейчас -> станет», затем
                               validate_only-мутация (Google проверяет, ничего не меняет);
  --set ... --execute        : запись через AdGroupService (field mask), затем чтение обратно и таблица фактического состояния.
Каналы: discover, gmail, youtube_in_feed, youtube_in_stream, youtube_shorts, display.
Маска: всегда передаётся ПОЛНЫЙ набор каналов (текущие значения из кабинета + изменения из --set), чтобы не сбросить
неуказанные флаги (в Demand Gen selected_channels - единая структура). Статус, оптимизированный таргетинг и прочее не трогаются.
Включение/пауза групп и кампаний здесь не делается.

Ключи берутся из secrets/google-ads.yaml (через gads_stats.GOOGLE_ADS_YAML), в вывод не печатаются.

Примеры (из каталога Скрипты):
    python gads_dg_adgroup_channels.py --customer-id 755-278-1705 --campaign-id 24628971252
    python gads_dg_adgroup_channels.py --customer-id 755-278-1705 --campaign-id 24628971252 --set display=false discover=true
    python gads_dg_adgroup_channels.py --customer-id 755-278-1705 --adgroup-id 123456 --set display=false --execute
Дата: 2026-12-18.
"""
import argparse
import sys

from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException

from gads_stats import GOOGLE_ADS_YAML

CHANNELS = ["discover", "gmail", "youtube_in_feed", "youtube_in_stream", "youtube_shorts", "display"]
PREFIX = "demand_gen_ad_group_settings.channel_controls.selected_channels."


def read_groups(client, cid, campaign_id=None, adgroup_id=None):
    """-> список {id, name, status, campaign, ch:{канал: bool}}"""
    ga = client.get_service("GoogleAdsService")
    E = client.enums
    fields = ", ".join("ad_group.demand_gen_ad_group_settings.channel_controls.selected_channels." + c for c in CHANNELS)
    where = f"ad_group.id = {int(adgroup_id)}" if adgroup_id else f"campaign.id = {int(campaign_id)}"
    q = ("SELECT ad_group.id, ad_group.name, ad_group.status, campaign.id, campaign.name, campaign.advertising_channel_type, "
         f"{fields} FROM ad_group WHERE {where} AND ad_group.status != 'REMOVED' ORDER BY ad_group.id")
    out = []
    for r in ga.search(customer_id=cid, query=q):
        s = r.ad_group.demand_gen_ad_group_settings.channel_controls.selected_channels
        out.append({
            "id": r.ad_group.id, "name": r.ad_group.name,
            "status": E.AdGroupStatusEnum.AdGroupStatus.Name(r.ad_group.status),
            "campaign": f"{r.campaign.id} {r.campaign.name}",
            "type": E.AdvertisingChannelTypeEnum.AdvertisingChannelType.Name(r.campaign.advertising_channel_type),
            "ch": {c: bool(getattr(s, c)) for c in CHANNELS}})
    return out


def parse_set(items):
    res = {}
    for it in items:
        if "=" not in it:
            raise SystemExit(f"--set: ожидается канал=true|false, получено «{it}»")
        k, v = it.split("=", 1)
        k, v = k.strip().lower(), v.strip().lower()
        if k not in CHANNELS:
            raise SystemExit(f"--set: неизвестный канал «{k}». Допустимы: {', '.join(CHANNELS)}")
        if v not in ("true", "false"):
            raise SystemExit(f"--set: значение {k} должно быть true или false, получено «{v}»")
        res[k] = (v == "true")
    return res


def yn(b):
    return "вкл" if b else "выкл"


def print_current(groups):
    print(f"{'группа':<40} | {'id':<14} | {'статус':<8} | " + " | ".join(CHANNELS))
    for g in groups:
        print(f"{g['name'][:40]:<40} | {g['id']:<14} | {g['status']:<8} | " + " | ".join(yn(g['ch'][c]) for c in CHANNELS))


def print_plan(groups, changes):
    print(f"{'группа':<32} | {'id':<14} | {'статус':<8} | канал: сейчас -> станет")
    for g in groups:
        parts = []
        for c in CHANNELS:
            now = g["ch"][c]
            new = changes.get(c, now)
            parts.append(f"{c}: {yn(now)} -> {yn(new)}" + (" *" if new != now else ""))
        print(f"{g['name'][:32]:<32} | {g['id']:<14} | {g['status']:<8} | " + "; ".join(parts))


def mutate(client, cid, groups, changes, validate_only):
    svc = client.get_service("AdGroupService")
    ops = []
    for g in groups:
        op = client.get_type("AdGroupOperation")
        ag = op.update
        ag.resource_name = f"customers/{cid}/adGroups/{g['id']}"
        sel = ag.demand_gen_ad_group_settings.channel_controls.selected_channels
        for c in CHANNELS:  # полный набор: текущее + изменения
            setattr(sel, c, changes.get(c, g["ch"][c]))
        op.update_mask.paths.extend(PREFIX + c for c in CHANNELS)
        ops.append(op)
    req = client.get_type("MutateAdGroupsRequest")
    req.customer_id = cid
    req.operations.extend(ops)
    req.validate_only = validate_only
    return svc.mutate_ad_groups(request=req)


def main():
    ap = argparse.ArgumentParser(description="Каналы групп Demand Gen: чтение и правка (запись только с --execute)")
    ap.add_argument("--customer-id", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--campaign-id", help="все группы этой кампании")
    g.add_argument("--adgroup-id", help="одна группа")
    ap.add_argument("--set", nargs="+", default=[], metavar="канал=true|false",
                    help="например: display=false discover=true (каналы: " + ", ".join(CHANNELS) + ")")
    ap.add_argument("--read-only", action="store_true", help="только прочитать текущие каналы")
    ap.add_argument("--execute", action="store_true", help="реально записать; без флага - только validate_only")
    args = ap.parse_args()
    if args.execute and (args.read_only or not args.set):
        ap.error("--execute требует --set и несовместим с --read-only")
    cid = args.customer_id.replace("-", "").strip()
    client = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    try:
        groups = read_groups(client, cid, args.campaign_id, args.adgroup_id)
        if not groups:
            print("групп не найдено (проверьте id; кампания должна быть Demand Gen)")
            return 1
        print("Кампания:", ", ".join(sorted({g["campaign"] for g in groups})), "| тип:", ", ".join(sorted({g["type"] for g in groups})))
        if args.read_only or not args.set:
            print_current(groups)
            return 0
        if any(g["type"] != "DEMAND_GEN" for g in groups):
            print("ОСТАНОВ: не Demand Gen, каналы такого вида правятся только у Demand Gen")
            return 1
        changes = parse_set(args.set)
        print("\n=== Было -> станет (* - изменение) ===")
        print_plan(groups, changes)
        if not any(changes[c] != g["ch"][c] for g in groups for c in changes):
            print("Изменений нет: все указанные каналы уже в нужном состоянии.")
            return 0
        mutate(client, cid, groups, changes, validate_only=True)
        print("\nvalidate_only: Google принял запрос, ничего не изменено.")
        if not args.execute:
            print("Запись не выполнена (нет --execute).")
            return 0
        mutate(client, cid, groups, changes, validate_only=False)
        print("\n=== Прочитано обратно из кабинета ===")
        after = read_groups(client, cid, args.campaign_id, args.adgroup_id)
        print_current(after)
        bad = [(g["id"], c) for g in after for c in changes if g["ch"][c] != changes[c]]
        print("Расхождений с заданным нет." if not bad else f"РАСХОЖДЕНИЕ с заданным: {bad}")
        return 0 if not bad else 2
    except GoogleAdsException as ex:
        print("ОШИБКА от Google Ads:")
        for err in ex.failure.errors:
            loc = " > ".join(str(e.field_name) for e in err.location.field_path_elements)
            print(f"  - {err.message} [{loc}]")
        return 1


if __name__ == "__main__":
    sys.exit(main())
