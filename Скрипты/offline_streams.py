#!/usr/bin/env python
# coding: utf-8
"""Дополнительные потоки офлайн-выгрузки в Google Ads: формы сайта, статические звонки по нажатиям на номер, отчёт по потокам. 2026-12-03.

Зачем: модуль для `gads_offline_unique_calls.py`; подключается только при `--streams` с forms/static, с `--ad-call-view` или когда в
реестре форм клиента уже есть отправки. Прежний режим «только звонки» его не использует.

Что делает (только преобразование и чтение; сам ничего не пишет и не отправляет):
  form_events      строки таблицы заявок Supabase -> события общей цепочки (отсев пачек, тестов, служебных заходов, строк без номера);
  static_pairs     годные пары «нажатие на tel: -> звонок на статический пул»; сопоставление - функции `tel_click_call_join.py`;
  ad_call_view_ids звонки Ringostat, которые Google Ads видит как звонки из объявлений (call_view, допуск как в leads_standard);
  report           счёт по потокам для сухого прогона (без телефонов).

Режимы: отдельного запуска нет, `--help` и прогоны - у основного скрипта:
    python gads_offline_unique_calls.py --customer-id <ID> --client-folder <Имя> --upload --unique-rule window --streams calls,forms,static
"""
import re
from collections import Counter, defaultdict

import pandas as pd

import leads_standard as L
import tel_click_call_join as TC

FORM_PREFIX = "form-"                       # transactionId формы: form-<id строки>; id звонков Ringostat так не начинаются
FORM_POOL = "форма сайта"
CLICK_TYPES = ("gclid", "wbraid", "gbraid")
CLICK_RE = re.compile(r"^[A-Za-z0-9_\-]{20,}$")
UTM_GCLID_RE = re.compile(r"gclid[_=]([A-Za-z0-9_\-]{20,})")
TEST_CAMPAIGNS = {"test", "page_tracking_check"}                    # метки наших проверок
SERVICE_PAGES = ("gtm-msr.appspot.com",)                            # служебный рендер тегов Google, не посетитель
SERIAL_MIN = 5                                                      # как значение --serial-min по умолчанию в tel_click_call_join.py

FORM_STAGES = ["пачка мусора (правило монитора)", "тестовая метка или тестовое имя", "служебный заход (рендер тегов Google)",
               "нет номера (меньше 9 цифр)", "номер-заглушка"]
STATIC_STAGES = ["звонок раньше первого нажатия в таблице", "нет номера, на который звонили", "нет нажатия на номер за 60 с",
                 "несколько нажатий за 60 с", "нажатие уже досталось более раннему звонку", "звонок из объявления",
                 "тестовое нажатие", "кампания нажатия не совпала с пулом", "серийный посетитель", "в нажатии нет идентификатора клика",
                 "годная пара"]


def click_value(v):
    """Идентификатор клика или пусто: тестовые и обрезанные отброшены."""
    v = str(v or "").strip()
    return v if CLICK_RE.match(v) and not v.lower().startswith("test") else ""


def _low(x):
    return str(x or "").strip().lower()


# ---------------------------------------------------------------- формы
def form_marks(x):
    """Метки строки формы для общей классификации. Форма с идентификатором клика, но без utm_source - клик по рекламе Google:
    метки дописываются google/cpc (дальше источник и проект определяются теми же функциями монитора, что у звонков)."""
    src, med = str(x.get("utm_source") or ""), str(x.get("utm_medium") or "")
    filled = False
    if not src.strip() and any(str(x.get(t) or "").strip() for t in CLICK_TYPES):
        src, med, filled = "google", med or "cpc", True
    return src, med, str(x.get("utm_campaign") or ""), filled


