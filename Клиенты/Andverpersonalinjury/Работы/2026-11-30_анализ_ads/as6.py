import os
OUT = os.path.dirname(os.path.abspath(__file__))
exec(open(os.path.join(OUT, "pos.py"), encoding="utf-8").read().split("M = {24331208797")[0])
d=q("SELECT campaign.id, ad_group.name, ad_group.status, ad_group_criterion.keyword.text, ad_group_criterion.keyword.match_type, ad_group_criterion.negative FROM ad_group_criterion WHERE campaign.id IN (24331208797,24447075486,24460857016) AND ad_group_criterion.type='KEYWORD' AND ad_group_criterion.negative=TRUE AND ad_group_criterion.status!='REMOVED'")
x=d[d["ad_group_criterion.keyword.text"].str.contains("near|best|top|local|close to",regex=True)]
print("групповые минусы с near/best/top/local:"); print(x[["campaign.id","ad_group.name","ad_group.status","ad_group_criterion.keyword.text","ad_group_criterion.keyword.match_type"]].to_csv(index=False,sep="|"))
e=q("SELECT campaign.id, campaign_criterion.keyword.text, campaign_criterion.keyword.match_type FROM campaign_criterion WHERE campaign.id IN (24331208797,24447075486,24460857016) AND campaign_criterion.type='KEYWORD' AND campaign_criterion.negative=TRUE")
print("минусов кампаний:",e.groupby("campaign.id").size().to_dict())
x=e[e["campaign_criterion.keyword.text"].str.fullmatch(r".*(near me|nearby|best|top|local|beverly hills|los angeles).*")]
print("кампанийные с near/best/top/local/гео:",len(x)); print(x.head(60).to_csv(index=False,sep="|"))
s=q("SELECT campaign.id, shared_set.name, shared_set.member_count, campaign_shared_set.status FROM campaign_shared_set WHERE campaign.id IN (24331208797,24447075486,24460857016) AND campaign_shared_set.status='ENABLED'")
print(s.to_csv(index=False,sep="|"))
for r in ["near me","nearby","best","top","local"]:
    m=q(f"SELECT shared_set.name, shared_criterion.keyword.text, shared_criterion.keyword.match_type FROM shared_criterion WHERE shared_criterion.keyword.text='{r}'")
    if len(m): print(r, m.to_csv(index=False,header=False,sep="|"))
