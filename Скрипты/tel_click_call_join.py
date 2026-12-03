#!/usr/bin/env python
# coding: utf-8
"""Сопоставление звонков Ringostat с нажатиями на tel: из Supabase по времени и разбор потерь. ТОЛЬКО ЧТЕНИЕ (2026-11-12, расширен 2026-12-02).

Зачем: у статических пулов звонок приходит без gclid, `client_id` звонка не равен cookie посетителя. Здесь звонок связывается с нажатием по окну в
секундах до звонка. Клиенты - словарь CLIENTS (EkspertAgro: expertagro_tel_clicks, время ts_ms; ProfiMet: profimet_tel_clicks, время click_ts
timestamptz) либо --config + --table.

РЕЖИМЫ (оба только чтение: Ringostat API, Supabase select, при --call-view Google Ads GAQL):
  по умолчанию  окна 5/15/30/60/120 с, пары, совпадение метки кампании, CSV по звонкам (отметки нажатия, отвечен ли, первый/повторный);
  --losses      плюс разбор потерь: (а) звонки без однозначной пары за 60 с по группам; (б) разбивка всех нажатий (номер, метки, устройство,
                клик Google, дни, повторы посетителей, площадки); (в) звонки на эти номера по ВСЕМ источникам Ringostat; (г) все источники с
                нажатием за 60 с, связь по client_id и контроль случайных совпадений. Отчёт .txt и CSV по звонкам всех источников;
  --call-view   (дополнение) сверить звонки со строками call_view Google Ads (звонки из объявлений) и показать звонковые ассеты.

Правило пары: нажатие не позже звонка (допуск вперёд 5 с на расхождение часов). «Однозначная» пара - в окне ровно одно нажатие с тем же номером,
что n_alias звонка. Звонки раньше первой строки таблицы пары иметь не могут и в долю не входят. Время звонка - `calldate` (с поясом; сверено с
`uniqueid` 12.11). Секунды целые: точность пары +-1 с. Время нажатия - часы устройства посетителя. Строки без номера (не 9+ цифр) в пары не берутся.
Звонок на статический пул (по данным): в utm_content / utm_term стоит «.*» (пул ставит своё условие, а не метки посетителя); можно задать номера
--static-numbers. Признак у звонка, а не навсегда у номера: номер могли перевести из динамического пула в статический посреди периода.
Номера звонящих не печатаются и в файлы не пишутся: вместо них ярлыки A01, A02... в пределах одного запуска.

    PYTHONUTF8=1 python tel_click_call_join.py [--client EkspertAgro|ProfiMet] [--from 2026-11-12] [--to СЕГОДНЯ] [--pool-filter pmax]
    PYTHONUTF8=1 python tel_click_call_join.py --from 2026-11-12 --to 2026-12-02 --pool-filter "" --losses --call-view --focus-number 48222565341
Пишет в Клиенты/<клиент>/Статистика/ (или --out-dir): tel_click_call_join_<с>_<по>_pool-<фильтр|all>.csv; с --losses ещё
tel_click_losses_<с>_<по>_pool-<фильтр|all>.txt и tel_click_losses_calls_<с>_<по>.csv.
"""
import argparse
import re
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import unquote

import pandas as pd
import requests
import yaml

MON = "E:/PythonProjects/RedBird/monitoring scripts/monitoring/config/"
CLIENTS = {
    "EkspertAgro": dict(config=MON + "experagro.yaml", table="expertagro_tel_clicks", sources="google",
                        criterion="Критерий (реестр Э-…): успех - >=5 однозначных пар в окне <=60 с с совпавшей кампанией за 14 дней; "
                                  "стоп - задержка >60 с чаще 30% или неоднозначных >30% или звонков <5 за 14 дней («данных нет»)."),
    "ProfiMet": dict(config=MON + "profimet.yaml", table="profimet_tel_clicks", sources="google,dspl,kms,performance_max"),
}
ROOT = Path(__file__).resolve().parent.parent
FIELDS = ("calldate,caller,call_type,disposition,billsec,duration,pool_name,client_id,utm_source,utm_medium,utm_campaign,utm_content,"
          "utm_term,unique_call,uniqueid,n_alias")
WINDOWS = [5, 15, 30, 60, 120]
MAIN_W = 60
AHEAD_MS = 5000
SHIFTS_MIN = [s * m for m in range(15, 121, 15) for s in (-1, 1)]   # контроль случайных совпадений: те же звонки, сдвинутые во времени
EPOCH = pd.Timestamp("1970-01-01", tz="UTC")
GROUPS = ["несколько нажатий за 60 с", "нажатие 1-10 мин до звонка", "повторный звонящий", "нажатие раньше в тот же день",
          "нажатие в предыдущие 7 суток", "нажатий на номер за 7 суток нет"]

REPORT = []


def say(s=""):
    print(s)
    REPORT.append(str(s))


def table(df, index=False):
    say(df.to_string(index=index) if len(df) else "  (пусто)")


def digits(x):
    return "".join(ch for ch in str(x) if ch.isdigit())


def p9(x):
    return digits(x)[-9:]


def to_ms(series):
    return (series - EPOCH) // pd.Timedelta(milliseconds=1)


def norm_label(x):
    return str(x).strip().lower().replace("-", "_")


# ---------------------------------------------------------------- чтение

def load_taps(sb, tbl, csv_path=None):
    if csv_path:
        return pd.read_csv(csv_path, dtype=str, keep_default_na=False)
    hd = {"apikey": sb["secret_key"], "Authorization": "Bearer " + sb["secret_key"]}
    rows, start = [], 0
    while True:
        r = requests.get(f"{sb['url']}/rest/v1/{tbl}", timeout=120, headers={**hd, "Range": f"{start}-{start + 999}"},
                         params={"select": "*", "order": "id.asc"})
        if r.status_code == 404 or "PGRST205" in r.text[:300]:
            raise SystemExit(f"Таблицы {tbl} в Supabase нет - сопоставлять нечего. Её создаёт человек по SQL (gtm_tel_click_tag.py пишет "
                             f"<таблица>.sql в --out-dir), затем тег GTM и первые нажатия. Звонки не читались.")
        if r.status_code not in (200, 206):
            raise SystemExit(f"Supabase, таблица {tbl}: HTTP {r.status_code} {r.text[:200]}")
        chunk = r.json()
        rows += chunk
        if len(chunk) < 1000:
            break
        start += 1000
    return pd.DataFrame(rows)


