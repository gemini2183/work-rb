#!/usr/bin/env python
# coding: utf-8
"""Проверить версию контейнера GTM в браузере ДО публикации — без вреда для данных. Пишет только временную среду GTM (и удаляет её).

Как: создаёт среду GTM на указанной версии (type=user), открывает сайт в Playwright, подменяя `gtm.js` на версию из среды
(`gtm_preview=env-N`, `gtm_auth=<код>`), блокирует всё, кроме сайта, Tilda и GTM, запросы GA4 (`/g/collect`) ПЕРЕХВАТЫВАЕТ,
разбирает и отвечает сам (204) — в аналитику ничего не уходит; форма сайта не отправляется. Согласие задаётся из командной строки.
Сценарий: плавная прокрутка всей страницы (блоки), клик по каждой видимой ссылке `tel:` (место номера), затем отчёт —
какие события GA4 ушли и с какими параметрами. Повтор в мобильном окне. В конце среда удаляется.

    python gtm_test_version.py --account 6003760261 --container 44158621 --version 64 --url https://mocnaszklarnia.pl/ \\
        --grant analytics_storage [--events block_view block_time click_tel] [--no-mobile] [--keep-env]
    python gtm_test_version.py ... --grant none     # контроль: без согласия события не должны уходить

Режим «клики по расписанию + конверсии Ads» (2026-12-11): включается `--click-at`, прокрутка и обход мест номера тогда не идут.
Шаги `--click-at` по порядку: число = секунд от загрузки страницы, затем клик по первому видимому `--click-selector`
(на мобильном окне - tap); `reload` = перезагрузка (отсчёт заново, localStorage остаётся); `js:<код>` = выполнить JS.
Конверсии Ads считаются по перехваченным запросам с меткой; `--expect-ads-label МЕТКА=0,1,0` - сколько ждём на каждом клике
(одно число на клик), при несовпадении код возврата 1. `--watch-storage` и `--watch-event` печатают ключи localStorage и число
событий dataLayer после каждого клика. `--version live` - контроль на живой версии: среда не создаётся, в GTM ничего не пишется.

    python gtm_test_version.py --account A --container C --version 24 --url "https://site/?utm_campaign=test" \\
        --grant ad_storage ad_user_data ad_personalization analytics_storage \\
        --click-at 5 38 43 reload 38 --expect-ads-label NewLabel=0,1,0,0 OldLabel=1,1,1,1 --watch-event my_event

Наружу не уходит: GA4, Ads, Supabase, Ringostat, статистика и формы Tilda перехватываются и получают ответ от скрипта,
прочие чужие домены обрываются; у браузера DNS закрыт для всего, кроме сайта, Tilda, GTM и шрифтов; service worker выключен.
"""
import argparse
import io
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import parse_qsl, urlparse, urlsplit

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account
from playwright.sync_api import sync_playwright

KEY = Path(__file__).resolve().parent / "secrets" / "rb_cloud_service.json"
BASE = "https://tagmanager.googleapis.com/tagmanager/v2/"
SCOPES = ["https://www.googleapis.com/auth/tagmanager.edit.containers",
          "https://www.googleapis.com/auth/tagmanager.edit.containerversions",
          "https://www.googleapis.com/auth/tagmanager.publish"]
ALLOWED = ("tildacdn", "tilda.ws", "tilda.cc", "googletagmanager.com", "mocnaszklarnia.pl", "ekspertagro.pl", "fonts.g", "fonts.googleapis")
GTM_JS_PATHS = ("/gtm.js", "/gtag/js", "/gtag/destination")  # с googletagmanager.com наружу только библиотеки, не телеметрия
# хосты, которым отвечаем сами (реклама, аналитика, коллтрекинг, база, статистика и формы Tilda)
FAKE_HOSTS = re.compile(r"(^|\.)(google\.[a-z.]+|googleadservices\.com|doubleclick\.net|googlesyndication\.com|google-analytics\.com|"
                        r"analytics\.google\.com|ringostat\.(com|net)|supabase\.co)$|^(stat|forms)\.tilda")
GIF = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")


def fake_reply(r):
    """Ответить на запрос самим: «успех» нужного вида, чтобы библиотека не повторяла запрос другим способом."""
    kind = r.request.resource_type
    head = {"access-control-allow-origin": r.request.headers.get("origin", "*"), "access-control-allow-credentials": "true"}
    if kind == "script":
        return r.fulfill(status=200, headers=head, content_type="application/javascript", body="")
    if kind == "image":
        return r.fulfill(status=200, headers=head, content_type="image/gif", body=GIF)
    return r.fulfill(status=200, headers=head, content_type="text/plain", body="")


