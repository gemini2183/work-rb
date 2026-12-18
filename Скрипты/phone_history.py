#!/usr/bin/env python
# coding: utf-8
"""Полная хронология по списку телефонов: оба проекта Ringostat, все листы выгрузки CRM, формы Tilda и Supabase. ТОЛЬКО ЧТЕНИЕ (2026-12-11).

Зачем (П-097): источник обращения нельзя определять по одному проекту. Звонок с пулом `ekspertagro.pl` в Ringostat ProfiMet -
переадресованный звонок EkspertAgro, настоящий источник лежит в Ringostat Ekspertagro; часть звонков в CRM не попадает.

Модуль вызывается из `phone_list_dashboard_check.py --history`; свой запуск не нужен. Режим один - чтение, `--execute` нет.

Что читает (с `--history-from`, по умолчанию 2024-01-01):
  Ringostat ProfiMet (`profimet_ringostat_full_export.fetch`, по годам) и Ringostat Ekspertagro (`ea_ringostat_vs_sheet.fetch_ringostat`),
  входящие и исходящие; все листы выгрузки CRM; Tilda ProfiMet (старая и новая таблицы) и ExpertAgro (все три раскладки строк);
  Supabase обоих проектов. Источник, который не прочитался, печатается в консоль и в начало отчёта.
Источник «как в дашборде» считают функции дашбордов, правила не копируются:
  звонки ProfiMet - `categorize_source` + `profimet_sources_dashboard.tag_youtube`; звонки Ekspertagro - `ea_dashboard_reconcile.cat_of`
  (им считает `ea_sources_dashboard`); строки CRM - колонка «Источник»; формы CRM «Нет метки» - `profimet_our_leads.resolve_unlabeled`;
  формы Tilda/Supabase - `profimet_our_leads._verdict_from`. Противоречия между местами не разрешаются, показываются все.
Выход в `--out-dir`: `numlist_<name>_хронология.md` (компактный) и `numlist_<name>_хронология.csv` (все записи, все поля). В них телефоны.

Пример (из папки Скрипты):
    PYTHONUTF8=1 python phone_list_dashboard_check.py --client ProfiMet --history --phones-file <список.csv> \
        --out-dir "../Клиенты/<Имя>/Работы/<папка>" --name спорные [--history-from 2024-01-01] [--cache путь_вне_вики.pkl]
"""
import pickle
import re
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd

W = "Europe/Warsaw"
EA_SITE = "Ekspertagro.pl"
SITE_SHORT = {"mocnaszklarnia.pl": "mocna", "szklarniaprofimet.pl": "seo", EA_SITE: "ea"}
NO_TALK = {"NO ANSWER": "не отв", "BUSY": "занято", "FAILED": "сбой", "VOICEMAIL": "голос. почта"}
RECOGNIZED = ("Google Ads", "YouTube", "Facebook", "Google SEO")
# настройки двух проектов; `funnel` - ключ forms_funnel_reconcile.CLIENTS (Tilda, Supabase, GA4)
PROJECTS = {
    "PM": dict(funnel="ProfiMet", folder="ProfiMet", ga4="349001266", extra_tilda=[("10tbWmIXUkN70ii9DTR99WhVuA_phTDtr2JBDYTveB3o", "Лист1", "новая")]),
    "EA": dict(funnel="ExpertAgro", folder="EkspertAgro", ga4="514863743", extra_tilda=[]),
}
# переадресация EkspertAgro в проект ProfiMet: номер (последние 9 цифр) и слово в схеме/пуле/источнике (ea_pm_forwarded_calls.py)
FORWARD_DST9 = {"579774289"}
FORWARD_WORD = "ekspertagro"


def l9(x):
    d = re.sub(r"\D", "", str(x or ""))
    return d[-9:] if len(d) >= 9 else ""


def clean(x):
    s = "" if x is None else str(x)
    return "" if s in ("nan", "NaT", "None", "—") else s.strip()


def when(ts, date_only=False):
    t = ts.tz_convert(W)
    return t.strftime("%d.%m.%y") if date_only else t.strftime("%d.%m.%y %H:%M")


def span(delta):
    s = int(delta.total_seconds())
    if s < 3600:
        return f"{max(s // 60, 0)} мин"
    if s < 2 * 86400:
        return f"{s // 3600} ч"
    return f"{s // 86400} дн"


def talk(sec):
    sec = int(sec)
    return f"{sec}с" if sec < 60 else f"{sec // 60}м{sec % 60:02d}с"


def num(x):
    v = pd.to_numeric(x, errors="coerce")
    return 0 if pd.isna(v) else int(v)


def short_url(u, camp_flag=True):
    u = clean(u)
    if not u:
        return ""
    p = urlparse(u if "//" in u else "//" + u)
    host = (p.netloc or "").lower().replace("www.", "")
    path = p.path.rstrip("/")
    flags = [f for f in ("gclid", "gbraid", "wbraid", "fbclid") if f + "=" in u]
    camp = re.search(r"utm_campaign=([^&#]+)", u) if camp_flag else None
    if camp:
        flags.append("camp=" + camp.group(1)[:25])
    return host + (path[:24] if path else "") + (f" ?{','.join(flags)}" if flags else "")


# ------------------------------------------------------------------ чтение источников
def _years(d0):
    """Отрезки по календарным годам: один запрос на всю историю большой."""
    start, today = pd.Timestamp(d0), pd.Timestamp.now().normalize()
    while start <= today:
        end = min(pd.Timestamp(year=start.year, month=12, day=31), today)
        yield f"{start:%Y-%m-%d}", f"{end:%Y-%m-%d}"
        start = end + pd.Timedelta(days=1)


