#!/usr/bin/env python
# coding: utf-8
"""Тест тегов нажатия на `tel:` и памяти gclid на версии контейнера GTM ДО публикации (2026-11-12; общий режим тега - 2026-12-02,
память gclid - 2026-12-03).
В Supabase и аналитику ничего не уходит; в GTM создаётся и удаляется временная среда (это ЗАПИСЬ в GTM, поэтому только с --execute).

Как: временная среда GTM на указанной версии, Playwright с мобильным экраном открывает сайт по ссылке с тестовым gclid, ждёт подмену номера
Ringostat, нажимает на ссылку `tel:`. Запросы GA/Ads/Facebook/Яндекс/Clarity перехватываются (204), все запросы в Supabase перехватываются (201),
строки таблицы нажатий печатаются, Ringostat и сайт идут как обычно (иначе не будет cookie `rngst` и подмены).
Сценарии: single (заход с gclid, нажатие); double (два нажатия через 3 с - две разные строки); second_page (только память gclid: заход
с gclid, переход на страницу без параметров в той же вкладке, нажатие - в строке тот же gclid и mark_source rb_gclid); no_utm (заход
без меток, нажатие; записи gclid в браузере нет); no_tap (заход с gclid без нажатия - записей нет). Баннер согласия тест не нажимает,
значение consent печатается в строках. Каждый сценарий - чистый браузерный профиль.

Две схемы строки (по профилю клиента):
  ea       прежний тег EkspertAgro (`ts_ms`, ...), таблица expertagro_tel_clicks;
  generic  тег общего режима gtm_tel_click_tag.py --table (`click_ts` ISO, phone_norm, click_type, device_class, user_agent, ...), ProfiMet.

Режимы:
  без --execute и --selftest   печатает план (профиль, адреса, сценарии, что будет создано в GTM); сети нет, ничего не меняется;
  --selftest                   без сети: тела обоих тегов общего режима выполняются в node с подставными window/document/localStorage/fetch
                               (заходы идут по порядку на общем хранилище), строки проверяются тем же кодом, что и в боевом тесте
                               (и проверяется, что испорченная строка не проходит);
  --execute                    тест: временная среда на --version, прогон сценариев, удаление среды. НЕ публикует.

    PYTHONUTF8=1 python gtm_tel_click_test.py --client ProfiMet --selftest
    PYTHONUTF8=1 python gtm_tel_click_test.py --client ProfiMet --version <N>            # план
    PYTHONUTF8=1 python gtm_tel_click_test.py --client ProfiMet --version <N> --execute  # тест (после «да»)
Другой клиент: --account --container --table --url (схема generic). Тег собран с другими параметрами - --gclid-key, --no-gclid-memory,
--attrib-days (в --selftest). Вторая страница по умолчанию - --url без параметров, другая - --second-url (тот же поддомен:
localStorage общий только внутри одного адреса сайта).
"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlparse

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

from gtm_tel_click_tag import (CLIENTS, GCLID_KEY, GEN_COLS, NEED_COLS, gen_html, gen_memory_html, node_selftest, script_body,
                               selftest_cases)

KEY = Path(__file__).resolve().parent / "secrets" / "rb_cloud_service.json"
BASE = "https://tagmanager.googleapis.com/tagmanager/v2/"
SCOPES = ["https://www.googleapis.com/auth/tagmanager.edit.containers",
          "https://www.googleapis.com/auth/tagmanager.edit.containerversions",
          "https://www.googleapis.com/auth/tagmanager.publish"]
EA_QUERY = ("utm_source=google&utm_medium=cpc&utm_campaign=shop_pmax&utm_content=rb_cid_24230255260_%7Cgid_%7Caid_%7Cpos_%7Cdev_m"
            "%7Cplc_youtube.com%7Cregion_id_1011430%7Ctargetid_%7Cgclid_TESTTELCLICK_AbC123&gclid=TESTTELCLICK_AbC123")
TEST_QUERY = "utm_source=google&utm_medium=cpc&utm_campaign=test&utm_content=TESTTELCLICK&gclid=TESTTELCLICK_AbC123"
PROFILES = {   # gclid_key: ключ памяти gclid (пустая строка - у тега профиля памяти нет)
    "EkspertAgro": dict(account=CLIENTS["EkspertAgro"]["account"], container=CLIENTS["EkspertAgro"]["container"],
                        table=CLIENTS["EkspertAgro"]["table"], url="https://ekspertagro.pl", schema="ea", query=EA_QUERY, locale="pl-PL",
                        gclid_key=""),
    "ProfiMet": dict(account="6003760261", container="44158621", table="profimet_tel_clicks", url="https://mocnaszklarnia.pl",
                     schema="generic", query=TEST_QUERY, locale="pl-PL", click_type="tel_link", gclid_key=GCLID_KEY),
}
SCENARIOS = ["single", "double", "second_page", "no_utm", "no_tap"]
READ_STORE_JS = "(k)=>{try{return localStorage.getItem(k)}catch(e){return null}}"
BLOCK_ADS = ("googleadservices", "/pagead/", "doubleclick")
BLOCK_OTHER = ("/g/collect", "google-analytics", "facebook", "fbevents", "mc.yandex", "clarity.ms")
COOKIE_JS = "(()=>{const m=document.cookie.match(/(?:^|; )rngst=([^;]*)/);if(!m)return null;try{return JSON.parse(decodeURIComponent(m[1])).clientId}catch(e){return 'ERR'}})()"
TEL_JS = "Array.from(document.querySelectorAll('a[href^=\"tel:\"]')).map(a=>({href:a.getAttribute('href'),text:(a.textContent||'').trim().slice(0,40),vis:!!(a.offsetWidth||a.offsetHeight)}))"
TAP_JS = """(h)=>{const l=Array.from(document.querySelectorAll('a[href^="tel:"]'));
const a=l.find(x=>x.getAttribute('href')===h&&(x.offsetWidth||x.offsetHeight))||l.find(x=>x.getAttribute('href')===h);
a.addEventListener('click',e=>e.preventDefault(),{once:true}); a.click();}"""


def call(s, method, path, **kw):
    r = s.request(method, BASE + path, **kw)
    if r.status_code not in (200, 201, 204):
        raise SystemExit(f"GTM API {method} {path}: {r.status_code} {r.text[:400]}")
    return r.json() if r.text else {}


def phone_norm(href):
    s = re.sub(r"^[\s\S]*?tel:", "", unquote(href), flags=re.I)
    d = re.sub(r"\D", "", re.split(r"[;?,#]", s)[0])
    return d[-11:]


def check_rows(rows, scen, prof, cookie, href):
    """Проверки строк таблицы нажатий. Возвращает {название: True/False | значение}."""
    expected = {n for n, _ in GEN_COLS} if prof["schema"] == "generic" else set(NEED_COLS)
    out = {
        "строк ожидалось": len(rows) == (2 if scen == "double" else 1),
        "поля строки = колонки таблицы": all(set(r) == expected for r in rows),
        "rngst_client_id = cookie": all(r.get("rngst_client_id") == (cookie or "") for r in rows),
        "cookie rngst есть": bool(cookie),
        "phone_href = показанный номер": all(r.get("phone_href") == href for r in rows),
        "mark_source": [r.get("mark_source") for r in rows],
    }
    if scen == "no_utm":
        out["без меток: click_key пуст"] = all(r.get("click_key") == "" for r in rows)
    else:
        where = "из памяти" if scen == "second_page" else "из адреса"
        out[f"клик {where}: click_key = gclid = тестовый"] = all(
            r.get("click_key") == r.get("gclid") and "TESTTELCLICK" in r.get("click_key", "") for r in rows)
    if scen == "second_page":
        landing = parse_qs(prof["query"])
        out["вторая страница: в page_url нет клика Google"] = all(
            not re.search(r"[?&](gclid|gbraid|wbraid)=", r.get("page_url", "")) for r in rows)
        out["utm захода сохранены (source, campaign)"] = all(
            (r.get("utm_source"), r.get("utm_campaign")) == tuple(landing.get(k, [""])[0] for k in ("utm_source", "utm_campaign"))
            for r in rows)
        out["mark_source = rb_gclid"] = all(r.get("mark_source") == "rb_gclid" for r in rows)
    elif scen in ("single", "double") and prof["schema"] == "generic":
        out["mark_source = url"] = all(r.get("mark_source") == "url" for r in rows)
    if prof["schema"] == "generic":
        out["phone_norm = цифры номера"] = all(r.get("phone_norm") == phone_norm(href) for r in rows)
        out["click_ts - ISO UTC до секунды"] = all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", str(r.get("click_ts", ""))) for r in rows)
        out["повторы различимы (client_id, click_ts, phone_norm)"] = len({(r.get("rngst_client_id"), r.get("click_ts"), r.get("phone_norm"))
                                                                       for r in rows}) == len(rows)
        out["click_type"] = all(r.get("click_type") == prof.get("click_type", "tel_link") for r in rows)
        out["device_class = mobile"] = all(r.get("device_class") == "mobile" for r in rows)
        out["user_agent заполнен"] = all(r.get("user_agent") for r in rows)
        if scen == "no_utm":
            out["без меток: mark_source = none"] = all(r.get("mark_source") == "none" for r in rows)
    else:
        out["ts_ms разные"] = len({r.get("ts_ms") for r in rows}) == len(rows)
    return out


def scenario(br, prof, gtm_id, env_id, code, scen):
    ctx = br.new_context(locale=prof["locale"], viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                         user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
    pg = ctx.new_page()
    taps, other_sb, ads = [], [], []
    table = prof["table"]

    def route(r):
        u = r.request.url
        low = u.lower()
        if "supabase.co" in urlparse(u).netloc:
            if urlparse(u).path.rstrip("/").endswith("/" + table):
                taps.append(r.request.post_data or "")
            elif r.request.method == "POST":
                other_sb.append(urlparse(u).path.rsplit("/", 1)[-1])
            return r.fulfill(status=201, body="")
        if "googletagmanager.com/gtm.js" in u and f"id={gtm_id}" in u:
            return r.continue_(url=f"{u}&gtm_preview=env-{env_id}&gtm_auth={code}&gtm_cookies_win=x")
        if any(k in low for k in BLOCK_ADS):
            ads.append(u[:120])
            return r.fulfill(status=204, body="")
        if any(k in low for k in BLOCK_OTHER):
            return r.fulfill(status=204, body="")
        return r.continue_()

    ctx.route("**/*", route)
    out = {"сценарий": scen}
    qs = prof["query"] if scen != "no_utm" else ""
    pg.goto(f"{prof['url'].rstrip('/')}/{('?' + qs) if qs else ''}", wait_until="domcontentloaded", timeout=60000)
    pg.wait_for_timeout(7000)
    stored = None
    if prof.get("gclid_key"):
        # запись памяти читается сразу после захода; для second_page - уже на второй странице
        if scen == "second_page":
            pg.goto(prof.get("second_url") or f"{prof['url'].rstrip('/')}/", wait_until="domcontentloaded", timeout=60000)
            pg.wait_for_timeout(7000)
            out["вторая страница"] = pg.url[:200]
        stored = pg.evaluate(READ_STORE_JS, prof["gclid_key"])
        out[f"localStorage.{prof['gclid_key']}"] = stored
    cookie = pg.evaluate(COOKIE_JS)
    out["cookie rngst.clientId"] = cookie
    tel = pg.evaluate(TEL_JS)
    out["ссылки tel: на странице (после подмены)"] = tel
    if scen == "no_tap":
        out["записей без нажатия (должно быть 0)"] = len(taps)
    else:
        vis = [t for t in tel if t["vis"]] or tel
        if not vis:
            out["ошибка"] = "на странице нет ссылок tel:"
        else:
            for i in range(2 if scen == "double" else 1):
                ads_before = len(ads)
                try:
                    pg.evaluate(TAP_JS, vis[0]["href"])
                except Exception as e:  # noqa: BLE001
                    out["ошибка нажатия"] = str(e)[:200]
                pg.wait_for_timeout(3000)
                out[f"нажатие {i + 1}: запросов Ads (прежние теги клика по номеру)"] = len(ads) - ads_before
            rows = [json.loads(b) for b in taps]
            out["строк в таблице нажатий"] = len(rows)
            out["строки"] = rows
            out["проверки"] = check_rows(rows, scen, prof, cookie, vis[0]["href"]) if rows else {"строк ожидалось": False}
    if prof.get("gclid_key"):
        out.setdefault("проверки", {}).update(check_memory(stored, scen, prof))
    out["POST в другие таблицы Supabase (перехвачены)"] = sorted(set(other_sb))
    out["записей в *_leads из-за теста (должно быть 0)"] = sum(t.endswith("_leads") for t in other_sb)
    ctx.close()
    return out


def check_memory(stored, scen, prof):
    """Проверка записи тега «память gclid» в браузере после захода (stored - строка localStorage или None)."""
    try:
        rec = json.loads(stored) if stored else None
    except ValueError:
        return {"запись памяти gclid читается": False}
    if scen == "no_utm":
        return {"без меток: записи памяти gclid нет": rec is None}
    return {"память gclid записана (тестовый gclid и время)": bool(rec) and "TESTTELCLICK" in rec.get("gclid", "") and bool(rec.get("_ts"))}


def selftest(prof, attrib_days):
    """Без сети: тела тегов общего режима в node, сценарии генератора и строки через check_rows. Возвращает True, если всё прошло."""
    if prof["schema"] != "generic":
        raise SystemExit("--selftest есть только для тега общего режима (схема generic)")
    node = shutil.which("node")
    if not node:
        raise SystemExit("node не найден: самопроверка невозможна")
    memory = bool(prof.get("gclid_key"))
    a = SimpleNamespace(table=prof["table"], attrib_days=attrib_days, click_type=prof.get("click_type", "tel_link"),
                        only_google_clicks=False, gclid_key=prof.get("gclid_key") or GCLID_KEY, no_gclid_memory=not memory)
    res, err = node_selftest(node, script_body(gen_html(a)), script_body(gen_memory_html(a)), a)
    if err:
        raise SystemExit(err)
    ok = True

    def show(name, v):
        nonlocal ok
        print(f"  {name}: {v if not isinstance(v, bool) else ('да' if v else 'НЕТ')}")
        ok &= v is not False

    print("Сценарии тегов (node, общее хранилище между заходами):")
    for name, v in selftest_cases(res, a):
        show(name, bool(v))
    href = "tel:+48%2022%20123-45-67"
    test = dict(prof, query=TEST_QUERY)   # сухой прогон идёт с тестовыми метками TEST_QUERY
    row = res["url_click"][0]["body"]
    print("Строка single тем же кодом, что в боевом тесте:")
    for name, v in check_rows([row], "single", test, "test-cid", href).items():
        show(name, v)
    bad = check_rows([dict(row, phone_norm="0", rngst_client_id="x")], "single", test, "test-cid", href)
    show("испорченная строка не проходит проверки", not bad["phone_norm = цифры номера"] and not bad["rngst_client_id = cookie"])
    if memory:
        second = res["second_denied"]["rows"][0]
        print("Строка second_page тем же кодом, что в боевом тесте (без согласия):")
        for name, v in check_rows([second], "second_page", test, "test-cid", href).items():
            show(name, v)
        for name, v in check_memory(json.dumps(res["second_denied"]["saved"]), "second_page", test).items():
            show(name, v)
        bad = check_rows([dict(second, mark_source="url", gclid="", click_key="")], "second_page", test, "test-cid", href)
        show("строка без gclid на второй странице не проходит проверки",
             not bad["mark_source = rb_gclid"] and not bad["клик из памяти: click_key = gclid = тестовый"])
    return bool(ok)


def main():
    ap = argparse.ArgumentParser(description="Тест тега нажатия tel: на версии GTM до публикации. Без --execute только план.")
    ap.add_argument("--client", default="EkspertAgro", help="профиль: " + ", ".join(PROFILES) + "; другой - с --account --container --table --url")
    ap.add_argument("--version", help="id версии контейнера (обязателен без --selftest)")
    ap.add_argument("--account")
    ap.add_argument("--container")
    ap.add_argument("--table")
    ap.add_argument("--url")
    ap.add_argument("--query", help="строка запроса для сценариев с кликом (должна содержать gclid=TESTTELCLICK...)")
    ap.add_argument("--scen", nargs="*", choices=SCENARIOS, help="по умолчанию все; second_page - только при памяти gclid")
    ap.add_argument("--gclid-key", help=f"ключ localStorage памяти gclid, с которым собран тег (по умолчанию из профиля, {GCLID_KEY})")
    ap.add_argument("--no-gclid-memory", action="store_true", help="тег собран с --no-gclid-memory: память не проверяется")
    ap.add_argument("--second-url", help="вторая страница для second_page (по умолчанию --url без параметров)")
    ap.add_argument("--attrib-days", type=int, default=30, help="срок сохранённой метки для --selftest, дней")
    ap.add_argument("--selftest", action="store_true", help="проверки без сети (node), только схема generic")
    ap.add_argument("--execute", action="store_true", help="ЗАПИСЬ в GTM: временная среда на --version, тест, удаление среды")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if a.client in PROFILES:
        prof = dict(PROFILES[a.client])
    elif all((a.account, a.container, a.table, a.url)):
        prof = dict(schema="generic", query=TEST_QUERY, locale="pl-PL", click_type="tel_link", gclid_key=GCLID_KEY)
    else:
        ap.error(f"профиля {a.client} нет: задайте --account --container --table --url")
    for k in ("account", "container", "table", "url", "query", "second_url"):
        if getattr(a, k):
            prof[k] = getattr(a, k)
    if a.gclid_key:
        if prof["schema"] != "generic":
            ap.error("--gclid-key: у тега прежней схемы (ea) памяти gclid нет")
        prof["gclid_key"] = a.gclid_key
    if a.no_gclid_memory:
        prof["gclid_key"] = ""
    if a.selftest:
        if a.execute:
            ap.error("--selftest и --execute вместе не используются")
        print(f"Самопроверка без сети: профиль {a.client}, таблица {prof['table']}, схема {prof['schema']}, "
              f"память gclid: {prof.get('gclid_key') or 'нет'}")
        ok = selftest(prof, a.attrib_days)
        print("Самопроверка пройдена." if ok else "Самопроверка НЕ пройдена.")
        raise SystemExit(0 if ok else 1)
    if not a.version:
        ap.error("нужен --version (или --selftest)")
    if a.scen and "second_page" in a.scen and not prof.get("gclid_key"):
        ap.error("сценарий second_page - только для тега с памятью gclid")
    a.scen = a.scen or [s for s in SCENARIOS if s != "second_page" or prof.get("gclid_key")]
    print(f"Профиль {a.client}: контейнер {prof['account']}/{prof['container']}, таблица {prof['table']}, схема {prof['schema']}, "
          f"сайт {prof['url']}, версия {a.version}, память gclid: {prof.get('gclid_key') or 'нет'}, сценарии: {', '.join(a.scen)}")
    if prof.get("gclid_key"):
        print(f"В версии должны быть оба тега (нажатие и память gclid); вторая страница: "
              f"{prof.get('second_url') or prof['url'].rstrip('/') + '/'}")
    if not a.execute:
        print(f"План: было - временной среды нет; станет - среда test-telclick-v{a.version} на версии {a.version}, после прогона удаляется. "
              "Запросы в Supabase и аналитику перехватываются; публикации нет.")
        print("Сети не было, в GTM ничего не изменено (нужен --execute).")
        return

    from playwright.sync_api import sync_playwright
    s = AuthorizedSession(service_account.Credentials.from_service_account_file(str(KEY), scopes=SCOPES))
    cont = f"accounts/{prof['account']}/containers/{prof['container']}"
    gtm_id = call(s, "GET", cont)["publicId"]
    envs = call(s, "GET", cont + "/environments").get("environment", [])
    print(f"Сред в контейнере до теста: {len(envs)}")
    env = call(s, "POST", cont + "/environments", json={
        "accountId": prof["account"], "containerId": prof["container"], "name": f"test-telclick-v{a.version}", "type": "user",
        "containerVersionId": a.version, "description": "временная среда для проверки тега клика по номеру, удаляется скриптом"})
    env_id, code = env["environmentId"], env["authorizationCode"]
    print(f"среда {env['name']} id {env_id} на версии {a.version}; контейнер {gtm_id}")
    failed = []
    try:
        with sync_playwright() as p:
            br = p.chromium.launch()
            for scen in a.scen:
                try:
                    r = scenario(br, prof, gtm_id, env_id, code, scen)
                except Exception as e:  # noqa: BLE001
                    r = {"сценарий": scen, "ошибка": str(e)[:300]}
                print("=" * 70)
                print(json.dumps(r, ensure_ascii=False, indent=1))
                if "ошибка" in r or any(v is False for v in r.get("проверки", {}).values()) or r.get("записей без нажатия (должно быть 0)"):
                    failed.append(scen)
            br.close()
    finally:
        call(s, "DELETE", f"{cont}/environments/{env_id}")
        left = len(call(s, "GET", cont + "/environments").get("environment", []))
        print(f"\nсреда {env_id} удалена; сред в контейнере: было {len(envs)} -> стало {left}")
    print("ИТОГ: " + ("все проверки прошли" if not failed else "не прошли сценарии: " + ", ".join(failed)))


if __name__ == "__main__":
    main()