def make_route(gtm_id, env, allowed, labels, log):
    """Один обработчик всех запросов контекста. env = (id среды, код) или None (живая версия)."""
    def route(r):
        u = r.request.url
        parts = urlsplit(u)
        host = parts.hostname or ""
        body = (r.request.post_data_buffer or b"").decode("utf-8", "replace")
        for lab in labels:
            if lab in u or lab in body:
                q = dict(parse_qsl(parts.query))
                log["ads"].append({"label": lab, "endpoint": host + parts.path, "method": r.request.method,
                                   "type": r.request.resource_type, "random": q.get("random", ""),
                                   "fst": q.get("fst", ""), "gcs": q.get("gcs", "")})
        if "/g/collect" in u or "/j/collect" in u:
            if os.environ.get("RAW") and "click_tel" in (u + body):
                qs = u.split("?", 1)[-1]
                print("      RAW", "|".join(x for x in qs.split("&") if x.split("=")[0] in ("gtm", "en", "ep.click_place", "_et", "_s", "_eu", "ep.block_name", "dt", "dr", "ur", "tfd", "ecid", "_dbg", "_fv", "_nsi", "_ss", "seg", "sid")), "| BODY:", body[:200])
            log["ga4"].extend(parse_collect(r.request))
            return r.fulfill(status=204, body="")  # «успех» без отправки: иначе Google Tag повторяет оборванные запросы
        if host.endswith("supabase.co"):  # тело записи запоминаем и показываем в отчёте; в Supabase ничего не уходит
            log["sb"].append((r.request.method, u.split("?")[0], body))
            return r.fulfill(status=201, headers={"access-control-allow-origin": "*", "access-control-allow-headers": "*"}, body="")
        if host.endswith("googletagmanager.com"):
            if parts.path not in GTM_JS_PATHS:
                log["faked"][host + parts.path] += 1
                return fake_reply(r)
            if env and parts.path == "/gtm.js" and f"id={gtm_id}" in u:
                return r.continue_(url=f"{u}&gtm_preview=env-{env[0]}&gtm_auth={env[1]}&gtm_cookies_win=x")
            return r.continue_()
        if FAKE_HOSTS.search(host):
            log["faked"][host + parts.path] += 1
            return fake_reply(r)
        if any(k in host for k in allowed):
            return r.continue_()
        log["aborted"][host] += 1
        return r.abort()
    return route


def new_log():
    return {"ga4": [], "sb": [], "ads": [], "faked": Counter(), "aborted": Counter()}


def conversions(hits, label):
    """Число конверсий по метке: один клик может дать запросы на несколько адресов, берём максимум по одному адресу."""
    per = Counter(h["endpoint"] for h in hits if h["label"] == label)
    return max(per.values()) if per else 0


def age_text(v):
    """Значение localStorage: метки времени (13 цифр) показываем как «сколько секунд назад»."""
    if v is None:
        return "нет"
    now = time.time() * 1000
    return re.sub(r"\d{13}", lambda m: f"[{(now - int(m.group())) / 1000:.0f} с назад]", v)[:120]


def set_consent(pg, grant):
    if grant == ["none"]:
        return
    state = {k: ("granted" if k in grant else "denied")
             for k in ("ad_storage", "ad_user_data", "ad_personalization", "analytics_storage")}
    pg.evaluate("window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments)};gtag('consent','update'," + repr(state) + ")")


def load_page(pg, a, reload=False):
    if reload:
        pg.reload(wait_until="domcontentloaded", timeout=60000)
    else:
        pg.goto(a.url, wait_until="domcontentloaded", timeout=60000)
    t0 = time.monotonic()
    pg.wait_for_timeout(1500)
    set_consent(pg, a.grant)
    return t0


