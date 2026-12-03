# разовое чтение: позиция по окнам/неделям/группам/ключам, слоты по устройствам и периодам
import sys, os
sys.dont_write_bytecode = True
OUT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, "D:/GitHub/work-rb/Скрипты")
sys.path.insert(0, OUT)
from google.ads.googleads.client import GoogleAdsClient
from gads_stats import GOOGLE_ADS_YAML
from google.protobuf.json_format import MessageToDict
import pandas as pd
from st import wil

sys.stdout.reconfigure(encoding="utf-8")
pd.set_option("display.width", 250)
os.chdir("D:/GitHub/work-rb/Скрипты")
c = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
svc = c.get_service("GoogleAdsService")


def flat(d, p=""):
    o = {}
    for k, v in d.items():
        if isinstance(v, dict):
            o.update(flat(v, p + k + "."))
        else:
            o[p + k] = v
    return o


def q(x):
    rows = []
    for b in svc.search_stream(customer_id="2136216123", query=x):
        for r in b.results:
            d = flat(MessageToDict(getattr(r, "_pb", r), preserving_proto_field_name=True))
            d = {k: v for k, v in d.items() if not k.endswith("resource_name")}
            for k in list(d):
                if k.endswith("_micros") or k.endswith("average_cpc"):
                    d[k] = float(d[k]) / 1e6
            rows.append(d)
    return pd.DataFrame(rows)


M = {24331208797: "main", 24447075486: "labh", 24460857016: "es"}
IDS = ",".join(str(i) for i in M)
NAMES = ["search_impression_share", "search_budget_lost_impression_share", "search_rank_lost_impression_share",
         "search_top_impression_share", "search_absolute_top_impression_share", "top_impression_percentage",
         "absolute_top_impression_percentage", "search_rank_lost_top_impression_share",
         "search_rank_lost_absolute_top_impression_share", "search_budget_lost_top_impression_share",
         "search_budget_lost_absolute_top_impression_share", "search_exact_match_impression_share",
         "search_click_share"]
SH = ["IS", "lost_budget", "lost_rank", "top_IS", "abs_IS", "top_pct", "abs_pct", "lostR_top", "lostR_abs",
      "lostB_top", "lostB_abs", "exact_IS", "click_share"]
SHORT = dict(zip(NAMES, SH))
BASE = "metrics.impressions, metrics.clicks, metrics.cost_micros"


def clean(df):
    if not len(df):
        return df
    df.columns = [SHORT.get(x.replace("metrics.", ""), x.replace("metrics.", "")) for x in df.columns]
    if "campaign.id" in df:
        df.insert(0, "c", df["campaign.id"].astype("int64").map(M))
    for x in ("impressions", "clicks"):
        if x in df:
            df[x] = pd.to_numeric(df[x]).fillna(0).astype(int)
        else:
            df[x] = 0
    if "cost_micros" in df:
        df["cost_micros"] = pd.to_numeric(df["cost_micros"]).fillna(0)
    else:
        df["cost_micros"] = 0.0
    return df


def show(df, cols):
    cols = [x for x in cols if x in df.columns]
    d = df[cols].copy()
    for x in SH:
        if x in d:
            d[x] = d[x].map(lambda v: "-" if pd.isna(v) else f"{100 * float(v):.0f}")
    if "cost_micros" in d:
        d["cost_micros"] = d["cost_micros"].astype(float).round(0)
    print(d.to_string(index=False))


WIN = [("nov01-29", "2026-11-01", "2026-11-29"), ("A01-06", "2026-11-01", "2026-11-06"),
       ("B10-16", "2026-11-10", "2026-11-16"), ("C1_17-20", "2026-11-17", "2026-11-20"),
       ("C2_23-25", "2026-11-23", "2026-11-25"), ("C3_26-29", "2026-11-26", "2026-11-29"),
       ("wk02-08", "2026-11-02", "2026-11-08"), ("wk09-15", "2026-11-09", "2026-11-15"),
       ("wk16-22", "2026-11-16", "2026-11-22"), ("wk23-29", "2026-11-23", "2026-11-29"),
       ("oct", "2026-10-01", "2026-10-31")]
allw = []
sel = BASE + ", " + ", ".join("metrics." + n for n in NAMES)
for n, a, b in WIN:
    d = clean(q(f"SELECT campaign.id, campaign.name, {sel} FROM campaign WHERE campaign.advertising_channel_type='SEARCH' AND segments.date BETWEEN '{a}' AND '{b}' AND metrics.impressions>0"))
    if len(d):
        d.insert(0, "window", n)
        d["c"] = d["c"].fillna(d["campaign.name"])
        allw.append(d)
