# coding: utf-8
"""Только чтение. Конверсии кампаний/групп по конверсионным действиям за окно (GAQL, как campaign_slices.py).
Аргументы: --customer-id --from --to --campaigns id,id --mode daily|group --out csv
Столбцы: conversions и all_conversions по действию; дата = дата клика (segments.date). Для даты конверсии - segments.conversion_date не смешивать,
здесь второй прогон --by-conv-date использует metrics.all_conversions_by_conversion_date."""
import argparse, sys, csv
sys.path.insert(0, r"D:\GitHub\work-rb\Скрипты")
from google.ads.googleads.client import GoogleAdsClient
from gads_stats import GOOGLE_ADS_YAML
ap = argparse.ArgumentParser()
ap.add_argument("--customer-id", required=True); ap.add_argument("--from", dest="d0", required=True); ap.add_argument("--to", dest="d1", required=True)
ap.add_argument("--campaigns", required=True); ap.add_argument("--mode", choices=["daily", "group"], required=True)
ap.add_argument("--by-conv-date", action="store_true"); ap.add_argument("--out", required=True)
a = ap.parse_args()
c = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML); ga = c.get_service("GoogleAdsService")
ids = ",".join(a.campaigns.split(","))
if a.by_conv_date:
    m = "metrics.conversions_by_conversion_date, metrics.all_conversions_by_conversion_date"
else:
    m = "metrics.conversions, metrics.all_conversions"
if a.mode == "daily":
    sel = "campaign.id, campaign.name, segments.date, segments.conversion_action_name, segments.conversion_action"
    fr = "campaign"; w = f"campaign.id IN ({ids})"
else:
    sel = "campaign.id, ad_group.id, ad_group.name, segments.conversion_action_name, segments.conversion_action"
    fr = "ad_group"; w = f"campaign.id IN ({ids})"
q = f"SELECT {sel}, {m} FROM {fr} WHERE segments.date BETWEEN '{a.d0}' AND '{a.d1}' AND {w}"
rows = []
for b in ga.search_stream(customer_id=a.customer_id, query=q):
    for r in b.results:
        s = r.segments
        v = (r.metrics.conversions_by_conversion_date, r.metrics.all_conversions_by_conversion_date) if a.by_conv_date else (r.metrics.conversions, r.metrics.all_conversions)
        if v[0] == 0 and v[1] == 0: continue
        rows.append([r.campaign.id, r.campaign.name, (s.date if a.mode == "daily" else r.ad_group.id), ("" if a.mode == "daily" else r.ad_group.name), s.conversion_action_name, s.conversion_action.split("/")[-1], v[0], v[1]])
with open(a.out, "w", newline="", encoding="utf-8") as f:
    w_ = csv.writer(f); w_.writerow(["campaign_id", "campaign", "date_or_group_id", "group", "action", "action_id", "conv", "all_conv"]); w_.writerows(rows)
print(len(rows), "rows ->", a.out)