def timed_clicks(pg, a, name, log, expect):
    """Сценарий --click-at. Возвращает список несовпадений с ожиданием."""
    bad, n_click, seen = [], 0, 0
    t0 = load_page(pg, a)
    for step in a.click_at:
        if step == "reload":
            print("  -- перезагрузка страницы")
            t0 = load_page(pg, a, reload=True)
            continue
        if step.startswith("js:"):
            res = pg.evaluate(step[3:])
            print(f"  -- JS: {step[3:][:150]}" + (f" -> {str(res)[:200]}" if res is not None else ""))
            continue
        pg.wait_for_timeout(max(0, int((t0 + float(step) - time.monotonic()) * 1000)))
        stray = log["ads"][seen:]
        for lab in expect:
            if conversions(stray, lab):
                bad.append(f"{name}: запрос с меткой {lab} вне окна клика (перед кликом {n_click + 1})")
        before = len(log["ads"])
        loc = pg.locator(a.click_selector + " >> visible=true")
        found = loc.count()
        at = time.monotonic() - t0
        try:
            el = loc.first
            el.scroll_into_view_if_needed(timeout=4000)
            at = time.monotonic() - t0
            (el.tap if name == "mobile" else el.click)(timeout=4000, no_wait_after=True)
            how = "tap" if name == "mobile" else "клик"
        except Exception as e:
            try:
                pg.locator(a.click_selector).first.dispatch_event("click")
                how = "программный клик (" + str(e).splitlines()[0][:60] + ")"
            except Exception as e2:
                how = "НЕ кликнулось (" + str(e2).splitlines()[0][:60] + ")"
                bad.append(f"{name}: клик {n_click + 1} не выполнен")
        pg.wait_for_timeout(int(a.settle * 1000))
        got = log["ads"][before:]
        seen = len(log["ads"])
        marks = []
        for lab, exp in expect.items():
            c = conversions(got, lab)
            if exp is None:
                marks.append(f"{lab}={c}")
                continue
            ok = c == exp[n_click]
            marks.append(f"{lab}={c} (ждали {exp[n_click]}{'' if ok else ' - НЕ СОВПАЛО'})")
            if not ok:
                bad.append(f"{name}: клик {n_click + 1} (+{at:.0f} с), метка {lab}: {c} вместо {exp[n_click]}")
        n_click += 1
        print(f"  клик {n_click} на +{at:.1f} с от загрузки, {how}, видимых элементов {found}: " + "; ".join(marks))
        for h in got:
            print(f"      {h['label']}: {h['method']} {h['type']} {h['endpoint']} random={h['random']} fst={h['fst']} gcs={h['gcs']}")
        for key in a.watch_storage:
            print(f"      localStorage {key}: {age_text(pg.evaluate('k=>localStorage.getItem(k)', key))}")
        for ev in a.watch_event:
            c = pg.evaluate("n=>(window.dataLayer||[]).filter(x=>x&&x.event===n).length", ev)
            print(f"      dataLayer {ev} на этой загрузке: {c}")
    pg.wait_for_timeout(3000)
    for lab in expect:
        if conversions(log["ads"][seen:], lab):
            bad.append(f"{name}: запрос с меткой {lab} пришёл после окна последнего клика")
    return bad


def call(s, method, path, **kw):
    r = s.request(method, BASE + path, **kw)
    if r.status_code not in (200, 201, 204):
        raise SystemExit(f"GTM API {method} {path}: {r.status_code} {r.text[:400]}")
    return r.json() if r.text else {}


def parse_collect(request):
    """Все события из одного запроса /g/collect (одно в URL, остальные — строками тела)."""
    base = dict(parse_qsl(urlsplit(request.url).query))
    out = []
    body = request.post_data or ""
    lines = [l for l in body.splitlines() if l.strip()]
    if lines:
        for l in lines:
            d = dict(base); d.update(dict(parse_qsl(l))); out.append(d)
    else:
        out.append(base)
    return out


def run_steps(pg, clicks, evals):
    """Доп. сценарий (2026-10-24, Landver): клики по CSS-селекторам по порядку (квиз: один и тот же селектор несколько раз) и JS-вставки."""
    for sel in clicks:
        try:
            loc = pg.locator(sel).first
            loc.scroll_into_view_if_needed(timeout=4000)
            pg.wait_for_timeout(300)
            loc.click(timeout=4000, no_wait_after=True)
        except Exception as e:
            print(f"      клик не удался: {sel} ({str(e).splitlines()[0][:60]})")
        pg.wait_for_timeout(700)
    for js in evals:
        try:
            res = pg.evaluate(js)
            if res is not None:
                print("      JS ->", str(res)[:600])
        except Exception as e:
            print(f"      JS не выполнился: {js[:50]} ({str(e).splitlines()[0][:70]})")
        pg.wait_for_timeout(1200)


