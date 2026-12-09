#!/usr/bin/env python
# coding: utf-8
"""Новый ценовой ассет (PRICE) из YAML и замена ценовых привязок у указанных кампаний Google Ads. ЗАПИСЬ только с --execute.

Зачем (2026-12-07): цены на сайте клиента разошлись с ценовым ассетом, а ассет общий с другими кампаниями, и править его
на месте нельзя. `gads_standardize_assets.py --price-only` берёт позиции и список кампаний из констант; здесь всё в аргументах.

Что делает:
  - читает указанные кампании и их PRICE-привязки с позициями, печатает «было -> станет»;
  - предупреждает, где ещё привязан старый ассет, и если у групп этих кампаний есть свои PRICE (они перекрывают кампанийный);
  - создаёт НОВЫЙ PRICE-ассет из --price-file (или берёт готовый --price-asset-id, это же способ отката);
  - привязывает его к кампаниям и снимает их прежние PRICE-привязки. Одна атомарная транзакция.
  Старые ассеты не меняются и не удаляются. Привязки аккаунта, групп и других кампаний не трогаются.
  Статусы кампаний не меняет.

Режимы:
  без --execute - validate_only: Google проверяет пакет, ничего не создаёт; снимок «до» (CSV) пишется и здесь;
  --execute     - запись, чтение обратно, команды отката. Файл с `test: true` записать нельзя.

Снимок: Клиенты/<Имя>/Статистика/snapshot_before_price_asset_<время>.csv (строка на позицию каждой старой привязки).
Откат: тот же скрипт с --price-asset-id <старый id>; если у кампании цен не было -
  gads_campaign_asset_link.py --field-type PRICE --unlink-assets <новый id>.

Формат --price-file (YAML; путь от корня вики или абсолютный):
    type: BRANDS               # BRANDS, EVENTS, LOCATIONS, NEIGHBORHOODS, PRODUCT_CATEGORIES, PRODUCT_TIERS,
                               # SERVICES, SERVICE_CATEGORIES, SERVICE_TIERS
    language: pl
    qualifier: UNSPECIFIED     # UNSPECIFIED (без квалификатора; можно не писать), FROM, UP_TO, AVERAGE
    test: true                 # необязательно: пробный файл, --execute откажет
    offerings:                 # 3-8 позиций
      - header: "..."          # <=25 знаков, без повторов
        description: "..."     # <=25 знаков
        price: 1199            # число, можно с копейками
        currency: PLN
        unit: UNSPECIFIED      # UNSPECIFIED (можно не писать), PER_HOUR, PER_DAY, PER_WEEK, PER_MONTH, PER_YEAR, PER_NIGHT
        final_url: https://...
        final_mobile_url: https://...   # необязательно

Примеры (из Скрипты/):
    python gads_price_asset_swap.py --customer-id 8826134558 --client-folder EkspertAgro --campaign-id 23337339547 \\
        --price-file "Клиенты/<Имя>/Работы/<папка>/файлы/price.yaml"
    ... --execute
    python gads_price_asset_swap.py ... --campaign-id 23337339547 --price-asset-id <старый id> --execute    # откат

Дата: 2026-12-07.
"""
import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

import yaml
from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException

from _config import VAULT_ROOT, client_stats_dir
from gads_campaign_asset_link import other_links
from gads_quota_ledger import record_mutate, wrap_ga
from gads_standardize_assets import link_op, price_asset_op, read_links, unlink_op
from gads_stats import GOOGLE_ADS_YAML

SCRIPT = "gads_price_asset_swap"
HEADER_LIMIT = DESCRIPTION_LIMIT = 25
MIN_ITEMS, MAX_ITEMS = 3, 8
TOP_KEYS = {"type", "language", "qualifier", "offerings", "test"}
ITEM_KEYS = {"header", "description", "price", "currency", "unit", "final_url", "final_mobile_url"}
CSV_FIELDS = ["campaign_id", "campaign", "link", "link_status", "asset_id", "type", "qualifier", "language", "pos",
              "header", "description", "price", "currency", "unit", "final_url", "final_mobile_url"]


def enum_names(enum_wrapper):
    return [n for n in enum_wrapper.keys() if n != "UNKNOWN"]