def prepare_taps(raw, tz):
    """Приводит строки обеих схем (ts_ms | click_ts) к общему виду."""
    t = raw.copy()
    for c in ("rngst_client_id", "click_key", "gclid", "gbraid", "wbraid", "utm_source", "utm_medium", "utm_campaign", "utm_content",
              "page_url", "phone_href", "phone_norm", "consent", "mark_source"):
        if c not in t.columns:
            t[c] = ""
        t[c] = t[c].fillna("").astype(str)
    if "ts_ms" in t.columns:
        t["ts_ms"] = pd.to_numeric(t["ts_ms"], errors="coerce")
    elif "click_ts" in t.columns:
        t["ts_ms"] = to_ms(pd.to_datetime(t["click_ts"], utc=True, errors="coerce", format="ISO8601"))
    else:
        raise SystemExit("В таблице нажатий нет ни ts_ms, ни click_ts - незнакомая схема.")
    t = t[t["ts_ms"].notna()].copy()
    t["ts_ms"] = t["ts_ms"].astype("int64")
    num = t["phone_norm"].where(t["phone_norm"] != "", t["phone_href"].map(lambda h: unquote(h).split(";")[0]))
    t["num"] = num.map(digits)
    t.loc[t["num"].str.len() < 9, "num"] = ""
    t["num9"] = t["num"].str[-9:]
    local = pd.to_datetime(t["ts_ms"], unit="ms", utc=True).dt.tz_convert(tz)
    t["day"] = local.dt.strftime("%Y-%m-%d")
    t["gclid_есть"] = (t[["click_key", "gclid", "gbraid", "wbraid"]] != "").any(axis=1)
    if "device_class" in t.columns:
        t["устройство"], dev_src = t["device_class"].fillna("").replace("", "не определено"), "колонка device_class"
    elif "user_agent" in t.columns:
        ua = t["user_agent"].fillna("")
        t["устройство"] = "desktop"
        t.loc[ua.str.contains("Mobi|iPhone|iPod|Android", case=False), "устройство"] = "mobile"
        t.loc[ua.str.contains("iPad|Tablet", case=False), "устройство"] = "tablet"
        t.loc[ua == "", "устройство"] = "не определено"
        dev_src = "по user_agent"
    else:
        t["устройство"], dev_src = "нет колонки", None
    t["dev_метки"] = t["utm_content"].str.extract(r"dev_([a-z]+)", expand=False).fillna("нет")
    t["площадка"] = t["utm_content"].str.extract(r"plc_([^|]*)", expand=False).fillna("")
    vis = t["rngst_client_id"]
    counts = vis[(vis != "") & (t["num"] != "")].value_counts()
    t["нажатий_у_посетителя"] = vis.map(counts).fillna(1).astype(int)
    return t.sort_values("ts_ms").reset_index(drop=True), dev_src


def load_calls(key, d0, d1, tz):
    """Все входящие звонки периода по всем источникам."""
    r = requests.get("https://api.ringostat.net/calls/list", timeout=600,
                     params={"export_type": "json", "from": f"{d0} 00:00:00", "to": f"{d1} 23:59:59", "fields": FIELDS},
                     headers={"Auth-key": key, "Content-Type": "application/json; charset=utf-8"})
    if r.status_code != 200:
        raise SystemExit(f"Ringostat: HTTP {r.status_code} {r.text[:200]}")
    if not r.text.strip():
        return pd.DataFrame()
    try:
        data = r.json()
    except ValueError:
        raise SystemExit(f"Ringostat вернул не JSON: {r.text[:200]}")
    df = pd.DataFrame(data)
    if df.empty:
        return df
    for c in FIELDS.split(","):
        if c not in df.columns:
            df[c] = ""
    df = df.fillna("")
    df = df[df["call_type"] == "in"].copy()
    df["ts"] = pd.to_datetime(df["calldate"], utc=True, errors="coerce")
    df = df[df["ts"].notna()].sort_values("ts").reset_index(drop=True)
    df["ts_ms"] = to_ms(df["ts"]).astype("int64")
    df["day"] = df["ts"].dt.tz_convert(tz).dt.strftime("%Y-%m-%d")
    labels = {}
    df["звонящий"] = [labels.setdefault(str(c), f"A{len(labels) + 1:02d}") if str(c) else "?" for c in df["caller"]]
    return df.drop(columns=["caller"])


# ---------------------------------------------------------------- сопоставление

def mark_static(calls, override):
    """Добавляет calls['static'] (звонок на статический пул) и возвращает множество номеров, у которых такие звонки есть."""
    if override:
        nums = {p9(x) for x in override.split(",") if p9(x)}
        calls["static"] = calls["n_alias"].map(p9).isin(nums)
        return nums
    calls["static"] = (calls["utm_content"].astype(str) == ".*") | (calls["utm_term"].astype(str) == ".*")
    return {p9(x) for x in calls.loc[calls["static"], "n_alias"] if p9(x)}


