import os
OUT = os.path.dirname(os.path.abspath(__file__))
exec(open(os.path.join(OUT, "pos.py"), encoding="utf-8").read().split("M = {24331208797")[0])
M={24331208797:"main",24447075486:"labh",24460857016:"es"}; IDS=",".join(map(str,M))
# URL быстрых ссылок группового уровня (текущие)
d=q(f"SELECT campaign.id, ad_group.name, asset.sitelink_asset.link_text, asset.final_urls, ad_group_asset.status, asset.id FROM ad_group_asset WHERE campaign.id IN ({IDS}) AND ad_group_asset.field_type='SITELINK' AND ad_group_asset.status!='REMOVED' AND ad_group.name IN ('Motorcycle - Exact','Pedestrian - Exact','Bicycle - Exact','Car Accident - LA/BH Exact','Abogado Accidentes Auto - Exact')")
for _,r in d.iterrows():
    u=r["asset.final_urls"][0] if isinstance(r["asset.final_urls"],list) else r["asset.final_urls"]
    print(M[int(r["campaign.id"])], r["ad_group.name"], "|", r["asset.sitelink_asset.link_text"], "|", u.split("?")[0].split("tilda.ws/")[-1], u.split("#")[-1] if "#" in u else "")
p=q(f"SELECT segments.date, campaign.id, metrics.phone_impressions, metrics.phone_calls FROM campaign WHERE campaign.advertising_channel_type='SEARCH' AND segments.date BETWEEN '2026-10-01' AND '2026-11-30' AND metrics.phone_impressions>0")
print(p.sort_values("segments.date").to_csv(index=False))
cv=q("SELECT campaign.name, call_view.start_call_date_time, call_view.call_duration_seconds, call_view.type, call_view.call_status FROM call_view WHERE call_view.start_call_date_time>='2026-10-01 00:00:00'")
print("call_view since 10-01:",len(cv)); print(cv.to_csv(index=False))