def load_price_file(path, E):
    """Читает YAML и проверяет лимиты. Возвращает (план, предупреждения); при ошибках останавливает скрипт."""
    p = Path(path)
    if not p.is_absolute():
        p = p.resolve() if p.exists() else VAULT_ROOT / p
    if not p.exists():
        raise SystemExit(f"СТОП: нет файла {p}")
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit("СТОП: в файле цен ожидается словарь (type, language, qualifier, offerings).")
    errs, warns = [], []
    if set(data) - TOP_KEYS:
        errs.append(f"неизвестные ключи файла: {sorted(set(data) - TOP_KEYS)}")
    types = [n for n in enum_names(E.PriceExtensionTypeEnum.PriceExtensionType) if n != "UNSPECIFIED"]
    qualifiers = enum_names(E.PriceExtensionPriceQualifierEnum.PriceExtensionPriceQualifier)
    units = enum_names(E.PriceExtensionPriceUnitEnum.PriceExtensionPriceUnit)
    plan = {"path": p, "test": bool(data.get("test")),
            "type": str(data.get("type") or "").upper(),
            "qualifier": str(data.get("qualifier") or "UNSPECIFIED").upper(),
            "language": str(data.get("language") or "").strip(),
            "offerings": []}
    if plan["type"] not in types:
        errs.append(f"type «{plan['type']}» не из списка: {', '.join(types)}")
    if plan["qualifier"] not in qualifiers:
        errs.append(f"qualifier «{plan['qualifier']}» не из списка: {', '.join(qualifiers)}")
    if not plan["language"]:
        errs.append("не задан language")
    items = data.get("offerings") or []
    if not isinstance(items, list) or not MIN_ITEMS <= len(items) <= MAX_ITEMS:
        errs.append(f"позиций должно быть {MIN_ITEMS}-{MAX_ITEMS}, в файле {len(items) if isinstance(items, list) else 'не список'}")
        items = items if isinstance(items, list) else []
    seen_headers, seen_urls = {}, {}
    for i, raw in enumerate(items, 1):
        if not isinstance(raw, dict):
            errs.append(f"позиция {i}: ожидается словарь")
            continue
        if set(raw) - ITEM_KEYS:
            errs.append(f"позиция {i}: неизвестные ключи {sorted(set(raw) - ITEM_KEYS)}")
        it = {k: str(raw.get(k) or "").strip() for k in ("header", "description", "final_url", "final_mobile_url")}
        it["currency"] = str(raw.get("currency") or "").strip().upper()
        it["unit"] = str(raw.get("unit") or "UNSPECIFIED").upper()
        it["price"] = raw.get("price")
        for key, limit in (("header", HEADER_LIMIT), ("description", DESCRIPTION_LIMIT)):
            if not it[key]:
                errs.append(f"позиция {i}: пустой {key}")
            elif len(it[key]) > limit:
                errs.append(f"позиция {i}: {key} {len(it[key])}>{limit}: {it[key]}")
        if isinstance(it["price"], bool) or not isinstance(it["price"], (int, float)) or it["price"] <= 0:
            errs.append(f"позиция {i}: price должен быть числом больше 0, получено {it['price']!r}")
        if len(it["currency"]) != 3:
            errs.append(f"позиция {i}: currency - три буквы (PLN, EUR, USD), получено {it['currency']!r}")
        if it["unit"] not in units:
            errs.append(f"позиция {i}: unit «{it['unit']}» не из списка: {', '.join(units)}")
        if not it["final_url"].startswith(("https://", "http://")):
            errs.append(f"позиция {i}: final_url должен начинаться с http(s)://")
        h = " ".join(it["header"].lower().split())
        if h and h in seen_headers:
            errs.append(f"позиция {i}: дубль header позиции {seen_headers[h]}: {it['header']}")
        seen_headers.setdefault(h, i)
        if it["final_url"] and it["final_url"] in seen_urls:
            warns.append(f"позиции {seen_urls[it['final_url']]} и {i} ведут на один адрес: {it['final_url']}")
        seen_urls.setdefault(it["final_url"], i)
        plan["offerings"].append(it)
    if errs:
        raise SystemExit("СТОП, ошибки файла цен:\n  " + "\n  ".join(errs))
    return plan, warns


