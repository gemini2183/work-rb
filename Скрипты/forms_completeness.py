#!/usr/bin/env python
# coding: utf-8
"""Полнота данных по формам сайта: где формы полнее - Tilda, CRM, Supabase, GA4. ТОЛЬКО ЧТЕНИЕ. 2026-12-03.

Зачем: воронка `forms_funnel_reconcile.py` берёт Tilda за эталон и сопоставляет источники по номеру без времени (повторы
одного номера засчитываются как найденные). Здесь эталон - объединение отправок Tilda ∪ CRM ∪ Supabase: пара один к одному по
последним 9 цифрам телефона И времени; повторная отправка с того же номера - отдельная отправка.

Что делает:
  - читает всю выгрузку Tilda, включая строки старой раскладки (дата без времени; строки со сдвигом колонок), и считает их;
  - по каждому окну: сколько отправок объединения есть / пропущено / только в источнике; строки без телефона (пара по времени);
    GA4 (пара по минуте, второе событие на отправку отделяется, события без пары с Tilda разбираются);
    полнота полей по источникам, отдельно Google Ads и Facebook; точный и строчный gclid (--check-clicks сверяет с click_view);
  - история по месяцам с начала самого раннего источника;
  - --compare-tilda-sheet: чем отличаются две выгрузки Tilda (по requestid).
Телефоны в выводе и CSV маскируются (последние 3 цифры), имена не читаются в вывод.

Режимы: только чтение; запускается как режим основного скрипта (из папки Скрипты):
    PYTHONUTF8=1 python forms_funnel_reconcile.py --client ExpertAgro --completeness \
        --window 2026-10-17:2026-12-02 --window 2026-11-12:2026-12-02 --to 2026-12-02 --check-clicks
Вывод - markdown в stdout; CSV построчно - `Клиенты/<Имя>/Статистика/forms_completeness_<с>_<по>.csv`.
"""
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from urllib.parse import unquote_plus

import gspread
import pandas as pd
import yaml
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

import forms_funnel_reconcile as F
from _config import SERVICE_ACCOUNT_FILE, client_stats_dir
from offline_streams import SERVICE_PAGES, TEST_CAMPAIGNS, UTM_GCLID_RE, click_value

SRC = ("Tilda", "CRM", "Supabase")
ISO_RE = F.ISO
DMY_RE = re.compile(r"\d\d\.\d\d\.\d{4}")
NATIVE, DATE_ONLY, SHIFTED = "родная (дата и время в sent)", "старая: в sent только дата", "старая: сдвиг колонок (время нашлось в другой колонке)"
UNPARSED = "не разобрана (нет даты)"
WIDE_MIN = 120      # широкий допуск пары для сравнения в истории
GCL_AW_RE = re.compile(r"_gcl_aw=GCL\.\d+\.([A-Za-z0-9_\-]+)")


# ---------------------------------------------------------------- вывод
def md(df, index=True, title=None):
    if title:
        print(f"\n**{title}**\n")
    if df is None or not len(df):
        print("(пусто: строк 0)")
        return
    d = df.reset_index() if index else df
    cols = [str(c) for c in d.columns]
    print("| " + " | ".join(cols) + " |")
    print("|" + "---|" * len(cols))
    for r in d.itertuples(index=False):
        print("| " + " | ".join("" if (isinstance(x, float) and x != x) else str(x).replace("|", "/") for x in r) + " |")


def share(n, total):
    return f"{n} ({n / total:.0%})" if total else "-"


def mask(p9):
    return f"***{p9[-3:]}" if p9 else ""


# ---------------------------------------------------------------- разбор строк источников
def url_param(url, name):
    m = re.search(rf"[?&]{name}=([^&#]*)", str(url or ""))
    return unquote_plus(m.group(1)).strip() if m else ""


def pick_gclid(places):
    """[(где, сырое значение)] по порядку доверия -> (точный, где, только строчный). Строчное значение негодно: gclid чувствителен к регистру."""
    low = ""
    for where, v in places:
        v = click_value(v)
        if not v:
            continue
        if v != v.lower():
            return v, where, ""
        low = low or v
    return "", "", low


def utm_gclid(s):
    m = UTM_GCLID_RE.search(str(s or ""))
    return m.group(1) if m else ""


def blank_row(src):
    return dict(src=src, ts=pd.NaT, sent=pd.NaT, day=None, p9="", short_phone=False, form="", own_src="", own_med="", own_camp="",
                url_src="", url_med="", url_camp="", crm_label="", gclid="", gclid_place="", gclid_low="", gclid_url=False,
                gclid_col=False, fbclid=False, name=False, order="", status=False, sale=False, ga_cid=False, test=False, burst=False,
                service=False, layout="", requestid="")


def row_test(r, name=""):
    camps = {r["own_camp"].lower(), r["url_camp"].lower()}
    srcs = {r["own_src"].lower(), r["url_src"].lower()}
    return bool((r["p9"] and (F.is_test(r["p9"]) or r["p9"] == "123456789")) or "test" in str(name).lower() or camps & TEST_CAMPAIGNS
                or "test" in srcs or r["gclid"].lower().startswith("test"))


def set_phone(r, raw):
    p = F.last9(raw)
    r["p9"] = p if len(p) == 9 else ""
    r["short_phone"] = bool(str(raw or "").strip()) and len(p) != 9


