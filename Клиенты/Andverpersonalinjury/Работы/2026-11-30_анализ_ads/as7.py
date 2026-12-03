import os
OUT = os.path.dirname(os.path.abspath(__file__))
exec(open(os.path.join(OUT, "pos.py"), encoding="utf-8").read().split("M = {24331208797")[0])
for name,query in [("customer_asset_set","SELECT asset_set.name, asset_set.type, customer_asset_set.status FROM customer_asset_set"),
 ("campaign_asset_set","SELECT campaign.id, asset_set.name, asset_set.type, campaign_asset_set.status FROM campaign_asset_set WHERE campaign.id IN (24331208797,24447075486,24460857016)"),
 ("click_type_all_with_impr","SELECT campaign.id, segments.click_type, metrics.impressions, metrics.clicks FROM campaign WHERE campaign.id IN (24331208797,24447075486,24460857016) AND segments.date BETWEEN '2026-11-01' AND '2026-11-29'"),
 ("business_name","SELECT campaign.id, campaign_asset.field_type, campaign_asset.status, campaign_asset.primary_status, asset.text_asset.text FROM campaign_asset WHERE campaign.id IN (24331208797,24447075486,24460857016) AND campaign_asset.field_type IN ('BUSINESS_NAME') AND campaign_asset.status!='REMOVED'")]:
    try:
        d=q(query); print("==",name); print(d.to_csv(index=False,sep="|"))
    except Exception as e:
        print(name,str(e)[:300])
