# -*- coding: utf-8 -*-
"""Только чтение: тексты PMax-групп ассетов, все связи ассетов по кампаниям, все текстовые ассеты аккаунта."""
import json
import sys

sys.path.insert(0, r"D:\GitHub\work-rb\Скрипты")

from google.ads.googleads.client import GoogleAdsClient
from google.protobuf.json_format import MessageToDict

from gads_stats import GOOGLE_ADS_YAML
from gads_quota_ledger import wrap_ga

CID = "8826134558"
OUT = sys.argv[1]

client = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
ga = wrap_ga(client.get_service("GoogleAdsService"), "scout_read2_poliweglan")
result = {}


def run(key, q):
    rows = []
    try:
        for batch in ga.search_stream(customer_id=CID, query=q):
            for r in batch.results:
                rows.append(MessageToDict(getattr(r, "_pb", r), preserving_proto_field_name=True))
    except Exception as e:  # noqa
        rows = {"error": str(e)[-600:]}
    result[key] = rows
    print(key, len(rows) if isinstance(rows, list) else rows)


run("pmax_assets", """SELECT campaign.id, campaign.name, campaign.status, asset_group.id, asset_group.name,
 asset_group.status, asset_group.final_urls, asset_group_asset.field_type, asset_group_asset.status,
 asset_group_asset.policy_summary.approval_status, asset.id, asset.text_asset.text
 FROM asset_group_asset WHERE campaign.id IN (24479597485, 24610529446)
 AND asset_group_asset.status != 'REMOVED'
 AND asset_group_asset.field_type IN ('HEADLINE','LONG_HEADLINE','DESCRIPTION','BUSINESS_NAME')""")

run("campaign_links", """SELECT campaign.id, campaign.name, campaign.status, campaign.advertising_channel_type,
 campaign_asset.field_type, campaign_asset.status, asset.id, asset.type, asset.sitelink_asset.link_text,
 asset.sitelink_asset.description1, asset.sitelink_asset.description2, asset.final_urls,
 asset.callout_asset.callout_text, asset.call_asset.phone_number,
 asset.structured_snippet_asset.header, asset.structured_snippet_asset.values
 FROM campaign_asset WHERE campaign_asset.status != 'REMOVED' AND campaign.status != 'REMOVED'""")

run("adgroup_links", """SELECT campaign.id, campaign.name, ad_group.id, ad_group_asset.field_type,
 ad_group_asset.status, asset.id FROM ad_group_asset WHERE ad_group_asset.status != 'REMOVED'
 AND campaign.status != 'REMOVED'""")

run("assets_all", """SELECT asset.id, asset.type, asset.name, asset.final_urls, asset.sitelink_asset.link_text,
 asset.sitelink_asset.description1, asset.sitelink_asset.description2, asset.callout_asset.callout_text,
 asset.call_asset.phone_number, asset.structured_snippet_asset.header, asset.structured_snippet_asset.values,
 asset.price_asset.type, asset.promotion_asset.promotion_target, asset.lead_form_asset.business_name,
 asset.policy_summary.approval_status
 FROM asset WHERE asset.type IN ('SITELINK','CALLOUT','CALL','STRUCTURED_SNIPPET','PRICE','PROMOTION','LEAD_FORM')""")

run("account_goals", """SELECT customer_conversion_goal.category, customer_conversion_goal.origin,
 customer_conversion_goal.biddable FROM customer_conversion_goal""")

run("call_conv_179", """SELECT conversion_action.id, conversion_action.name, conversion_action.status,
 conversion_action.primary_for_goal, conversion_action.phone_call_duration_seconds, conversion_action.type
 FROM conversion_action WHERE conversion_action.status = 'ENABLED'""")

run("aud_names", """SELECT user_interest.user_interest_id, user_interest.name, user_interest.taxonomy_type
 FROM user_interest WHERE user_interest.user_interest_id IN (91910,90800,80240,90700,91601,91602,92507,92508,80241,80237,80253,80287,80268,80438,80483,80494,80486,80502,80501,92913,80605,80607,93003,80495,92926,92946,80896,80926,80927)""")

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(result, f, ensure_ascii=False, indent=1)
print("saved")