def read_sheet(sheet_id, tab):
    sc = Credentials.from_service_account_file(str(SERVICE_ACCOUNT_FILE), scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    v = gspread.authorize(sc).open_by_key(sheet_id).worksheet(tab).get_all_values()
    h = [x or f"c{i}" for i, x in enumerate(v[0])]
    return h, [r + [""] * (len(h) - len(r)) for r in v[1:] if any(str(x).strip() for x in r)]


def tilda_rows(sheet_id, tab):
    """Все непустые строки выгрузки Tilda, три раскладки. -> список словарей (время `sent` ещё без поправки пояса)."""
    h, body = read_sheet(sheet_id, tab)
    ix = {n: i for i, n in enumerate(h)}
    names = [i for i, n in enumerate(h) if re.search(r"imi|name", n, re.I) and n != "Form name"]
    out = []
    for raw in body:
        def get(n):
            return str(raw[ix[n]]).strip() if n in ix else ""
        r = blank_row("Tilda")
        sent = get("sent")
        referer, name, requestid = get("referer"), " ".join(str(raw[i]).strip() for i in names).strip(), get("requestid")
        own = {k: get(k) for k in ("utm_source", "utm_medium", "utm_campaign", "utm_content")}
        form, orderid, cookies, ga_cid = get("Form name"), get("orderid"), get("cookies"), get("ga_client_id")
        if ISO_RE.fullmatch(sent):
            r["layout"], r["sent"] = NATIVE, pd.Timestamp(sent)
            r["day"] = r["sent"].date()
        elif DMY_RE.fullmatch(sent):
            r["layout"], r["day"] = DATE_ONLY, datetime.strptime(sent, "%d.%m.%Y").date()
        else:
            other = [str(x).strip() for x in raw if ISO_RE.fullmatch(str(x).strip())]
            if not other:
                r["layout"] = UNPARSED
            else:
                r["layout"], r["sent"] = SHIFTED, pd.Timestamp(other[0])
                r["day"] = r["sent"].date()
            # колонки сдвинуты: берём только то, что узнаётся по виду значения; метки - только из адреса страницы
            referer = next((str(x).strip() for x in raw if str(x).strip().startswith("http")), "")
            requestid = next((str(x).strip() for x in raw if re.fullmatch(r"\d{6,8}:\d{9,11}", str(x).strip())), "")
            own, form, orderid, name, cookies, ga_cid = {k: "" for k in own}, "", "", "", "", ""
        set_phone(r, next((get(n) for n in ("Phone", "phone", "Telefon") if get(n)), ""))
        r.update(form=form, own_src=own["utm_source"], own_med=own["utm_medium"], own_camp=own["utm_campaign"], order=orderid,
                 url_src=url_param(referer, "utm_source"), url_med=url_param(referer, "utm_medium"),
                 url_camp=url_param(referer, "utm_campaign"), ga_cid=bool(ga_cid), requestid=requestid, name=bool(name))
        aw = GCL_AW_RE.search(cookies)
        r["gclid"], r["gclid_place"], r["gclid_low"] = pick_gclid([
            ("referer ?gclid", url_param(referer, "gclid")), ("utm_content внутри referer", utm_gclid(url_param(referer, "utm_content"))),
            ("cookies _gcl_aw", aw.group(1) if aw else ""), ("колонка utm_content", utm_gclid(own["utm_content"]))])
        r["gclid_url"] = bool(url_param(referer, "gclid"))
        r["fbclid"] = bool(url_param(referer, "fbclid")) or "_fbc=" in cookies
        r["test"] = row_test(r, name) or url_param(referer, "gclid").lower().startswith("test")
        r["raw"] = {n: str(raw[i]).strip() for n, i in ix.items() if str(raw[i]).strip()}
        out.append(r)
    return h, out


def crm_rows(sheet_id, tab):
    df = F.load_crm(sheet_id, tab)
    df = df[(df["type"] == "форма") & df["ts"].notna()].fillna("")
    out = []
    for x in df.to_dict("records"):
        r = blank_row("CRM")
        if x["ts"] == x["ts"].normalize():      # ровно 00:00:00 UTC - в таблице только дата, времени нет
            r["day"], r["layout"] = x["ts"].date(), DATE_ONLY
        else:
            r["ts"], r["day"] = x["ts"], x["ts"].tz_convert(F.W).date()
        set_phone(r, x["phone"])
        r.update(own_src=x["utm_source"].strip(), own_med=x["utm_medium"].strip(), own_camp=x["utm_campaign"].strip(),
                 crm_label=x["src"].strip(), order=x["order"].strip(), status=bool(x["status"].strip()), sale=bool(x["sale_date"].strip()))
        r["gclid"], r["gclid_place"], r["gclid_low"] = pick_gclid([("колонка gclid", x["gclid"]), ("utm_content", utm_gclid(x["utm_content"]))])
        r["gclid_col"] = bool(x["gclid"].strip())
        r["test"] = row_test(r)
        out.append(r)
    return out


def supabase_rows(c, d0, d1):
    df = F.load_supabase(c, d0, d1, select="*").drop_duplicates("id").reset_index(drop=True)
    cols = [k for k in df.columns if k not in ("ts", "burst", "p9")]
    for k in ("gclid", "utm_content", "page_url", "fbclid", "wbraid", "gbraid"):
        if k not in df:
            df[k] = ""
    df = df.fillna("")
    out = []
    for x in df.to_dict("records"):
        r = blank_row("Supabase")
        r["ts"] = x["ts"]
        r["day"] = x["ts"].tz_convert(F.W).date()
        set_phone(r, x["phone"])
        url = str(x["page_url"])
        r.update(own_src=str(x["utm_source"]).strip(), own_med=str(x["utm_medium"]).strip(), own_camp=str(x["utm_campaign"]).strip(),
                 url_src=url_param(url, "utm_source"), url_med=url_param(url, "utm_medium"), url_camp=url_param(url, "utm_campaign"),
                 burst=bool(x["burst"]), service=any(s in url.lower() for s in SERVICE_PAGES))
        r["gclid"], r["gclid_place"], r["gclid_low"] = pick_gclid([
            ("колонка gclid", x["gclid"]), ("utm_content", utm_gclid(x["utm_content"])), ("page_url ?gclid", url_param(url, "gclid")),
            ("utm_content внутри page_url", utm_gclid(url_param(url, "utm_content")))])
        r["gclid_col"] = bool(str(x["gclid"]).strip())
        r["gclid_url"] = bool(url_param(url, "gclid"))
        r["fbclid"] = bool(str(x["fbclid"]).strip() or url_param(url, "fbclid"))
        r["test"] = row_test(r) or url_param(url, "gclid").lower().startswith("test")
        out.append(r)
    return out, cols


# ---------------------------------------------------------------- пояс Tilda
def tilda_offset(tilda, sb, crm, forced):
    """Поправка `sent` в часах: медиана (sent - время той же заявки по номеру) в Supabase и CRM; --tilda-offset задаёт явно."""
    pairs = {}
    for label, other in (("Supabase", sb), ("CRM", crm)):
        by = defaultdict(list)
        for r in other:
            if r["p9"] and not r["burst"] and pd.notna(r["ts"]):
                by[r["p9"]].append(r["ts"].tz_localize(None))
        pairs[label] = []
        for t in tilda:
            if t["layout"] == NATIVE and t["p9"] and not t["test"] and t["p9"] in by:
                d = min(((t["sent"] - x).total_seconds() / 3600 for x in by[t["p9"]]), key=abs)
                if abs(d) <= 14:
                    pairs[label].append((t["sent"].strftime("%Y-%m"), d))
    base = pairs["Supabase"] or pairs["CRM"]
    off = forced if forced is not None else (round(pd.Series([d for _, d in base]).median()) if base else 0)
    rows = []
    for label, p in pairs.items():
        for m in sorted({m for m, _ in p}):
            d = pd.Series([d for mm, d in p if mm == m])
            res = (d - off).abs() * 60
            rows.append({"пара": f"Tilda - {label}", "месяц": m, "пар по номеру": len(d), "медиана разницы, ч": round(d.median(), 2),
                         "из них в пределах 3 мин после поправки": share(int((res <= 3).sum()), len(d))})
    return off, rows, forced is not None


# ---------------------------------------------------------------- объединение
def local_noon(day):
    return (pd.Timestamp(day) + pd.Timedelta(hours=12)).tz_localize(F.W).tz_convert("UTC")


def build_union(rows, pair_min, tol_min):
    """rows - строки трёх источников без пачек и служебных. -> список отправок {members: {источник: строка}}, строки Supabase без пары."""
    parent = list(range(len(rows)))
    have = [{r["src"]} for r in rows]

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_phone = defaultdict(list)
    for i, r in enumerate(rows):
        if r["p9"]:
            by_phone[r["p9"]].append(i)
    edges = []
    for ids in by_phone.values():
        for n, i in enumerate(ids):
            for j in ids[n + 1:]:
                a, b = rows[i], rows[j]
                if a["src"] == b["src"]:
                    continue
                if pd.notna(a["ts"]) and pd.notna(b["ts"]):
                    d = abs((a["ts"] - b["ts"]).total_seconds()) / 60
                    if d <= pair_min:
                        edges.append((d, i, j))
                else:                                   # строка только с датой: тот же номер и та же дата (±1 день), после всех пар по времени
                    dd = abs((a["day"] - b["day"]).days)
                    if dd <= 1:
                        t = a["ts"] if pd.notna(a["ts"]) else b["ts"]
                        noon = local_noon(a["day"] if pd.isna(a["ts"]) else b["day"])
                        edges.append((1e6 + dd * 1e4 + (abs((t - noon).total_seconds()) / 60 if pd.notna(t) else 0), i, j))
    for _, i, j in sorted(edges):
        x, y = find(i), find(j)
        if x != y and not have[x] & have[y]:
            parent[y] = x
            have[x] |= have[y]
    groups = defaultdict(dict)
    for i, r in enumerate(rows):
        if r["p9"]:
            groups[find(i)][r["src"]] = r
    subs = [{"members": m, "by_time": set()} for m in groups.values()]

    def rep(s):
        for k in SRC:
            r = s["members"].get(k)
            if r is not None and pd.notna(r["ts"]):
                return r["ts"]
        return pd.NaT

    loose = []
    # строки без телефона: Tilda и CRM без пары образуют свою отправку, Supabase без пары остаётся вне объединения
    for src in ("Tilda", "CRM", "Supabase"):
        phoneless = [r for r in rows if r["src"] == src and not r["p9"]]
        cand = []
        times = [(n, rep(s)) for n, s in enumerate(subs) if src not in s["members"]]
        for k, r in enumerate(phoneless):
            if pd.isna(r["ts"]):
                continue
            for n, t in times:
                if pd.notna(t):
                    d = abs((t - r["ts"]).total_seconds()) / 60
                    if d <= tol_min:
                        cand.append((d, k, n))
        used_r, used_s = set(), set()
        for _, k, n in sorted(cand):
            if k in used_r or n in used_s:
                continue
            used_r.add(k)
            used_s.add(n)
            subs[n]["members"][src] = phoneless[k]
            subs[n]["by_time"].add(src)
        for k, r in enumerate(phoneless):
            if k not in used_r:
                if src == "Supabase":
                    loose.append(r)
                else:
                    subs.append({"members": {src: r}, "by_time": set()})
    for s in subs:
        m = s["members"]
        s["ts"] = rep(s)
        first = next(m[k] for k in SRC if k in m)
        s["day"] = s["ts"].tz_convert(F.W).date() if pd.notna(s["ts"]) else first["day"]
        s["p9"] = next((m[k]["p9"] for k in SRC if k in m and m[k]["p9"]), "")
        s["test"] = any(r["test"] for r in m.values())
        s["ga"] = None
    subs.sort(key=lambda s: (s["day"], s["ts"] if pd.notna(s["ts"]) else local_noon(s["day"])))
    return subs, loose


# ---------------------------------------------------------------- канал
def mark_channel(r):
    """Канал по метке самой строки (utm колонки или адреса, источник CRM); без метки - по идентификатору клика в колонке или адресе."""
    for s, m in ((r["own_src"], r["own_med"]), (r["url_src"], r["url_med"])):
        if s:
            return F.chan(s, m)
    if r["crm_label"] in ("Google Ads", "Facebook"):
        return r["crm_label"]
    return ""


def click_channel(r):
    if r["gclid_col"] or r["gclid_url"]:
        return "Google Ads"
    return ""


def sub_channel(s):
    m = s["members"]
    for k in ("Tilda", "Supabase", "CRM"):
        if k in m and mark_channel(m[k]):
            return mark_channel(m[k]), f"метка {k}"
    for k in ("Tilda", "Supabase", "CRM"):
        if k in m and click_channel(m[k]):
            return "Google Ads", f"клик-id {k}"
    if s.get("ga") is not None:
        c = s["ga"]["ch"]
        if c in ("Google Ads", "Facebook"):
            return c, "сеанс GA4"
        return "Нет метки (GA4: не google/facebook)", "сеанс GA4"
    return "Нет метки", "-"


# ---------------------------------------------------------------- GA4
def ga4_session():
    return AuthorizedSession(Credentials.from_service_account_file(F.GA4_KEY, scopes=["https://www.googleapis.com/auth/analytics.readonly"]))


def quarters(d0, d1):
    """Период кусками по кварталу: на длинном периоде GA4 отдаёт минутный отчёт по выборке (семплирует) и числа искажаются."""
    a, end = date.fromisoformat(d0), date.fromisoformat(d1)
    while a <= end:
        nxt = date(a.year + (a.month > 9), (a.month - 1) // 3 * 3 + 4 if a.month <= 9 else 1, 1)
        yield a.isoformat(), min(end, nxt - timedelta(days=1)).isoformat()
        a = nxt


def ga4_source_minutes(c, d0, d1):
    """F.ga4_minutes по кварталам (событие form_submit с источником и кампанией сеанса)."""
    parts = [F.ga4_minutes(c, a, b, dims=("sessionCampaignName",)) for a, b in quarters(d0, d1)]
    full = [p for p in parts if len(p)]
    return pd.concat(full).sort_values("ts").reset_index(drop=True) if full else parts[0]


def ga4_extra(c, d0, d1):
    """Помесячный отчёт form_submit (yearMonth), минутный срез без источника, глубина среза с источником, выборка (sampling),
    пояс ресурса, свои измерения и есть ли измерения телефона / gclid / client id."""
    s = ga4_session()
    base = f"https://analyticsdata.googleapis.com/v1beta/properties/{c['ga4']}"
    flt = {"filter": {"fieldName": "eventName", "stringFilter": {"value": "form_submit"}}}
    months, rows, trunc, sampled, tz = Counter(), [], set(), set(), "?"
    for a, b in quarters(d0, d1):
        for names in (["yearMonth", "sessionSourceMedium"], ["dateHourMinute", "sessionSourceMedium", "sessionCampaignName"], ["dateHourMinute"]):
            r = s.post(base + ":runReport", timeout=180, json={"dateRanges": [{"startDate": a, "endDate": b}], "limit": 100000,
                       "dimensions": [{"name": n} for n in names], "metrics": [{"name": "eventCount"}], "dimensionFilter": flt})
            r.raise_for_status()
            k = r.json()
            meta = k.get("metadata", {})
            tz = meta.get("timeZone", tz)
            if meta.get("samplingMetadatas"):
                sampled.add(f"{a}..{b} ({names[0]})")
            if k.get("rowCount", 0) > len(k.get("rows", [])):
                print(f"\nВНИМАНИЕ: GA4 вернул не все строки за {a}..{b} ({len(k.get('rows', []))} из {k['rowCount']}).")
            got = [([v["value"] for v in x["dimensionValues"]], int(float(x["metricValues"][0]["value"]))) for x in k.get("rows", [])]
            if names[0] == "yearMonth":
                for (ym, sm), n in got:
                    if not re.search("test|tagassistant", sm, re.I):
                        months[f"{ym[:4]}-{ym[4:]}"] += n
            elif len(names) > 1:
                trunc |= {x.get("dataTruncationDate", "") for x in meta.get("dataTruncationReasons", [])
                          if x.get("dataTruncationType") == "DATA_TRUNCATION_TYPE_PROPERTY"}
            else:
                rows += [(v[0], n) for v, n in got]
    md_ = s.get(base + "/metadata", timeout=60)
    md_.raise_for_status()
    dims = md_.json().get("dimensions", [])
    custom = [d["apiName"] for d in dims if d.get("customDefinition")]
    ids = [d["apiName"] for d in dims if re.search(r"gclid|clickid|click_id|clientid|client_id|phone", d["apiName"], re.I)]
    g = pd.DataFrame(rows, columns=["dhm", "n"])
    g["w"] = pd.to_datetime(g["dhm"], format="%Y%m%d%H%M").dt.tz_localize(F.W, ambiguous="NaT", nonexistent="shift_forward")
    ev = g.loc[g.index.repeat(g["n"])].dropna(subset=["w"])
    ev = ev.assign(ts=ev["w"].dt.tz_convert("UTC"), sm="", ch="").sort_values("ts").reset_index(drop=True)
    return {"months": months, "tz": tz, "custom": custom, "ids": ids, "truncated_before": ", ".join(sorted(trunc)),
            "sampled": sorted(sampled), "nosrc": ev}


def match_ga4(subs, loose, ev, tol_min, per_submit):
    """Пары отправка - событие GA4 один к одному по минуте; при N событиях на отправку соседние (±1 мин, тот же источник) гасятся как дубли.
    -> K по месяцам, множество дублей, пары строк Supabase без телефона вне объединения."""
    ev["min"] = ev["ts"].dt.floor("min")
    sizes = ev.groupby(["min", "sm"]).size()
    month = sizes.index.get_level_values(0).tz_convert(F.W).strftime("%Y-%m")
    k_by = {m: (per_submit or int(sizes[month == m].mode().iloc[0])) for m in sorted(set(month))}
    emin = ev["min"].dt.tz_localize(None).to_numpy()
    sm, ch = ev["sm"].tolist(), ev["ch"].tolist()
    evm = ev["ts"].dt.tz_convert(F.W).dt.strftime("%Y-%m").tolist()
    used, dups = set(), set()

    def near(t, minutes):
        t = t.floor("min").tz_localize(None)
        lo = emin.searchsorted((t - pd.Timedelta(minutes=minutes)).to_datetime64(), "left")
        hi = emin.searchsorted((t + pd.Timedelta(minutes=minutes)).to_datetime64(), "right")
        return [(abs((pd.Timestamp(emin[j]) - t).total_seconds()) / 60, j) for j in range(lo, hi)]

    def greedy(items, chan_of, assign):
        cand = []
        for n, t in items:
            want = chan_of(n)
            for d, j in near(t, tol_min):
                cand.append((d, int(bool(want) and want != ch[j]), n, j))
        done = set()
        for _, _, n, j in sorted(cand):
            if n in done or j in used:
                continue
            done.add(n)
            used.add(j)
            assign(n, j)
            extra = k_by.get(evm[j], 1) - 1
            for d, q in sorted(near(ev["min"].iat[j], 1), key=lambda x: (x[0], x[1])):
                if extra <= 0:
                    break
                if q not in used and sm[q] == sm[j]:
                    used.add(q)
                    dups.add(q)
                    extra -= 1

    def a_sub(n, j):
        subs[n]["ga"] = {"j": j, "sm": sm[j], "ch": ch[j]}

    def want_sub(n):
        c = sub_channel(subs[n])[0]
        return c if c in ("Google Ads", "Facebook") else ""

    greedy([(n, s["ts"]) for n, s in enumerate(subs) if pd.notna(s["ts"])], want_sub, a_sub)
    loose_ga = {}
    greedy([(n, r["ts"]) for n, r in enumerate(loose) if not r["test"]], lambda n: mark_channel(loose[n]) if mark_channel(loose[n]) in
           ("Google Ads", "Facebook") else "", lambda n, j: loose_ga.__setitem__(n, j))
    return k_by, dups, used, loose_ga


def ga4_leftovers(ev, subs, loose, other_rows, k_by, dups, used, tol_min):
    """Группы событий без пары (тот же источник, соседние минуты) и что есть в источниках в эти минуты."""
    free = [j for j in range(len(ev)) if j not in used]
    groups = []
    for j in sorted(free, key=lambda q: (ev["sm"].iat[q], ev["min"].iat[q])):
        g = groups[-1] if groups else None
        if g and ev["sm"].iat[g[-1]] == ev["sm"].iat[j] and (ev["min"].iat[j] - ev["min"].iat[g[-1]]) <= pd.Timedelta(minutes=1):
            g.append(j)
        else:
            groups.append([j])
    tol = pd.Timedelta(minutes=tol_min)
    with_ga = [s for s in subs if s["ga"] is not None]
    out = []
    for g in groups:
        t, src = ev["min"].iat[g[0]], ev["sm"].iat[g[0]]
        k = k_by.get(t.tz_convert(F.W).strftime("%Y-%m"), 1)
        close = [r for r in other_rows if pd.notna(r["ts"]) and abs(r["ts"].floor("min") - t) <= tol]
        near_sub = [s for s in with_ga if abs(s["ts"].floor("min") - t) <= tol]
        same = [s for s in near_sub if s["ga"]["sm"] == src and not s["test"]]
        flags = {"тест": any(r["test"] for r in close), "пачка Supabase": any(r["burst"] for r in close),
                 "служебная строка": any(r["service"] for r in close)}
        if same:
            kind = "повтор или лишнее событие: рядом отправка того же источника, уже получившая своё событие"
        elif flags["тест"] or any(s["test"] for s in near_sub):
            kind = "рядом тестовая строка"
        elif near_sub:
            kind = "неизвестно: рядом есть только отправка с другим источником сеанса, у неё своё событие"
        elif flags["пачка Supabase"]:
            kind = "неизвестно: в эти минуты в Supabase только пачка (мусор по правилу монитора), в Tilda и CRM пусто"
        elif flags["служебная строка"]:
            kind = "неизвестно: в эти минуты только служебная строка Supabase"
        else:
            kind = "неизвестно: ни одной строки в Tilda, CRM, Supabase"
        out.append({"t": t, "sm": src, "ch": ev["ch"].iat[g[0]], "events": len(g), "subs": -(-len(g) // k), "kind": kind})
    return out


# ---------------------------------------------------------------- отчёты
def inwin(day, d0, d1):
    return day is not None and d0 <= day <= d1


def real_rows(subs, loose):
    """Реальные строки каждого источника: без пачек, служебных и тестовых (тест у пары по отправке распространяется на пару)."""
    out = {k: [] for k in SRC}
    for s in subs:
        if not s["test"]:
            for k, r in s["members"].items():
                out[k].append((r, s["channel"]))
    for r in loose:
        if not r["test"]:
            out["Supabase"].append((r, mark_channel(r) or click_channel(r) or "Нет метки"))
    return out


def source_table(allrows, subs, loose, d0, d1):
    test_ids = {id(r) for s in subs if s["test"] for r in s["members"].values()} | {id(r) for r in loose if r["test"]}
    loose_ids = {id(r) for r in loose}
    out = {}
    for k in SRC:
        w = [r for r in allrows[k] if inwin(r["day"], d0, d1)]
        burst = [r for r in w if r["burst"]]
        serv = [r for r in w if r["service"] and not r["burst"]]
        rest = [r for r in w if not r["burst"] and not r["service"]]
        test = [r for r in rest if r["test"] or id(r) in test_ids]
        real = [r for r in rest if not (r["test"] or id(r) in test_ids)]
        nophone = [r for r in real if not r["p9"]]
        out[k] = {"строк в окне": len(w), "пачки (мусор)": len(burst), "служебные": len(serv), "тестовые": len(test),
                  "реальных строк": len(real), "с телефоном": len(real) - len(nophone),
                  "разных номеров": len({r["p9"] for r in real if r["p9"]}), "без телефона": len(nophone),
                  "  из них вошли в пару по времени или сами образуют отправку": sum(id(r) not in loose_ids for r in nophone),
                  "  из них вне объединения": sum(id(r) in loose_ids for r in nophone),
                  "в поле телефона 1-8 цифр": sum(r["short_phone"] for r in real)}
    return pd.DataFrame(out)


def same_phone_gap(s, rows):
    """Минуты от отправки до ближайшей строки источника с тем же номером (со знаком) или None."""
    if not s["p9"] or pd.isna(s["ts"]):
        return None
    d = [(r["ts"] - s["ts"]).total_seconds() / 60 for r in rows if r["p9"] == s["p9"] and pd.notna(r["ts"]) and not r["burst"]]
    return min(d, key=abs) if d else None


def gap_text(m):
    return f"{m:+.1f} мин" if abs(m) < 120 else f"{m / 60:+.1f} ч" if abs(m) < 2880 else f"{m / 1440:+.0f} дн."


def union_tables(subs, win, allrows, d0, d1, started, tol_min):
    n = len(win)
    t = {}
    for k in SRC:
        has = sum(k in s["members"] for s in win)
        only = sum(set(s["members"]) == {k} for s in win)
        t[k] = {"есть из объединения": share(has, n), "из них пара только по времени (без телефона)": sum(k in s["by_time"] for s in win),
                "пропущено": share(n - has, n), "только в этом источнике": only}
    ga = sum(s["ga"] is not None for s in win)
    t["GA4 (событие в паре по минуте)"] = {"есть из объединения": share(ga, n), "из них пара только по времени (без телефона)": ga,
                                           "пропущено": share(n - ga, n), "только в этом источнике": "см. раздел GA4"}
    md(pd.DataFrame(t).T, title=f"Отправок в объединении Tilda ∪ CRM ∪ Supabase: {n} (разных номеров {len({s['p9'] for s in win if s['p9']})}, "
                                f"повторных отправок с уже встречавшегося номера {sum(bool(s['p9']) for s in win) - len({s['p9'] for s in win if s['p9']})}, "
                                f"без телефона {sum(not s['p9'] for s in win)})")
    pat = Counter(" + ".join(k for k in SRC if k in s["members"]) for s in win)
    md(pd.DataFrame([{"в каких источниках": k, "отправок": v} for k, v in pat.most_common()]), index=False, title="Состав объединения")
    why = []
    for k in SRC:
        miss = [s for s in win if k not in s["members"]]
        times = defaultdict(list)
        for r in allrows[k]:
            if r["p9"] and not r["burst"] and not r["service"]:
                times[r["p9"]].append(r)
        c = Counter()
        for s in miss:
            if not s["p9"]:
                c["у отправки нет телефона"] += 1
                continue
            other = times.get(s["p9"], [])
            if not other:
                c["номера в источнике нет вовсе"] += 1
                continue
            d = min(abs((r["ts"] - s["ts"]).total_seconds()) / 60 if pd.notna(r["ts"]) and pd.notna(s["ts"]) else
                    abs((r["day"] - s["day"]).days) * 1440 for r in other)
            c["номер есть, ближайшая строка до 60 мин"] += d <= 60
            c["номер есть, ближайшая строка 1-24 ч"] += 60 < d <= 1440
            c["номер есть, ближайшая строка дальше суток"] += d > 1440
        junk = [r["ts"] for r in allrows[k] if r["burst"] or r["service"]]
        c["junk"] = sum(pd.notna(s["ts"]) and any(abs((x - s["ts"]).total_seconds()) <= tol_min * 60 for x in junk) for s in miss)
        why.append({"источник": k, "пропущено": len(miss), **{x: c[x] for x in (
            "номера в источнике нет вовсе", "номер есть, ближайшая строка до 60 мин", "номер есть, ближайшая строка 1-24 ч",
            "номер есть, ближайшая строка дальше суток", "у отправки нет телефона")},
            "«есть», если сопоставлять только по номеру (без времени, вся история)": share(n - len(miss) + sum(
                bool(s["p9"]) and s["p9"] in times for s in miss), n),
            f"у пропущенных в ±{tol_min:g} мин есть пачка или служебная строка этого источника": c["junk"]})
    md(pd.DataFrame(why), index=False, title="Почему пропущено (номер в источнике при другом времени) и что давало бы сопоставление без времени")
    twins = []
    timed = sorted((s for s in win if pd.notna(s["ts"])), key=lambda s: s["ts"])
    for i, a_ in enumerate(timed):
        for b_ in timed[i + 1:]:
            if (b_["ts"] - a_["ts"]).total_seconds() > 5:
                break
            if a_["p9"] != b_["p9"] and not set(a_["members"]) & set(b_["members"]):
                twins.append(f"{a_['ts'].tz_convert(F.W):%d.%m %H:%M:%S} {mask(a_['p9'])} ({' + '.join(a_['members'])}) и "
                             f"{mask(b_['p9'])} ({' + '.join(b_['members'])})")
    print(f"\nПар отправок с разными номерами, из разных источников и с разницей до 5 с (возможно одна заявка, записанная с другим "
          f"номером; в объединении посчитаны дважды): {len(twins)}" + (": " + "; ".join(twins[:10]) if twins else "") + ".")
    miss = [s for s in win if len([k for k in SRC if k in s["members"]]) < 3]
    if 0 < len(miss) <= 60:
        md(pd.DataFrame([{"время (Варшава)": s["ts"].tz_convert(F.W).strftime("%d.%m %H:%M") if pd.notna(s["ts"]) else str(s["day"]),
                          "телефон": mask(s["p9"]), "есть в": " + ".join(k for k in SRC if k in s["members"]), "канал": s["channel"],
                          "форма (Tilda)": s["members"].get("Tilda", {}).get("form", ""), "событие GA4": s["ga"]["sm"] if s["ga"] else "нет",
                          "тот же номер в пропустившем источнике, другая строка": "; ".join(
                              f"{k} {gap_text(g)}" for k in SRC if k not in s["members"]
                              for g in [same_phone_gap(s, allrows[k])] if g is not None) or "нет"}
                         for s in miss]), index=False, title="Отправки, которых нет хотя бы в одном из трёх источников")
    elif miss:
        print(f"\nОтправок, которых нет хотя бы в одном из трёх источников: {len(miss)} (построчно - в CSV).")


def loose_report(loose, loose_ga_ids, d0, d1):
    w = [r for r in loose if inwin(r["day"], d0, d1) and not r["test"]]
    print(f"\n**Строки Supabase без телефона вне объединения (пара по времени не нашлась): {len(w)}**"
          f" (с utm_source {sum(bool(r['own_src']) for r in w)}, с gclid {sum(bool(r['gclid']) for r in w)}, "
          f"с событием GA4 в паре {sum(id(r) in loose_ga_ids for r in w)}). В объединение не включены: подтвердить отправку нечем.")


def ga4_section(ev, subs, win, loose, loose_ga, k_by, dups, left, d0, d1, allrows):
    e = ev[(ev["ts"].dt.tz_convert(F.W).dt.date >= d0) & (ev["ts"].dt.tz_convert(F.W).dt.date <= d1)]
    ids = set(e.index)
    in_sub = {s["ga"]["j"]: s for s in subs if s["ga"] is not None}
    groups = Counter(e.groupby(["min", "sm"]).size().tolist())
    ks = sorted({k_by.get(m) for m in e["ts"].dt.tz_convert(F.W).dt.strftime("%Y-%m") if m in k_by})
    print(f"\n**GA4 form_submit в окне (без источников test/tagassistant): событий {len(e)}, групп «минута + источник» "
          f"{len(e.groupby(['min', 'sm']))}.** Событий на отправку (по моде месяца): {', '.join(map(str, ks)) or '-'}; "
          f"размеры групп (событий в группе: групп): {dict(sorted(groups.items()))}.")
    tild = sum(j in ids and not s["test"] and "Tilda" in s["members"] for j, s in in_sub.items())
    nontild = [s for j, s in in_sub.items() if j in ids and not s["test"] and "Tilda" not in s["members"]]
    tst = sum(j in ids and s["test"] for j, s in in_sub.items())
    lo = [n for n, j in loose_ga.items() if j in ids]
    d = len(dups & ids)
    lw = [g for g in left if inwin(g["t"].tz_convert(F.W).date(), d0, d1)]
    t = [("пара с реальной отправкой, которая есть в Tilda", tild),
         ("пара с отправкой, которой в Tilda нет (есть в CRM и/или Supabase)", len(nontild)),
         ("пара со строкой Supabase без телефона, не вошедшей в объединение (в Tilda и CRM пары нет)", len(lo)),
         ("пара с тестовой отправкой", tst), ("дубли (второе и следующие события той же отправки)", d),
         ("без пары вовсе, событий", sum(g["events"] for g in lw))]
    md(pd.DataFrame(t, columns=["что", "событий"]), index=False, title=f"Разложение событий (сумма {sum(x for _, x in t)} из {len(e)})")
    rows = []
    for s in nontild:
        g = same_phone_gap(s, allrows["Tilda"])
        again = g is not None and abs(g) <= 60
        rows.append({"время (Варшава)": s["ts"].tz_convert(F.W).strftime("%d.%m %H:%M"), "источник GA4": s["ga"]["sm"],
                     "что в эту минуту": "нет в Tilda; есть: " + " + ".join(k for k in SRC if k in s["members"])
                     + (f"; в Tilda тот же номер другой строкой {gap_text(g)}" if again else ""),
                     "вывод": "повторная отправка того же номера в пределах часа, в Tilda записана одна: отдельная форма или двойное "
                              "срабатывание - не установлено" if again else "отправка подтверждена вторым источником: потеряна в Tilda",
                     "отправок": 1, "событий": 1})
    for n in lo:
        r = loose[n]
        rows.append({"время (Варшава)": r["ts"].tz_convert(F.W).strftime("%d.%m %H:%M"), "источник GA4": ev["sm"].iat[loose_ga[n]],
                     "что в эту минуту": "только строка Supabase без телефона",
                     "вывод": "вероятная отправка без записи в Tilda и CRM: пара только по времени", "отправок": 1, "событий": 1})
    for g in lw:
        rows.append({"время (Варшава)": g["t"].tz_convert(F.W).strftime("%d.%m %H:%M"), "источник GA4": g["sm"],
                     "что в эту минуту": g["kind"], "вывод": "повтор или тест" if g["kind"].startswith(("повтор", "рядом тест")) else "неизвестно",
                     "отправок": g["subs"], "событий": g["events"]})
    if rows:
        r = pd.DataFrame(rows)
        md(r.groupby(["вывод", "что в эту минуту"])[["отправок", "событий"]].sum(), title="События без пары с Tilda: что это (после отделения дублей)")
        md(r.groupby(["источник GA4"])[["отправок", "событий"]].sum().sort_values("отправок", ascending=False).head(10),
           title="Они же по источнику сеанса")
        if len(r) <= 40:
            md(r.sort_values("время (Варшава)"), index=False, title="Построчно")
    else:
        print("\nСобытий без пары с Tilda: 0.")
    no = [s for s in win if s["ga"] is None]
    c = pd.DataFrame([{"канал": s["channel"], "отправок в объединении": 1, "без события GA4": int(s["ga"] is None),
                       "в Tilda с ga_client_id": int(bool(s["members"].get("Tilda", {}).get("ga_cid"))),
                       "в Tilda с ga_client_id и без события": int(s["ga"] is None and bool(s["members"].get("Tilda", {}).get("ga_cid"))),
                       "в Tilda без ga_client_id и без события": int(s["ga"] is None and "Tilda" in s["members"] and not s["members"]["Tilda"]["ga_cid"])}
                      for s in win])
    if len(c):
        g = c.groupby("канал").sum()
        g.loc["ИТОГО"] = g.sum()
        md(g, title=f"Отправки объединения без события GA4: {len(no)} из {len(win)}")
    camp = e["sessionCampaignName"] if "sessionCampaignName" in e else pd.Series(dtype=str)
    known = int((~camp.isin(["", "(not set)", "(direct)", "(organic)", "(referral)"])).sum())
    print(f"\nЧто есть в GA4 по этим событиям: источник/канал сеанса у всех (google / cpc {int((e['ch'] == 'Google Ads').sum())}, "
          f"facebook {int((e['ch'] == 'Facebook').sum())}, прочее и без метки {int((e['ch'] == 'Прочее/без метки').sum())}), "
          f"кампания сеанса названа у {share(known, len(e))}. Телефона и имени нет.")


FIELDS = [
    ("телефон", lambda r: bool(r["p9"]), SRC),
    ("utm_source (колонка)", lambda r: bool(r["own_src"]), SRC),
    ("utm_source (колонка или адрес страницы)", lambda r: bool(r["own_src"] or r["url_src"]), ("Tilda", "Supabase")),
    ("источник «как в CRM» (не «Нет метки»)", lambda r: r["crm_label"] not in ("", "Нет метки"), ("CRM",)),
    ("utm_campaign (колонка)", lambda r: bool(r["own_camp"]), SRC),
    ("utm_campaign (колонка или адрес страницы)", lambda r: bool(r["own_camp"] or r["url_camp"]), ("Tilda", "Supabase")),
    ("gclid точный (регистр сохранён)", lambda r: bool(r["gclid"]), SRC),
    ("gclid только строчный (негоден)", lambda r: bool(r["gclid_low"]) and not r["gclid"], SRC),
    ("fbclid (адрес, колонка или cookie _fbc)", lambda r: r["fbclid"], ("Tilda", "Supabase")),
    ("имя", lambda r: r["name"], ("Tilda",)),
    ("номер заказа (CRM - заказ клиента; Tilda - свой orderid)", lambda r: bool(r["order"]), ("Tilda", "CRM")),
    ("статус заказа на момент обращения", lambda r: r["status"], ("CRM",)),
    ("дата продажи заполнена", lambda r: r["sale"], ("CRM",)),
]


def fields_section(subs, loose, win_subs, d0, d1):
    rr = real_rows(win_subs, [r for r in loose if inwin(r["day"], d0, d1)])
    for ch in (None, "Google Ads", "Facebook"):
        sel = {k: [r for r, c in rr[k] if ch is None or c == ch] for k in SRC}
        t = []
        for label, fn, where in FIELDS:
            t.append({"поле": label, **{k: (share(sum(fn(r) for r in sel[k]), len(sel[k])) if k in where else "нет колонки") for k in SRC},
                      "GA4": "нет"})
        title = "все каналы" if ch is None else f"канал {ch} (определён по объединению: метка Tilda → Supabase → CRM → клик-id → GA4)"
        n = sum(ch is None or s["channel"] == ch for s in win_subs)
        md(pd.DataFrame(t), index=False, title=f"Полнота полей, {title}. Отправок в объединении {n}; реальных строк: "
                                               + ", ".join(f"{k} {len(sel[k])}" for k in SRC))
    own = []
    for k in SRC:
        c = Counter(mark_channel(r) or "без своей метки" for r, _ in rr[k])
        own.append({"источник": k, "строк": len(rr[k]), **{x: c[x] for x in ("Google Ads", "Facebook", "Прочее", "без своей метки")}})
    md(pd.DataFrame(own), index=False, title="Канал по собственной метке источника (utm колонки или адреса, поле «Источник» CRM)")
    ch = Counter((s["channel"], s["channel_from"]) for s in win_subs)
    md(pd.DataFrame([{"канал": a, "по чему определён": b, "отправок": v} for (a, b), v in sorted(ch.items())]), index=False,
       title="Откуда взят канал отправки")


def gclid_section(win, clicks):
    g = [s for s in win if s["channel"] == "Google Ads"]
    n = len(g)

    def has(s, ks, key="gclid"):
        return any(k in s["members"] and s["members"][k][key] for k in ks)
    t = [{"откуда берём gclid": " ∪ ".join(ks), "отправок Google Ads с точным gclid": share(sum(has(s, ks) for s in g), n)}
         for ks in (("Tilda",), ("CRM",), ("Supabase",), ("Tilda", "CRM"), ("Tilda", "Supabase"), ("CRM", "Supabase"), SRC)]
    md(pd.DataFrame(t), index=False, title=f"Точный gclid на уровне отправки, канал Google Ads: отправок {n}")
    print(f"\nБез точного gclid во всех трёх: {sum(not has(s, SRC) for s in g)}; из них со строчным gclid хоть где-то: "
          f"{sum(not has(s, SRC) and has(s, SRC, 'gclid_low') for s in g)}. "
          f"Отправок не из Google Ads с точным gclid: {sum(has(s, SRC) for s in win if s['channel'] != 'Google Ads')}.")
    cmp_ = []
    for a, b in (("Tilda", "CRM"), ("Tilda", "Supabase"), ("CRM", "Supabase")):
        p = [(s["members"][a]["gclid"], s["members"][b]["gclid"]) for s in win if a in s["members"] and b in s["members"]
             and s["members"][a]["gclid"] and s["members"][b]["gclid"]]
        cmp_.append({"пара": f"{a} - {b}", "обе с точным gclid": len(p), "равны": sum(x == y for x, y in p),
                     "различаются только регистром": sum(x != y and x.lower() == y.lower() for x, y in p),
                     "разные": sum(x.lower() != y.lower() for x, y in p)})
    md(pd.DataFrame(cmp_), index=False, title="Совпадение gclid между источниками в одной отправке")
    places = []
    for k in SRC:
        for p, v in Counter(s["members"][k]["gclid_place"] for s in win if k in s["members"] and s["members"][k]["gclid"]).most_common():
            places.append({"источник": k, "откуда взят точный gclid (первое годное место по порядку)": p, "строк": v})
    md(pd.DataFrame(places), index=False, title="Откуда взят точный gclid")
    if clicks is not None:
        found, floor = clicks
        out = []
        for k in SRC:
            rows = [s["members"][k] for s in win if k in s["members"]]
            for label, key in (("точные", "gclid"), ("только строчные", "gclid_low")):
                v = [r[key] for r in rows if r[key] and (key == "gclid" or not r["gclid"]) and r["day"] >= floor]
                old = sum(bool(r[key]) and r["day"] < floor for r in rows)
                out.append({"источник": k, "gclid": label, "проверено строк": len(v), "найдено в click_view (регистр точный)": sum(x in found for x in v),
                            "старше 90 дн., не проверялись": old})
        md(pd.DataFrame(out), index=False, title="Проверка gclid по click_view Google Ads")


def window_report(d0, d1, allrows, subs, loose, ev, loose_ga, k_by, dups, left, started, clicks, ga_trunc, tol_min):
    print(f"\n\n## Окно {d0} … {d1}")
    for k, v in started.items():
        if v and v > d0:
            print(f"\nВнимание: источник {k} начинается {v}, позже начала окна.")
    if ga_trunc and ga_trunc >= d0.isoformat():
        print(f"\nВнимание: минутный срез GA4 с источником полон только после {ga_trunc}; события GA4 в начале окна неполны.")
    md(source_table(allrows, subs, loose, d0, d1), title="Строки источников в окне")
    win = [s for s in subs if inwin(s["day"], d0, d1) and not s["test"]]
    tests = sum(inwin(s["day"], d0, d1) and s["test"] for s in subs)
    print(f"\nТестовых отправок в объединении окна (исключены): {tests}.")
    print("\n### а) Объединение отправок")
    union_tables(subs, win, allrows, d0, d1, started, tol_min)
    loose_report(loose, {id(loose[n]) for n in loose_ga}, d0, d1)
    print("\n### б) GA4")
    ga4_section(ev, subs, win, loose, loose_ga, k_by, dups, left, d0, d1, allrows)
    print("\n### в) Полнота полей")
    fields_section(subs, loose, win, d0, d1)
    gclid_section(win, clicks)


def history(allrows, subs, loose, ev, ga, d0, d1, started, tol_min, per_submit, wide):
    print(f"\n\n## История по месяцам ({d0} … {d1})")
    print("\nНачало данных в источниках: " + "; ".join(f"{k} {v or 'строк нет'}" for k, v in started.items()) + ".")
    rr = real_rows(subs, loose)
    for k in SRC:
        t = []
        for r, _ in rr[k]:
            if not inwin(r["day"], d0, d1):
                continue
            t.append({"месяц": r["day"].strftime("%Y-%m"), "реальных строк": 1, "с телефоном": int(bool(r["p9"])),
                      "utm_source (колонка)": int(bool(r["own_src"])), "utm_source (колонка или адрес)": int(bool(r["own_src"] or r["url_src"])),
                      "utm_campaign (колонка или адрес)": int(bool(r["own_camp"] or r["url_camp"])), "gclid точный": int(bool(r["gclid"])),
                      "gclid только строчный": int(bool(r["gclid_low"]) and not r["gclid"]),
                      **({"только дата, без времени": int(r["layout"] == DATE_ONLY), "строки со сдвигом колонок": int(r["layout"] == SHIFTED)}
                         if k == "Tilda" else {}),
                      **({"только дата, без времени": int(r["layout"] == DATE_ONLY),
                          "источник CRM не «Нет метки»": int(r["crm_label"] not in ("", "Нет метки")), "дата продажи": int(r["sale"])}
                         if k == "CRM" else {})})
        g = pd.DataFrame(t).groupby("месяц").sum() if t else None
        if k == "Supabase" and g is not None:
            b = Counter(r["day"].strftime("%Y-%m") for r in allrows[k] if r["burst"] and inwin(r["day"], d0, d1))
            g = g.reindex(sorted(set(g.index) | set(b)), fill_value=0)
            g["пачки (не считаются)"] = [b[m] for m in g.index]
            g.index.name = "месяц"
        md(g, title=f"{k}: реальные формы по месяцам")
    t = defaultdict(Counter)
    for s in subs:
        if s["test"] or not inwin(s["day"], d0, d1):
            continue
        c = t[s["day"].strftime("%Y-%m")]
        c["отправок в объединении"] += 1
        for k in SRC:
            c[f"есть в {k}"] += k in s["members"]
            c[f"только в {k}"] += set(s["members"]) == {k}
        c["с точным gclid хоть где-то"] += any(r["gclid"] for r in s["members"].values())
        c["канал Google Ads"] += s["channel"] == "Google Ads"
        c["канал Facebook"] += s["channel"] == "Facebook"
        c["с событием GA4"] += s["ga"] is not None
    for r in loose:
        if not r["test"] and inwin(r["day"], d0, d1):
            t[r["day"].strftime("%Y-%m")]["Supabase без телефона вне объединения"] += 1
    cols = ["отправок в объединении", *[f"есть в {k}" for k in SRC], *[f"только в {k}" for k in SRC], "с точным gclid хоть где-то",
            "канал Google Ads", "канал Facebook", "с событием GA4", "Supabase без телефона вне объединения"]
    g = pd.DataFrame([{"месяц": m, **{c: t[m][c] for c in cols}} for m in sorted(t)])
    md(g, index=False, title="Объединение по месяцам (месяцы, когда источник ещё не начался или пуст, дают нули)")
    t = []
    for m in sorted({s["day"].strftime("%Y-%m") for s in subs if inwin(s["day"], d0, d1)}):
        row = {"месяц": m}
        for label, ss in (("строгий", subs), (f"{WIDE_MIN} мин", wide)):
            w = [s for s in ss if not s["test"] and s["day"].strftime("%Y-%m") == m]
            row[f"объединение ({label})"] = len(w)
            for k in SRC:
                row[f"только в {k} ({label})"] = sum(set(s["members"]) == {k} for s in w)
        t.append(row)
    md(pd.DataFrame(t), index=False, title=f"То же при широком допуске {WIDE_MIN} мин (время одной заявки в источниках расходится на десятки "
                                           "минут): разница «строгий - широкий» - не потери, а расхождение времени либо повторы")
    ga4_history(subs, ev, ga, d0, d1, tol_min, per_submit)


def ga4_history(subs, ev, ga, d0, d1, tol_min, per_submit):
    """GA4 по месяцам: отчёт yearMonth, минутный срез с источником (глубина ограничена ресурсом) и без источника (вся глубина)."""
    full = ga["nosrc"]
    full = full[(full["ts"].dt.tz_convert(F.W).dt.date >= d0) & (full["ts"].dt.tz_convert(F.W).dt.date <= d1)].reset_index(drop=True)
    copies = [dict(s, ga=None) for s in subs]
    k_by, dups, used, _ = match_ga4(copies, [], full, tol_min, per_submit)
    month = lambda x: x["ts"].dt.tz_convert(F.W).dt.strftime("%Y-%m")
    m_full, m_src = month(full), month(ev)
    allm = sorted(m for m in set(ga["months"]) | set(m_full) if d0.strftime("%Y-%m") <= m <= d1.strftime("%Y-%m"))
    t = []
    for m in allm:
        s = [x for x in copies if not x["test"] and x["day"].strftime("%Y-%m") == m]
        timed = [x for x in s if pd.notna(x["ts"])]
        idx = set(m_full[m_full == m].index)
        t.append({"месяц": m, "form_submit, отчёт yearMonth (без test)": ga["months"].get(m, 0),
                  "минутный срез с источником (без test)": int((m_src == m).sum()), "минутный срез без источника (все)": len(idx),
                  "разных минут": int(full.loc[sorted(idx), "min"].nunique()) if idx else 0, "событий на отправку (мода)": k_by.get(m, "-"),
                  "отправок объединения": len(s), "из них со временем": len(timed),
                  "со временем и с событием GA4 ±мин": sum(x["ga"] is not None for x in timed),
                  "событий без пары (после дублей)": len(idx - used)})
    md(pd.DataFrame(t), index=False, title="GA4 по месяцам (событие form_submit)")
    print("\nМинутный срез с источником сеанса полон только после: " + (ga["truncated_before"] or "ограничение не сообщено")
          + " (так отвечает сам GA4). Минутный срез без источника доступен на всю глубину, но тестовые источники в нём не отсеиваются. "
            "Телефона в GA4 нет; в месяцах, где у отправок только дата, пары по минуте невозможны.")


def phone_runs(rows):
    """Когда в Supabase писался телефон: подряд идущие дни со строками (без пачек, служебных, тестовых), где телефон есть хоть в одной / ни в одной."""
    days = defaultdict(lambda: [0, 0])
    for r in rows:
        if not (r["burst"] or r["service"] or r["test"]):
            days[r["day"]][0] += 1
            days[r["day"]][1] += bool(r["p9"])
    runs = []
    for d in sorted(days):
        n, p = days[d]
        if runs and runs[-1]["телефон пишется"] == ("да" if p else "нет"):
            x = runs[-1]
        else:
            x = {"с": d, "по": d, "телефон пишется": "да" if p else "нет", "дней со строками": 0, "строк": 0, "с телефоном": 0}
            runs.append(x)
        x["по"] = d
        x["дней со строками"] += 1
        x["строк"] += n
        x["с телефоном"] += p
    md(pd.DataFrame(runs), index=False, title="Supabase: периоды с телефоном и без (по дням, где есть реальные строки)")


# ---------------------------------------------------------------- Tilda: раскладка и сравнение выгрузок
def layout_report(rows, title):
    print(f"\n\n## Выгрузка Tilda: раскладка строк ({title})")
    t = []
    for lay in (NATIVE, DATE_ONLY, SHIFTED, UNPARSED):
        r = [x for x in rows if x["layout"] == lay]
        days = [x["day"] for x in r if x["day"]]
        t.append({"раскладка": lay, "строк": len(r), "с телефоном (9+ цифр)": sum(bool(x["p9"]) for x in r), "тестовых": sum(x["test"] for x in r),
                  "даты с": min(days) if days else "-", "по": max(days) if days else "-"})
    md(pd.DataFrame(t), index=False, title=f"Непустых строк {len(rows)}; прежний load_tilda берёт только родную раскладку, "
                                           f"отбрасывает {sum(x['layout'] != NATIVE for x in rows)}")
    nat = [x for x in rows if x["layout"] == NATIVE]
    for col, key in (("utm_source", "own_src"),):
        have = sorted(x["sent"] for x in nat if x[key])
        print(f"\nКолонка {col} в родных строках заполнена у {len(have)} из {len(nat)}" + (f", первая такая строка {have[0]}" if have else "") + ".")
    dropped = [x for x in rows if x["layout"] != NATIVE and x["day"]]
    if dropped:
        g = pd.DataFrame([{"месяц": x["day"].strftime("%Y-%m"), "раскладка": x["layout"], "строк": 1, "с телефоном": int(bool(x["p9"])),
                           "тестовых": int(x["test"]), "p9": x["p9"] or None} for x in dropped])
        a = g.groupby(["месяц", "раскладка"])[["строк", "с телефоном", "тестовых"]].sum()
        a["разных номеров"] = g.groupby(["месяц", "раскладка"])["p9"].nunique()
        md(a, title="Отброшенные прежним фильтром строки по месяцам")


def dropped_vs_crm(tilda, subs):
    d = [s for s in subs if not s["test"] and "Tilda" in s["members"] and s["members"]["Tilda"]["layout"] != NATIVE]
    if not d:
        return
    t = []
    for lay in (DATE_ONLY, SHIFTED):
        r = [s for s in d if s["members"]["Tilda"]["layout"] == lay]
        diff = [abs((s["members"]["CRM"]["ts"] - s["members"]["Tilda"]["ts"]).total_seconds()) / 60
                for s in r if "CRM" in s["members"] and pd.notna(s["members"]["Tilda"]["ts"]) and pd.notna(s["members"]["CRM"]["ts"])]
        t.append({"раскладка": lay, "реальных отправок": len(r), "есть пара в CRM": share(sum("CRM" in s["members"] for s in r), len(r)),
                  "есть пара в Supabase": sum("Supabase" in s["members"] for s in r),
                  "разница с CRM, мин (медиана / максимум)": f"{pd.Series(diff).median():.1f} / {max(diff):.1f}" if diff else "-"})
    md(pd.DataFrame(t), index=False, title="Отброшенные строки против CRM (строки только с датой: номер и дата ±1 день)")


def compare_tilda(main_rows, other_id, tab, main_id):
    _, other = tilda_rows(other_id, tab)
    a = {r["requestid"]: r for r in main_rows if r["requestid"]}
    b = {r["requestid"]: r for r in other if r["requestid"]}
    both = set(a) & set(b)
    cols = Counter(n for k in both for n in set(a[k]["raw"]) | set(b[k]["raw"]) if a[k]["raw"].get(n, "") != b[k]["raw"].get(n, ""))
    print(f"\n\n## Сравнение двух выгрузок Tilda по requestid\n\nОсновная `{main_id}`: строк {len(main_rows)}, requestid {len(a)}. "
          f"Вторая `{other_id}`: строк {len(other)}, requestid {len(b)}. Общих {len(set(a) & set(b))}; "
          f"из общих с разным содержимым: {sum(a[k]['raw'] != b[k]['raw'] for k in both)}"
          + (" (ячеек по колонкам: " + ", ".join(f"{n} {v}" for n, v in cols.most_common(8)) + ")" if cols else "") + ".\n")
    t = []
    for label, rows, ids in (("только в основной", a, set(a) - set(b)), ("только во второй", b, set(b) - set(a))):
        r = [rows[k] for k in ids]
        s = sorted(str(x["sent"]) if pd.notna(x["sent"]) else str(x["day"]) for x in r)
        t.append({"где": label, "строк": len(r), "реальных": sum(not x["test"] for x in r), "первая (sent)": s[0] if s else "-",
                  "последняя (sent)": s[-1] if s else "-"})
    for label, rows in (("основная целиком", main_rows), ("вторая целиком", other)):
        s = sorted(str(x["sent"]) for x in rows if pd.notna(x["sent"]))
        t.append({"где": label, "строк": len(rows), "реальных": sum(not x["test"] for x in rows), "первая (sent)": s[0] if s else "-",
                  "последняя (sent)": s[-1] if s else "-"})
    md(pd.DataFrame(t), index=False)


def write_csv(path, subs, loose, left):
    out = []

    def w(ts, day):
        return ts.tz_convert(F.W).strftime("%Y-%m-%d %H:%M:%S") if pd.notna(ts) else str(day)
    for s in subs:
        m = s["members"]
        row = {"тип": "тестовая отправка" if s["test"] else "отправка", "время_варшава": w(s["ts"], s["day"]), "телефон": mask(s["p9"]),
               "канал": s["channel"], "канал_по": s["channel_from"], "ga4": s["ga"]["sm"] if s["ga"] else ""}
        for k in SRC:
            r = m.get(k)
            row.update({f"{k}_есть": int(r is not None), f"{k}_время": w(r["ts"], r["day"]) if r is not None else "",
                        f"{k}_utm_campaign": (r["own_camp"] or r["url_camp"]) if r is not None else "",
                        f"{k}_gclid": ("точный" if r["gclid"] else "строчный" if r["gclid_low"] else "нет") if r is not None else ""})
        row["CRM_заказ"] = m["CRM"]["order"] if "CRM" in m else ""
        row["CRM_продажа"] = int(m["CRM"]["sale"]) if "CRM" in m else ""
        row["Tilda_форма"] = m["Tilda"]["form"] if "Tilda" in m else ""
        out.append(row)
    for r in loose:
        out.append({"тип": "Supabase без телефона вне объединения" + (" (тест)" if r["test"] else ""), "время_варшава": w(r["ts"], r["day"]),
                    "канал": mark_channel(r), "Supabase_есть": 1, "Supabase_utm_campaign": r["own_camp"] or r["url_camp"],
                    "Supabase_gclid": "точный" if r["gclid"] else "строчный" if r["gclid_low"] else "нет"})
    for g in left:
        out.append({"тип": "GA4 без пары", "время_варшава": w(g["t"], None), "ga4": g["sm"], "канал": g["ch"], "канал_по": g["kind"]})
    pd.DataFrame(out).sort_values("время_варшава").to_csv(path, index=False, encoding="utf-8-sig")


def check_clicks(customer_id, allrows, today):
    """gclid всех трёх источников за последние 89 дней по click_view (функция из gads_offline_forms_gclid.py, только чтение)."""
    from google.ads.googleads.client import GoogleAdsClient
    from gads_offline_forms_gclid import click_lookup
    from gads_stats import GOOGLE_ADS_YAML
    floor = today - timedelta(days=89)
    ids = {r[k] for src in SRC for r in allrows[src] for k in ("gclid", "gclid_low") if r[k] and r["day"] and r["day"] >= floor}
    ga = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML).get_service("GoogleAdsService")
    found, errors, days = click_lookup(ga, customer_id, ids, floor - timedelta(days=1), today)
    print(f"\nclick_view аккаунта {customer_id}: искали gclid {len(ids)}, найдено {sum(v in found for v in ids)}; дней просмотрено {days}; "
          f"ошибок запросов {len(errors)}" + (f" (первая: {errors[0]})" if errors else "") + ".")
    return found, floor


# ---------------------------------------------------------------- запуск
def run(a, c):
    today = date.today()
    d1 = date.fromisoformat(a.d1) if a.d1 else today - timedelta(days=1)
    if a.window:
        windows = [tuple(date.fromisoformat(x) for x in w.split(":")) for w in a.window]
    else:
        windows = [(date.fromisoformat(a.d0) if a.d0 else d1.replace(day=1), d1)]
    d1 = max([d1] + [w[1] for w in windows])
    h0 = date.fromisoformat(a.history_from)
    c = dict(c)
    for key, val in (("tilda", a.tilda_sheet), ("tab", a.tilda_tab), ("crm_sheet", a.crm_sheet), ("crm_tab", a.crm_tab)):
        if val:
            c[key] = val
    crm_sheet = c.get("crm_sheet") or F.CRM_SHEET

    print(f"# Полнота данных по формам: {a.client} (прогон {datetime.now():%d.%m.%Y %H:%M}, только чтение)")
    _, tilda = tilda_rows(c["tilda"], c["tab"])
    crm = crm_rows(crm_sheet, c["crm_tab"])
    sb, sb_cols = supabase_rows(c, h0.isoformat(), d1.isoformat())
    off, off_rows, forced = tilda_offset(tilda, sb, crm, a.tilda_offset)
    for r in tilda:
        if pd.notna(r["sent"]):
            r["ts"] = (r["sent"] - pd.Timedelta(hours=off)).tz_localize("UTC")
            r["day"] = r["ts"].tz_convert(F.W).date()
    ev = ga4_source_minutes(c, h0.isoformat(), d1.isoformat())
    ga = ga4_extra(c, h0.isoformat(), d1.isoformat())
    ga_tz, custom, id_dims = ga["tz"], ga["custom"], ga["ids"]

    allrows = {k: [r for r in v if r["day"] is not None and h0 <= r["day"] <= d1] for k, v in
               (("Tilda", tilda), ("CRM", crm), ("Supabase", sb))}
    ev = ev[(ev["ts"].dt.tz_convert(F.W).dt.date >= h0) & (ev["ts"].dt.tz_convert(F.W).dt.date <= d1)].reset_index(drop=True)
    started = {k: min((r["day"] for r in v), default=None) for k, v in allrows.items()}
    started["GA4"] = ga["nosrc"]["ts"].min().tz_convert(F.W).date() if len(ga["nosrc"]) else None

    print(f"\nИсточники: Tilda `{c['tilda']}` лист «{c['tab']}»; CRM `{crm_sheet}` лист «{c['crm_tab']}», строки «форма»; Supabase из "
          f"конфига `{c['cfg']}`, колонки: {', '.join(sb_cols)}; GA4 `{c['ga4']}`, событие form_submit (пояс ресурса {ga_tz}).")
    print("GA4: отчёты читаются кусками по кварталу; кварталы, где ответ построен по выборке (семплирован): "
          + (", ".join(ga["sampled"]) or "нет") + ".")
    if ga_tz != F.W:
        print(f"ВНИМАНИЕ: пояс ресурса GA4 {ga_tz}, а минуты читаются как {F.W}: пары по минуте недостоверны.")
    print(f"Правила: пара между источниками - последние 9 цифр номера и разница не больше {a.pair_min} мин, один к одному; без телефона - "
          f"по времени ±{a.tol_min} мин; GA4 - по минуте ±{a.tol_min}; конец данных {d1}.")
    print(f"GA4: своих измерений в ресурсе {len(custom)}{' (' + ', '.join(custom) + ')' if custom else ''}; измерения с gclid / client id / "
          f"телефоном в списке API: {', '.join(id_dims) or 'нет'}.")
    print(f"\nПояс Tilda `sent`: UTC{off:+d} ({'задан параметром' if forced else 'оценён по парам номера'}).")
    md(pd.DataFrame(off_rows), index=False, title="Проверка пояса по месяцам")

    phone_runs(allrows["Supabase"])
    layout_report(tilda, f"`{c['tilda']}`")
    if a.compare_tilda_sheet:
        compare_tilda(tilda, a.compare_tilda_sheet, c["tab"], c["tilda"])

    flat = [r for k in SRC for r in allrows[k] if not r["burst"] and not r["service"]]
    subs, loose = build_union(flat, a.pair_min, a.tol_min)
    for s in subs:
        s["channel"], s["channel_from"] = sub_channel(s)
    k_by, dups, used, loose_ga = match_ga4(subs, loose, ev, a.tol_min, a.ga4_per_submit)
    for s in subs:
        s["channel"], s["channel_from"] = sub_channel(s)
    other = [r for k in SRC for r in allrows[k]]
    left = ga4_leftovers(ev, subs, loose, other, k_by, dups, used, a.tol_min)
    dropped_vs_crm(tilda, subs)

    diffs = []
    for x, y in (("Tilda", "CRM"), ("Tilda", "Supabase"), ("CRM", "Supabase")):
        d = pd.Series([abs((s["members"][x]["ts"] - s["members"][y]["ts"]).total_seconds()) for s in subs
                       if x in s["members"] and y in s["members"] and s["members"][x]["p9"] and s["members"][y]["p9"]
                       and pd.notna(s["members"][x]["ts"]) and pd.notna(s["members"][y]["ts"])], dtype=float)
        if len(d):
            diffs.append({"пара": f"{x} - {y}", "пар по номеру и времени": len(d), "разница, с: медиана": round(d.median(), 1),
                          "95-й процентиль": round(d.quantile(0.95), 1), "максимум": round(d.max(), 1)})
    md(pd.DataFrame(diffs), index=False, title="Разница времени внутри пар (вся история)")

    sens = []
    for pm in sorted({1, a.pair_min, 10, 60, 1440}):
        s2, _ = build_union(flat, pm, a.tol_min)
        row = {"допуск пары, мин": pm}
        for d0w, d1w in windows:
            w = [s for s in s2 if inwin(s["day"], d0w, d1w) and not s["test"]]
            row[f"{d0w:%d.%m}-{d1w:%d.%m}: объединение / " + " / ".join(SRC)] = f"{len(w)} / " + " / ".join(
                str(sum(k in s["members"] for s in w)) for k in SRC)
        sens.append(row)
    md(pd.DataFrame(sens), index=False, title="Чувствительность к допуску времени в паре")

    clicks = None
    if a.check_clicks:
        cid = (a.customer_id or c.get("ads") or "").replace("-", "")
        if not cid:
            print("\nclick_view: не задан аккаунт (--customer-id) - проверка не выполнялась.")
        else:
            try:
                clicks = check_clicks(cid, allrows, today)
            except Exception as ex:
                print(f"\nclick_view не проверен: {type(ex).__name__}: {str(ex)[:200]}")

    for d0w, d1w in windows:
        window_report(d0w, d1w, allrows, subs, loose, ev, loose_ga, k_by, dups, left, started, clicks, ga["truncated_before"], a.tol_min)
    history(allrows, subs, loose, ev, ga, max(h0, min(v for v in started.values() if v)), d1, started, a.tol_min, a.ga4_per_submit,
            build_union(flat, WIDE_MIN, a.tol_min)[0])

    if not a.no_csv:
        path = client_stats_dir(c["folder"]) / f"forms_completeness_{h0}_{d1}{a.csv_suffix}.csv"
        write_csv(path, subs, loose, left)
        print(f"\nCSV построчно (телефоны замаскированы): {path}")
