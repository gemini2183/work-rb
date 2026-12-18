#!/usr/bin/env python
# coding: utf-8
"""Статус одобрения объявлений Google Ads (политики): ТОЛЬКО ЧТЕНИЕ.

Зачем: после правок/запуска быстро увидеть, какие объявления одобрены, на ревью, ограничены или отклонены, и по какой теме
политики. Выводов не делает. Привязки к клиенту или кампании нет: всё через аргументы.

Что печатает:
  [1] ad_group_ad (Search RSA, Demand Gen, прочие типы): кампания, группа, ad id, тип, ad_group_ad.status,
      policy_summary.approval_status, review_status, policy_topic_entries (тема:тип), ad_strength (для RSA).
  [2] PMax asset groups (только если попали в фильтр): статус, ad_strength, primary_status и его причины.

Режим: только чтение, ничего не пишет в кабинет.

    python gads_ad_approval_status.py --customer-id 755-278-1705
    python gads_ad_approval_status.py --customer-id 7552781705 --campaign-id 24650576338,111 --status-filter ENABLED
    --status-filter: статус объявления (ENABLED/PAUSED) ИЛИ approval_status (APPROVED/DISAPPROVED/APPROVED_LIMITED/
    AREA_OF_INTEREST_ONLY/UNKNOWN); можно несколько через запятую. По умолчанию REMOVED не показываются.
Запускать из каталога Скрипты (secrets/google-ads.yaml относительно него). Дата создания: 2026-12-18.
"""
import argparse
import datetime as dt
from google.ads.googleads.client import GoogleAdsClient

from gads_stats import GOOGLE_ADS_YAML, get_ads_service

_CL = None
APPROVAL = {"APPROVED", "DISAPPROVED", "APPROVED_LIMITED", "AREA_OF_INTEREST_ONLY", "UNKNOWN", "UNSPECIFIED"}
STATUS = {"ENABLED", "PAUSED", "REMOVED"}


def enum_name(enum_type, field, value):
    global _CL
    if _CL is None:
        _CL = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    return getattr(_CL.enums, enum_type).DESCRIPTOR.enum_types_by_name[field].values_by_number[value].name


def q(svc, cid, query):
    out = []
    for b in svc.search_stream(customer_id=cid, query=query):
        out.extend(b.results)
    return out


def topics(ps):
    res = []
    for t in ps.policy_topic_entries:
        res.append(f"{t.topic}:{enum_name('PolicyTopicEntryTypeEnum', 'PolicyTopicEntryType', t.type_)}")
    return "; ".join(res) or "-"


def main():
    ap = argparse.ArgumentParser(description="Статус одобрения объявлений Google Ads (только чтение)")
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--campaign-id", help="id кампании, несколько через запятую; без параметра - все кампании аккаунта")
    ap.add_argument("--status-filter", help="статус объявления или approval_status, через запятую")
    a = ap.parse_args()
    cid = a.customer_id.replace("-", "")

    where = ["ad_group_ad.status != 'REMOVED'"]
    camp_ids = []
    if a.campaign_id:
        camp_ids = [x.strip() for x in a.campaign_id.split(",") if x.strip()]
        if not all(x.isdigit() for x in camp_ids):
            ap.error("--campaign-id: только цифры, через запятую")
        where.append(f"campaign.id IN ({','.join(camp_ids)})")
    flt = [x.strip().upper() for x in (a.status_filter or "").split(",") if x.strip()]
    bad = [x for x in flt if x not in APPROVAL | STATUS]
    if bad:
        ap.error(f"--status-filter: неизвестные значения {bad}")
    st_f = [x for x in flt if x in STATUS]
    ap_f = [x for x in flt if x in APPROVAL]
    if st_f:
        where.append("ad_group_ad.status IN (" + ",".join(f"'{x}'" for x in st_f) + ")")
    if ap_f:
        where.append("ad_group_ad.policy_summary.approval_status IN (" + ",".join(f"'{x}'" for x in ap_f) + ")")

    login = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML).login_customer_id
    svc = get_ads_service(login)

    print(f"=== Одобрение объявлений, customer {cid}, {dt.datetime.now():%Y-%m-%d %H:%M} (чтение) ===")
    print(f"    кампании: {','.join(camp_ids) or 'все'}; фильтр: {','.join(flt) or 'нет'}")
    rows = q(svc, cid, f"""SELECT campaign.id, campaign.name, ad_group.name, ad_group_ad.ad.id, ad_group_ad.ad.type,
        ad_group_ad.status, ad_group_ad.ad_strength, ad_group_ad.policy_summary.approval_status,
        ad_group_ad.policy_summary.review_status, ad_group_ad.policy_summary.policy_topic_entries
        FROM ad_group_ad WHERE {' AND '.join(where)} ORDER BY campaign.name, ad_group.name, ad_group_ad.ad.id""")

    print("\n[1] Объявления (ad_group_ad):")
    print("кампания | группа | ad id | тип | статус | approval | review | политики (тема:тип) | ad_strength")
    cnt = {}
    for x in rows:
        g = x.ad_group_ad
        ps = g.policy_summary
        appr = enum_name("PolicyApprovalStatusEnum", "PolicyApprovalStatus", ps.approval_status)
        cnt[appr] = cnt.get(appr, 0) + 1
        strength = enum_name("AdStrengthEnum", "AdStrength", g.ad_strength)
        ty = enum_name("AdTypeEnum", "AdType", g.ad.type_)
        print(f"{x.campaign.name} ({x.campaign.id}) | {x.ad_group.name} | {g.ad.id} | {ty} | "
              f"{enum_name('AdGroupAdStatusEnum', 'AdGroupAdStatus', g.status)} | {appr} | "
              f"{enum_name('PolicyReviewStatusEnum', 'PolicyReviewStatus', ps.review_status)} | {topics(ps)} | "
              f"{strength if ty == 'RESPONSIVE_SEARCH_AD' else '-'}")
    print(f"Итого объявлений: {len(rows)}; по approval: {cnt or 'нет'}")

    awhere = ["asset_group.status != 'REMOVED'"]
    if camp_ids:
        awhere.append(f"campaign.id IN ({','.join(camp_ids)})")
    ag_rows = q(svc, cid, f"""SELECT campaign.id, campaign.name, asset_group.id, asset_group.name, asset_group.status,
        asset_group.ad_strength, asset_group.primary_status, asset_group.primary_status_reasons
        FROM asset_group WHERE {' AND '.join(awhere)} ORDER BY campaign.name, asset_group.name""")
    print("\n[2] PMax asset groups:")
    if not ag_rows:
        print("    нет (в выбранных кампаниях asset groups не найдены)")
    for x in ag_rows:
        g = x.asset_group
        reasons = ", ".join(enum_name("AssetGroupPrimaryStatusReasonEnum", "AssetGroupPrimaryStatusReason", r)
                            for r in g.primary_status_reasons) or "-"
        print(f"{x.campaign.name} ({x.campaign.id}) | {g.name} | {g.id} | "
              f"{enum_name('AssetGroupStatusEnum', 'AssetGroupStatus', g.status)} | "
              f"primary {enum_name('AssetGroupPrimaryStatusEnum', 'AssetGroupPrimaryStatus', g.primary_status)} | "
              f"{reasons} | strength {enum_name('AdStrengthEnum', 'AdStrength', g.ad_strength)}")


if __name__ == "__main__":
    main()