W = pd.concat(allw)
W.to_csv(f"{OUT}/pos_campaign_windows.csv", index=False, encoding="utf-8-sig")
print("== campaigns by window (shares in %)")
show(W, ["window", "c", "impressions", "clicks", "cost_micros"] + SH)

rng = "segments.date BETWEEN '2026-11-01' AND '2026-11-29'"
sub = ", ".join("metrics." + n for n in ["search_impression_share", "search_rank_lost_impression_share",
                                          "search_top_impression_share", "search_absolute_top_impression_share",
                                          "top_impression_percentage", "absolute_top_impression_percentage"])
G = clean(q(f"SELECT campaign.id, ad_group.name, ad_group.status, {BASE}, {sub} FROM ad_group WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.impressions>0"))
G.to_csv(f"{OUT}/pos_adgroups.csv", index=False, encoding="utf-8-sig")
cols = ["impressions", "clicks", "cost_micros", "IS", "lost_rank", "top_IS", "abs_IS", "top_pct", "abs_pct"]
print("== ad groups November")
show(G.sort_values(["c", "impressions"], ascending=[True, False]), ["c", "ad_group.name"] + cols)
K = clean(q(f"SELECT campaign.id, ad_group.name, ad_group_criterion.keyword.text, ad_group_criterion.status, {BASE}, {sub} FROM keyword_view WHERE campaign.id IN ({IDS}) AND {rng} AND metrics.impressions>0"))
K.to_csv(f"{OUT}/pos_keywords.csv", index=False, encoding="utf-8-sig")
print("== keywords with >=30 impr or >=2 clicks")
show(K[(K.impressions >= 30) | (K.clicks >= 2)].sort_values(["c", "impressions"], ascending=[True, False]),
     ["c", "ad_group_criterion.keyword.text"] + cols)

S = clean(q(f"SELECT campaign.id, segments.date, segments.slot, segments.device, {BASE} FROM campaign WHERE campaign.id IN ({IDS}) AND {rng}"))
S.to_csv(f"{OUT}/slots_daily_device.csv", index=False, encoding="utf-8-sig")


def tab(df, by, title):
    g = df.groupby(by)[["impressions", "clicks", "cost_micros"]].sum().reset_index()
    print(f"== {title}")
    for _, r in g.iterrows():
        i, k, s = int(r["impressions"]), int(r["clicks"]), float(r["cost_micros"])
        lo, hi = wil(k, i) if k <= i else (0, 0)
        print(" | ".join(str(r[b]) for b in by),
              f"| CTR {100 * k / i if i else 0:.2f}% ({k}/{i}) [{100 * lo:.2f}-{100 * hi:.2f}] | CPC {s / k if k else 0:.0f} | cost {s:.0f}")


tab(S, ["segments.slot"], "slot, all Search, November")
tab(S, ["c", "segments.slot"], "campaign x slot")
tab(S, ["segments.device"], "device")
tab(S, ["segments.device", "segments.slot"], "device x slot")
tab(S, ["c", "segments.device", "segments.slot"], "campaign x device x slot")


def per(r):
    d, cc = r["segments.date"], r["c"]
    if cc == "main":
        if d <= "2026-11-06":
            return "A 01-06 manual old"
        if d <= "2026-11-16":
            return "B 12-16 manual new"
        if d <= "2026-11-22":
            return "C1 TIS 17-22"
        return "C2 TIS 23-25" if d <= "2026-11-25" else "C3 26-29"
    if cc == "labh":
        if d <= "2026-11-17":
            return "L1 10-17"
        return "L2 18-25" if d <= "2026-11-25" else "L3 26-29"
    return "es"


S["per"] = S.apply(per, axis=1)
tab(S, ["c", "per", "segments.slot"], "campaign x period x slot")
N = clean(q(f"SELECT campaign.id, segments.ad_network_type, {BASE} FROM campaign WHERE campaign.id IN ({IDS}) AND {rng}"))
print("== network")
print(N.to_string(index=False))
X = q(f"SELECT campaign.id, campaign.name, campaign.network_settings.target_google_search, campaign.network_settings.target_search_network, campaign.network_settings.target_content_network, campaign.network_settings.target_partner_search_network, campaign.bidding_strategy_type, campaign.target_impression_share.location, campaign.target_impression_share.location_fraction_micros, campaign.target_impression_share.cpc_bid_ceiling_micros, campaign.geo_target_type_setting.positive_geo_target_type, campaign_budget.amount_micros FROM campaign WHERE campaign.id IN ({IDS})")
print(X.T.to_string())
