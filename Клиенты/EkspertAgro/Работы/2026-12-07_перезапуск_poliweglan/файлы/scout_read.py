# -*- coding: utf-8 -*-
"""Разовое чтение (только search_stream) того, чего нет в готовых скриптах. Ничего не пишет в кабинет."""
import json
import sys

sys.path.insert(0, r"D:\GitHub\work-rb\Скрипты")

from google.ads.googleads.client import GoogleAdsClient
from google.protobuf.json_format import MessageToDict

from gads_stats import GOOGLE_ADS_YAML
from gads_quota_ledger import wrap_ga

CID = "8826134558"
CAMP = "23337339547"
OUT = sys.argv[1]

client = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
ga = wrap_ga(client.get_service("GoogleAdsService"), "scout_read_poliweglan")

result = {}


def run(key, q):
    rows = []
    try:
        for batch in ga.search_stream(customer_id=CID, query=q):
            for r in batch.results:
                rows.append(MessageToDict(getattr(r, "_pb", r), preserving_proto_field_name=True))
    except Exception as e:  # noqa
        rows = {"error": str(e)[:900]}
    result[key] = rows
    print(key, len(rows) if isinstance(rows, list) else rows)


W = f"campaign.id = {CAMP}"

run("campaign", f"""SELECT campaign.id, campaign.name, campaign.status, campaign.primary_status,
 campaign.primary_status_reasons, campaign.serving_status, campaign.bidding_strategy_type,
 campaign.manual_cpc.enhanced_cpc_enabled, campaign.url_custom_parameters, campaign.tracking_url_template,
 campaign.final_url_suffix, campaign.ai_max_setting.enable_ai_max, campaign.asset_automation_settings,
 campaign.dynamic_search_ads_setting.domain_name, campaign.dynamic_search_ads_setting.language_code,
 campaign.dynamic_search_ads_setting.use_supplied_urls_only,
 campaign.network_settings.target_google_search, campaign.network_settings.target_search_network,
 campaign.network_settings.target_content_network, campaign.network_settings.target_partner_search_network,
 campaign.ad_serving_optimization_status, campaign.start_date_time, campaign.end_date_time,
 campaign.keyword_match_type, campaign_budget.amount_micros, campaign_budget.explicitly_shared,
 campaign.selective_optimization.conversion_actions
 FROM campaign WHERE {W}""")

run("campaign_criteria", f"""SELECT campaign_criterion.criterion_id, campaign_criterion.type, campaign_criterion.negative,
 campaign_criterion.bid_modifier, campaign_criterion.location.geo_target_constant,
 campaign_criterion.user_list.user_list, campaign_criterion.user_interest.user_interest_category,
 campaign_criterion.webpage.criterion_name, campaign_criterion.status
 FROM campaign_criterion WHERE {W} AND campaign_criterion.type != 'KEYWORD'""")

run("shared_sets", f"""SELECT campaign_shared_set.status, shared_set.id, shared_set.name, shared_set.type,
 shared_set.member_count FROM campaign_shared_set WHERE {W}""")

run("ad_groups", f"""SELECT ad_group.id, ad_group.name, ad_group.status, ad_group.type, ad_group.primary_status,
 ad_group.primary_status_reasons, ad_group.cpc_bid_micros, ad_group.url_custom_parameters,
 ad_group.ad_rotation_mode, ad_group.targeting_setting.target_restrictions
 FROM ad_group WHERE {W}""")

run("keywords", f"""SELECT ad_group.name, ad_group_criterion.criterion_id, ad_group_criterion.keyword.text,
 ad_group_criterion.keyword.match_type, ad_group_criterion.status, ad_group_criterion.negative,
 ad_group_criterion.approval_status, ad_group_criterion.disapproval_reasons,
 ad_group_criterion.system_serving_status, ad_group_criterion.primary_status,
 ad_group_criterion.primary_status_reasons, ad_group_criterion.final_urls,
 ad_group_criterion.tracking_url_template, ad_group_criterion.final_url_suffix,
 ad_group_criterion.url_custom_parameters, ad_group_criterion.cpc_bid_micros,
 ad_group_criterion.effective_cpc_bid_micros, ad_group_criterion.effective_cpc_bid_source,
 ad_group_criterion.quality_info.quality_score, ad_group_criterion.position_estimates.first_page_cpc_micros,
 ad_group_criterion.position_estimates.top_of_page_cpc_micros
 FROM ad_group_criterion WHERE {W} AND ad_group_criterion.type = 'KEYWORD'
 AND ad_group_criterion.status != 'REMOVED'""")

