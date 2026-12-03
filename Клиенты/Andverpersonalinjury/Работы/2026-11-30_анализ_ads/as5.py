import os
OUT = os.path.dirname(os.path.abspath(__file__))
exec(open(os.path.join(OUT, "pos.py"), encoding="utf-8").read().split("M = {24331208797")[0])
from st import fm
for a,b in [("2026-10-01","2026-10-31")]:
    d=q(f"SELECT campaign.id, segments.slot, metrics.impressions, metrics.clicks, metrics.cost_micros FROM campaign WHERE campaign.id=24331208797 AND segments.date BETWEEN '{a}' AND '{b}'")
    for _,r in d.iterrows():
        i,k=int(r["metrics.impressions"]),int(r.get("metrics.clicks",0) or 0)
        print("октябрь main",r["segments.slot"],fm(k,i),"CPC",round(float(r["metrics.cost_micros"])/k if k else 0))
    d=q(f"SELECT campaign.id, metrics.invalid_clicks, metrics.clicks, metrics.impressions FROM campaign WHERE campaign.id IN (24331208797,24447075486,24460857016) AND segments.date BETWEEN '2026-11-01' AND '2026-11-29'")
    print(d.to_csv(index=False))
    d=q("SELECT campaign.id, campaign_criterion.type, campaign_criterion.negative, campaign_criterion.bid_modifier, campaign_criterion.device.type, campaign_criterion.proximity.radius, campaign_criterion.location.geo_target_constant, campaign_criterion.ad_schedule.day_of_week, campaign_criterion.language.language_constant FROM campaign_criterion WHERE campaign.id IN (24331208797,24447075486,24460857016) AND campaign_criterion.type IN ('DEVICE','LOCATION','AD_SCHEDULE','PROXIMITY','LANGUAGE')")
    print(d.fillna('').to_csv(index=False))
    for gid in ["21137","9073452","9073451"]:
        g=q(f"SELECT geo_target_constant.id, geo_target_constant.canonical_name FROM geo_target_constant WHERE geo_target_constant.id={gid}")
        print(g.to_csv(index=False,header=False).strip())
