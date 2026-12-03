# разовое чтение: Quality Score, оценки ставок по позиции, RSA, ассеты, невалидные клики, click_view
import sys, os
sys.dont_write_bytecode = True
OUT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, OUT)
exec(open(os.path.join(OUT, "pos.py"), encoding="utf-8").read().split("M = {24331208797")[0])
import json

M = {24331208797: "main", 24447075486: "labh", 24460857016: "es"}
IDS = ",".join(str(i) for i in M)
rng = "segments.date BETWEEN '2026-11-01' AND '2026-11-29'"
pd.set_option("display.max_rows", 500)
pd.set_option("display.max_colwidth", 80)


def run(name, query, show=True):
    try:
        d = q(query)
    except Exception as e:
        print(f"== {name}: ERROR {str(e)[:600]}")
        return pd.DataFrame()
    if "campaign.id" in d:
        d.insert(0, "c", d["campaign.id"].astype("int64").map(M))
        d = d.drop(columns=["campaign.id"])
    d.columns = [x.replace("ad_group_criterion.", "").replace("metrics.", "").replace("quality_info.", "").replace("position_estimates.", "") for x in d.columns]
    d.to_csv(f"{OUT}/{name}.csv", index=False, encoding="utf-8-sig")
    print(f"== {name}: rows {len(d)}")
    if show and len(d):
        print(d.to_csv(index=False, sep="|"))
    return d


run("qs_enabled_keywords", f"""SELECT campaign.id, ad_group.name, ad_group.status, ad_group_criterion.keyword.text, ad_group_criterion.keyword.match_type, ad_group_criterion.quality_info.quality_score, ad_group_criterion.quality_info.search_predicted_ctr, ad_group_criterion.quality_info.creative_quality_score, ad_group_criterion.quality_info.post_click_quality_score, ad_group_criterion.effective_cpc_bid_micros, ad_group_criterion.position_estimates.first_page_cpc_micros, ad_group_criterion.position_estimates.top_of_page_cpc_micros, ad_group_criterion.position_estimates.first_position_cpc_micros, ad_group_criterion.system_serving_status, ad_group_criterion.approval_status, metrics.impressions, metrics.clicks, metrics.cost_micros FROM keyword_view WHERE campaign.id IN ({IDS}) AND ad_group_criterion.status='ENABLED' AND ad_group.status='ENABLED' AND {rng}""")
run("qs_all_with_impr", f"""SELECT campaign.id, ad_group.name, ad_group.status, ad_group_criterion.keyword.text, ad_group_criterion.status, ad_group_criterion.quality_info.quality_score, ad_group_criterion.quality_info.search_predicted_ctr, ad_group_criterion.quality_info.creative_quality_score, ad_group_criterion.quality_info.post_click_quality_score, metrics.impressions, metrics.clicks, metrics.cost_micros FROM keyword_view WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.impressions>0""", show=False)
run("hist_qs_weekly", f"""SELECT campaign.id, segments.week, ad_group_criterion.keyword.text, metrics.historical_quality_score, metrics.historical_search_predicted_ctr, metrics.historical_creative_quality_score, metrics.historical_landing_page_quality_score, metrics.impressions FROM keyword_view WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.impressions>20""", show=False)
run("rsa_ads", f"""SELECT campaign.id, ad_group.name, ad_group.status, ad_group_ad.ad.id, ad_group_ad.status, ad_group_ad.ad_strength, ad_group_ad.policy_summary.approval_status, ad_group_ad.policy_summary.review_status, ad_group_ad.ad.final_urls, ad_group_ad.ad.responsive_search_ad.path1, ad_group_ad.ad.responsive_search_ad.path2, ad_group_ad.ad.responsive_search_ad.headlines, ad_group_ad.ad.responsive_search_ad.descriptions, metrics.impressions, metrics.clicks, metrics.cost_micros FROM ad_group_ad WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.impressions>0""", show=False)
run("rsa_combos", f"""SELECT campaign.id, ad_group.name, ad_group_ad.ad.id, ad_group_ad_asset_combination_view.served_assets, metrics.impressions FROM ad_group_ad_asset_combination_view WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.impressions>0 ORDER BY metrics.impressions DESC LIMIT 60""", show=False)
run("campaign_assets_perf", f"""SELECT campaign.id, asset.id, asset.type, campaign_asset.field_type, campaign_asset.status, campaign_asset.primary_status, asset.policy_summary.approval_status, asset.sitelink_asset.link_text, asset.sitelink_asset.description1, asset.callout_asset.callout_text, asset.structured_snippet_asset.header, asset.structured_snippet_asset.values, asset.call_asset.phone_number, asset.name, metrics.impressions, metrics.clicks FROM campaign_asset WHERE campaign.id IN ({IDS}) AND {rng}""", show=False)
run("adgroup_assets_perf", f"""SELECT campaign.id, ad_group.name, asset.id, asset.type, ad_group_asset.field_type, ad_group_asset.status, ad_group_asset.primary_status, asset.policy_summary.approval_status, asset.sitelink_asset.link_text, asset.callout_asset.callout_text, asset.name, metrics.impressions, metrics.clicks FROM ad_group_asset WHERE campaign.id IN ({IDS}) AND {rng}""", show=False)
run("customer_assets_perf", f"""SELECT asset.id, asset.type, customer_asset.field_type, customer_asset.status, customer_asset.primary_status, asset.policy_summary.approval_status, asset.sitelink_asset.link_text, asset.callout_asset.callout_text, asset.structured_snippet_asset.values, asset.call_asset.phone_number, asset.name, metrics.impressions, metrics.clicks FROM customer_asset WHERE {rng}""", show=False)
run("assets_shown_by_type", f"""SELECT campaign.id, segments.asset_interaction_target.asset, segments.asset_interaction_target.interaction_on_this_asset, metrics.impressions, metrics.clicks FROM campaign_asset WHERE campaign.id IN ({IDS}) AND {rng}""", show=False)
run("click_types", f"""SELECT campaign.id, segments.click_type, metrics.clicks, metrics.cost_micros FROM campaign WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.clicks>0""")
run("invalid_clicks", f"""SELECT campaign.id, segments.date, metrics.clicks, metrics.invalid_clicks, metrics.invalid_click_rate, metrics.cost_micros FROM campaign WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.impressions>0""", show=False)
run("calls_view", "SELECT campaign.id, call_view.start_call_date_time, call_view.call_duration_seconds, call_view.call_status, call_view.type, call_view.caller_area_code FROM call_view WHERE call_view.start_call_date_time >= '2026-11-01 00:00:00'")
run("phone_metrics", f"""SELECT campaign.id, metrics.phone_calls, metrics.phone_impressions FROM campaign WHERE campaign.id IN ({IDS}) AND {rng}""")