def load_all(a, api_fields):
    """Все источники. Каждый читается отдельно: сбой одного не скрывается и не останавливает остальные."""
    import forms_completeness as FC
    import forms_funnel_reconcile as F
    src = {"errors": {}, "stats": [], "loaded_at": pd.Timestamp.now(tz=W)}

    def read(key, label, fn, dates):
        try:
            res = fn()
            d = [x for x in dates(res) if x is not None and not pd.isna(x)]
            src["stats"].append({"источник": label, "строк": len(res), "данные с": f"{min(d):%d.%m.%Y}" if d else "-",
                                 "по": f"{max(d):%d.%m.%Y}" if d else "-"})
            src[key] = res
            print(f"прочитано: {label}: строк {len(res)}, данные с {src['stats'][-1]['данные с']} по {src['stats'][-1]['по']}", flush=True)
        except Exception as ex:
            msg = f"{type(ex).__name__}: {str(ex)[:200]}"
            src["errors"][label] = msg
            src[key] = None
            print(f"!!! НЕ ПРОЧИТАН источник «{label}»: {msg}", flush=True)

    def ringo_pm():
        from profimet_ringostat_full_export import fetch
        parts = [fetch(d0, fields=api_fields, d1=d1) for d0, d1 in _years(a.history_from)]
        return pd.concat([p for p in parts if len(p)], ignore_index=True).fillna("")

    def ringo_ea():
        from ea_ringostat_vs_sheet import fetch_ringostat
        parts = [fetch_ringostat(d0, fields=api_fields, date_to=d1) for d0, d1 in _years(a.history_from)]
        return pd.concat([p for p in parts if len(p)], ignore_index=True).fillna("")

    def crm():
        from profimet_sales_vs_ringostat import SHEET_ID, load_sheet
        df = load_sheet(a.sheet_id or SHEET_ID, with_row=True)
        return df

    read("ringo_PM", "Ringostat ProfiMet", ringo_pm, lambda d: [d["ts"].min(), d["ts"].max()])
    read("ringo_EA", "Ringostat Ekspertagro", ringo_ea, lambda d: [d["ts"].min(), d["ts"].max()])
    read("crm", "CRM (все листы)", crm, lambda d: [d["ts"].min(), d["ts"].max()])
    if src["crm"] is not None:
        for site, g in src["crm"].groupby("site"):
            src["stats"].append({"источник": f"- лист CRM {site}", "строк": len(g), "данные с": f"{g['ts'].min():%d.%m.%Y}", "по": f"{g['ts'].max():%d.%m.%Y}"})

    for pr, p in PROJECTS.items():
        c = F.CLIENTS[p["funnel"]]
        read(f"supabase_{pr}", f"Supabase {p['funnel']}",
             lambda c=c: F.load_supabase(c, a.history_from, None, select="*").drop_duplicates("id").fillna(""),
             lambda d: [d["ts"].min(), d["ts"].max()])
        tables = [(c["tilda"], c["tab"], "основная")] + p["extra_tilda"]
        for sheet_id, tab, tag in tables:
            read(f"tilda_{pr}_{tag}", f"Tilda {p['funnel']} ({tag})", lambda s=sheet_id, t=tab: FC.tilda_rows(s, t)[1],
                 lambda rows: [min((r["day"] for r in rows if r["day"]), default=None), max((r["day"] for r in rows if r["day"]), default=None)])
    return src


# ------------------------------------------------------------------ записи по номерам
def rec(source, project, kind, ts, p9, **kw):
    base = dict(source=source, project=project, kind=kind, ts=ts, p9=p9, date_only=False, dst="", cat="", pool="", utm="", page="",
                site="", crm_src="", tag="", order="", status="", note="", raw={})
    base.update(kw)
    return base


def call_records(df, project, wanted, categories):
    """Звонки номеров списка. Клиент: у входящего `caller`, у остальных `dst` (если он из списка), иначе `caller`."""
    if df is None:
        return []
    df = df.copy()
    in_ = df["call_type"] == "in"
    c9, d9 = df["caller"].map(l9), df["dst"].map(l9)
    df["p9"] = c9.where(in_ | ~d9.isin(wanted), d9)
    df = df[df["p9"].isin(wanted)]
    if not len(df):
        return []
    cats = categories(df)
    out = []
    for r, cat in zip(df.to_dict("records"), cats):
        kind = {"in": "вх", "out": "исх"}.get(r["call_type"], r["call_type"])
        pool = clean(r.get("pool_name"))
        utm = [clean(r.get(k)) for k in ("utm_source", "utm_medium", "utm_campaign")]
        utm = "" if set(x for x in utm if x) <= {pool} else "/".join(x[:30] or "-" for x in utm).rstrip("/-")
        ref, land = short_url(r.get("referrer") or r.get("refferrer"), not utm), short_url(r.get("landing"), not utm)
        page = " ".join(x for x in (f"ref {ref}" if ref else "", f"стр {land}" if land else "") if x)
        disp, sec = clean(r.get("disposition")), num(r.get("billsec"))
        raw = {k: clean(v) for k, v in r.items() if k not in ("ts", "p9", "client9", "dst9", "manager")}
        out.append(rec(f"Ringostat {project}", project, kind, r["ts"], r["p9"], dst=clean(r.get("dst")) if kind == "вх" else "",
                       cat=cat if kind == "вх" else "", pool=pool if kind == "вх" else "", utm=utm if kind == "вх" else "",
                       page=page if kind == "вх" else "", status=NO_TALK.get(disp) or f"разг {talk(sec)}", raw=raw,
                       note=clean(r.get("n_alias")), duration=num(r.get("duration")), scheme=clean(r.get("scheme_name")),
                       utm_source=clean(r.get("utm_source"))))
    return out