def read_price_assets(ga, cid, ids, E):
    """Содержимое PRICE-ассетов по id."""
    out = {}
    if not ids:
        return out
    q = ("SELECT asset.id, asset.price_asset.type, asset.price_asset.price_qualifier, asset.price_asset.language_code, "
         f"asset.price_asset.price_offerings FROM asset WHERE asset.id IN ({', '.join(str(i) for i in sorted(ids))})")
    for r in ga.search(customer_id=cid, query=q):
        pa = r.asset.price_asset
        if not pa.price_offerings:
            continue
        out[r.asset.id] = {
            "type": E.PriceExtensionTypeEnum.PriceExtensionType.Name(pa.type_),
            "qualifier": E.PriceExtensionPriceQualifierEnum.PriceExtensionPriceQualifier.Name(pa.price_qualifier),
            "language": pa.language_code,
            "offerings": [{"header": o.header, "description": o.description, "price": o.price.amount_micros / 1_000_000,
                           "currency": o.price.currency_code,
                           "unit": E.PriceExtensionPriceUnitEnum.PriceExtensionPriceUnit.Name(o.unit),
                           "final_url": o.final_url, "final_mobile_url": o.final_mobile_url}
                          for o in pa.price_offerings]}
    return out


def content_key(a):
    """Содержимое ассета для сравнения «одинаково / нет»."""
    return (a["type"], a["qualifier"], a["language"],
            tuple((o["header"], o["description"], int(round(o["price"] * 1_000_000)), o["currency"], o["unit"],
                   o["final_url"], o.get("final_mobile_url") or "") for o in a["offerings"]))


def head(a):
    return f"{a['type']} | язык {a['language']} | квалификатор {a['qualifier']}"


def cell(o):
    if o is None:
        return "-"
    unit = "" if o["unit"] == "UNSPECIFIED" else f" {o['unit']}"
    return f"{o['price']:.2f} {o['currency']}{unit}, «{o['description']}»"


def print_diff(old, new):
    """Таблица по позициям; позиции сопоставляются по header."""
    old_by = {o["header"].lower(): o for o in (old["offerings"] if old else [])}
    print("    | Позиция | Было | Станет | Адрес |")
    print("    |---|---|---|---|")
    for o in new["offerings"]:
        was = old_by.pop(o["header"].lower(), None)
        url = "новый" if was is None else ("тот же" if was["final_url"] == o["final_url"] else "другой")
        print(f"    | {o['header']} | {cell(was)} | {cell(o)} | {url} |")
    for was in old_by.values():
        print(f"    | {was['header']} | {cell(was)} | - (позиции не будет) | - |")


def write_snapshot(client_folder, campaigns, links, assets):
    snap = client_stats_dir(client_folder) / f"snapshot_before_price_asset_{datetime.now():%Y%m%d_%H%M%S}.csv"
    with open(snap, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, restval="")
        w.writeheader()
        for camp_id, camp in campaigns.items():
            if not links[camp_id]:
                w.writerow({"campaign_id": camp_id, "campaign": camp["name"], "link": "PRICE-привязок не было"})
            for r in links[camp_id]:
                base = {"campaign_id": camp_id, "campaign": camp["name"], "link": r["link"], "link_status": r["status"],
                        "asset_id": r["asset_id"]}
                a = assets.get(r["asset_id"])
                if not a:
                    w.writerow(base)
                    continue
                for pos, o in enumerate(a["offerings"], 1):
                    w.writerow({**base, "type": a["type"], "qualifier": a["qualifier"], "language": a["language"], "pos": pos, **o})
    return snap


def print_rollback(cid, client_folder, campaigns, links, new_id):
    by_old, empty = {}, []
    for camp_id in campaigns:
        if not links[camp_id]:
            empty.append(camp_id)
        for r in links[camp_id]:
            by_old.setdefault(r["asset_id"], []).append(camp_id)
    base = f"--customer-id {cid} --client-folder {client_folder}"
    print("\nОткат (без --execute сначала покажет план):")
    done = set()
    for old, camps in by_old.items():
        if old == new_id:
            continue
        first = [c for c in camps if c not in done]
        extra = [c for c in camps if c in done]
        if first:
            print(f"  python gads_price_asset_swap.py {base} --campaign-id {' '.join(map(str, first))} --price-asset-id {old} --execute")
        for c in extra:
            print(f"  python gads_campaign_asset_link.py {base} --campaign-id {c} --field-type PRICE --link-assets {old} --execute")
        done.update(camps)
    for c in empty:
        print(f"  python gads_campaign_asset_link.py {base} --campaign-id {c} --field-type PRICE --unlink-assets {new_id or '<id нового>'} --execute")


