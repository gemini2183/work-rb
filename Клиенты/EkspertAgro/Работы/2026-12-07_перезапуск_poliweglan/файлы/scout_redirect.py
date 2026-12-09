# -*- coding: utf-8 -*-
"""Только чтение: сохраняются ли метки при переходе по адресам ценового ассета (смена адреса на стороне сайта)."""
import re

from playwright.sync_api import sync_playwright

BLOCK = re.compile(r"googletagmanager|google-analytics|googleadservices|doubleclick|facebook|mc\.yandex|ringostat|supabase")
Q = "?utm_source=google&utm_medium=cpc&utm_campaign=test&gclid=TEST"
URLS = [
    "https://ekspertagro.pl/szklarni/tproduct/1500649011-759704932172-szklarnia-ekspert-tunel-2020-3x2m-z-poli",
    "https://ekspertagro.pl/szklarni/tproduct/1500649011-616744282622-szklarnia-ekspert-tunel-4020-3x4m-z-poli",
]
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(**p.devices["iPhone 13"], locale="pl-PL")
    ctx.route("**/*", lambda r: r.abort() if BLOCK.search(r.request.url) else r.continue_())
    for u in URLS:
        pg = ctx.new_page()
        resp = pg.goto(u + Q, wait_until="load", timeout=90000)
        pg.wait_for_timeout(4000)
        print(resp.status, "->", pg.url)
        pg.close()
    b.close()