def categories_pm(df):
    from profimet_sources_dashboard import tag_youtube
    from ringostat_stats_profimet import categorize_source
    d = df.copy()
    d["category"] = d.apply(categorize_source, axis=1)
    empty = pd.DataFrame({"src": [], "utm_campaign": []})
    return list(tag_youtube(d, empty)[0]["category"])


def categories_ea(df):
    from ea_dashboard_reconcile import cat_of
    return list(cat_of(df))


def crm_records(sheet, wanted):
    if sheet is None:
        return []
    from profimet_sources_dashboard import tag_youtube
    empty = pd.DataFrame({"category": [], "utm_campaign": []})
    sheet = tag_youtube(empty, sheet)[1]
    out = []
    for r in sheet[sheet["p9"].isin(wanted)].to_dict("records"):
        project = "EA" if r["site"] == EA_SITE else "PM"
        utm = "/".join(clean(r[k])[:30] or "-" for k in ("utm_source", "utm_medium", "utm_campaign")).rstrip("/-")
        raw = {k: clean(v) for k, v in r.items() if k not in ("ts", "p9")}
        out.append(rec(f"CRM {r['site']}", project, "crm " + clean(r["type"]), r["ts"], r["p9"], site=r["site"],
                       date_only=r["ts"] == r["ts"].normalize(), crm_src=clean(r["src"]) or "Нет метки", cat=clean(r["src"]) or "Нет метки",
                       tag=" ".join(clean(r["reason"]).split()), order=clean(r["order"]), status=clean(r["status"]), utm=utm,
                       page="gclid есть" if clean(r["gclid"]) else "", raw=raw))
    return out


def supabase_records(df, project, wanted):
    if df is None:
        return []
    from profimet_our_leads import _verdict_from
    out = []
    for r in df[df["p9"].isin(wanted)].to_dict("records"):
        url, gclid = clean(r.get("page_url")), clean(r.get("gclid"))
        utm = "/".join(clean(r.get(k))[:30] or "-" for k in ("utm_source", "utm_medium", "utm_campaign")).rstrip("/-")
        out.append(rec(f"Supabase {project}", project, "форма", r["ts"], r["p9"], cat=_verdict_from(url, gclid) or "нет следа рекламы", utm=utm,
                       page=("стр " + short_url(url, not utm) if url else "") + (" +gclid" if gclid else ""),
                       raw={k: clean(v) for k, v in r.items() if k not in ("ts", "p9", "burst")}))
    return out


def tilda_records(tables, project, wanted, others):
    """tables: [(метка, строки forms_completeness.tilda_rows)]; others: записи Supabase и CRM-форм того же проекта (для пояса `sent`).
    Пояс `sent` меняется с сезоном, поэтому: если рядом есть форма того же номера в Supabase/CRM и разница - целые часы (±4 мин) -
    берётся она; иначе медиана поправки по месяцу (по всем таким парам), иначе по всей таблице."""
    from profimet_our_leads import _verdict_from
    by = defaultdict(list)
    for r in others:
        if not r["date_only"]:
            by[r["p9"]].append(r["ts"].tz_localize(None))
    rows, seen = [], set()
    for tag, table in tables:
        for t in table or []:
            key = t["requestid"] or id(t)
            if key in seen:
                continue
            seen.add(key)
            rows.append((tag, t))

    def exact(t):
        for x in by.get(t["p9"], []):
            d = (t["sent"] - x).total_seconds() / 3600
            if abs(d) <= 4 and abs(d - round(d)) <= 4 / 60:
                return round(d)
        return None

    month = defaultdict(list)
    for _, t in rows:
        if pd.notna(t["sent"]):
            off = exact(t)
            if off is not None:
                month[t["sent"].strftime("%Y-%m")].append(off)
    everything = [x for v in month.values() for x in v]
    out = []
    for tag, t in rows:
        if t["p9"] not in wanted:
            continue
        raw_ = t.get("raw", {})
        ref = raw_.get("referer", "") or next((v for v in raw_.values() if str(v).startswith("http")), "")
        date_only = pd.isna(t["sent"])
        if date_only:
            if not t["day"]:
                ts, note = pd.Timestamp("1970-01-01", tz="UTC"), "даты в строке нет"
            else:
                ts, note = pd.Timestamp(t["day"]).tz_localize(W).tz_convert("UTC") + pd.Timedelta(hours=12), "в строке только дата"
        else:
            off = exact(t)
            if off is None:
                vals = month.get(t["sent"].strftime("%Y-%m")) or everything
                off = round(pd.Series(vals).median()) if vals else 0
            ts, note = (t["sent"] - pd.Timedelta(hours=off)).tz_localize("UTC"), ""
        utm = "/".join(x[:30] or "-" for x in (t["own_src"] or t["url_src"], t["own_med"] or t["url_med"], t["own_camp"] or t["url_camp"])).rstrip("/-")
        verdict = _verdict_from(ref, t["gclid"])
        out.append(rec(f"Tilda {project} ({tag})", project, "форма", ts, t["p9"], date_only=date_only, cat=verdict or "нет следа рекламы", utm=utm,
                       page=("ref " + short_url(ref, not utm) if ref else "") + (" +gclid" if t["gclid"] else ""), note=note,
                       status=t["form"][:30], raw={k: v for k, v in raw_.items() if k != "cookies"}))
    return out