def enrich(calls, taps):
    """Признаки пары для каждого звонка (все источники)."""
    m = taps[taps["num"] != ""].reset_index(drop=True)
    t_ms, t_num, t_vis = m["ts_ms"].to_numpy(), m["num9"].to_numpy(), m["rngst_client_id"].to_numpy()
    out, paired_callers, paired_cids, seen = [], {}, {}, {}
    for _, c in calls.iterrows():
        ts, num, cid, who = int(c["ts_ms"]), p9(c["n_alias"]), str(c["client_id"]), c["звонящий"]
        before = t_ms <= ts + AHEAD_MS
        same = before & (t_num == num) if num else before
        row = dict(calldate=c["calldate"], day=c["day"], звонящий=who, pool=c["pool_name"], n_alias=c["n_alias"],
                   статический_пул="да" if c["static"] else "нет", utm_source=c["utm_source"], utm_medium=c["utm_medium"],
                   utm_campaign=c["utm_campaign"], устройство_по_метке_звонка=(re.findall(r"dev_([a-z]+)", str(c["utm_content"])) or ["нет"])[0],
                   disposition=c["disposition"], billsec=c["billsec"], duration=c["duration"],
                   отвечен="да" if pd.to_numeric(c["billsec"], errors="coerce") > 0 else "нет", unique_call=c["unique_call"],
                   первый_повторный="первый" if str(c["unique_call"]) == "1" else "повторный (unique_call=0)",
                   звонков_того_же_номера_ранее=seen.get(who, 0), client_id=cid, ts_ms=ts)
        seen[who] = seen.get(who, 0) + 1
        near10 = int((before & (t_ms >= ts - 600_000)).sum())
        row["нажатий за 10 мин до звонка"] = near10
        row["задержка_с_до_ближайшего"] = round((ts - int(t_ms[before & (t_ms >= ts - 600_000)][-1])) / 1000, 1) if near10 else None
        for name, sec in (("10м", 600), ("24ч", 86400), ("7сут", 7 * 86400)):
            win = same & (t_ms >= ts - sec * 1000)
            row[f"тот_же_номер_нажатий_{name}"] = int(win.sum())
        row["тот_же_номер_посетителей_7сут"] = len(set(t_vis[same & (t_ms >= ts - 7 * 86400_000)]) - {""})
        row["тот_же_номер_задержка_с_последнего"] = round((ts - int(t_ms[same][-1])) / 1000, 1) if same.any() else None
        row["тот_же_номер_нажатие_в_тот_же_день"] = "да" if bool((m["day"].to_numpy()[same] == c["day"]).any()) else "нет"
        for w in WINDOWS:
            cand = before & (t_ms >= ts - w * 1000)
            sn = cand & (t_num == num) if num else cand
            row[f"нажатий_{w}с"], row[f"с_тем_же_номером_{w}с"] = int(cand.sum()), int(sn.sum())
            pick = m[sn if sn.any() else cand]
            row[f"кампания_совпала_{w}с"] = row[f"кампания_совпала_норм_{w}с"] = None
            row[f"gclid_{w}с"] = ""
            if len(pick):
                p = pick.iloc[-1]
                row[f"кампания_совпала_{w}с"] = p["utm_campaign"] == c["utm_campaign"]
                row[f"кампания_совпала_норм_{w}с"] = norm_label(p["utm_campaign"]) == norm_label(c["utm_campaign"])
                row[f"gclid_{w}с"] = p["click_key"] if len(pick) == 1 else ""
        cand = before & (t_ms >= ts - MAIN_W * 1000)
        sn = cand & (t_num == num) if num else cand
        pick = m[sn]
        row["посетителей_60с"] = len(set(t_vis[sn]) - {""})
        p = pick.iloc[-1] if len(pick) else None
        row["нажатие60_utm_source"] = p["utm_source"] if p is not None else ""
        row["нажатие60_utm_campaign"] = p["utm_campaign"] if p is not None else ""
        row["нажатие60_задержка_с"] = round((ts - int(p["ts_ms"])) / 1000, 1) if p is not None else None
        row["нажатие60_ts_ms"] = int(p["ts_ms"]) if p is not None else None
        row["нажатие60_всего_нажатий_у_посетителя"] = int(p["нажатий_у_посетителя"]) if p is not None else None
        # связь по визиту: client_id звонка = cookie rngst посетителя (бывает у динамических пулов)
        link = before & (t_vis == cid) if cid else before & False
        row["client_id_есть_в_нажатиях"] = "да" if (cid and bool((t_vis == cid).any())) else "нет"
        row["свой_посетитель_задержка_с"] = round((ts - int(t_ms[link][-1])) / 1000, 1) if link.any() else None
        row["свой_посетитель_тот_же_номер"] = ("да" if t_num[link][-1] == num else "нет") if link.any() else ""
        one = many = 0
        for sh in SHIFTS_MIN:
            s_ts = ts + sh * 60_000
            k = int(((t_ms <= s_ts + AHEAD_MS) & (t_ms >= s_ts - MAIN_W * 1000) & (t_num == num)).sum())
            one += k == 1
            many += k >= 1
        row["контроль_ровно1"], row["контроль_хотя_бы1"] = one / len(SHIFTS_MIN), many / len(SHIFTS_MIN)
        earlier = bool(paired_callers.get(who)) or bool(cid and paired_cids.get(cid))
        row["тот_же_звонящий_раньше_с_парой"] = "да" if earlier else "нет"
        if row[f"с_тем_же_номером_{MAIN_W}с"] == 1:
            paired_callers[who] = True
            if cid:
                paired_cids[cid] = True
        out.append(row)
    return pd.DataFrame(out)


def loss_group(r):
    k = r[f"с_тем_же_номером_{MAIN_W}с"]
    if k == 1:
        return "однозначная пара"
    if k > 1:
        return GROUPS[0]
    if r["тот_же_номер_нажатий_10м"] > 0:
        return GROUPS[1]
    if r["первый_повторный"] != "первый" or r["звонков_того_же_номера_ранее"] > 0:
        return GROUPS[2]
    if r["тот_же_номер_нажатие_в_тот_же_день"] == "да":
        return GROUPS[3]
    if r["тот_же_номер_нажатий_7сут"] > 0:
        return GROUPS[4]
    return GROUPS[5]


def window_summary(df, head):
    n = len(df)
    say(f"\n{head}")
    say("Окно N с: звонков с хотя бы одним нажатием | однозначно (ровно 1 с тем же номером) | неоднозначно (>1) | кампания совпала у однозначных "
        "точно / с заменой «-» на «_» | однозначных с gclid")
    for w in WINDOWS:
        key = df[f"с_тем_же_номером_{w}с"]
        uniq = df[key == 1]
        say(f"  {w:>3} с: {int((df[f'нажатий_{w}с'] > 0).sum())}/{n} | {len(uniq)} | {int((key > 1).sum())} | "
            f"{int((uniq[f'кампания_совпала_{w}с'] == True).sum())} / {int((uniq[f'кампания_совпала_норм_{w}с'] == True).sum())} | "  # noqa: E712
            f"{int((uniq[f'gclid_{w}с'] != '').sum())}")