# click_view: только по одному дню за запрос
cv = []
for i in range(1, 30):
    day = f"2026-11-{i:02d}"
    try:
        d = q(f"SELECT campaign.id, ad_group.name, segments.date, segments.device, segments.slot, click_view.gclid, click_view.keyword_info.text, click_view.page_number, click_view.location_of_presence.most_specific, click_view.area_of_interest.most_specific, click_view.location_of_presence.city, metrics.clicks FROM click_view WHERE segments.date = '{day}' AND campaign.id IN ({IDS})")
    except Exception as e:
        print(day, "click_view ERROR", str(e)[:400])
        break
    if len(d):
        cv.append(d)
if cv:
    cv = pd.concat(cv)
    geo = {}
    ids = set()
    for col in ("click_view.location_of_presence.most_specific", "click_view.location_of_presence.city"):
        if col in cv:
            ids |= set(cv[col].dropna())
    if ids:
        lst = ",".join(f"'{x}'" for x in ids)
        g = q(f"SELECT geo_target_constant.resource_name, geo_target_constant.canonical_name FROM geo_target_constant WHERE geo_target_constant.resource_name IN ({lst})")
        raw = []
        for b in svc.search_stream(customer_id="2136216123", query=f"SELECT geo_target_constant.resource_name, geo_target_constant.canonical_name FROM geo_target_constant WHERE geo_target_constant.resource_name IN ({lst})"):
            for r in b.results:
                geo[r.geo_target_constant.resource_name] = r.geo_target_constant.canonical_name
    for col in list(cv.columns):
        if col.startswith("click_view.location_of_presence") or col.startswith("click_view.area_of_interest"):
            cv[col] = cv[col].map(lambda v: geo.get(v, v))
    cv.insert(0, "c", cv["campaign.id"].astype("int64").map(M))
    cv.to_csv(f"{OUT}/click_view_nov.csv", index=False, encoding="utf-8-sig")
    print("== click_view rows", len(cv))
    print(cv.drop(columns=["campaign.id", "click_view.gclid"]).to_csv(index=False, sep="|"))