def resolve_crm_forms(records, errors):
    """Формы CRM «Нет метки» - по следам, функцией дашборда (resolve_unlabeled), отдельно по проектам."""
    from profimet_our_leads import resolve_unlabeled
    from profimet_sources_dashboard import GA4_KEY
    for pr, p in PROJECTS.items():
        items = [r for r in records if r["project"] == pr and r["kind"] == "crm форма" and r["crm_src"] == "Нет метки"]
        if not items:
            continue
        try:
            forms = pd.DataFrame({"ts": [r["ts"] for r in items], "p9": [r["p9"] for r in items], "gclid": [r["raw"].get("gclid", "") for r in items]})
            days = forms["ts"].dt.tz_convert(W).dt.date
            res = resolve_unlabeled(forms, GA4_KEY, p["ga4"], days.min(), days.max(), client=p["folder"], tilda_client=p["funnel"])
            for r, v, e in zip(items, res["verdict"], res["evidence"]):
                r["note"], r["resolved"] = f"по следам: {v} ({e})", v
        except Exception as ex:
            errors[f"проверка следов форм без метки {pr}"] = f"{type(ex).__name__}: {str(ex)[:200]}"
            print(f"!!! проверка следов форм без метки {pr} не выполнена: {type(ex).__name__}: {str(ex)[:200]}", flush=True)


# ------------------------------------------------------------------ склейка в события
def is_forward_leg(r):
    text = " ".join((r.get("scheme", ""), r["pool"], r.get("utm_source", ""))).lower()
    return r["source"] == "Ringostat PM" and r["kind"] == "вх" and (l9(r["dst"]) in FORWARD_DST9 or FORWARD_WORD in text)


def build_events(records, tol_call, tol_form, fwd_min):
    """Записи одного номера -> события. Одно событие = один звонок или одна отправка формы во всех местах, где он записан."""
    events = []
    calls = sorted((r for r in records if r["source"].startswith("Ringostat")), key=lambda r: r["ts"])
    # плечо переадресации внутри проекта: входящий на короткий (внутренний) номер, пока идёт другой входящий того же клиента
    legs = []
    for r in calls:
        if r["kind"] == "вх" and r["dst"] and len(re.sub(r"\D", "", r["dst"])) < 9:
            parent = next((x for x in reversed(calls) if x is not r and x["source"] == r["source"] and x["kind"] == "вх" and len(re.sub(r"\D", "", x["dst"])) >= 9
                           and x["ts"] <= r["ts"] <= x["ts"] + pd.Timedelta(seconds=x.get("duration", 0) + 5)), None)
            if parent is not None:
                parent.setdefault("legs", []).append(r)
                legs.append(r)
    calls = [r for r in calls if not any(r is x for x in legs)]
    # переадресация EA -> PM: пара по времени, один к одному, ближайшие первыми
    fw = [r for r in calls if is_forward_leg(r)]
    ea = [r for r in calls if r["source"] == "Ringostat EA" and r["kind"] == "вх"]
    pairs = sorted((abs(x["ts"] - y["ts"]), i, j) for i, x in enumerate(fw) for j, y in enumerate(ea) if abs(x["ts"] - y["ts"]) <= pd.Timedelta(minutes=fwd_min))
    used_fw, used_ea, paired_pm = set(), set(), []
    for _, i, j in pairs:
        if i not in used_fw and j not in used_ea:
            used_fw.add(i)
            used_ea.add(j)
            ea[j]["fw"] = fw[i]
            paired_pm.append(fw[i])
    for i, r in enumerate(fw):
        if i not in used_fw:
            near = min(ea, key=lambda y: abs(y["ts"] - r["ts"]), default=None)
            r["unpaired"] = "пара в Ringostat EA не найдена" + (f" (ближайший звонок EA этого номера {when(near['ts'])})" if near is not None else " (звонков этого номера в EA нет)")
    for r in calls:
        if any(r is x for x in paired_pm):
            continue
        recs = [r] + ([r["fw"]] if "fw" in r else []) + r.get("legs", []) + (r["fw"].get("legs", []) if "fw" in r else [])
        events.append({"kind": r["kind"], "ts": r["ts"], "date_only": False, "recs": recs, "main": r})

    # строки-звонки CRM: сначала к входящим, остатки к исходящим; в одном событии не больше строки с одного листа
    crm_calls = sorted((r for r in records if r["kind"].startswith("crm") and r["kind"] != "crm форма"), key=lambda r: r["ts"])
    tol = pd.Timedelta(minutes=tol_call)
    left = list(crm_calls)
    for direction in ("вх", "другое"):
        cand = []
        for k, c in enumerate(left):
            for j, e in enumerate(events):
                if (e["kind"] == "вх") != (direction == "вх") or c["date_only"]:
                    continue
                gap = min(abs(x["ts"] - c["ts"]) for x in e["recs"])
                if gap <= tol:
                    cand.append((not any(x["project"] == c["project"] for x in e["recs"]), gap, k, j))
        taken = set()
        for _, _, k, j in sorted(cand):
            if k not in taken and not any(x["source"] == left[k]["source"] for x in events[j]["recs"]):
                events[j]["recs"].append(left[k])
                taken.add(k)
        left = [c for k, c in enumerate(left) if k not in taken]
    for c in left:
        events.append({"kind": "crm " + c["kind"][4:], "ts": c["ts"], "date_only": c["date_only"], "recs": [c], "main": c})

    # формы: Tilda, Supabase, CRM одного проекта в пределах tol_form
    forms = sorted((r for r in records if r["kind"] in ("форма", "crm форма")), key=lambda r: (r["date_only"], r["ts"]))
    groups = []
    tol = pd.Timedelta(minutes=tol_form)
    for r in forms:
        for g in groups:
            if g["project"] != r["project"]:
                continue
            if r["date_only"] or g["date_only"]:
                ok = r["ts"].tz_convert(W).date() == g["ts"].tz_convert(W).date()
            else:
                ok = abs(r["ts"] - g["ts"]) <= tol
            if ok:
                g["recs"].append(r)
                break
        else:
            groups.append({"kind": "форма", "project": r["project"], "ts": r["ts"], "date_only": r["date_only"], "recs": [r], "main": r})
    events += groups
    return sorted(events, key=lambda e: e["ts"])


