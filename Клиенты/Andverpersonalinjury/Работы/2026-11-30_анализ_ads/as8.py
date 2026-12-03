import os
OUT = os.path.dirname(os.path.abspath(__file__))
exec(open(os.path.join(OUT, "pos.py"), encoding="utf-8").read().split("M = {24331208797")[0])
d=q("SELECT campaign.id, segments.date, segments.click_type, metrics.impressions FROM campaign WHERE campaign.id IN (24331208797,24447075486,24460857016) AND segments.date BETWEEN '2026-11-01' AND '2026-11-29' AND segments.click_type IN ('CALLS')")
d["metrics.impressions"]=d["metrics.impressions"].astype(int)
print(d.pivot_table(index="segments.date",columns="campaign.id",values="metrics.impressions",aggfunc="sum").fillna(0).astype(int).to_string())
for t,f in [("campaign_asset","campaign.id, campaign_asset.field_type"),]:
    a=q("SELECT campaign.id, segments.date, asset.id, campaign_asset.field_type, metrics.impressions FROM campaign_asset WHERE campaign_asset.field_type='CALL' AND segments.date BETWEEN '2026-11-01' AND '2026-11-29'")
    print("CALL asset по дням"); print(a.to_csv(index=False,sep="|"))