def summary(df, taps, a):
    n = len(df)
    window_summary(df, f"Звонков в разрезе: {n}")
    d = df["задержка_с_до_ближайшего"].dropna()
    if len(d):
        say(f"\nЗадержка нажатие -> звонок (ближайшее нажатие за 10 мин, звонков {len(d)}): медиана {d.median():.0f} с, "
            f"90-й процентиль {d.quantile(.9):.0f} с, <=60 с у {(d <= 60).mean():.0%}")
    say(f"Звонков без нажатия за 10 мин: {int((df['нажатий за 10 мин до звонка'] == 0).sum())} из {n}")
    say(f"Отвечено (billsec>0): {int((df['отвечен'] == 'да').sum())} из {n}; повторных по unique_call=0: "
        f"{int((df['первый_повторный'] != 'первый').sum())} из {n}; разных звонящих: {df['звонящий'].nunique()}")
    u = df[df[f"с_тем_же_номером_{MAIN_W}с"] == 1]
    say(f"\nОднозначные пары за {MAIN_W} с: {len(u)}; из них нажатие от посетителя с >= {a.serial_min} нажатиями: "
        f"{int((u['нажатие60_всего_нажатий_у_посетителя'] >= a.serial_min).sum())}; разных нажатий в этих парах: {u['нажатие60_ts_ms'].nunique()}"
        f" (если меньше числа пар - одно нажатие досталось двум звонкам подряд)")
    say(f"Контроль случайных совпадений (те же {n} звонков, время сдвинуто на {SHIFTS_MIN[1]}..{SHIFTS_MIN[-1]} мин в обе стороны): ожидаемо "
        f"«ровно 1 нажатие на тот же номер за {MAIN_W} с» у {df['контроль_ровно1'].sum():.1f} звонка, «хотя бы 1» у {df['контроль_хотя_бы1'].sum():.1f} "
        f"(фактически {len(u)} и {int((df[f'с_тем_же_номером_{MAIN_W}с'] > 0).sum())})")
    if len(u):
        say("\nОднозначные пары: метка звонка (Ringostat) против метки нажатия (тег)")
        table(u[["calldate", "звонящий", "pool", "utm_campaign", "нажатие60_utm_source", "нажатие60_utm_campaign", "нажатие60_задержка_с",
                 "нажатие60_всего_нажатий_у_посетителя", "отвечен", "billsec", "первый_повторный"]])
    cl, tl = df["utm_campaign"].value_counts(), taps.loc[taps["num"] != "", "utm_campaign"].value_counts()
    say("\nНаписание utm_campaign: в звонках разреза и во всех нажатиях таблицы")
    labels = sorted(set(cl.index) | set(tl.index), key=norm_label)
    table(pd.DataFrame({"utm_campaign": [x or "(пусто)" for x in labels], "звонков": [int(cl.get(x, 0)) for x in labels],
                        "нажатий": [int(tl.get(x, 0)) for x in labels]}))
    variants = {}
    for x in labels:
        variants.setdefault(norm_label(x), []).append(x)
    diff = [v for v in variants.values() if len(v) > 1]
    say("Метки, различающиеся только «-»/«_» или регистром: " + ("; ".join(" = ".join(v) for v in diff) if diff else "нет"))


# ---------------------------------------------------------------- разбор потерь

def losses_calls(df, a):
    say(f"\n=== (а) Звонки разреза без однозначной пары за {MAIN_W} с ===")
    lost = df[df[f"с_тем_же_номером_{MAIN_W}с"] != 1].copy()
    lost["группа"] = lost.apply(loss_group, axis=1) if len(lost) else []
    say(f"Таких {len(lost)} из {len(df)}. Группы взаимоисключающие, присваиваются по порядку списка:")
    for g in GROUPS:
        say(f"  {g}: {int((lost['группа'] == g).sum())}")
    if not len(lost):
        return
    say("Признаки по отдельности (пересекаются):")
    flags = [("есть нажатие на тот же номер за предыдущие 24 ч", lost["тот_же_номер_нажатий_24ч"] > 0),
             ("есть нажатие на тот же номер за предыдущие 7 суток", lost["тот_же_номер_нажатий_7сут"] > 0),
             ("повторный по unique_call=0", lost["первый_повторный"] != "первый"),
             ("этот номер звонил раньше в периоде", lost["звонков_того_же_номера_ранее"] > 0),
             ("у того же звонящего раньше был звонок с найденной парой", lost["тот_же_звонящий_раньше_с_парой"] == "да"),
             ("client_id звонка встречается среди нажатий", lost["client_id_есть_в_нажатиях"] == "да"),
             ("звонок на статический пул", lost["статический_пул"] == "да"),
             ("не отвечен (billsec=0)", lost["отвечен"] == "нет")]
    for name, f in flags:
        say(f"  {name}: {int(f.sum())} из {len(lost)}")
    say(f"  в день звонка на этот номер до звонка не было ни одного нажатия: {int((lost['тот_же_номер_нажатие_в_тот_же_день'] == 'нет').sum())} из {len(lost)}")
    if "из_объявления_call_view" in lost.columns:
        say(f"  звонок есть в call_view (набран из объявления, без сайта): {int((lost['из_объявления_call_view'] == 'да').sum())} из {len(lost)}")
    cols = [c for c in ["из_объявления_call_view", "посетителей_60с"] if c in lost.columns]
    table(lost[["calldate", "звонящий", "n_alias", "pool", "группа", f"с_тем_же_номером_{MAIN_W}с", *cols, "тот_же_номер_нажатий_24ч",
                "тот_же_номер_нажатий_7сут", "тот_же_номер_посетителей_7сут", "тот_же_номер_задержка_с_последнего",
                "тот_же_звонящий_раньше_с_парой", "первый_повторный", "отвечен", "billsec"]])


