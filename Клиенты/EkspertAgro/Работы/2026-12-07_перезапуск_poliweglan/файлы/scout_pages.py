# -*- coding: utf-8 -*-
"""Только чтение: полный текст посадочных, наличие якорей #bs1-#bs6, коды ответа. Аналитика и подмена номера заблокированы."""
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
BASE = "https://ekspertagro.pl"
URLS = {
    "main": "/",
    "wysylka": "/wysylka-i-platnosc",
    "kontakt": "/kontakt",
    "szklarni": "/szklarni",
    "p3x2": "/szklarni/tproduct/1500649011-759704932172-szklarnia-ekspert-tunel-2020-3x2m-z-poli",
    "p3x4": "/szklarni/tproduct/1500649011-616744282622-szklarnia-ekspert-tunel-4020-3x4m-z-poli",
    "p3x6": "/szklarni/tproduct/1500649011-611456390152-szklarnia-ekspert-tunel-4020-3x6m-z-poli",
    "p3x8": "/szklarni/tproduct/1500649011-917018440262-szklarnia-ekspert-tunel-4020-3x8m-z-poli",
}
BLOCK = re.compile(r"googletagmanager|google-analytics|googleadservices|doubleclick|facebook|mc\.yandex|ringostat|clarity\.ms|supabase")
JS_ANCHORS = """() => ['bs1','bs2','bs3','bs4','bs5','bs6','promo','order'].map(n => {
  const el = document.querySelector('a[name="'+n+'"], [id="'+n+'"]');
  if (!el) return {anchor:n, found:false};
  const rec = el.closest('.t-rec') || el;
  let next = rec, text = '';
  for (let i=0;i<4 && next && text.length<500;i++){ text += ' ' + (next.innerText||''); next = next.nextElementSibling; }
  return {anchor:n, found:true, tag:el.tagName, rec: rec.id, y: Math.round(rec.getBoundingClientRect().top + window.scrollY), after: text.replace(/\\s+/g,' ').trim().slice(0,500)};
})"""


def route(r):
    if BLOCK.search(r.request.url):
        return r.abort()
    return r.continue_()


summary = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1366, "height": 850}, locale="pl-PL")
    ctx.route("**/*", route)
    for key, path in URLS.items():
        page = ctx.new_page()
        resp = page.goto(BASE + path, wait_until="load", timeout=90000)
        page.wait_for_timeout(3500)
        code = resp.status if resp else None
        if code == 410:
            print("410, стоп")
            break
        for _ in range(30):
            page.mouse.wheel(0, 900)
            page.wait_for_timeout(120)
        text = page.evaluate("() => document.body.innerText")
        full = page.evaluate("() => document.body.textContent.replace(/\\n\\s*\\n+/g,'\\n')")
        (out / f"{key}_2026-12-07.txt").write_text(f"URL: {BASE+path}\nHTTP: {code}\nTITLE: {page.title()}\n\n{text}", encoding="utf-8")
        summary[key] = {"url": page.url, "http": code, "title": page.title(), "chars": len(text)}
        if key == "main":
            summary["anchors"] = page.evaluate(JS_ANCHORS)
            summary["meta"] = page.evaluate("() => (document.querySelector('meta[name=description]')||{}).content")
            hidden = page.evaluate("""() => { const c = document.body.cloneNode(true); c.querySelectorAll('script,style,noscript').forEach(e=>e.remove());
              return c.textContent.replace(/[ \\t]+/g,' ').replace(/\\n\\s*\\n+/g,'\\n'); }""")
            (out / "main_textcontent_incl_hidden_2026-12-07.txt").write_text(hidden, encoding="utf-8")
        page.close()
    ctx.close()
    # мобильный первый экран и переход по якорям
    m = b.new_context(**p.devices["iPhone 13"], locale="pl-PL")
    m.route("**/*", route)
    page = m.new_page()
    page.goto(BASE + "/", wait_until="load", timeout=90000)
    page.wait_for_timeout(3500)
    page.screenshot(path=str(out / "main_mobile_first_screen.png"))
    summary["mobile_anchor_scroll"] = []
    for n in range(1, 7):
        pg = m.new_page()
        pg.goto(f"{BASE}/?utm_source=google#bs{n}", wait_until="load", timeout=90000)
        pg.wait_for_timeout(4000)
        summary["mobile_anchor_scroll"].append({"anchor": f"bs{n}", "scrollY": pg.evaluate("() => Math.round(window.scrollY)")})
        pg.close()
    m.close()
    b.close()
(out / "pages_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False, indent=1))