def _form_reject(x, p9):
    """Причина отсева строки формы или ''."""
    if x.get("_burst"):
        return FORM_STAGES[0]
    names = " ".join(str(v or "") for k, v in x.items() if re.search(r"name|imi", k, re.I))
    if (_low(x.get("utm_campaign")) in TEST_CAMPAIGNS or _low(x.get("utm_source")) == "test" or re.search(r"\btest\b|\bтест\b", names, re.I)
            or any(_low(x.get(t)).startswith("test") for t in CLICK_TYPES)):
        return FORM_STAGES[1]
    if any(s in _low(x.get("page_url")) for s in SERVICE_PAGES):
        return FORM_STAGES[2]
    if len(p9) < 9:
        return FORM_STAGES[3]
    if len(set(p9)) == 1 or p9 == "123456789":
        return FORM_STAGES[4]
    return ""


def form_events(rows, m_s, tz):
    """Строки таблицы заявок -> (DataFrame событий с колонками звонка + kind='form', Counter отсева и пометок).
    Время формы - created_at в поясе tz. Идентификатор клика: колонка строки, иначе gclid_ внутри utm_content той же строки."""
    st = Counter()
    rows = [dict(x) for x in rows]
    st["строк прочитано"] = len(rows)
    if rows and "id" not in rows[0]:
        raise SystemExit("в таблице заявок нет колонки id: не из чего сделать transactionId")
    out = []
    for x in m_s.mark_bursts(rows):
        p9 = L._p9(x.get("phone"))
        why = _form_reject(x, p9)
        if why:
            st[why] += 1
            st["из отсеянных строк с идентификатором клика"] += any(str(x.get(t) or "").strip() for t in CLICK_TYPES)
            continue
        ids = {t: click_value(x.get(t)) for t in CLICK_TYPES}
        if not ids["gclid"]:
            m = UTM_GCLID_RE.search(str(x.get("utm_content") or ""))
            if m and click_value(m.group(1)):
                ids["gclid"] = click_value(m.group(1))
                st["gclid взят из utm_content строки"] += 1
        src, med, camp, filled = form_marks(x)
        st["метки дописаны по идентификатору клика (utm_source пуст)"] += filled
        start = pd.to_datetime(x["created_at"], utc=True).tz_convert(tz)
        out.append({"uniqueid": f"{FORM_PREFIX}{x['id']}", "start": start, "caller": str(x.get("phone") or ""), "call_type": "in",
                    "utm_source": src, "utm_medium": med, "utm_campaign": camp, "utm_content": str(x.get("utm_content") or ""),
                    "pool_name": FORM_POOL, "client_id": "", "landing": "", "disposition": "", "unique_call": 0,
                    "own_gclid": ids["gclid"], "own_wbraid": ids["wbraid"], "own_gbraid": ids["gbraid"], "kind": "form"})
    cols = ["uniqueid", "start", "caller", "call_type", "utm_source", "utm_medium", "utm_campaign", "utm_content", "pool_name", "client_id",
            "landing", "disposition", "unique_call", "own_gclid", "own_wbraid", "own_gbraid", "kind"]
    df = pd.DataFrame(out, columns=cols)
    df["start"] = pd.to_datetime(df["start"], utc=True).dt.tz_convert(tz)
    df["call_date"] = df["start"].dt.tz_localize(None)
    df["date_only"] = df["call_date"].dt.date
    st["строк после отсева"] = len(df)
    return df, st


def form_identity(rows, m_r, tz):
    """{transactionId формы: (последние 9 цифр номера, проект, дата)} по всем строкам, без отсева: нужно, чтобы по реестру форм
    (телефонов в нём нет) защищать номер от повторной отправки."""
    out = {}
    for x in rows:
        src, med, camp, _ = form_marks(x)
        project = m_r._determine_client({"utm_source": src, "utm_medium": med, "utm_campaign": camp})
        day = pd.to_datetime(x["created_at"], utc=True).tz_convert(tz).date()
        out[f"{FORM_PREFIX}{x.get('id')}"] = (L._p9(x.get("phone")), project, day)
    return out


