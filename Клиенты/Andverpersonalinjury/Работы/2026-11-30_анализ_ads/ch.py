# разовое чтение change_event со значениями было -> стало
import sys, os, csv
sys.path.insert(0, "D:/GitHub/work-rb/Скрипты"); sys.dont_write_bytecode = True
from google.ads.googleads.client import GoogleAdsClient
from gads_stats import GOOGLE_ADS_YAML
from google.protobuf.json_format import MessageToDict
sys.stdout.reconfigure(encoding="utf-8")
os.chdir("D:/GitHub/work-rb/Скрипты")
c = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML); svc = c.get_service("GoogleAdsService")
def D(m): return MessageToDict(getattr(m,'_pb',m), preserving_proto_field_name=True)
def q(x):
    for b in svc.search_stream(customer_id="2136216123", query=x):
        yield from b.results
names = {r.campaign.resource_name: r.campaign.name for r in q("SELECT campaign.name, campaign.resource_name FROM campaign")}
ag = {r.ad_group.resource_name: r.ad_group.name for r in q("SELECT ad_group.name, ad_group.resource_name FROM ad_group")}
kw = {}
for rr in q("SELECT ad_group_criterion.resource_name, ad_group_criterion.keyword.text, ad_group_criterion.keyword.match_type, ad_group_criterion.negative FROM ad_group_criterion WHERE ad_group_criterion.type='KEYWORD'"):
    d = D(rr)["ad_group_criterion"]
    kw[d["resource_name"]] = f"{d['keyword'].get('text')} [{d['keyword'].get('match_type')}]{' NEG' if d.get('negative') else ''}"
def get(d, path):
    for p in path.split("."):
        if not isinstance(d, dict): return None
        d = d.get(p)
    return d
def fmt(path, v):
    if v is not None and path.endswith("micros") and not path.endswith("location_fraction_micros"):
        return round(float(v)/1e6, 2)
    if v is not None and path.endswith("location_fraction_micros"):
        return f"{float(v)/1e4:.0f}%"
    return v
out = []
for r in q("SELECT change_event.change_date_time, change_event.change_resource_type, change_event.change_resource_name, change_event.user_email, change_event.client_type, change_event.resource_change_operation, change_event.changed_fields, change_event.campaign, change_event.ad_group, change_event.old_resource, change_event.new_resource FROM change_event WHERE change_event.change_date_time >= '2026-11-02 00:00:00' AND change_event.change_date_time <= '2026-11-30 23:59:59' ORDER BY change_event.change_date_time LIMIT 10000"):
    e = r.change_event
    ed = D(r)["change_event"]
    old = ed.get("old_resource", {}); new = ed.get("new_resource", {})
    t = ed.get("change_resource_type", "")
    key = t.lower()
    o = old.get(key, {}); n = new.get(key, {})
    vals = []
    for p in e.changed_fields.paths:
        if p in ("resource_name",): continue
        vals.append(f"{p}: {fmt(p, get(o,p))} -> {fmt(p, get(n,p))}")
    obj = kw.get(e.change_resource_name, "")
    out.append([e.change_date_time[:19], e.user_email, ed.get('client_type'), t, ed.get('resource_change_operation'), names.get(e.campaign, ""), ag.get(e.ad_group, ""), obj, " | ".join(vals)[:900]])
with open(sys.argv[1], "w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f, delimiter=";"); w.writerow("time user client type op campaign adgroup object changes".split()); w.writerows(out)
print(len(out))