def losses_taps(t, static, all_df, a):
    say(f"\n=== (б) Все нажатия таблицы за {a.d0}..{a.d1} ===")
    junk = t[t["num"] == ""]
    say(f"Строк: {len(t)}; без номера в href: {len(junk)}" +
        (" (адреса страниц: " + ", ".join(f"{k} - {v}" for k, v in junk["page_url"].str.replace(r"\?.*", "", regex=True).value_counts().head(3).items()) + ")"
         if len(junk) else ""))
    if "created_at" in t.columns and len(t):
        lag = (to_ms(pd.to_datetime(t["created_at"], utc=True, errors="coerce", format="ISO8601")) - t["ts_ms"]) / 1000
        say(f"Часы посетителя против сервера (created_at - время нажатия): медиана {lag.median():.1f} с, |разница| > 5 с у {int((lag.abs() > 5).sum())}, "
            f"> 60 с у {int((lag.abs() > 60).sum())}, наибольшая {lag.abs().max():.1f} с")
    t = t[t["num"] != ""]
    n = len(t)
    vis = t[t["rngst_client_id"] != ""]
    per = vis["rngst_client_id"].value_counts()
    serial = per[per >= a.serial_min]
    say(f"Нажатий с номером: {n}; разных посетителей (rngst.clientId): {len(per)}; нажатий без clientId: {n - len(vis)}")
    say(f"Посетителей по числу нажатий: 1 - {int((per == 1).sum())}; 2-{a.serial_min - 1} - {int(((per > 1) & (per < a.serial_min)).sum())}; "
        f">={a.serial_min} - {len(serial)} (на них {int(serial.sum())} нажатий из {n})")
    gap = vis.sort_values(["rngst_client_id", "ts_ms"]).groupby("rngst_client_id")["ts_ms"].diff().dropna() / 1000
    if len(gap):
        say(f"Интервалы между соседними нажатиями одного посетителя ({len(gap)}): <=3 с - {int((gap <= 3).sum())}; 3-60 с - "
            f"{int(((gap > 3) & (gap <= 60)).sum())}; 1-60 мин - {int(((gap > 60) & (gap <= 3600)).sum())}; больше часа - {int((gap > 3600).sum())}")
    if len(serial):
        say(f"\nПосетители с >= {a.serial_min} нажатиями (id обрезан):")
        rows = []
        for cid, k in serial.items():
            s = vis[vis["rngst_client_id"] == cid]
            g = s["ts_ms"].diff().dropna() / 1000
            rows.append(dict(посетитель=cid[:8], нажатий=int(k), день=s["day"].iloc[0], дней=s["day"].nunique(),
                             длительность_мин=round((s["ts_ms"].max() - s["ts_ms"].min()) / 60000), медиана_интервала_с=round(g.median()),
                             номеров=s["num"].nunique(), страниц=s["page_url"].nunique(), campaign=s["utm_campaign"].iloc[0],
                             dev=s["dev_метки"].iloc[0], площадка=s["площадка"].iloc[0] or "(нет в метке)"))
        table(pd.DataFrame(rows))
    t = t.copy()
    t["посетитель"] = t["rngst_client_id"]
    t["серийный"] = t["rngst_client_id"].isin(serial.index)

    say("\nОбратная сторона: за сколькими нажатиями последовал звонок на тот же номер (любой источник)")
    calls_by_num = {}
    for num, ts in zip(all_df["n_alias"].map(p9), all_df["ts_ms"]):
        calls_by_num.setdefault(num, []).append(int(ts))
    rows = []
    for sec in (MAIN_W, 600):
        t["звонок_после"] = [any(-AHEAD_MS <= c - ts <= sec * 1000 for c in calls_by_num.get(n, [])) for n, ts in zip(t["num9"], t["ts_ms"])]
        for name, s in (("серийные посетители", t[t["серийный"]]), ("остальные", t[~t["серийный"]])):
            who = s.loc[s["посетитель"] != "", "посетитель"]
            rows.append(dict(окно_с=sec, кто=name, нажатий=len(s), со_звонком_после=int(s["звонок_после"].sum()), посетителей=who.nunique(),
                             посетителей_со_звонком=s.loc[s["звонок_после"] & (s["посетитель"] != ""), "посетитель"].nunique()))
    table(pd.DataFrame(rows))

    def by(cols, title):
        say(f"\n{title}")
        g = t.groupby(cols, dropna=False)
        table(pd.DataFrame({"нажатий": g.size(), "посетителей": g["посетитель"].agg(lambda x: x[x != ""].nunique()),
                            "от_серийных": g["серийный"].sum()}).reset_index().sort_values("нажатий", ascending=False))

    t["статический_номер"] = t["num9"].isin(static).map({True: "да", False: "нет"})
    by(["num", "статический_номер"], "По номеру")
    say(f"Нажатий на номера, у которых есть звонки статического пула: {int((t['статический_номер'] == 'да').sum())} из {n}")
    for k in sorted(static):
        mine = all_df[all_df["n_alias"].map(p9) == k]
        dyn, st = mine[mine["статический_пул"] == "нет"], mine[mine["статический_пул"] == "да"]
        if len(dyn) and len(st):
            since, on = st["day"].min(), t[t["num9"] == k]
            say(f"  номер ..{k}: звонил и как динамический ({len(dyn)} звонков по {dyn['day'].max()}); первый звонок статического пула {since}; "
                f"нажатий до этого дня {int((on['day'] < since).sum())}, с этого дня {int((on['day'] >= since).sum())}")
    by(["num", "utm_campaign"], "Номер x utm_campaign нажатия")
    by(["utm_source", "utm_medium", "utm_campaign"], "По utm_source / utm_medium / utm_campaign")
    if a.dev_src:
        by(["устройство"], f"По устройству ({a.dev_src})")
    else:
        say("\nУстройство: в таблице нет колонок device_class и user_agent - по самой таблице не определяется. Косвенно, по dev_ в utm_content "
            "(устройство клика по рекламе, сохранённого в метке; m - мобильный, t - планшет, c - компьютер):")
    by(["dev_метки"], "По dev_ в utm_content")
    by(["gclid_есть"], "Наличие gclid/gbraid/wbraid")
    by(["mark_source"], "Откуда взята метка (mark_source)")
    by(["consent"], "consent")
    say("\nПо дням (пояс " + a.tz + ")")
    g = t.groupby("day")
    table(pd.DataFrame({"нажатий": g.size(), "посетителей": g["посетитель"].agg(lambda x: x[x != ""].nunique()),
                        "от_серийных": g["серийный"].sum()}).reset_index())
    pl = t[t["площадка"] != ""]
    say(f"\nПлощадки (plc_ в utm_content): есть у {len(pl)} из {n} нажатий; 12 самых частых")
    if len(pl):
        g = pl.groupby("площадка")
        table(pd.DataFrame({"нажатий": g.size(), "посетителей": g["посетитель"].agg(lambda x: x[x != ""].nunique())})
              .reset_index().sort_values("нажатий", ascending=False).head(12))


