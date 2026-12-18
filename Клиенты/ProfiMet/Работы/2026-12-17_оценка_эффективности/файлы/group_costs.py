# coding: utf-8
"""Только чтение. Клики/расход групп кампании за окно. Аргументы: --customer-id --campaign-id --from --to --out"""
import argparse, sys, csv
sys.path.insert(0, r"D:\GitHub\work-rb\Скрипты")
from google.ads.googleads.client import GoogleAdsClient
from gads_stats import GOOGLE_ADS_YAML
ap = argparse.ArgumentParser()
for k in ["--customer-id","--campaign-id","--from","--to","--out"]: ap.add_argument(k, required=True)
a = ap.parse_args()
ga = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML).get_service("GoogleAdsService")
q = f"SELECT ad_group.id, ad_group.name, metrics.clicks, metrics.cost_micros FROM ad_group WHERE campaign.id = {a.campaign_id} AND segments.date BETWEEN '{getattr(a,'from')}' AND '{a.to}'"
agg = {}
for b in ga.search_stream(customer_id=a.customer_id, query=q):
    for r in b.results:
        x = agg.setdefault((r.ad_group.id, r.ad_group.name), [0, 0]); x[0] += r.metrics.clicks; x[1] += r.metrics.cost_micros
with open(a.out, "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["group_id","group","clicks","cost"]); [w.writerow([k[0],k[1],v[0],round(v[1]/1e6,2)]) for k,v in agg.items()]
