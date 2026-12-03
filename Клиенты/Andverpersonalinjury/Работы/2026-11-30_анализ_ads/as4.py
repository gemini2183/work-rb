import os
OUT = os.path.dirname(os.path.abspath(__file__))
exec(open(os.path.join(OUT, "pos.py"), encoding="utf-8").read().split("M = {24331208797")[0])
M={24331208797:"main",24447075486:"labh",24460857016:"es"}; IDS=",".join(map(str,M))
rng="segments.date BETWEEN '2026-11-01' AND '2026-11-29'"
cv=pd.read_csv(f"{OUT}/campaign_daily.csv",sep=";",encoding="utf-8-sig")
lp=q(f"SELECT campaign.id, segments.date, landing_page_view.unexpanded_final_url, metrics.clicks, metrics.cost_micros FROM landing_page_view WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.clicks>0")
lp["page"]=lp["landing_page_view.unexpanded_final_url"].map(lambda u:u.split("tilda.ws/")[-1].split("?")[0].split("{")[0]+("#"+u.split("#")[-1] if "#" in u else ""))
print("== платные клики по посадочным и дням (clicks>0)")
print(lp[["campaign.id","segments.date","page","metrics.clicks","metrics.cost_micros"]].sort_values("segments.date").to_csv(index=False,sep="|"))
kw=q(f"SELECT campaign.id, ad_group.name, segments.date, ad_group_criterion.keyword.text, segments.device, segments.click_type, metrics.clicks, metrics.cost_micros FROM keyword_view WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.clicks>0")
kw.to_csv(f"{OUT}/paid_clicks_by_keyword_day.csv",index=False,encoding="utf-8-sig")
print("== платные клики по ключам и дням")
print(kw.to_csv(index=False,sep="|"))
st=q(f"SELECT campaign.id, segments.date, search_term_view.search_term, segments.keyword.info.text, metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.absolute_top_impression_percentage, metrics.top_impression_percentage FROM search_term_view WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.clicks>0")
print("== запросы с кликами по дням")
print(st.to_csv(index=False,sep="|"))
# бакеты ключ-день по доле абсолютного верха
k=q(f"SELECT campaign.id, segments.date, ad_group_criterion.keyword.text, metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.absolute_top_impression_percentage, metrics.top_impression_percentage FROM keyword_view WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.impressions>0")
for c in ["metrics.impressions","metrics.clicks","metrics.absolute_top_impression_percentage","metrics.top_impression_percentage"]:
    k[c]=pd.to_numeric(k.get(c),errors="coerce").fillna(0)
k.to_csv(f"{OUT}/keyword_day_position.csv",index=False,encoding="utf-8-sig")
from st import wil
for col in ["metrics.absolute_top_impression_percentage","metrics.top_impression_percentage"]:
    k["b"]=pd.cut(k[col],[-0.01,0.0001,0.25,0.5,0.75,1.0],labels=["0","1-25","26-50","51-75","76-100"])
    for scope,df in [("all",k),("main",k[k["campaign.id"].astype(int)==24331208797]),("labh",k[k["campaign.id"].astype(int)==24447075486])]:
        g=df.groupby("b",observed=False)[["metrics.impressions","metrics.clicks"]].sum()
        print(f"== бакеты ключ-день по {col.split('.')[-1]} ({scope})")
        for i,r in g.iterrows():
            n,x=int(r["metrics.impressions"]),int(r["metrics.clicks"])
            lo,hi=wil(x,n) if x<=n else (0,0)
            print(f"  {i}: CTR {100*x/n if n else 0:.2f}% ({x}/{n}) [{100*lo:.2f}-{100*hi:.2f}]; ключ-дней {int((df['b']==i).sum())}")
w=q(f"SELECT campaign.id, segments.week, metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.search_impression_share, metrics.search_rank_lost_impression_share, metrics.search_top_impression_share, metrics.search_absolute_top_impression_share, metrics.top_impression_percentage, metrics.absolute_top_impression_percentage FROM campaign WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.impressions>0")
print("== недели (пн)"); print(w.to_csv(index=False,sep="|"))
gw=q(f"SELECT campaign.id, ad_group.name, segments.week, metrics.impressions, metrics.clicks, metrics.search_impression_share, metrics.search_top_impression_share, metrics.search_absolute_top_impression_share, metrics.top_impression_percentage, metrics.absolute_top_impression_percentage FROM ad_group WHERE campaign.id IN ({IDS}) AND segments.date BETWEEN '2026-11-09' AND '2026-11-29' AND metrics.impressions>0")
gw.to_csv(f"{OUT}/pos_adgroup_week.csv",index=False,encoding="utf-8-sig")