run("webpage_criteria", f"""SELECT ad_group.name, ad_group_criterion.criterion_id, ad_group_criterion.status,
 ad_group_criterion.webpage.criterion_name, ad_group_criterion.webpage.conditions
 FROM ad_group_criterion WHERE {W} AND ad_group_criterion.type = 'WEBPAGE'""")

run("ads", f"""SELECT ad_group.name, ad_group.status, ad_group_ad.status, ad_group_ad.ad.id, ad_group_ad.ad.type,
 ad_group_ad.ad_strength, ad_group_ad.primary_status, ad_group_ad.primary_status_reasons,
 ad_group_ad.policy_summary.approval_status, ad_group_ad.policy_summary.review_status,
 ad_group_ad.policy_summary.policy_topic_entries, ad_group_ad.ad.url_custom_parameters,
 ad_group_ad.ad.final_mobile_urls, ad_group_ad.ad.url_collections,
 ad_group_ad.ad.expanded_dynamic_search_ad.description
 FROM ad_group_ad WHERE {W} AND ad_group_ad.status != 'REMOVED'""")

AF = """asset.id, asset.type, asset.name, asset.final_urls, asset.final_mobile_urls, asset.tracking_url_template,
 asset.final_url_suffix, asset.url_custom_parameters, asset.policy_summary.approval_status,
 asset.policy_summary.review_status, asset.policy_summary.policy_topic_entries, asset.source,
 asset.call_asset.phone_number, asset.call_asset.country_code, asset.call_asset.call_conversion_reporting_state,
 asset.call_asset.call_conversion_action, asset.call_asset.ad_schedule_targets,
 asset.sitelink_asset.start_date, asset.sitelink_asset.end_date, asset.sitelink_asset.ad_schedule_targets,
 asset.price_asset.price_offerings"""

run("campaign_assets", f"""SELECT campaign.id, campaign_asset.field_type, campaign_asset.status, campaign_asset.primary_status,
 campaign_asset.primary_status_reasons, campaign_asset.source, {AF} FROM campaign_asset WHERE {W}
 AND campaign_asset.status != 'REMOVED'""")

run("ad_group_assets", f"""SELECT campaign.id, ad_group.name, ad_group_asset.field_type, ad_group_asset.status, {AF}
 FROM ad_group_asset WHERE {W} AND ad_group_asset.status != 'REMOVED'""")

run("customer_assets", f"""SELECT customer_asset.field_type, customer_asset.status, customer_asset.primary_status,
 customer_asset.source, {AF} FROM customer_asset WHERE customer_asset.status != 'REMOVED'""")

run("customer", """SELECT customer.currency_code, customer.time_zone, customer.auto_tagging_enabled,
 customer.tracking_url_template, customer.final_url_suffix,
 customer.call_reporting_setting.call_reporting_enabled,
 customer.call_reporting_setting.call_conversion_action FROM customer""")

# история изменений кампании за 29 дней
run("change_events", f"""SELECT change_event.change_date_time, change_event.user_email, change_event.client_type,
 change_event.change_resource_type, change_event.resource_change_operation, change_event.changed_fields,
 change_event.old_resource, change_event.new_resource
 FROM change_event WHERE change_event.change_date_time >= '2026-11-08' AND change_event.change_date_time <= '2026-12-07 23:59:59'
 AND {W} ORDER BY change_event.change_date_time DESC LIMIT 500""")

run("last_days", f"""SELECT segments.date, metrics.cost_micros, metrics.clicks, metrics.impressions,
 metrics.conversions FROM campaign WHERE {W} AND segments.date BETWEEN '2026-08-01' AND '2026-12-07'
 AND metrics.impressions > 0 ORDER BY segments.date""")

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(result, f, ensure_ascii=False, indent=1)
print("saved", OUT)