def losses_numbers(all_df, taps, static, a):
    say(f"\n=== (в) Звонки на номера из нажатий и статических пулов: все источники Ringostat, входящие, {a.d0}..{a.d1}, после запуска тега ===")
    m = taps[taps["num"] != ""]
    nums = sorted(set(m["num9"]) | static)
    x = all_df.copy()
    x["num9"] = x["n_alias"].map(p9)
    rows = []
    for k in nums:
        s = x[x["num9"] == k]
        tp = m[m["num9"] == k]
        full = (s["n_alias"].map(digits).tolist() or tp["num"].tolist() or [k])[0]
        rows.append(dict(номер=full, есть_статич_пул="да" if k in static else "нет", нажатий=len(tp),
                         посетителей=tp.loc[tp["rngst_client_id"] != "", "rngst_client_id"].nunique(), звонков=len(s),
                         из_них_статич=int((s["статический_пул"] == "да").sum()), звонящих=s["звонящий"].nunique(), пулов=s["pool"].nunique(),
                         источников=s["utm_source"].nunique(),
                         ровно1_за60с=int((s[f"с_тем_же_номером_{MAIN_W}с"] == 1).sum()),
                         несколько_за60с=int((s[f"с_тем_же_номером_{MAIN_W}с"] > 1).sum()),
                         ожидаемо_случайно_ровно1=round(s["контроль_ровно1"].sum(), 1)))
    table(pd.DataFrame(rows))
    say("\nПулы и источники на номер")
    g = x[x["num9"].isin(nums)].groupby(["n_alias", "pool", "utm_source", "utm_campaign"])
    table(pd.DataFrame({"звонков": g.size(), "первый_день": g["day"].min(), "последний_день": g["day"].max()}).reset_index())
    other = x[~x["num9"].isin(nums)]
    say(f"Звонков на другие номера (нет ни нажатий, ни статического пула): {len(other)}")
    for f in a.focus_number or []:
        k = p9(f)
        s, tp = x[x["num9"] == k], m[m["num9"] == k]
        say(f"\n--- Номер {f}: звонки поштучно ({len(s)}) ---")
        table(s[["calldate", "звонящий", "pool", "utm_source", "utm_campaign", f"с_тем_же_номером_{MAIN_W}с", "тот_же_номер_нажатий_10м",
                 "тот_же_номер_нажатий_24ч", "нажатие60_utm_campaign", "нажатие60_всего_нажатий_у_посетителя",
                 "client_id_есть_в_нажатиях", "отвечен", "billsec", "первый_повторный"]])
        say(f"Нажатия на {f} по utm_source / utm_campaign:")
        if len(tp):
            g = tp.groupby(["utm_source", "utm_campaign"])
            table(pd.DataFrame({"нажатий": g.size(), "посетителей": g["rngst_client_id"].agg(lambda v: v[v != ""].nunique()),
                                "первый_день": g["day"].min(), "последний_день": g["day"].max()}).reset_index())
        else:
            say("  нажатий нет")


def losses_sources(all_df, a):
    say(f"\n=== (г) Все источники Ringostat: звонки с нажатием за {MAIN_W} с на тот же номер ===")

    def agg(cols):
        rows = []
        for key, s in all_df.groupby(cols):
            k = s[f"с_тем_же_номером_{MAIN_W}с"]
            rows.append(dict(zip(cols, key), звонков=len(s), ровно1=int((k == 1).sum()), несколько=int((k > 1).sum()),
                             нет_за_10мин=int((s["тот_же_номер_нажатий_10м"] == 0).sum()),
                             ожидаемо_случайно_хотя_бы1=round(s["контроль_хотя_бы1"].sum(), 1),
                             client_id_в_нажатиях=int((s["client_id_есть_в_нажатиях"] == "да").sum())))
        table(pd.DataFrame(rows))

    agg(["utm_source"])
    say("\nПо типу пула (статический по данным / остальные)")
    agg(["статический_пул", "utm_source"])
    dyn = all_df[all_df["статический_пул"] == "нет"]
    say(f"\nСвязь по визиту (client_id звонка = rngst.clientId нажатия), звонки не на статические пулы: {len(dyn)}")
    linked = dyn[dyn["client_id_есть_в_нажатиях"] == "да"]
    say(f"  посетитель звонка есть среди нажимавших: {len(linked)}")
    d = linked["свой_посетитель_задержка_с"].dropna()
    if len(d):
        say(f"  из них с нажатием этого посетителя до звонка: {len(d)}; задержка: <=15 с - {int((d <= 15).sum())}, <=30 с - {int((d <= 30).sum())}, "
            f"<=60 с - {int((d <= 60).sum())}, 1-10 мин - {int(((d > 60) & (d <= 600)).sum())}, больше 10 мин - {int((d > 600).sum())}; "
            f"медиана {d.median():.0f} с; на тот же номер - {int((linked['свой_посетитель_тот_же_номер'] == 'да').sum())}")
    st = all_df[all_df["статический_пул"] == "да"]
    say(f"  для сравнения: звонков на статические пулы {len(st)}, из них client_id есть в нажатиях: {int((st['client_id_есть_в_нажатиях'] == 'да').sum())}")
    if len(dyn):
        say("  по dev_ из метки звонка (m - мобильный, c - компьютер; «нет» - в метке не передано):")
        g = dyn.groupby(["utm_source", "устройство_по_метке_звонка"])
        table(pd.DataFrame({"звонков": g.size(), "посетитель_среди_нажимавших": g["client_id_есть_в_нажатиях"].agg(lambda v: int((v == "да").sum()))})
              .reset_index())