# ---------------------------------------------------------------- звонки из объявлений
def ad_call_view_ids(df, client, cid, d_from, d_to, tz):
    """Входящие звонки Ringostat, у которых есть строка call_view со временем начала в пределах +-L.DUP_SEC. Одна строка - один звонок.
    -> (множество uniqueid, счётчики). Строки call_view без пары в Ringostat номера не имеют и в правило не попадают."""
    ga = client.get_service("GoogleAdsService")
    zone = next(iter(ga.search(customer_id=cid, query="SELECT customer.time_zone FROM customer"))).customer.time_zone
    cv = L.call_view_rows(ga, cid, d_from.isoformat())
    calls = df[df.call_type == "in"]
    starts = calls["start"].dt.tz_convert("UTC")
    used, ids, total, matched = set(), set(), 0, 0
    for t in cv["t"]:
        ts = pd.Timestamp(t).tz_localize(zone, ambiguous=True, nonexistent="shift_forward")
        in_period = ts.tz_convert(tz).date() <= d_to
        total += in_period
        diff = (starts - ts.tz_convert("UTC")).abs().dt.total_seconds()
        cand = diff[(diff <= L.DUP_SEC) & ~diff.index.isin(used)]
        if len(cand):
            j = cand.idxmin()
            used.add(j)
            ids.add(str(calls.at[j, "uniqueid"]))
            matched += in_period
    return ids, {"строк call_view с начала истории цепочки": total, "из них найден звонок Ringostat": matched, "пояс аккаунта": zone}


