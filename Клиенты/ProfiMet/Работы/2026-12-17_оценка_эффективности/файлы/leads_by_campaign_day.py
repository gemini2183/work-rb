# coding: utf-8
"""Только чтение. Наши заявки (leads_standard.month_leads) по кампании и дню. Аргументы: --client --from --to --out"""
import argparse, sys
sys.path.insert(0, r"D:\GitHub\work-rb\Скрипты")
import leads_standard as L
ap = argparse.ArgumentParser(); ap.add_argument("--client", required=True); ap.add_argument("--from", dest="d0", required=True); ap.add_argument("--to", dest="d1", required=True); ap.add_argument("--out", required=True)
a = ap.parse_args()
r = L.month_leads(a.client, a.d0, a.d1)
i2n = r["id_to_name"]
rows = []
for _, x in r["calls"].iterrows():
    rows.append([str(x["day"]), str(x["camp"]), i2n.get(str(x["camp"]), x["camp"]), "call_ads" if x.get("via_call_view") else "call_dyn"])
for _, x in r["forms"].iterrows():
    if x["src"] == "google": rows.append([str(x["day"]), str(x["camp"]), i2n.get(str(x["camp"]), x["camp"]), "form"])
import csv
with open(a.out, "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["day", "camp_id", "camp", "type"]); w.writerows(rows)
print(len(rows)); print(r["calls"].columns.tolist(), r["forms"].columns.tolist())