def main():
    for stream in (sys.stdout, sys.stderr):   # польские буквы в консоли cp1251 не должны ронять скрипт после записи
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--client-folder", required=True, help="папка клиента для снимка «до» (Клиенты/<Имя>/Статистика)")
    ap.add_argument("--campaign-id", required=True, type=int, nargs="+", action="extend", help="одна или несколько кампаний")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--price-file", help="YAML с новыми ценами: будет создан новый ассет")
    src.add_argument("--price-asset-id", type=int, help="привязать готовый PRICE-ассет (в том числе откат), ничего не создавая")
    ap.add_argument("--execute", action="store_true", help="записать (по умолчанию validate_only)")
    args = ap.parse_args()

    cid = args.customer_id.replace("-", "").strip()
    camp_ids = list(dict.fromkeys(args.campaign_id))
    client = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    E = client.enums
    new, warns = (None, [])
    if args.price_file:
        new, warns = load_price_file(args.price_file, E)
        if args.execute and new["test"]:
            raise SystemExit("СТОП: в файле цен стоит test: true, такой файл не записывается. Подготовьте боевой файл без этого ключа.")
    ga = wrap_ga(client.get_service("GoogleAdsService"), SCRIPT)

    # ---------- состояние «до» ----------
    idl = ", ".join(map(str, camp_ids))
    campaigns, currency = {}, ""
    for r in ga.search(customer_id=cid, query=(
            "SELECT customer.currency_code, campaign.id, campaign.name, campaign.status, campaign.advertising_channel_type "
            f"FROM campaign WHERE campaign.id IN ({idl}) AND campaign.status != 'REMOVED'")):
        currency = r.customer.currency_code
        campaigns[r.campaign.id] = {"name": r.campaign.name,
                                    "status": E.CampaignStatusEnum.CampaignStatus.Name(r.campaign.status),
                                    "channel": E.AdvertisingChannelTypeEnum.AdvertisingChannelType.Name(r.campaign.advertising_channel_type)}
    missing = [c for c in camp_ids if c not in campaigns]
    if missing:
        raise SystemExit(f"СТОП: кампаний нет в аккаунте {cid} (или удалены): {missing}")
    campaigns = {c: campaigns[c] for c in camp_ids}
    links = {c: read_links(client, ga, cid, c, ["PRICE"]) for c in camp_ids}
    old_ids = {r["asset_id"] for rows in links.values() for r in rows}
    wanted = old_ids | ({args.price_asset_id} if args.price_asset_id else set())
    assets = read_price_assets(ga, cid, wanted, E)
    if args.price_asset_id:
        if args.price_asset_id not in assets:
            raise SystemExit(f"СТОП: в аккаунте {cid} нет PRICE-ассета {args.price_asset_id}.")
        new = assets[args.price_asset_id]

    if args.price_file:
        print(f"Файл цен: {new['path']}" + ("  [ТЕСТОВЫЙ: --execute запрещён]" if new["test"] else ""))
        foreign = sorted({o["currency"] for o in new["offerings"]} - {currency})
        if foreign:
            warns.append(f"валюта позиций {foreign} отличается от валюты аккаунта {currency}")
    for w in warns:
        print("ПРЕДУПРЕЖДЕНИЕ:", w)
    label = f"готовый ассет {args.price_asset_id}" if args.price_asset_id else "НОВЫЙ ассет"
    print(f"\nСтанет: {label}: {head(new)}; позиций {len(new['offerings'])}")
    for o in new["offerings"]:
        print(f"  {o['header']} ({len(o['header'])}) | {o['description']} ({len(o['description'])}) | {cell(o).split(',')[0]} | {o['final_url']}")

    for camp_id, camp in campaigns.items():
        print(f"\nКампания {camp_id} «{camp['name']}» ({camp['status']}, {camp['channel']}); PRICE-привязок: {len(links[camp_id])}")
        if not links[camp_id]:
            print("  БЫЛО: цен нет -> СТАНЕТ:", label)
            print_diff(None, new)
        for r in links[camp_id]:
            old = assets.get(r["asset_id"])
            same = old is not None and content_key(old) == content_key(new)
            keep = r["asset_id"] == args.price_asset_id
            action = "остаётся" if keep else "отвязать (сам ассет не меняется)"
            print(f"  БЫЛО: ассет {r['asset_id']} [{r['status']}] {head(old) if old else '(позиции не прочитаны)'} -> {action}"
                  + ("; содержимое совпадает с новым" if same and not keep else ""))
            if not keep:
                print_diff(old, new)

    # ---------- предупреждения о соседних привязках ----------
    for r in ga.search(customer_id=cid, query=(
            "SELECT campaign.id, ad_group.name, asset.id FROM ad_group_asset "
            f"WHERE campaign.id IN ({idl}) AND ad_group_asset.field_type = 'PRICE' AND ad_group_asset.status != 'REMOVED'")):
        print(f"\nПРЕДУПРЕЖДЕНИЕ: у группы «{r.ad_group.name}» (кампания {r.campaign.id}) свой PRICE {r.asset.id}: "
              "он перекрывает кампанийный, скрипт его не трогает")
    if old_ids:
        outside = [(a, where) for a, where in other_links(ga, cid, camp_ids[0], sorted(old_ids))
                   if not any(f"кампания {c} " in where for c in camp_ids)]
        if outside:
            print("\nСтарые ассеты привязаны ещё и здесь (эти привязки и сами ассеты не меняются):")
            for a, where in outside:
                print(f"  ассет {a}: {where}")
        else:
            print("\nДругих привязок старых ассетов не найдено.")

    snap = write_snapshot(args.client_folder, campaigns, links, assets)
    print(f"\nСнимок «до»: {snap}")

    # ---------- пакет ----------
    if args.price_file:
        already = all(len(links[c]) == 1 and links[c][0]["asset_id"] in assets
                      and content_key(assets[links[c][0]["asset_id"]]) == content_key(new) for c in camp_ids)
        if already:
            print("Изменений нет: у всех указанных кампаний уже привязан ассет с таким содержимым.")
            return
    ops = []
    if args.price_asset_id:
        asset_rn = f"customers/{cid}/assets/{args.price_asset_id}"
    else:
        asset_rn = f"customers/{cid}/assets/-1"
        ops.append(price_asset_op(client, asset_rn, new["type"], new["qualifier"], new["language"], new["offerings"]))
    for camp_id in camp_ids:
        for r in links[camp_id]:
            if r["asset_id"] != args.price_asset_id:
                ops.append(unlink_op(client, r["link"]))
        if args.price_asset_id not in {r["asset_id"] for r in links[camp_id]}:   # в режиме --price-file всегда True
            ops.append(link_op(client, cid, camp_id, asset_rn, "PRICE"))
    if not ops:
        print("Изменений нет: у всех указанных кампаний уже привязан только этот ассет.")
        return
    n_remove = sum(1 for c in camp_ids for r in links[c] if r["asset_id"] != args.price_asset_id)
    n_create = 1 if args.price_file else 0
    print(f"Операций: {len(ops)} (создать ассет {n_create}, отвязать {n_remove}, привязать {len(ops) - n_remove - n_create})")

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
            loc = " > ".join(str(e.field_name) for e in err.location.field_path_elements)
            print(f"  - {err.message} [{loc}]")
        raise SystemExit(1)

    if not args.execute:
        print("Проверка Google пройдена. НИЧЕГО не изменено (validate_only). Запись - с --execute.")
        print_rollback(cid, args.client_folder, campaigns, links, args.price_asset_id)
        return

    # ---------- чтение обратно ----------
    new_id = args.price_asset_id or int(resp.mutate_operation_responses[0].asset_result.resource_name.split("/")[-1])
    print(f"\nЗАПИСАНО. Ассет: {new_id}. Чтение обратно:")
    after = {c: read_links(client, ga, cid, c, ["PRICE"]) for c in camp_ids}
    got = read_price_assets(ga, cid, {new_id}, E).get(new_id)
    ok = got is not None and content_key(got) == content_key(new)
    print(f"  содержимое ассета {new_id}: {'совпадает с планом' if ok else 'НЕ совпадает с планом'}")
    for o in (got["offerings"] if got else []):
        print(f"    {o['header']} | {cell(o)} | {o['final_url']}")
    for camp_id in camp_ids:
        state = [(r["asset_id"], r["status"]) for r in after[camp_id]]
        good = [a for a, _ in state] == [new_id]
        ok = ok and good
        print(f"  кампания {camp_id}: PRICE-привязки {state} {'- как в плане' if good else '- НЕ как в плане'}")
    print("Результат совпадает с планом." if ok else "ВНИМАНИЕ: результат НЕ совпал с планом, проверить вручную.")
    print_rollback(cid, args.client_folder, campaigns, links, new_id)


if __name__ == "__main__":
    main()