# ---------------------------------------------------------------- статика по нажатиям
def static_pairs(raw_taps, auth_key, d0, d1, tz, google_ids, ad_ids, d_from, d_to, serial_min=SERIAL_MIN, campaign_match="norm",
                 static_numbers=None, networks=None):
    """Годные пары «нажатие -> звонок на статический пул».
    Пара годится: ровно одно нажатие на тот же номер за TC.MAIN_W с до звонка; кампания нажатия совпала с кампанией пула (campaign_match:
    norm - без учёта регистра и «-»/«_», exact - дословно); у номера сети (networks = leads_standard.parse_networks из guard_config.yaml,
    метка shop_network и т. п.) вместо этого кампания нажатия должна принадлежать той же сети; звонок не из объявления; нажатие не тестовое; посетитель не серийный
    (нажатий у посетителя во всей таблице < serial_min); одно нажатие отдаётся только первому звонку; есть идентификатор клика.
    google_ids - id звонков Google Ads (счётчики - только по ним, в периоде d_from..d_to).
    -> {'clicks': {uniqueid: {gclid, wbraid, gbraid}}, 'static_ids': все звонки статических пулов, 'numbers', 'funnel', 'by_pool', 'extra'}."""
    res = {"clicks": {}, "static_ids": set(), "numbers": set(), "funnel": Counter(), "by_pool": defaultdict(Counter), "extra": Counter()}
    taps, _ = TC.prepare_taps(raw_taps, tz)
    if taps.empty:
        return res
    calls = TC.load_calls(auth_key, d0, d1, tz)
    if calls.empty:
        return res
    calls["uniqueid"] = calls["uniqueid"].astype(str)
    res["numbers"] = TC.mark_static(calls, static_numbers)
    if networks and not static_numbers:   # пулы сетей статические по построению, даже если в метках звонка нет «.*»
        net_pool = calls["pool_name"].map(lambda p: L.static_network(networks, "", p) is not None).astype(bool)
        calls.loc[net_pool, "static"] = True
        res["numbers"] |= {TC.p9(x) for x in calls.loc[net_pool, "n_alias"] if TC.p9(x)}
    st = calls[calls["static"]].reset_index(drop=True)
    res["static_ids"] = set(st["uniqueid"])
    first = int(taps["ts_ms"].min())
    day_of = dict(zip(st["uniqueid"], pd.to_datetime(st["day"]).dt.date))

    def count(uid, pool, why):
        pool = pool or "(пусто)"
        if uid in google_ids and d_from <= day_of[uid] <= d_to:
            res["funnel"][why] += 1
            res["by_pool"][pool][why] += 1

    early = (st["ts_ms"] < first - TC.AHEAD_MS) | (st["n_alias"].map(TC.p9).str.len() < 9)
    for r in st[early].itertuples():
        count(r.uniqueid, r.pool_name, STATIC_STAGES[0] if r.ts_ms < first - TC.AHEAD_MS else STATIC_STAGES[1])
    st = st[~early].reset_index(drop=True)
    if st.empty:
        return res
    info = TC.enrich(st, taps)                       # порядок строк тот же, что в st
    info["uniqueid"] = st["uniqueid"].values
    m = taps[taps["num"] != ""]
    used = set()
    w = TC.MAIN_W
    for r in info.sort_values("ts_ms", kind="mergesort").to_dict("records"):
        uid, pool = r["uniqueid"], r["pool"]
        k = r[f"с_тем_же_номером_{w}с"]
        if k != 1:
            count(uid, pool, STATIC_STAGES[2] if k == 0 else STATIC_STAGES[3])
            continue
        tap = m[(m["ts_ms"] == int(r["нажатие60_ts_ms"])) & (m["num9"] == TC.p9(r["n_alias"]))].iloc[-1]
        tap_key = tap.name
        if tap_key in used:
            count(uid, pool, STATIC_STAGES[4])
            continue
        used.add(tap_key)                            # нажатие занято первым звонком, чем бы проверка ни кончилась
        ids = {t: click_value(tap.get(t)) for t in CLICK_TYPES}
        test = (_low(r["utm_campaign"]) == "test" or _low(tap.get("utm_campaign")) in TEST_CAMPAIGNS
                or any(_low(tap.get(t)).startswith("test") for t in ("gclid", "gbraid", "wbraid", "click_key"))
                or any(s in _low(tap.get("page_url")) for s in SERVICE_PAGES))
        exact, norm = bool(r[f"кампания_совпала_{w}с"]), bool(r[f"кампания_совпала_норм_{w}с"])
        net = L.static_network(networks, r["utm_campaign"], pool)                       # номер сети: годится любая кампания этой сети
        by_net = net is not None and L.network_of(networks, tap.get("utm_campaign")) is net
        if uid in google_ids and d_from <= day_of[uid] <= d_to:
            res["extra"]["однозначных пар: кампания совпала дословно"] += exact
            res["extra"]["однозначных пар: кампания совпала без учёта «-»/«_» и регистра"] += norm
            res["extra"]["однозначных пар всего"] += 1
            if by_net:
                res["extra"]["однозначных пар: номер сети, кампания нажатия из этой сети"] += 1
        if uid in ad_ids:
            why = STATIC_STAGES[5]
        elif test:
            why = STATIC_STAGES[6]
        elif not (by_net or (norm if campaign_match == "norm" else exact)):
            why = STATIC_STAGES[7]
        elif r["нажатие60_всего_нажатий_у_посетителя"] >= serial_min:
            why = STATIC_STAGES[8]
        elif not any(ids.values()):
            why = STATIC_STAGES[9]
        else:
            why = STATIC_STAGES[10]
            res["clicks"][uid] = ids
            if uid in google_ids and d_from <= day_of[uid] <= d_to:
                res["extra"]["годных пар с gclid"] += bool(ids["gclid"])
                res["extra"]["годных пар только с gbraid/wbraid"] += not ids["gclid"]
        count(uid, pool, why)
    return res


# ---------------------------------------------------------------- отчёт (без телефонов)
def _kind(e, static_ids):
    if getattr(e, "kind", "call") == "form":
        return "форма"
    if static_ids is None:
        return "звонок"
    return "звонок, статика (по «.*»)" if e.uniqueid in static_ids else "звонок, остальные пулы"