def incoming(e):
    """Обращение клиента: входящий звонок, форма или строка CRM, не прицепившаяся к исходящему."""
    return e["kind"] in ("вх", "форма") or e["kind"].startswith("crm")


def sources_of(e):
    """[(где, источник функцией дашборда)]. Нога переадресации в ProfiMet при найденной паре EA источником не считается."""
    out = []
    for r in e["recs"]:
        if r["source"] == "Ringostat PM" and r["project"] == "PM" and e["main"]["source"] == "Ringostat EA":
            continue
        if r.get("unpaired"):
            continue
        if r.get("cat") and r["kind"] != "исх":
            where = {"Ringostat PM": "Ringostat PM", "Ringostat EA": "Ringostat EA"}.get(r["source"])
            where = where or (f"CRM {SITE_SHORT.get(r['site'], r['site'])}" if r["site"] else r["source"].split(" (")[0])
            if r.get("resolved") in RECOGNIZED:      # в CRM «Нет метки», источник восстановлен по следам
                out.append((where + " по следам", r["resolved"]))
            else:
                out.append((where, r["cat"]))
    return out


# ------------------------------------------------------------------ представление события
def cell_source(e):
    parts = []
    for r in e["recs"]:
        if r["kind"].startswith("crm") and r["kind"] != "crm форма":
            continue
        if r["kind"] == "crm форма" or not r.get("cat"):
            continue
        label = r["source"].replace("Ringostat ", "").split(" (")[0]
        if r["source"] == "Ringostat PM" and e["main"]["source"] == "Ringostat EA":
            label = "[нога PM, не источник"
            parts.append(f"{label}: {r['cat']}]")
            continue
        parts.append(f"{label}: {r['cat']}")
    return "; ".join(dict.fromkeys(parts)) or "-"


def cell_raw(e, with_page=True):
    parts = []
    for r in e["recs"]:
        if r["kind"].startswith("crm"):
            continue
        if r["source"] == "Ringostat PM" and e["main"]["source"] == "Ringostat EA":
            bits = [f"пул «{r['pool']}»" if r["pool"] and r["pool"].lower() != "ekspertagro.pl" else "", r["utm"]]
            if any(bits):
                bits = ["[нога PM:"] + [x for x in bits if x]
                bits[-1] += "]"
        elif r["source"].startswith("Ringostat"):
            bits = [f"«{r['pool']}»" if r["pool"] else ("без пула" if r["kind"] == "вх" else ""), r["utm"], r["page"] if with_page else ""]
        else:
            bits = [r["source"].split(" ")[0] + ":", r["status"] and f"форма «{r['status']}»", r["utm"], r["page"] if with_page else "", r["note"]]
        text = " ".join(x for x in bits if x)
        if r.get("unpaired"):
            text += " !" + r["unpaired"]
        if text:
            parts.append(text)
    return "; ".join(dict.fromkeys(parts))[:260]


def cell_crm(e):
    parts = []
    for r in e["recs"]:
        if not r["kind"].startswith("crm"):
            continue
        bits = [f"{SITE_SHORT.get(r['site'], r['site'])}: {r['crm_src']}"]
        if r["tag"] and r["tag"].lower() != "не размечено":
            bits.append(f"тег «{r['tag'][:40]}»")
        if r["order"]:
            bits.append(f"зак {r['order'][:10]}" + (f" ({r['status']})" if r["status"] else ""))
        if r.get("resolved"):
            bits.append(f"по следам: {r['resolved']}")
        parts.append(" ".join(bits))
    return "; ".join(dict.fromkeys(parts))


def cell_where(e):
    m = e["main"]
    if m["source"] == "Ringostat EA" and "fw" in m:
        return f"EA {l9(m['dst'])} -> PM {l9(m['fw']['dst'])}"
    if m["source"].startswith("Ringostat"):
        return f"{m['project']} {l9(m['dst']) or m['dst']}" if m["kind"] == "вх" else m["project"]
    if e["kind"] == "форма":
        found = sorted({r["source"].split(" ")[0] for r in e["recs"]})
        return f"{m['project']} ({'+'.join(found)})"
    return f"{m['project']} (только CRM)"


def cell_what(e):
    if e["kind"] in ("вх", "исх"):
        return f"{e['kind']} {e['main']['status']}"
    if e["kind"] == "форма":
        return "форма"
    if e["kind"].startswith("crm"):
        return f"CRM {e['kind'][4:]}, в Ringostat пары нет"
    return f"{e['kind']} {e['main']['status']}"


def signature(e):
    if e["kind"] == "исх":
        return ("исх", cell_crm(e))
    return (e["kind"], cell_where(e), cell_source(e), cell_raw(e, with_page=False), cell_crm(e))