def run_scenario(pg, grant, wait_s):
    gtag = "window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments)}"
    if grant != ["none"]:
        state = {k: ("granted" if k in grant else "denied")
                 for k in ("ad_storage", "ad_user_data", "ad_personalization", "analytics_storage")}
        pg.evaluate(gtag + f";gtag('consent','update',{state!r})".replace("'granted'", "'granted'"))
    pg.wait_for_timeout(1500)
    height = pg.evaluate("document.documentElement.scrollHeight")
    vh = pg.evaluate("window.innerHeight")
    y = 0
    while y < height:
        pg.mouse.wheel(0, vh * 0.6)
        pg.wait_for_timeout(1700)
        y += vh * 0.6
    for k in range(max(1, wait_s // 3)):  # держим «активность» (движение мыши), чтобы таймеры активного времени шли
        pg.mouse.move(200 + (k % 5) * 40, 300 + (k % 3) * 30)
        pg.wait_for_timeout(3000)
    n = pg.evaluate("document.querySelectorAll('a[href^=\"tel:\"]').length")
    clicked = 0
    pg.wait_for_timeout(2500)
    return n, clicked


def tel_places(ctx, url, gtm_url_handler, grant, hits, prevent=True):
    """Каждую ссылку tel: проверяем на отдельной загрузке страницы (click_tel срабатывает раз за загрузку)."""
    res = []
    probe = ctx.new_page()
    probe.goto(url, wait_until="domcontentloaded", timeout=60000)
    probe.wait_for_timeout(3000)
    n = probe.evaluate("document.querySelectorAll('a[href^=\"tel:\"]').length")
    probe.close()
    for i in range(n):
        pg = ctx.new_page()
        before = len(hits)
        pg.goto(url, wait_until="domcontentloaded", timeout=60000)
        pg.wait_for_timeout(3000)
        if grant != ["none"]:
            state = {k: ("granted" if k in grant else "denied")
                     for k in ("ad_storage", "ad_user_data", "ad_personalization", "analytics_storage")}
            pg.evaluate("window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments)};gtag('consent','update'," + repr(state) + ")")
        pg.wait_for_timeout(1200 + int(os.environ.get("PRECLICK_MS", "0")))  # PRECLICK_MS — выдержка перед кликом (чтобы раньше ушли time_*/stay_*)
        if prevent:  # у триггера GTM «клик по ссылке» отменённый клик может не засчитываться, тогда --no-prevent
            pg.evaluate("document.addEventListener('click',e=>{const a=e.target.closest&&e.target.closest('a[href^=\"tel:\"]');if(a)e.preventDefault()},true)")
        desc = pg.evaluate("""(i)=>{const a=document.querySelectorAll('a[href^="tel:"]')[i];const r=a.closest('[id^=rec]');const el=a.closest('.tn-elem');
            const b=a.getBoundingClientRect();return (r?r.id:'?')+' / elem '+(el?el.getAttribute('data-elem-id'):'-')+' / '+Math.round(b.width)+'x'+Math.round(b.height)}""", i)
        try:
            loc = pg.locator('a[href^="tel:"]').nth(i)
            loc.scroll_into_view_if_needed(timeout=3000)
            pg.wait_for_timeout(500)
            loc.click(timeout=3000, no_wait_after=True)
            status = "клик"
        except Exception as e:
            try:  # перекрыто баннером/скрыто — шлём событие клика прямо в элемент (проверяет правила GTM, не геометрию)
                pg.locator('a[href^="tel:"]').nth(i).dispatch_event("click")
                status = "программный клик (элемент перекрыт: " + str(e).splitlines()[0][:40] + ")"
            except Exception as e2:
                status = "не кликнулось (" + str(e2).splitlines()[0][:50] + ")"
        pg.wait_for_timeout(2500)
        got = [h.get("ep.click_place", "<пусто>") for h in hits[before:] if h.get("en") == "click_tel"]
        if len(got) > 1:
            for h in hits[before:]:
                if h.get("en") == "click_tel":
                    print("      сырое событие:", {k: v for k, v in h.items() if k in ("en", "ep.click_place", "_et", "_s", "sid", "sct", "dl", "tid", "_p", "gcs", "gcd", "ec_seq")})
        res.append((i, desc, status, got))
        pg.close()
    return res


def main():
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", line_buffering=True)
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", required=True)
    ap.add_argument("--container", required=True)
    ap.add_argument("--version", required=True, help="номер версии или live (контроль без создания среды)")
    ap.add_argument("--url", required=True)
    ap.add_argument("--gtm-id", default=None, help="публичный id контейнера GTM-XXXX (по умолчанию из API)")
    ap.add_argument("--grant", nargs="+", default=["analytics_storage"], help="типы согласия или none")
    ap.add_argument("--events", nargs="*", default=[], help="показывать только эти события")
    ap.add_argument("--push-event", default=None, help="после сценария отправить в dataLayer это событие (например submit_form: проверка тегов формы; форма не отправляется, Supabase заблокирован)")
    ap.add_argument("--click", nargs="*", default=[], help="CSS-селекторы, по которым кликнуть по порядку после прокрутки (квиз: повторить селектор опции 5 раз)")
    ap.add_argument("--eval", nargs="*", default=[], dest="evals", help="JS-строки, выполнить после кликов (например открыть окно формы: location.hash='#accident-case-review')")
    ap.add_argument("--no-prevent", action="store_true", help="не отменять переход по tel: при клике (нужно, если click_tel — триггер «клик по ссылке», как у Landver)")
    ap.add_argument("--no-tel-places", action="store_true", help="не проверять места номера по одной загрузке на ссылку (долго; для Landver клики по номерам проверяются через --click)")
    ap.add_argument("--no-mobile", action="store_true")
    ap.add_argument("--wait", type=int, default=8)
    ap.add_argument("--keep-env", action="store_true")
    ap.add_argument("--click-at", nargs="+", default=[], help="сценарий: секунды от загрузки (клик), reload, js:<код>; заменяет прокрутку и обход номеров")
    ap.add_argument("--click-selector", default='a[href^="tel:"]', help="что кликать в --click-at (первый видимый)")
    ap.add_argument("--expect-ads-label", nargs="+", default=[], help="метки конверсий Ads: МЕТКА или МЕТКА=0,1,0 (ожидание на каждый клик)")
    ap.add_argument("--watch-storage", nargs="*", default=[], help="ключи localStorage, печатать после каждого клика")
    ap.add_argument("--watch-event", nargs="*", default=[], help="события dataLayer, печатать их число после каждого клика")
    ap.add_argument("--settle", type=float, default=4, help="секунд ждать запросы после клика")
    a = ap.parse_args()
    expect = {}
    for item in a.expect_ads_label:
        lab, _, seq = item.partition("=")
        expect[lab] = [int(x) for x in seq.split(",")] if seq else None
    clicks_n = sum(1 for x in a.click_at if x != "reload" and not x.startswith("js:"))
    for x in a.click_at:
        if x != "reload" and not x.startswith("js:"):
            float(x)
    if expect and not a.click_at:
        ap.error("--expect-ads-label работает вместе с --click-at")
    for lab, seq in expect.items():
        if seq is not None and len(seq) != clicks_n:
            ap.error(f"у метки {lab} чисел {len(seq)}, а кликов в --click-at {clicks_n}")
    s = AuthorizedSession(service_account.Credentials.from_service_account_file(str(KEY), scopes=SCOPES))
    cont = f"accounts/{a.account}/containers/{a.container}"
    gtm_id = a.gtm_id or call(s, "GET", cont)["publicId"]
    live_id = call(s, "GET", cont + "/versions:live")["containerVersionId"]
    env, env_id = None, None
    if a.version == "live":
        print(f"живая версия {live_id}, среда не создаётся; контейнер {gtm_id}; согласие: {a.grant}")
    else:
        made = call(s, "POST", cont + "/environments", json={
            "accountId": a.account, "containerId": a.container,
            "name": f"claude-test-v{a.version}", "type": "user", "containerVersionId": a.version,
            "description": "временная среда для проверки в браузере, удаляется скриптом"})
        env_id = made["environmentId"]
        env = (env_id, made["authorizationCode"])
        print(f"среда {made['name']} id {env_id} на версии {a.version}; живая версия {live_id}; контейнер {gtm_id}; согласие: {a.grant}")
    want_version = live_id if a.version == "live" else a.version
    allowed = ALLOWED + (urlparse(a.url).hostname,)
    # DNS браузера закрыт для всего вне списка: даже запрос мимо перехвата наружу не уйдёт
    rules = "MAP * ~NOTFOUND, " + ", ".join(f"EXCLUDE *{k}*" for k in allowed)
    bad = []
    try:
        with sync_playwright() as p:
            br = p.chromium.launch(args=[f"--host-resolver-rules={rules}"])
            for name, kw in (("desktop", dict(viewport={"width": 1440, "height": 900})),
                             ("mobile", dict(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True))):
                if name == "mobile" and a.no_mobile:
                    continue
                ctx = br.new_context(locale="pl-PL", service_workers="block", **kw)
                pg = ctx.new_page()
                log = new_log()
                hits, sb_hits = log["ga4"], log["sb"]
                errors, served = [], []
                pg.on("pageerror", lambda e: errors.append("исключение: " + str(e)[:200]))
                pg.on("console", lambda m: errors.append("console: " + m.text[:200]) if m.type == "error" and "Failed to load resource" not in m.text else None)

                def on_response(resp):
                    if "googletagmanager.com/gtm.js" in resp.url and f"id={gtm_id}" in resp.url:
                        try:
                            m = re.search(r'"version"\s*:\s*"(\d+)"', resp.text())
                            served.append(m.group(1) if m else "?")
                        except Exception:
                            served.append("?")
                pg.on("response", on_response)
                ctx.route("**/*", make_route(gtm_id, env, allowed, list(expect), log))
                if a.click_at:
                    print(f"\n=== {name}")
                    bad += timed_clicks(pg, a, name, log, expect)
                    print(f"  отдана версия контейнера (из gtm.js): {sorted(set(served)) or 'gtm.js не загружался'}, ждали {want_version}")
                    if set(served) != {want_version}:
                        bad.append(f"{name}: версия контейнера в браузере {sorted(set(served))}, ждали {want_version}")
                    for lab in expect:
                        mine = [h for h in log["ads"] if h["label"] == lab]
                        print(f"  метка {lab}: всего запросов {len(mine)}, адреса: {dict(Counter(h['endpoint'] for h in mine)) or '-'}")
                    print(f"  события GA4 перехвачены: {dict(Counter(h.get('en', '?') for h in hits))}")
                    print(f"  запросов в Supabase перехвачено (не отправлены): {len(sb_hits)}: {dict(Counter(m + ' ' + su.rsplit('/', 1)[-1] for m, su, _ in sb_hits))}")
                    print(f"  отвечено самими (адрес: раз): {dict(log['faked'])}")
                    print(f"  оборваны (хост: раз): {dict(log['aborted'])}")
                    print(f"  ошибки JS на странице: {len(errors)}")
                    for e, c in Counter(re.sub(r"gtm_auth=[^&\s]+", "gtm_auth=***", x) for x in errors).items():
                        print(f"      {e} x{c}")
                    ctx.close()
                    continue
                pg.goto(a.url, wait_until="domcontentloaded", timeout=60000)
                pg.wait_for_timeout(3000)
                n, clicked = run_scenario(pg, a.grant, a.wait)
                if a.click or a.evals:
                    run_steps(pg, a.click, a.evals)
                    pg.wait_for_timeout(2500)
                if a.push_event:
                    pg.evaluate("window.dataLayer.push({event:%r})" % a.push_event)
                    pg.wait_for_timeout(3000)
                print(f"\n=== {name}: ссылок tel: {n}, кликов {clicked}; запросов GA4 перехвачено событий: {len(hits)}")
                cnt, params = Counter(), defaultdict(Counter)
                for h in hits:
                    en = h.get("en", "?")
                    if a.events and en not in a.events:
                        continue
                    cnt[en] += 1
                    for k, v in h.items():
                        if k.startswith(("ep.", "epn.")):
                            params[en][f"{k.split('.', 1)[1]}={v}"] += 1
                for en, c in cnt.most_common():
                    print(f"  {en}: {c}")
                    for pv, pc in sorted(params[en].items()):
                        print(f"      {pv} ×{pc}")
                print(f"  запросов в Supabase перехвачено (не отправлены): {len(sb_hits)}")
                for m, su, body in sb_hits:
                    print(f"      {m} {su} {body[:900]}")
                print(f"  места номера ({name}), по одной загрузке на ссылку:")
                for i, desc, status, got in ([] if a.no_tel_places else tel_places(ctx, a.url, None, a.grant, hits, not a.no_prevent)):
                    print(f"    #{i} {desc}: {status} -> click_place {got or 'событие не ушло'}")
                ctx.close()
            br.close()
    finally:
        if env_id and not a.keep_env:
            call(s, "DELETE", f"{cont}/environments/{env_id}")
            print(f"\nсреда {env_id} удалена")
    if expect or a.click_at:
        print("\nИТОГ: " + ("все ожидания совпали" if not bad else f"расхождений {len(bad)}"))
        for b in bad:
            print("  -", b)
        if bad:
            sys.exit(1)


if __name__ == "__main__":
    main()
