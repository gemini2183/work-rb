#!/usr/bin/env python
# coding: utf-8
"""Demand Gen: замена товарного объявления (DEMAND_GEN_PRODUCT_AD) с новым описанием / заголовком - Google Ads API, любой клиент.

Зачем: заменить текст товарного объявления Demand Gen (description / headline).
Два способа (--mode):
  inplace  (по умолчанию) - AdService.mutate_ads, маска demand_gen_product_ad.description.text / headline.text; id объявления и
                            его история сохраняются. validate_only принял это 2026-12-17; реальная запись (--execute) НЕ проверена,
                            после неё объявление уходит на повторную модерацию;
  recreate - запасной вариант, если inplace отклонён: создать новое + удалить старое.
Схема recreate - ОДНОЙ атомарной операцией GoogleAdsService.mutate (всё или ничего): читает старое объявление из кабинета (название,
headline, description, business_name, logo, final_urls, breadcrumb1/2, кнопка, tracking_url_template, группа), создаёт новое
объявление в той же группе с теми же полями, где --description / --headline заменены, и удаляет (REMOVE) старое. Статус нового =
статусу старого. Лимиты: description 90, headline 40 (LIMITS из gads_dg_product_builder.py).
Не делает: другие поля (логотип, URL, кнопку менять нельзя - берутся из старого), включение/пауза кампании, группы и товары.
Привязок к клиенту и кампании в коде нет.

Режимы:
  без флагов     - validate_only: чтение, план «было -> станет», Google проверяет атомарный запрос, ничего не меняется;
  --execute      - запись (создать новое + удалить старое одним запросом) и чтение обратно;
  --read-back    - только чтение: активные товарные объявления кампании / группы (можно вместе с --execute для явной проверки).
Выбор объявления: --campaign-id или --ad-group-id; если в области несколько не удалённых товарных объявлений - обязателен --ad-id.
Ключи API берутся из gads_stats.GOOGLE_ADS_YAML (запускать из папки Скрипты), в вывод не печатаются.

Использование (из папки Скрипты, PYTHONUTF8=1):
    python gads_dg_product_ad_replace.py --customer-id 8826134558 --campaign-id 24640053728 --ad-id 834960488040 --description "..."
    python gads_dg_product_ad_replace.py ... --execute
    python gads_dg_product_ad_replace.py --customer-id ... --campaign-id ... --read-back

Дата создания: 2026-12-17.
"""
import argparse
import sys
from pathlib import Path

from gads_dg_product_builder import LIMITS

SCRIPT = "gads_dg_product_ad_replace"
HERE = Path(__file__).resolve().parent
P = "ad_group_ad.ad.demand_gen_product_ad."


def read_ads(ga, E, cid, campaign_id=None, ad_group_id=None, ad_id=None):
    where = ["ad_group_ad.status != 'REMOVED'", "ad_group_ad.ad.type = DEMAND_GEN_PRODUCT_AD"]
    if campaign_id:
        where.append(f"campaign.id = {int(campaign_id)}")
    if ad_group_id:
        where.append(f"ad_group.id = {int(ad_group_id)}")
    if ad_id:
        where.append(f"ad_group_ad.ad.id = {int(ad_id)}")
    q = ("SELECT campaign.id, campaign.name, ad_group.id, ad_group.name, ad_group_ad.resource_name, ad_group_ad.ad_group, ad_group_ad.status, "
         "ad_group_ad.ad.id, ad_group_ad.ad.name, ad_group_ad.ad.final_urls, ad_group_ad.ad.tracking_url_template, "
         f"ad_group_ad.policy_summary.approval_status, {P}headline, {P}description, {P}business_name, {P}logo_image, "
         f"{P}breadcrumb1, {P}breadcrumb2, {P}call_to_action FROM ad_group_ad WHERE " + " AND ".join(where))
    return list(ga.search(customer_id=cid, query=q))


