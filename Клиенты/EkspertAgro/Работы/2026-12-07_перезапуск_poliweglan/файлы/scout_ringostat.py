# -*- coding: utf-8 -*-
"""Только чтение: (1) как резолвер заявок сопоставит метки кампании; (2) номер -> пул по журналу звонков EA с 2026-11-15.
Телефоны звонящих не печатаются."""
import sys
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, r"D:\GitHub\work-rb\Скрипты")
import requests
import yaml

import gads_spend_guard_cpa as G
import leads_standard as L

cdir = Path(r"D:\GitHub\work-rb\Клиенты\EkspertAgro")
gc = yaml.safe_load((cdir / "guard_config.yaml").read_text(encoding="utf-8"))
m_r, m_s, _tg, cfg = G.load_monitoring(L.MON_DIR, str(Path(L.MON_DIR) / "config" / gc["monitoring_config"]))
rs = cfg["ringostat"]
regex = rs.get("campaign_id_regex", r"s_(\d+)_")
kw = rs.get("pmax_keywords", ["pmax", "performance max"])
print("regex:", regex, "| pmax_keywords:", kw, "| static:", rs.get("pmax_static_name", ""), "| excluded:", rs.get("excluded_campaigns", []),
      "| unique_scheme:", rs.get("unique_scheme", "channels"), "| window:", rs.get("unique_window_days", 60))
id_to_name = G.all_campaign_names(L._gads_client().get_service("GoogleAdsService"), str(gc["customer_id"]))
for camp in ("s_23337339547_search", "rb_cid_23337339547_search|gid_188429111903|aid_1"):
    row = {"utm_source": "google", "utm_campaign": camp, "pool_name": ""}
    print("resolve", camp[:40], "->", m_r._resolve_campaign_name(row, id_to_name, L.UNRESOLVED, regex, kw, ""))

resp = requests.get("https://api.ringostat.net/calls/list",
                    params={"export_type": "json", "from": "2026-11-15 00:00:00", "to": date.today().strftime("%Y-%m-%d 23:59:59"),
                            "fields": "calldate,call_type,dst,pool_name,utm_source,utm_medium,utm_campaign"},
                    headers={"Content-Type": "application/json; charset=utf-8", "Auth-key": rs["auth_key"]}, timeout=180)
resp.raise_for_status()
data = [d for d in resp.json() if d.get("call_type") == "in"]
print("входящих с 15.11:", len(data))
want = ["579775271", "225987224", "579774294", "225987216", "222565341", "739109802", "222572372"]
for n in want:
    sel = [d for d in data if str(d.get("dst", "")).replace("+", "").replace(" ", "").endswith(n)]
    print("\nномер", n, "звонков:", len(sel))
    c = Counter((d.get("pool_name") or "-", (d.get("utm_campaign") or "-")[:34]) for d in sel)
    for (p, u), v in c.most_common(8):
        print("   ", v, "| пул:", p, "| utm_campaign:", u)
    if sel:
        print("    последний звонок:", max(str(d.get("calldate"))[:16] for d in sel))
sel = [d for d in data if "23337339547" in str(d.get("utm_campaign"))]
print("\nзвонки с utm_campaign кампании 23337339547 с 15.11:", len(sel), [(str(d["calldate"])[:16], d.get("pool_name"), str(d.get("dst"))[-9:]) for d in sel])
sel = [d for d in data if str(d.get("utm_campaign", "")).startswith("s_")]
print("звонки с utm_campaign s_* с 15.11:", len(sel), Counter((str(d.get("utm_campaign"))[:24], d.get("pool_name")) for d in sel))
