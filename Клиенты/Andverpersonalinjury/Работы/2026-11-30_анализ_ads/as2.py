import os, ast
OUT = os.path.dirname(os.path.abspath(__file__))
exec(open(os.path.join(OUT, "pos.py"), encoding="utf-8").read().split("M = {24331208797")[0])
import pandas as pd
M={24331208797:"main",24447075486:"labh",24460857016:"es"}; IDS=",".join(map(str,M))
for t,lvl in [("campaign_asset","campaign.id, campaign.status,"),("customer_asset",""),("ad_group_asset","campaign.id, ad_group.name, ad_group.status,")]:
    w=f" AND campaign.id IN ({IDS})" if lvl else ""
    d=q(f"SELECT {lvl} {t}.field_type, {t}.status, {t}.primary_status, {t}.primary_status_reasons, asset.id, asset.call_asset.phone_number, asset.policy_summary.approval_status, asset.policy_summary.review_status, asset.policy_summary.policy_topic_entries, asset.sitelink_asset.link_text, asset.final_urls FROM {t} WHERE {t}.status!='REMOVED'{w}")
    d.to_csv(f"{OUT}/current_{t}.csv",index=False,encoding="utf-8-sig")
    print("=====",t,len(d))
    ft=f"{t}.field_type"
    for _,r in d[d[ft].isin(["CALL"])].iterrows():
        print({k:v for k,v in r.items() if str(v)!="nan"})
    if t=="campaign_asset":
        for _,r in d[d[ft]=="SITELINK"].iterrows():
            print(M[int(r["campaign.id"])], r.get("asset.sitelink_asset.link_text"), r.get("asset.final_urls"), r.get(f"{t}.primary_status"))
# тексты ассетов из показанных комбинаций
cb=pd.read_csv(f"{OUT}/rsa_combos.csv",encoding="utf-8-sig")
combos=[]; ids=set()
for _,r in cb.iterrows():
    L=ast.literal_eval(r["ad_group_ad_asset_combination_view.served_assets"])
    L=[(x["served_asset_field_type"],x["asset"].split("/")[-1]) for x in L]
    combos.append(L); ids|={a for _,a in L}
tx=q(f"SELECT asset.id, asset.type, asset.text_asset.text FROM asset WHERE asset.id IN ({','.join(ids)})")
T={str(r["asset.id"]):(r.get("asset.text_asset.text") if str(r.get("asset.text_asset.text"))!="nan" else r.get("asset.type", r.get("asset.type_"))) for _,r in tx.iterrows()}
print("===== top served combos (Nov 1-29)")
for (_,r),L in list(zip(cb.iterrows(),combos))[:30]:
    print(r["c"],r["ad_group.name"],r["metrics.impressions"] if "metrics.impressions" in r else r["impressions"],"::"," / ".join(f"{f.replace('HEADLINE_','H').replace('DESCRIPTION_','D')}:{T.get(a)}" for f,a in L if f.startswith(("HEAD","DESC"))))
# ассеты по дням: что показывалось с 17.11 на уровне кампании
for lvl in ["campaign_asset"]:
    d=q(f"SELECT campaign.id, asset.type, asset.sitelink_asset.link_text, asset.callout_asset.callout_text, campaign_asset.field_type, campaign_asset.status, metrics.impressions, metrics.clicks FROM campaign_asset WHERE campaign.id IN ({IDS}) AND segments.date BETWEEN '2026-11-17' AND '2026-11-29'")
    print("===== campaign assets with data 17-29")
    print(d.to_csv(index=False,sep="|"))