def describe(E, row):
    a = row.ad_group_ad
    d = a.ad.demand_gen_product_ad
    return (f"объявление {a.ad.id} | группа {row.ad_group.id} «{row.ad_group.name}» | кампания {row.campaign.id} «{row.campaign.name}» | "
            f"{E.AdGroupAdStatusEnum.AdGroupAdStatus.Name(a.status)} | "
            f"{E.PolicyApprovalStatusEnum.PolicyApprovalStatus.Name(a.policy_summary.approval_status)}\n"
            f"   headline: «{d.headline.text}» ({len(d.headline.text)}/{LIMITS['headline']})\n"
            f"   description: «{d.description.text}» ({len(d.description.text)}/{LIMITS['description']})\n"
            f"   business_name: «{d.business_name.text}» | logo: {d.logo_image.asset} | path: {d.breadcrumb1}/{d.breadcrumb2} | "
            f"кнопка: {d.call_to_action.asset or '-'}\n"
            f"   final_urls: {list(a.ad.final_urls)} | tracking: {a.ad.tracking_url_template or '-'}")


def build_ops(client, row, new_desc, new_headline):
    """Две операции в одном запросе: создать новое, удалить старое (временный id не нужен - объявления не ссылаются друг на друга)."""
    old = row.ad_group_ad
    d = old.ad.demand_gen_product_ad
    create = client.get_type("MutateOperation")
    aga = create.ad_group_ad_operation.create
    aga.ad_group = old.ad_group
    aga.status = old.status
    aga.ad.name = old.ad.name
    aga.ad.final_urls.extend(old.ad.final_urls)
    if old.ad.tracking_url_template:
        aga.ad.tracking_url_template = old.ad.tracking_url_template
    p = aga.ad.demand_gen_product_ad
    p.headline.text = new_headline or d.headline.text
    p.description.text = new_desc or d.description.text
    p.business_name.text = d.business_name.text
    p.logo_image.asset = d.logo_image.asset
    if d.breadcrumb1:
        p.breadcrumb1 = d.breadcrumb1
    if d.breadcrumb2:
        p.breadcrumb2 = d.breadcrumb2
    if d.call_to_action.asset:
        p.call_to_action.asset = d.call_to_action.asset
    remove = client.get_type("MutateOperation")
    remove.ad_group_ad_operation.remove = old.resource_name
    return [create, remove]


def build_inplace(client, cid, row, new_desc, new_headline):
    op = client.get_type("AdOperation")
    op.update.resource_name = f"customers/{cid}/ads/{row.ad_group_ad.ad.id}"
    p = op.update.demand_gen_product_ad
    if new_headline:
        p.headline.text = new_headline
        op.update_mask.paths.append("demand_gen_product_ad.headline.text")
    if new_desc:
        p.description.text = new_desc
        op.update_mask.paths.append("demand_gen_product_ad.description.text")
    return op