def rows_for(events, max_rows):
    """Строки таблицы: подряд идущие одинаковые события склеиваются; при переполнении остаются значимые, прочие считаются."""
    outs = [e for e in events if e["kind"] == "исх"]
    groups = []
    for e in events:
        prev_out = [o for o in outs if o["ts"] < e["ts"]]
        e["after_out"] = prev_out[-1]["ts"] if prev_out and incoming(e) else None
        g = groups[-1] if groups else None
        if g and not e["marks"] and not g[0]["marks"] and signature(g[0]) == signature(e):
            g.append(e)
        else:
            groups.append([e])
    keep = set(range(len(groups)))
    if len(groups) > max_rows:
        keep, seen = set(), set()
        for i, g in enumerate(groups):
            e = g[0]
            key = (e["kind"], tuple(sources_of(e)), e["main"]["pool"], tuple((r["order"], r["tag"]) for r in e["recs"] if r["kind"].startswith("crm")))
            new = e["kind"] != "исх" and key not in seen
            seen.add(key)
            if any(x["marks"] for x in g) or e["kind"] == "форма" or new:
                keep.add(i)
        for i in list(range(4)) + list(range(len(groups) - 1, -1, -1)):
            if len(keep) >= max_rows:
                break
            keep.add(i)
    lines, skipped = [], []

    def flush():
        if skipped:
            c = Counter(x["kind"] for g in skipped for x in g)
            lines.append(f"| {when(skipped[0][0]['ts'], True)}-{when(skipped[-1][-1]['ts'], True)} | ещё {sum(c.values())}: "
                         + ", ".join(f"{k} {n}" for k, n in c.items()) + " (в CSV) | | | | | |")
            skipped.clear()

    for i, g in enumerate(groups):
        if i not in keep:
            skipped.append(g)
            continue
        flush()
        e = g[0]
        t = when(e["ts"], e["date_only"])
        what = cell_what(e)
        if len(g) > 1:
            t += f" .. {when(g[-1]['ts'], g[-1]['date_only'])}"
            talked = sum(x["main"]["status"].startswith("разг") for x in g)
            what = f"{e['kind']} x{len(g)}" + (f" (с разговором {talked})" if e["kind"] in ("вх", "исх") else "")
        marks = list(e["marks"])
        if e["after_out"] is not None:
            marks.append(f"после нашего исх {when(e['after_out'])} (+{span(e['ts'] - e['after_out'])})")
        if e["kind"] == "исх" and any(r["kind"].startswith("crm") for r in e["recs"]):
            marks.append("строка CRM привязана к нашему исходящему")
        page_of = cell_raw(e)
        cells = [t, what, cell_where(e) if e["kind"] != "исх" else e["main"]["project"], cell_source(e), page_of, cell_crm(e), "; ".join(marks)]
        lines.append("| " + " | ".join(c.replace("|", "/") for c in cells) + " |")
    flush()
    return lines


# ------------------------------------------------------------------ заказы и сводка по номеру
def order_lines(sheet, p9, listed):
    from crm_utm_cohort import order_info
    out = []
    if sheet is None:
        return ["CRM не прочитана"]
    mine = sheet[sheet["p9"] == p9]
    ids = [o for o in dict.fromkeys(mine["order"]) if o]
    for o in ids:
        rows = sheet[sheet["order"] == o]
        inf = order_info(rows)
        tags = sorted({" ".join(t.split()) for t in rows["reason"] if t and t.lower() != "не размечено"})
        other = len(inf["phones"] - {p9})
        out.append(f"{o[:10]} [{', '.join(SITE_SHORT.get(s, s) for s in sorted(set(rows['site'])))}] создан {inf['created'] or '?'}, {inf['cat']}"
                   + (f" {inf['sale']}" if inf["sale"] else "") + (f", отмена {inf['cancel']}" if inf["cancel"] else "")
                   + f", последний статус «{inf['last_status']}»" + (f", теги: {', '.join(tags)[:80]}" if tags else ", тегов нет")
                   + (f", в заказе ещё номеров: {other}" if other else ""))
    loose = sorted({" ".join(t.split()) for t, o in zip(mine["reason"], mine["order"]) if t and not o and t.lower() != "не размечено"})
    text = [("; ".join(out) if out else "заказов по номеру в выгрузке CRM нет") + (f". Теги строк без заказа: {', '.join(loose)}" if loose else "")]
    for o in listed:
        if any(x.startswith(o) for x in ids):
            continue
        hit = sheet[sheet["order"].str.startswith(o)]
        text.append(f"Заказ {o} из списка: " + (f"в CRM есть на листе {', '.join(sorted(set(hit['site'])))} под другим номером" if len(hit)
                                                else "в выгрузке CRM не найден"))
    return text


def first_text(e, only=None):
    srcs = sources_of(e)
    if only:
        srcs = [(w, v) for w, v in srcs if v in only]
    return f"{when(e['ts'], e['date_only'])}, {cell_what(e)}, {cell_where(e)}: " + (", ".join(dict.fromkeys(f"{v} ({w})" for w, v in srcs)) or "источника нет")


def summary(events, touches, window_days):
    inc = [e for e in events if incoming(e) and e["ts"].year > 2000]
    outs = [e for e in events if e["kind"] == "исх"]
    L = [f"- Первое входящее обращение: {first_text(inc[0]) if inc else 'входящих обращений не найдено'}"
         + (f". Раньше него был наш исходящий {when(outs[0]['ts'])}" if outs and inc and outs[0]["ts"] < inc[0]["ts"] else "")]
    rec_ = [e for e in inc if any(v in RECOGNIZED for _, v in sources_of(e))]
    L.append(f"- С распознанным источником, вся история: {first_text(rec_[0], RECOGNIZED) if rec_ else 'нет ни одного'}")
    if touches:
        t = min(touches)
        lo = t - pd.Timedelta(days=window_days)
        win = [e for e in rec_ if lo <= e["ts"] <= t + pd.Timedelta(minutes=3)]
        all_src = Counter(v for e in win for v in {v for _, v in sources_of(e) if v in RECOGNIZED})
        L.append(f"- За {window_days} дней до спорного касания {when(t)} (включая его): "
                 + (first_text(win[0], RECOGNIZED) + f". Все распознанные в окне, обращений: {dict(all_src)}" if win else "распознанного источника нет"))
    pools = Counter(f"{e['main']['project']} «{e['main']['pool'] or 'без пула'}»" for e in inc if e["kind"] == "вх")
    L.append(f"- Входящие звонки по пулам: {', '.join(f'{k} {n}' for k, n in pools.most_common(8)) or 'нет'}; наших исходящих: {len(outs)}"
             + (f" ({when(outs[0]['ts'], True)} - {when(outs[-1]['ts'], True)})" if outs else ""))
    return L