def _table(title, df, top=40):
    print(f"\n{title}")
    if not len(df):
        print("  (пусто)")
        return
    print(df.head(top).to_string())
    if len(df) > top:
        print(f"  ... ещё строк: {len(df) - top}")


def event_rows(chain, d_from, d_to, resolve, static_ids):
    """По строке на событие цепочки в периоде: тип, кампания, пул, проект, «первое обращение окна», источник и тип клика."""
    rows = []
    for e in chain[(chain.date_only >= d_from) & (chain.date_only <= d_to)].itertuples():
        click = resolve(e)
        rows.append({"тип": _kind(e, static_ids), "кампания": e.utm_campaign or "(пусто)", "пул": e.pool_name or "(пусто)",
                     "проект": str(getattr(e, "client", "") or "-"), "событий": 1, "с клик-id": int(bool(click)),
                     "из них gclid": int(bool(click) and click[1] == "gclid"),
                     "первых в окне": int(e.call_type_unique == "unique"),
                     "первых с клик-id": int(e.call_type_unique == "unique" and bool(click))})
    return pd.DataFrame(rows, columns=["тип", "кампания", "пул", "проект", "событий", "с клик-id", "из них gclid", "первых в окне",
                                       "первых с клик-id"])


def _grouped(t, cols):
    if not len(t):
        return t
    g = t.groupby(cols)[["событий", "с клик-id", "из них gclid", "первых в окне", "первых с клик-id"]].sum().astype(int)
    g = g.sort_values("событий", ascending=False)
    g["доля первых с клик-id"] = [f"{a / b:.0%}" if b else "-" for a, b in zip(g["первых с клик-id"], g["первых в окне"])]
    return g


def cross_forms_calls(chain, d_from, d_to, window_days, resolve, number_of, title):
    """Пересечение «звонок + форма»: окна цепочки с первым обращением в периоде и номера периода (проект не учитывается)."""
    print(f"\nПЕРЕСЕЧЕНИЕ «звонок + форма», ключ цепочки: {title}")
    c = Counter()
    for _, g in chain.groupby("group", sort=False):
        ev = list(g.itertuples())
        if not d_from <= ev[0].date_only <= d_to:
            continue
        kinds = {getattr(e, "kind", "call") == "form" for e in ev}
        if len(kinds) < 2:
            continue
        first_form = getattr(ev[0], "kind", "call") == "form"
        c["окон, где есть и звонок, и форма"] += 1
        c["  первой была форма" if first_form else "  первым был звонок"] += 1
        if resolve(ev[0]):
            c["  у первого обращения есть клик-id"] += 1
        elif any(resolve(e) for e in ev[1:]):
            c["  у первого клик-id нет, у более позднего есть"] += 1
        else:
            c["  клик-id нет ни у одного"] += 1
    keys = ["окон, где есть и звонок, и форма", "  первым был звонок", "  первой была форма", "  у первого обращения есть клик-id",
            "  у первого клик-id нет, у более позднего есть", "  клик-id нет ни у одного"]
    for k in keys:
        print(f"  {k}: {c[k]}")
    period = chain[(chain.date_only >= d_from) & (chain.date_only <= d_to)]
    forms, calls, projects = defaultdict(list), defaultdict(list), defaultdict(set)
    for e in period.itertuples():
        n = number_of(e)
        (forms if getattr(e, "kind", "call") == "form" else calls)[n].append(e.date_only)
        projects[n].add(str(getattr(e, "client", "") or "-"))
    both = set(forms) & set(calls)
    near = sum(any(abs((a - b).days) <= window_days for a in forms[n] for b in calls[n]) for n in both)
    print(f"  номеров периода: со звонком {len(calls)}, с формой {len(forms)}, и то и другое {len(both)} (из них в пределах {window_days} дн. {near})")
    print(f"  номеров периода, попавших больше чем в один проект: {sum(len(v) > 1 for v in projects.values())}")


