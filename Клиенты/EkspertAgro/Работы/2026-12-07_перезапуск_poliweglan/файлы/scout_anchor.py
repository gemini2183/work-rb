# -*- coding: utf-8 -*-
"""Только чтение: якоря #bsN при загруженном GTM (сбор аналитики заблокирован); промежуточные тексты баннера."""
import json
import re

from playwright.sync_api import sync_playwright

BLOCK = re.compile(r"google-analytics\.com|/g/collect|googleadservices|doubleclick|facebook|mc\.yandex|supabase|/pagead/")
JS = """() => ({
 named: Array.from(document.querySelectorAll('a[name]')).map(a=>a.getAttribute('name')),
 bs: [1,2,3,4,5,6].map(n => !!document.querySelector('a[name="bs'+n+'"], [id="bs'+n+'"]')),
 dataAnchor: Array.from(document.querySelectorAll('[data-anchor],[data-record-type="215"] a, [data-record-type="173"]')).map(e=>e.getAttribute('data-anchor')||e.getAttribute('name')||e.id).slice(0,40)
})"""


def route(r):
    return r.abort() if BLOCK.search(r.request.url) else r.continue_()


with sync_playwright() as p:
    b = p.chromium.launch()
    for label, opts in (("desktop", {"viewport": {"width": 1366, "height": 850}}), ("mobile", dict(p.devices["iPhone 13"]))):
        ctx = b.new_context(locale="pl-PL", **opts)
        ctx.route("**/*", route)
        pg = ctx.new_page()
        pg.goto("https://ekspertagro.pl/", wait_until="load", timeout=90000)
        pg.wait_for_timeout(6000)
        for _ in range(25):
            pg.mouse.wheel(0, 900)
            pg.wait_for_timeout(120)
        print(label, json.dumps(pg.evaluate(JS), ensure_ascii=False))
        for n in (1, 2, 4, 6):
            q = ctx.new_page()
            q.goto(f"https://ekspertagro.pl/#bs{n}", wait_until="load", timeout=90000)
            q.wait_for_timeout(6000)
            print(label, f"#bs{n} scrollY", q.evaluate("() => Math.round(window.scrollY)"))
            q.close()
        ctx.close()
    b.close()