def call_view_check(cfg, a, all_df, tz):
    say(f"\n=== Звонки из объявлений: call_view Google Ads, {a.d0}..{a.d1} ===")
    cid = str(a.customer_id or cfg.get("google_ads", {}).get("customer_id", "")).replace("-", "")
    if not cid:
        say("Нет customer_id (конфиг google_ads.customer_id или --customer-id) - не проверено.")
        return
    from leads_standard import _gads_client
    client = _gads_client()
    ga = client.get_service("GoogleAdsService")

    def q(s):
        return list(ga.search(customer_id=cid, query=s))

    def ename(enum, value):
        try:
            return getattr(client.enums, enum + "Enum").DESCRIPTOR.enum_types_by_name[enum].values_by_number[int(value)].name
        except Exception:  # noqa: BLE001 - разные версии библиотеки отдают enum по-разному
            return str(int(value))

    cust = q("SELECT customer.time_zone, customer.call_reporting_setting.call_reporting_enabled FROM customer")[0].customer
    say(f"Пояс аккаунта {cust.time_zone}; учёт звонков (call reporting) включён: {cust.call_reporting_setting.call_reporting_enabled}")
    rows = q("SELECT call_view.start_call_date_time, call_view.call_duration_seconds, call_view.call_status, call_view.type, "
             "call_view.call_tracking_display_location, campaign.name FROM call_view "
             f"WHERE call_view.start_call_date_time >= '{a.d0} 00:00:00' AND call_view.start_call_date_time <= '{a.d1} 23:59:59'")
    say(f"Строк call_view: {len(rows)}")
    used, out = set(), []
    for r in rows:
        v = r.call_view
        ts = pd.Timestamp(v.start_call_date_time).tz_localize(cust.time_zone).tz_convert("UTC")
        diff = (all_df["ts"] - ts).abs().dt.total_seconds() if len(all_df) else pd.Series(dtype=float)
        cand = diff[(diff <= 5) & ~diff.index.isin(used)]
        rec = dict(call_view_начало=v.start_call_date_time, длит_с=v.call_duration_seconds, статус=ename("GoogleVoiceCallStatus", v.call_status),
                   тип=ename("CallType", v.type_), показан=ename("CallTrackingDisplayLocation", v.call_tracking_display_location),
                   кампания=r.campaign.name, пара_Ringostat="нет")
        if len(cand):
            j = cand.idxmin()
            used.add(j)
            c = all_df.loc[j]
            rec.update(пара_Ringostat="да", номер=c["n_alias"], пул=c["pool"], нажатий_за_60с=c[f"с_тем_же_номером_{MAIN_W}с"])
        out.append(rec)
    all_df["из_объявления_call_view"] = ["да" if i in used else "нет" for i in all_df.index]
    table(pd.DataFrame(out))
    say("(пара: начало звонка совпало в пределах 5 с; call_view видит только звонки через переадресующий номер Google)")
    say("\nЗвонковые ассеты, привязки в статусе ENABLED (сейчас, не за период)")
    links = []
    for lvl, extra in (("customer_asset", ""), ("campaign_asset", ", campaign.name, campaign.status"),
                       ("ad_group_asset", ", campaign.name, campaign.status")):
        for r in q(f"SELECT {lvl}.status, asset.call_asset.phone_number{extra} FROM {lvl} WHERE {lvl}.field_type = 'CALL' AND {lvl}.status = 'ENABLED'"):
            links.append(dict(уровень=lvl, номер=r.asset.call_asset.phone_number, кампания=r.campaign.name if extra else "",
                              статус_кампании=ename("CampaignStatus", r.campaign.status) if extra else ""))
    table(pd.DataFrame(links))
    say(f"\nКампании с кликами за {a.d0}..{a.d1}")
    camp = {}
    for r in q("SELECT segments.date, campaign.name, metrics.clicks FROM campaign "
               f"WHERE segments.date BETWEEN '{a.d0}' AND '{a.d1}' AND metrics.clicks > 0"):
        c = camp.setdefault(r.campaign.name, [0, r.segments.date, r.segments.date])
        c[0] += r.metrics.clicks
        c[1], c[2] = min(c[1], r.segments.date), max(c[2], r.segments.date)
    table(pd.DataFrame([dict(кампания=k, кликов=v[0], первый_день=v[1], последний_день=v[2]) for k, v in sorted(camp.items())]))


# ---------------------------------------------------------------- запуск