def report(ctx):
    """ctx: словарь от основного скрипта (см. вызов в gads_offline_unique_calls.extended_report)."""
    d_from, d_to = ctx["d_from"], ctx["d_to"]
    print(f"\n===== ПОТОКИ {', '.join(ctx['streams'])}: обращения Google Ads {d_from} … {d_to}, окно {ctx['window_days']} дн., "
          f"история с {ctx['hist_from']}, ключ цепочки: {ctx['chain_key']} =====")
    print("\nТАБЛИЦЫ Supabase:")
    for name, state in ctx["tables"].items():
        print(f"  {name}: {state}")
    if ctx.get("form_stats") is not None:
        st = ctx["form_stats"]
        print(f"\nФОРМЫ: строки таблицы с {ctx['forms_since']}")
        for k in ["строк прочитано", *FORM_STAGES, "из отсеянных строк с идентификатором клика", "строк после отсева",
                  "gclid взят из utm_content строки", "метки дописаны по идентификатору клика (utm_source пуст)"]:
            print(f"  {k}: {st[k]}")
        for k, v in ctx["form_sources"].items():
            print(f"  {k}: {v}")
    if ctx.get("ad_stats") is not None:
        print("\nЗВОНКИ ИЗ ОБЪЯВЛЕНИЙ:")
        for k, v in ctx["ad_stats"].items():
            print(f"  {k}: {v}")
    s = ctx.get("static")
    if s is not None:
        print(f"\nСТАТИКА: звонки Google Ads на статические пулы за период (номеров статических пулов по всем звонкам: {len(s['numbers'])})")
        print(f"  всего в воронке: {sum(s['funnel'].values())}")
        for k in STATIC_STAGES:
            print(f"    {k}: {s['funnel'][k]}")
        for k, v in s["extra"].items():
            print(f"  {k}: {v}")
        if s["by_pool"]:
            _table("  по пулам (причина или годная пара):",
                   pd.DataFrame(s["by_pool"]).T.fillna(0).astype(int).reindex(columns=[k for k in STATIC_STAGES if s["funnel"][k]]).T)
    chain, resolve = ctx["chain"], ctx["resolve"]
    t = event_rows(chain, d_from, d_to, resolve, s["static_ids"] if s is not None else None)
    _table("ПО ТИПАМ обращений (клик-id - свой или из пары нажатия, плюс --recover):", _grouped(t, ["тип"]))
    _table("ПО ПРОЕКТАМ:", _grouped(t, ["проект", "тип"]))
    _table("ЗВОНКИ по пулам:", _grouped(t[t["тип"] != "форма"], ["пул"]))
    _table("ПО КАМПАНИЯМ (utm_campaign обращения; у статического пула это условие пула):", _grouped(t, ["кампания", "тип"]))
    if "forms" in ctx["streams"]:
        for name, v in ctx["variants"].items():
            cross_forms_calls(v["chain"], d_from, d_to, ctx["window_days"], resolve, ctx["number_of"], name)

    print("\nК ОТПРАВКЕ по потокам и два варианта ключа цепочки (с учётом реестров и «одна конверсия на номер за окно»):")
    rows = []
    for name, v in ctx["variants"].items():
        row = {"ключ цепочки": name, "первых обращений в периоде": v["anchors"]}
        for st_name in ("calls", "forms", "static"):
            row[st_name] = sum(1 for i in v["items"] if i["stream"] == st_name)
        row["всего выбранных потоков"] = sum(1 for i in v["items"] if i["stream"] in ctx["streams"])
        row["окно занято невыбранным потоком"] = sum(1 for i in v["items"] if i["stream"] not in ctx["streams"])
        rows.append(row)
    print(pd.DataFrame(rows).set_index("ключ цепочки").T.to_string())
    names = list(ctx["variants"])
    if len(names) == 2:
        a, b = ({i["call"].uniqueid for i in ctx["variants"][n]["items"]} for n in names)
        print(f"  к отправке только в «{names[0]}»: {len(a - b)}; только в «{names[1]}»: {len(b - a)}")