# ------------------------------------------------------------------ запуск
def parse_touch(s):
    m = re.search(r"(\d\d)\.(\d\d)\.(\d{4})\s+(\d{1,2}):(\d\d)", str(s or ""))
    if not m:
        return None
    d, mo, y, h, mi = map(int, m.groups())
    return pd.Timestamp(year=y, month=mo, day=d, hour=h, minute=mi, tz=W).tz_convert("UTC")


def run(a, phones, api_fields, out_dir):
    vault = Path(__file__).resolve().parent.parent
    cache = Path(a.cache).resolve() if a.cache else None
    if cache and vault in cache.parents:
        raise SystemExit("--cache содержит телефоны: путь должен быть вне вики")
    if cache and cache.exists():
        with open(cache, "rb") as fh:
            src = pickle.load(fh)
        print(f"источники из кэша от {src['loaded_at']:%d.%m.%Y %H:%M} (Варшава): {cache}")
    else:
        src = load_all(a, api_fields)
        if cache:
            with open(cache, "wb") as fh:
                pickle.dump(src, fh)

    for ph in phones:
        ph["p9"] = l9(ph["phone"])
    wanted = {ph["p9"] for ph in phones}
    errors = dict(src["errors"])
    records = call_records(src.get("ringo_PM"), "PM", wanted, categories_pm) + call_records(src.get("ringo_EA"), "EA", wanted, categories_ea)
    records += crm_records(src.get("crm"), wanted)
    for pr in PROJECTS:
        sup = supabase_records(src.get(f"supabase_{pr}"), pr, wanted)
        records += sup
        tables = [(k.split("_")[2], v) for k, v in src.items() if k.startswith(f"tilda_{pr}_")]
        records += tilda_records(tables, pr, wanted, sup + [r for r in records if r["kind"] == "crm форма" and r["project"] == pr])
    resolve_crm_forms(records, errors)

    by_phone = defaultdict(list)
    for r in records:
        by_phone[r["p9"]].append(r)
    people = {}
    for ph in phones:
        people.setdefault(ph["p9"], []).append(ph)

    L = ["---", "status: данные (формирует phone_list_dashboard_check.py --history, при повторном запуске перезаписывается)",
         f"updated: {src['loaded_at']:%Y-%m-%d}", "---", "",
         f"# Хронология по номерам: {a.client}, {len(phones)} строк списка, {len(people)} номеров",
         f"Источники прочитаны {src['loaded_at']:%d.%m.%Y %H:%M} (Варшава), запрошено с {a.history_from}. Время в таблицах - Варшава.", "",
         "| источник | строк всего | данные с | по | записей по номерам списка |", "|---|---|---|---|---|"]
    mine = Counter()
    for r in records:
        if r["source"].startswith("CRM "):
            mine["CRM (все листы)"] += 1
            mine["- лист " + r["source"].replace("CRM ", "CRM ")] += 1
        elif r["source"].startswith("Ringostat"):
            mine["Ringostat ProfiMet" if r["project"] == "PM" else "Ringostat Ekspertagro"] += 1
        else:
            name = PROJECTS[r["project"]]["funnel"]
            mine[r["source"].replace(r["project"], name)] += 1
    for s in src["stats"]:
        L.append(f"| {s['источник']} | {s['строк']} | {s['данные с']} | {s['по']} | {mine.get(s['источник'], 0)} |")
    at_edge = [s["источник"] for s in src["stats"] if s["данные с"] != "-"
               and pd.to_datetime(s["данные с"], format="%d.%m.%Y") <= pd.Timestamp(a.history_from) + pd.Timedelta(days=2)]
    if at_edge:
        L.append(f"\n**Внимание: {', '.join(at_edge)} - данные начинаются прямо с границы запроса {a.history_from}; раньше они могут быть, "
                 "запустить с более ранним --history-from.**")
        print(f"Внимание: данные начинаются с границы запроса ({', '.join(at_edge)}): возможны более ранние, см. --history-from")
    crm_last = src["crm"]["ts"].max() if src.get("crm") is not None else None
    if crm_last is not None:
        L.append(f"\nПоследняя строка CRM: {when(crm_last)} (выгрузка перезаписывается ночью): что было позже, в CRM ещё не отражено.")
    for k, v in errors.items():
        L.append(f"\n**НЕ ПРОЧИТАНО: {k}: {v}**")
    if not errors:
        L.append("\nНепрочитанных источников нет.")
    L += ["",
          "Как читать. «Источник» посчитан функциями дашбордов: звонки PM - `categorize_source` + `tag_youtube`; звонки EA - `ea_dashboard_reconcile.cat_of`; "
          "CRM - колонка «Источник» (в колонке CRM); формы Tilda/Supabase - `_verdict_from`; формы CRM «Нет метки» - `resolve_unlabeled` («по следам»). "
          "`Other` и `No Source` - рекламного источника функция не нашла (`No Source`: органика, карты Google; у EA так же кампания (organic)). "
          "«Распознанный» = Google Ads, YouTube, Facebook, Google SEO; пулы Allegro, СМС, «САЙТ», «Исходящие» сюда не входят, они видны по названию пула. "
          "В «Заказах» продажа и отмена - по датам CRM, а «последний статус» - статус на момент последнего обращения, не нынешний. "
          "Метка ноги PM у переадресованного звонка EA источником не считается. «после нашего исх» - последний наш исходящий на номер до обращения: "
          "перезвон на номер из динамического пула может получить чужую метку (П-069). mocna = mocnaszklarnia.pl, seo = szklarniaprofimet.pl, ea = Ekspertagro.pl. "
          "В выгрузке CRM только эти три листа и данные с 01.08.2025; заказов площадок Allegro/Tilda отдельными листами в ней нет."]

    csv_rows, fw_total, fw_paired = [], 0, 0
    for p9, rows in people.items():
        recs = by_phone.get(p9, [])
        events = build_events(recs, a.tol_call_min, a.tol_form_min, a.fwd_min)
        for e in events:
            e["marks"] = []
        touches, head, listed = [], [], []
        for ph in rows:
            raw = ph["raw"]
            t = parse_touch(raw.get(a.touch_header, ""))
            extra = [clean(raw.get(h)) for h in (a.touch_header, "Сайт в дашборде", "Источник / пул в дашборде", "Причина", "Тег") if clean(raw.get(h))]
            order = clean(raw.get(a.order_header))
            if order:
                listed.append(order.split()[0])
                extra.append("заказ " + order)
            head.append(f"№{ph['id']}: " + " · ".join(extra))
            if t is None:
                continue
            touches.append(t)
            cand = [e for e in events if incoming(e) and -pd.Timedelta(minutes=1) <= e["ts"] - t <= pd.Timedelta(minutes=2)]
            cand = cand or [e for e in events if incoming(e) and abs(e["ts"] - t) <= pd.Timedelta(minutes=5)]
            if cand:
                hit = min(cand, key=lambda e: abs(e["ts"] - t))
                hit["marks"].append(f"СПОРНОЕ №{ph['id']}")
                said = re.search(r"пул:\s*([^·]+)", clean(raw.get("Источник / пул в дашборде")))
                pools = [r["pool"] for r in hit["recs"] if r["source"].startswith("Ringostat")]
                if said and pools and said.group(1).strip().lower() not in [x.lower() for x in pools]:
                    head[-1] += (f" - РАСХОЖДЕНИЕ: в списке пул «{said.group(1).strip()}», у этого звонка в API Ringostat пулы: "
                                 + ", ".join(f"«{x or 'пусто'}»" for x in pools))
            else:
                head[-1] += " - ТАКОГО СОБЫТИЯ В ИСТОЧНИКАХ НЕТ (±5 мин)"
            if crm_last is not None and t > crm_last:
                head[-1] += " - касание позже последней строки CRM"
        name = clean(rows[0]["raw"].get("Клиент"))
        L += ["", f"## №{', '.join(ph['id'] for ph in rows)} · +{rows[0]['phone']}" + (f" · {name}" if name else "")]
        L += head
        L += summary(events, touches, a.window_days)
        L.append("- Заказы: " + ". ".join(order_lines(src.get("crm"), p9, list(dict.fromkeys(listed)))))
        fws = [e for e in events if e["main"]["source"].startswith("Ringostat") and ("fw" in e["main"] or e["main"].get("unpaired"))]
        if fws:
            ok = sum("fw" in e["main"] for e in fws)
            fw_total, fw_paired = fw_total + len(fws), fw_paired + ok
            L.append(f"- Переадресованные звонки EA -> PM: {len(fws)}, пара в Ringostat EA найдена у {ok}")
        if events:
            L += ["", "| когда | что | проект, номер | источник | пул / utm / страница | CRM | пометки |", "|---|---|---|---|---|---|---|"]
            L += rows_for(events, a.max_rows)
        else:
            L.append("- НИ ОДНОЙ записи по номеру ни в одном источнике")
        for n, e in enumerate(events, 1):
            for r in e["recs"]:
                csv_rows.append({"№": ",".join(ph["id"] for ph in rows), "телефон": rows[0]["phone"], "событие": n,
                                 "время (Варшава)": e["ts"].tz_convert(W).strftime("%Y-%m-%d %H:%M:%S"),
                                 "время записи": r["ts"].tz_convert(W).strftime("%Y-%m-%d %H:%M:%S"), "только дата": "да" if r["date_only"] else "",
                                 "источник данных": r["source"], "проект": r["project"], "вид": r["kind"], "источник функцией дашборда": r["cat"],
                                 "по следам": r.get("resolved", ""), "переадресация": ("нога PM звонка EA" if is_forward_leg(r) else ""),
                                 "пометки": "; ".join(e["marks"]) + (" " + r["unpaired"] if r.get("unpaired") else ""),
                                 **{f"{'rs' if r['source'].startswith('Ringostat') else r['source'].split(' ')[0].lower()}_{k}": v for k, v in r["raw"].items()}})
    stem = out_dir / f"numlist_{a.name}_хронология"
    md_path, csv_path = Path(f"{stem}.md"), Path(f"{stem}.csv")
    md_path.write_text("\n".join(L) + "\n", encoding="utf-8")
    pd.DataFrame(csv_rows).to_csv(csv_path, index=False, encoding="utf-8-sig", sep=";")
    ignore = out_dir / ".gitignore"
    have = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    if "numlist_*" not in have:
        ignore.write_text("".join(x + "\n" for x in have + ["numlist_*"]), encoding="utf-8")
    print(f"Номеров {len(people)}, записей по ним {len(records)}: {dict(Counter(r['source'] for r in records))}")
    print(f"Номеров без единой записи: {sum(not by_phone.get(p) for p in people)}; переадресованных звонков {fw_total}, с парой в EA {fw_paired}")
    print(f"Непрочитанные источники: {errors or 'нет'}")
    for path in (md_path, csv_path):
        print("Файл:", path.resolve(), f"({path.stat().st_size} байт)")