def main():
    ap = argparse.ArgumentParser(description="Demand Gen: заменить товарное объявление (создать новое + удалить старое); запись только с --execute")
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--campaign-id", type=int)
    ap.add_argument("--ad-group-id", type=int)
    ap.add_argument("--ad-id", type=int, help="какое объявление заменить (обязателен, если в области их несколько)")
    ap.add_argument("--description", help=f"новое описание (до {LIMITS['description']} знаков)")
    ap.add_argument("--headline", help=f"новый заголовок (до {LIMITS['headline']} знаков), необязателен")
    ap.add_argument("--mode", choices=("inplace", "recreate"), default="inplace", help="inplace - правка текста на месте (по умолчанию); recreate - создать новое + удалить старое")
    ap.add_argument("--execute", action="store_true", help="реально создать новое и удалить старое. Без флага - validate_only")
    ap.add_argument("--read-back", action="store_true", help="только прочитать товарные объявления области")
    args = ap.parse_args()

    if not (args.campaign_id or args.ad_group_id):
        raise SystemExit("нужен --campaign-id или --ad-group-id")
    if not args.read_back:
        if not (args.description or args.headline):
            raise SystemExit("нужен --description и/или --headline")
        for key, val in (("description", args.description), ("headline", args.headline)):
            if val is not None and not 0 < len(val) <= LIMITS[key]:
                raise SystemExit(f"{key}: {len(val)} знаков, лимит {LIMITS[key]}")

    from google.ads.googleads.client import GoogleAdsClient
    from google.ads.googleads.errors import GoogleAdsException
    from gads_stats import GOOGLE_ADS_YAML
    from gads_quota_ledger import record_mutate, wrap_ga

    cid = args.customer_id.replace("-", "").strip()
    client = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    ga = wrap_ga(client.get_service("GoogleAdsService"), SCRIPT)
    E = client.enums
    try:
        rows = read_ads(ga, E, cid, args.campaign_id, args.ad_group_id, args.ad_id)
        if args.read_back:
            print(f"=== Товарных объявлений (не удалённых): {len(rows)} ===")
            for r in rows:
                print(describe(E, r))
            return
        if not rows:
            raise SystemExit("товарных объявлений (DEMAND_GEN_PRODUCT_AD, не удалённых) в области нет" +
                             (f" с id {args.ad_id}" if args.ad_id else ""))
        if len(rows) > 1:
            print("Найдено несколько объявлений:")
            for r in rows:
                print(describe(E, r))
            raise SystemExit("укажи --ad-id")
        row = rows[0]
        d = row.ad_group_ad.ad.demand_gen_product_ad
        print("=== Было ===")
        print(describe(E, row))
        print("=== Станет (" + ("текст правится на месте" if args.mode == "inplace" else "новое объявление создаётся, старое удаляется") + ") ===")
        if args.headline:
            print(f"   headline: «{d.headline.text}» -> «{args.headline}»")
        if args.description:
            print(f"   description: «{d.description.text}» -> «{args.description}»")
        print("   остальные поля - как у старого" + ("; ad id сохраняется" if args.mode == "inplace" else "; новый ad id назначит Google"))
        if (args.headline or d.headline.text) == d.headline.text and (args.description or d.description.text) == d.description.text:
            raise SystemExit("новые тексты совпадают со старыми - менять нечего")
        if args.mode == "inplace":
            op = build_inplace(client, cid, row, args.description, args.headline)
            request = client.get_type("MutateAdsRequest")
            request.customer_id = cid
            request.operations.append(op)
            request.validate_only = not args.execute
            print(f"\nAdService.mutate_ads: 1 операция (update, маска {list(op.update_mask.paths)}), validate_only={not args.execute}")
            record_mutate(SCRIPT, 1, validate_only=not args.execute)
            response = client.get_service("AdService").mutate_ads(request=request)
        else:
            ops = build_ops(client, row, args.description, args.headline)
            request = client.get_type("MutateGoogleAdsRequest")
            request.customer_id = cid
            request.mutate_operations.extend(ops)
            request.validate_only = not args.execute
            print(f"\nатомарный запрос: {len(ops)} операции (create + remove), validate_only={not args.execute}")
            record_mutate(SCRIPT, len(ops), validate_only=not args.execute)
            response = client.get_service("GoogleAdsService").mutate(request=request)
    except GoogleAdsException as ex:
        print("ОШИБКА от Google Ads (запрос атомарный: ничего не изменено):")
        for e in ex.failure.errors:
            loc = ".".join(str(getattr(el, "field_name", "")) for el in e.location.field_path_elements)
            print(f"  {e.error_code} | {e.message} | {loc}")
        raise SystemExit(1)

    if not args.execute:
        print("Проверка пройдена. НИЧЕГО не изменено (validate_only).")
        print("Не проверяется в этом режиме: реальная модерация нового объявления, показ.")
        return
    if args.mode == "inplace":
        print("  обновлено:", response.results[0].resource_name)
    else:
        for r in response.mutate_operation_responses:
            kind = r.WhichOneof("response")
            print(" ", kind, getattr(r, kind).resource_name)
    print("\n=== Прочитано обратно ===")
    for r in read_ads(ga, E, cid, args.campaign_id, args.ad_group_id):
        print(describe(E, r))


if __name__ == "__main__":
    sys.exit(main())
