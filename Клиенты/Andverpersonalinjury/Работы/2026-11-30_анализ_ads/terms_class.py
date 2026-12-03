# классификация поисковых запросов (правила видны ниже; прочитано глазами по списку). Вход - CSV срезов.
import glob, os, re, sys
import pandas as pd
sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from st import fm

BRAND = r"(the broadway law firm|janelle bailey|rana abuershaid|mr accidentes)"
LAWYER = r"(lawyer|attorney|law firm|lawyers|attorneys|counsel|legal|advocates|litigation|abogad)"
INCIDENT = r"(accident|crash|collision|wreck|hit|struck|injur|accidente|choque|lesion)"
VEHICLE = r"(car|auto|automobile|automotive|motorcycle|motorbike|motorcyclist|biker|bike|bicycle|cycl|pedestrian|truck|uber|lyft|rideshare|traffic|motor vehicle|brain|carro|coche|vehiculo)"
MONEY = r"(settlement|payout|pay out|payment|payments|average|compensation|claim|claims|amount|amounts)"


def cls(t):
    s = t.lower()
    if re.search(BRAND, s):
        return "5 имя другой фирмы / человека"
    law, inc, veh, money = (bool(re.search(p, s)) for p in (LAWYER, INCIDENT, VEHICLE, MONEY))
    if law and inc and (veh or "near me" in s or "abogad" in s):
        return "1 целевой: ищет юриста по ДТП/травме"
    if money:
        return "2 выплаты / страховой claim (инфо, деньги)"
    if law and inc:
        return "1б юрист по травме без вида ДТП"
    if law and re.search(r"(brain)", s):
        return "1 целевой: ищет юриста по ДТП/травме"
    if law and re.search(r"(motorcycle|motorbike|biker|bike|bicycle|uber|lyft|auto|car\b|cars\b|truck|pedestrian)", s):
        return "3 неоднозначно: юрист + транспорт без слова о ДТП"
    if re.search(r"(death|wrongful)", s):
        return "4 не та услуга / не по теме группы"
    if inc and veh:
        return "6 инфо/новости о ДТП без запроса юриста"
    return "7 прочее"


rows = []
for cid, n in [("24331208797", "main"), ("24447075486", "labh"), ("24460857016", "es")]:
    t = pd.read_csv(glob.glob(os.path.join(HERE, f"slices_{cid}/*/term.csv"))[0], encoding="utf-8-sig")
    t["c"] = n
    rows.append(t)
T = pd.concat(rows)
T["class"] = T["Запрос"].map(cls)
T.to_csv(os.path.join(HERE, "search_terms_classified.csv"), index=False, encoding="utf-8-sig")
camp = {"main": (3028, 30, 3981.66), "labh": (1284, 16, 2415.70), "es": (233, 4, 314.20)}
for c in ["main", "labh", "es", "all"]:
    x = T if c == "all" else T[T.c == c]
    tot = camp[c] if c != "all" else tuple(sum(v[i] for v in camp.values()) for i in range(3))
    I, K, S = x.imp.sum(), x.clk.sum(), x.cost.sum()
    print(f"\n== {c}: запросов {len(x)}; видно показов {I}/{tot[0]} ({100*I/tot[0]:.0f}%), кликов {K}/{tot[1]} ({100*K/tot[1]:.0f}%), расхода ${S:.0f}/${tot[2]:.0f} ({100*S/tot[2]:.0f}%)")
    g = x.groupby("class")[["imp", "clk", "cost"]].sum()
    for i, r in g.iterrows():
        print(f"  {i}: n={int((x['class']==i).sum())} | показы {int(r.imp)} ({100*r.imp/I:.0f}%) | клики {int(r.clk)} ({100*r.clk/K if K else 0:.0f}%) | расход ${r.cost:.0f} ({100*r.cost/S if S else 0:.0f}%) | CTR {fm(r.clk, r.imp) if r.clk<=r.imp else 'клики>показов'}")
    if c in ("main",):
        for i in sorted(x["class"].unique()):
            if not i.startswith("1 "):
                print("   примеры", i, ":", "; ".join(x[x["class"] == i].sort_values(["clk", "imp"], ascending=False)["Запрос"].head(14)))
# гео-слова в запросе
def geo(s):
    s = s.lower()
    if "beverly hills" in s:
        return "beverly hills"
    if "los angeles" in s or re.search(r"\bla\b", s):
        return "los angeles"
    if "near me" in s:
        return "near me"
    return "другой город / без гео"
T["geo"] = T["Запрос"].map(geo)
print("\n== гео в тексте запроса (все три кампании, только видимые запросы)")
for (c, gg), r in T.groupby(["c", "geo"])[["imp", "clk", "cost"]].sum().iterrows():
    print(f"  {c} | {gg}: CTR {fm(r.clk, r.imp) if r.clk<=r.imp else f'{r.clk}/{r.imp}'} | ${r.cost:.0f}")
