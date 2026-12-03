# разовый GAQL на чтение: python q.py "<GAQL>" [out.csv]
import sys, csv, os
sys.path.insert(0, r"D:\GitHub\work-rb\Скрипты")
sys.dont_write_bytecode = True
from google.ads.googleads.client import GoogleAdsClient
from gads_stats import GOOGLE_ADS_YAML
from google.protobuf.json_format import MessageToDict
sys.stdout.reconfigure(encoding="utf-8")
_cwd = os.getcwd(); os.chdir("D:/GitHub/work-rb/Скрипты")
c = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML); os.chdir(_cwd)
svc = c.get_service("GoogleAdsService")
def flat(d, p=""):
    o = {}
    for k, v in d.items():
        if isinstance(v, dict):
            o.update(flat(v, p + k + "."))
        else:
            o[p + k] = v
    return o
rows = []
for b in svc.search_stream(customer_id="2136216123", query=sys.argv[1]):
    for r in b.results:
        d = flat(MessageToDict(getattr(r, "_pb", r), preserving_proto_field_name=True))
        d = {k: v for k, v in d.items() if not k.endswith("resource_name")}
        for k in list(d):
            if k.endswith("_micros") or k.endswith("average_cpc"):
                try: d[k] = round(float(d[k]) / 1e6, 2)
                except Exception: pass
        rows.append(d)
keys = []
for r in rows:
    for k in r:
        if k not in keys: keys.append(k)
f = open(sys.argv[2], "w", encoding="utf-8-sig", newline="") if len(sys.argv) > 2 else sys.stdout
w = csv.DictWriter(f, fieldnames=keys, delimiter=";")
w.writeheader()
for r in rows: w.writerow(r)
print(f"rows={len(rows)}", file=sys.stderr)