def main():
    ap = argparse.ArgumentParser(description="Звонки Ringostat <-> нажатия tel: из Supabase по времени и разбор потерь. ТОЛЬКО ЧТЕНИЕ.")
    ap.add_argument("--client", default="EkspertAgro", help="словарь CLIENTS: " + ", ".join(CLIENTS) + "; другой клиент - вместе с --config и --table")
    ap.add_argument("--config", help="yaml с ringostat.auth_key, supabase.url/secret_key, google_ads.customer_id (по умолчанию из CLIENTS)")
    ap.add_argument("--table", help="таблица нажатий в Supabase (по умолчанию из CLIENTS)")
    ap.add_argument("--from", dest="d0", help="ГГГГ-ММ-ДД; по умолчанию день первого нажатия")
    ap.add_argument("--to", dest="d1", default=date.today().isoformat())
    ap.add_argument("--pool-filter", default="pmax", help="подстрока в названии пула (по умолчанию pmax); пусто - все пулы выбранных источников")
    ap.add_argument("--sources", help="utm_source звонков основного разреза через запятую (по умолчанию из CLIENTS)")
    ap.add_argument("--tz", default="Europe/Warsaw", help="пояс для дней")
    ap.add_argument("--losses", action="store_true", help="разбор потерь: разделы (а)-(г), отчёт .txt и CSV по всем звонкам")
    ap.add_argument("--call-view", action="store_true", help="сверить с call_view и звонковыми ассетами Google Ads (чтение)")
    ap.add_argument("--customer-id", help="Google Ads customer id для --call-view (по умолчанию из конфига)")
    ap.add_argument("--focus-number", action="append", help="номер для поштучного списка звонков и нажатий в разделе (в); можно повторять")
    ap.add_argument("--static-numbers", help="номера статических пулов через запятую (по умолчанию определяются по «.*» в метках звонков)")
    ap.add_argument("--serial-min", type=int, default=5, help="с какого числа нажатий посетитель считается «серийным»")
    ap.add_argument("--out-dir", help="куда писать файлы (по умолчанию Клиенты/<клиент>/Статистика)")
    ap.add_argument("--taps-csv", help="вместо Supabase прочитать нажатия из CSV с колонками таблицы (проверка, повтор по выгрузке)")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    known = CLIENTS.get(a.client, {})
    cfg_path, tbl = a.config or known.get("config"), a.table or known.get("table")
    if not (cfg_path and tbl):
        ap.error(f"клиента {a.client} нет в CLIENTS: задайте --config и --table")
    if a.taps_csv and not a.out_dir:
        ap.error("--taps-csv только вместе с --out-dir (чтобы не писать в Статистику клиента по подменным данным)")
    with open(cfg_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    raw = load_taps(cfg.get("supabase", {}), tbl, a.taps_csv)
    if raw.empty:
        print(f"Таблица {tbl} есть, но пуста: тег не опубликован или нажатий ещё не было.")
        return
    taps, a.dev_src = prepare_taps(raw, a.tz)
    if taps.empty:
        print(f"В таблице {tbl} нет строк с читаемым временем нажатия.")
        return
    first = int(taps["ts_ms"].min())
    a.d0 = a.d0 or pd.to_datetime(first, unit="ms", utc=True).tz_convert(a.tz).date().isoformat()
    in_period = taps[(taps["day"] >= a.d0) & (taps["day"] <= a.d1)]
    sources = {s.strip().lower() for s in (a.sources or known.get("sources", "google")).split(",") if s.strip()}
    say(f"Запуск {datetime.now():%Y-%m-%d %H:%M} (чтение). Клиент {a.client}, таблица {tbl}, период {a.d0}..{a.d1}")
    say(f"Нажатий в {tbl}: всего {len(taps)}, за период {len(in_period)} (первое {pd.to_datetime(first, unit='ms', utc=True):%Y-%m-%d %H:%M} UTC; "
        f"за период с клиентским id: {int((in_period['rngst_client_id'] != '').sum())}, с gclid/gbraid/wbraid: {int(in_period['gclid_есть'].sum())}, "
        f"без номера: {int((in_period['num'] == '').sum())})")
    calls = load_calls(cfg["ringostat"]["auth_key"], a.d0, a.d1, a.tz)
    if calls.empty:
        say(f"Входящих звонков в Ringostat за {a.d0}..{a.d1}: 0")
        return
    calls = calls[calls["ts_ms"] >= first - AHEAD_MS].reset_index(drop=True)
    static = mark_static(calls, a.static_numbers)
    all_df = enrich(calls, taps)
    all_df["ts"] = calls["ts"]
    if all_df.empty:
        say(f"Входящих звонков после запуска тега за {a.d0}..{a.d1}: 0")
        return
    sel = all_df[all_df["utm_source"].astype(str).str.lower().isin(sources)]
    if a.pool_filter:
        sel = sel[sel["pool"].astype(str).str.lower().str.contains(a.pool_filter.lower(), regex=False)]
    sel = sel.copy()
    say(f"Входящих звонков после запуска тега, все источники: {len(all_df)}; в разрезе (utm_source {', '.join(sorted(sources))}, "
        f"пул «{a.pool_filter or 'любой'}»): {len(sel)}")
    say("Статические номера (" + ("заданы" if a.static_numbers else "по «.*» в метках звонков") + "): " + (", ".join(sorted(static)) or "нет"))

    out = Path(a.out_dir) if a.out_dir else ROOT / "Клиенты" / a.client / "Статистика"
    out.mkdir(parents=True, exist_ok=True)
    slug = "pool-" + (re.sub(r"[^\w\-]+", "_", a.pool_filter.lower()).strip("_") if a.pool_filter else "all")
    stem = f"{a.d0}_{a.d1}"
    written = []
    if a.call_view:
        call_view_check(cfg, a, all_df, a.tz)
        sel = all_df.loc[sel.index].copy()
    if sel.empty:
        say(f"Звонков в разрезе нет (0): окна и пары считать не по чему.")
    else:
        path = out / f"tel_click_call_join_{stem}_{slug}.csv"
        sel.drop(columns=["ts", "ts_ms"]).to_csv(path, index=False, encoding="utf-8-sig")
        written.append(path)
        summary(sel, taps, a)
    if a.losses:
        if not sel.empty:
            losses_calls(sel, a)
        losses_taps(in_period, static, all_df, a)
        losses_numbers(all_df, taps, static, a)
        losses_sources(all_df, a)
    if a.losses:
        p_all = out / f"tel_click_losses_calls_{stem}.csv"
        all_df.drop(columns=["ts", "ts_ms"]).to_csv(p_all, index=False, encoding="utf-8-sig")
        written.append(p_all)
    if known.get("criterion") and not a.table:
        say("\n" + known["criterion"])
    if a.losses or a.call_view:
        rep = out / f"tel_click_losses_{stem}_{slug}.txt"
        rep.write_text("\n".join(REPORT) + "\n", encoding="utf-8")
        written.append(rep)
    print("\nФайлы:" if written else "\nФайлы не писались.")
    for p in written:
        print(f"  {p}")


if __name__ == "__main__":
    main()
