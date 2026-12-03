#!/usr/bin/env python
# coding: utf-8
"""Тег GTM на нажатие по ссылке `tel:` -> строка в Supabase. ЗАПИСЬ в черновик GTM (2026-11-12, общий режим 2026-12-02).

ДВА РЕЖИМА.
А) ОБЩИЙ (задан --table), любой клиент и контейнер, 2026-12-02, память gclid 2026-12-03. СТАТУС: черновик, не применялся.
   Создаёт НОВЫЙ триггер (linkClick, Click URL начинается с `tel:`) и ДВА НОВЫХ тега Custom HTML; существующие объекты не правит.
   Тег «нажатие» - на новый триггер. Тег «память gclid» - на All Pages (встроенный триггер 2147479553), без условия согласия:
   если в адресе есть gclid/gbraid/wbraid, кладёт их с utm этого захода и временем в localStorage под СВОИМ ключом (--gclid-key,
   по умолчанию rb_gclid); ничего не отправляет; перезаписывает только новый клик Google; чужой ключ rb_utm не трогает.
   Метка в строке нажатия, по порядку: (а) клик Google или utm_source из адреса текущей страницы -> mark_source url;
   (б) запись под своим ключом не старше --attrib-days -> rb_gclid; (в) localStorage.rb_utm того же срока -> rb_utm; (г) none.
   Значение mark_source `rb_gclid` не зависит от имени ключа. --no-gclid-memory: второй тег не создаётся, шага (б) в первом нет.
   Пишет каждое нажатие: click_ts (ISO, UTC, до секунды), phone_norm (последние до 11 цифр номера из href), phone_href (сырой),
   rngst_client_id, click_key, gclid/gbraid/wbraid, utm_*, page_url, consent (ad_storage), mark_source, click_type, device_class,
   user_agent. Без условия согласия; повтор (rngst_client_id, click_ts, phone_norm) отсекает уникальный индекс (ответ 409).
   Без --execute: пишет в --out-dir план JSON (вместо адреса и ключа маркеры) и SQL таблицы (НЕ выполняет), проверяет план,
   синтаксис JS (node --check) и сухой прогон JS в node без сети (в т.ч. два захода с общим хранилищем); читает живой контейнер
   и схему Supabase (--offline: без чтения).
   С --execute: новая рабочая область, триггер, оба тега, одна версия; НЕ публикует. SQL таблицы выполняет человек.
   Ключ: из живого тега --sb-tag (по умолчанию «Supabase - Leads») или из переменных окружения (--key-source env); в файлы плана и
   в вывод не попадает. Секретный ключ для чтения схемы - из yaml --supabase-config (или переменная GTM_SB_CONFIG).

       PYTHONUTF8=1 python gtm_tel_click_tag.py --account <A> --container <C> --table <таблица> \\
           --tag-name "<имя тега>" --trigger-name "<имя триггера>" --gclid-tag-name "<имя тега памяти>" \\
           --supabase-config <yaml> --ref-table <образец> --out-dir <папка>

Б) ПРЕЖНИЙ (без --table): словарь CLIENTS, EkspertAgro, 2026-11-12; поведение не менялось. Описание ниже.


Зачем: звонки на СТАТИЧЕСКИЕ пулы Ringostat (PMax) приходят без gclid, а `client_id` звонка не равен cookie `rngst` посетителя
(тест ProfiMet 12.11). На телефоне человек нажимает на номер `tel:`, звонок появляется через секунды. Тег записывает КАЖДОЕ нажатие
на `tel:` (время в мс, rngst.clientId, gclid/gbraid/wbraid из адреса или localStorage.rb_utm, utm, страница, номер из href, состояние
согласия) в таблицу Supabase; `tel_click_call_join.py` сопоставляет звонок с нажатием по окну в секунды. Клик по номеру НЕ конверсия:
в Ads идёт только пара «звонок ↔ найденный клик» (отдельный шаг по «да»).

Что делает тег:
  - триггер — существующий «Клики tel» (id 16; click, Click URL содержит `tel:`); сам триггер и тег 17 «GADS - click_num_web» НЕ правятся;
  - без условия согласия (как тег визитов ProfiMet; решение 2026-11-05); состояние ad_storage пишется в `consent`;
  - ничего не сохраняет на устройстве; запись через fetch keepalive (страница может уйти в набор номера);
  - пишет и нажатия без клика Google (gclid пустой): нужны для замера неоднозначности; адрес Supabase и публичный ключ берёт из
    живого тега «Supabase - Leads», ключи в код не пишутся.

Без --execute — только проверка и SQL для таблицы. С --execute: НОВАЯ рабочая область от последней версии, новый тег, версия. НЕ публикует
(публикация — `gtm_publish_version.py` после `gtm_tel_click_test.py` и явного «да» с номером версии).

    PYTHONUTF8=1 python gtm_tel_click_tag.py                # проверка
    PYTHONUTF8=1 python gtm_tel_click_tag.py --execute      # черновик + версия
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import requests
import yaml
from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

import _runlog

KEY = Path(__file__).resolve().parent / "secrets" / "rb_cloud_service.json"
BASE = "https://tagmanager.googleapis.com/tagmanager/v2/"
SCOPES = ["https://www.googleapis.com/auth/tagmanager.edit.containers",
          "https://www.googleapis.com/auth/tagmanager.edit.containerversions"]
CLIENTS = {
    "EkspertAgro": dict(cfg="E:/PythonProjects/RedBird/monitoring scripts/monitoring/config/experagro.yaml",
                        account="6326663960", container="236673117", table="expertagro_tel_clicks",
                        sb_tag="Supabase - Leads", trigger_name="Клики tel", ws="tel-click-tag-2026-11-12"),
}
NEED_COLS = ["ts_ms", "rngst_client_id", "click_key", "gclid", "gbraid", "wbraid", "utm_source", "utm_medium", "utm_campaign",
             "utm_content", "page_url", "phone_href", "consent", "mark_source"]
TAG_NAME = "Клик по номеру - rngst и клик в Supabase"

SQL = """create table public.{t} (
  id bigint generated always as identity primary key,
  created_at timestamptz not null default now(),
  ts_ms bigint not null,
  rngst_client_id text not null default '',
  click_key text not null default '', gclid text not null default '', gbraid text not null default '', wbraid text not null default '',
  utm_source text not null default '', utm_medium text not null default '', utm_campaign text not null default '', utm_content text not null default '',
  page_url text not null default '', phone_href text not null default '', consent text not null default '', mark_source text not null default ''
);
create unique index {t}_uq on public.{t} (rngst_client_id, ts_ms);
alter table public.{t} enable row level security;
create policy "anon insert" on public.{t} for insert to anon with check (true);
-- чтение для anon НЕ открываем; читает скрипт с секретным ключом"""

TAG_HTML = r"""<script>
(function() {
  // Нажатие на tel: -> Supabase (__TABLE__). Ничего не сохраняет на устройстве. Согласие не требуется; его состояние пишется в consent.
  var SB_URL = '__URL__';
  var SB_KEY = '__KEY__';
  var href = '{{Click URL}}';
  function adGranted() {
    try {
      var e = window.google_tag_data.ics.entries.ad_storage;
      var v = (e.update !== undefined) ? e.update : e.default;
      return v === true || v === 'granted';
    } catch (x) { return false; }
  }
  function cid() {
    try {
      var c = document.cookie.match(/(?:^|; )rngst=([^;]*)/);
      if (!c) { return ''; }
      var o = JSON.parse(decodeURIComponent(c[1]));
      return (o && o.clientId) ? String(o.clientId) : '';
    } catch (e) { return ''; }
  }
  var q = new URLSearchParams(window.location.search);
  var src = 'url';
  var m = {
    gclid: q.get('gclid') || '', gbraid: q.get('gbraid') || '', wbraid: q.get('wbraid') || '',
    utm_source: q.get('utm_source') || '', utm_medium: q.get('utm_medium') || '',
    utm_campaign: q.get('utm_campaign') || '', utm_content: q.get('utm_content') || ''
  };
  if (!m.gclid && !m.gbraid && !m.wbraid) {
    try {
      var raw = localStorage.getItem('rb_utm');
      var o = raw ? JSON.parse(raw) : null;
      if (o && o._ts && (Date.now() - o._ts) < 30 * 24 * 3600 * 1000) {
        m.gclid = o.gclid || ''; m.gbraid = o.gbraid || ''; m.wbraid = o.wbraid || '';
        m.utm_source = o.utm_source || ''; m.utm_medium = o.utm_medium || '';
        m.utm_campaign = o.utm_campaign || ''; m.utm_content = o.utm_content || '';
        src = 'rb_utm';
      }
    } catch (e) {}
  }
  var body = JSON.stringify({
    ts_ms: Date.now(),
    rngst_client_id: cid(),
    click_key: m.gclid || m.gbraid || m.wbraid,
    gclid: m.gclid, gbraid: m.gbraid, wbraid: m.wbraid,
    utm_source: m.utm_source, utm_medium: m.utm_medium, utm_campaign: m.utm_campaign, utm_content: m.utm_content,
    page_url: String(window.location.href || '').substring(0, 300),
    phone_href: String(href || '').substring(0, 60),
    consent: adGranted() ? 'granted' : 'denied',
    mark_source: src
  });
  try {
    fetch(SB_URL + '/rest/v1/__TABLE__', {
      method: 'POST', keepalive: true,
      headers: { 'Content-Type': 'application/json', 'apikey': SB_KEY, 'Authorization': 'Bearer ' + SB_KEY, 'Prefer': 'return=minimal' },
      body: body
    }).catch(function() {});
  } catch (e) {}
})();
</script>
"""


def call(s, method, path, **kw):
    r = s.request(method, BASE + path, **kw)
    if r.status_code not in (200, 201):
        raise SystemExit(f"GTM API {method} {path}: {r.status_code} {r.text[:600]}")
    return r.json() if r.text else {}


def param(items, key):
    return next(p["value"] for p in items if p["key"] == key)


# ---------------------------------------------------------------- ОБЩИЙ РЕЖИМ (--table), 2026-12-02

READ_SCOPE = "https://www.googleapis.com/auth/tagmanager.readonly"
PH_URL, PH_KEY = "__SB_URL__", "__SB_KEY__"
ALL_PAGES = "2147479553"   # встроенный триггер All Pages
GCLID_KEY, GCLID_TAG = "rb_gclid", "gclid память"   # значения по умолчанию: ключ localStorage и имя тега памяти
MARK_MAXLEN = 512   # предел длины каждого значения из адреса в записи тега памяти
GEN_COLS = [("click_ts", "timestamptz not null"), ("phone_norm", "text not null default ''"), ("phone_href", "text not null default ''"),
            ("rngst_client_id", "text not null default ''"), ("click_key", "text not null default ''"),
            ("gclid", "text not null default ''"), ("gbraid", "text not null default ''"), ("wbraid", "text not null default ''"),
            ("utm_source", "text not null default ''"), ("utm_medium", "text not null default ''"),
            ("utm_campaign", "text not null default ''"), ("utm_content", "text not null default ''"),
            ("page_url", "text not null default ''"), ("consent", "text not null default ''"),
            ("mark_source", "text not null default ''"), ("click_type", "text not null default ''"),
            ("device_class", "text not null default ''"), ("user_agent", "text not null default ''")]

GEN_HTML = r"""<script>
(function() {
  // Нажатие на tel: -> Supabase (__TABLE__). Ничего не сохраняет на устройстве. Согласие не требуется; его состояние пишется в consent.
  var SB_URL = '__SB_URL__';
  var SB_KEY = '__SB_KEY__';
  var href = String('{{Click URL}}' || '');
  if (href.toLowerCase().indexOf('tel:') === -1) { return; }
  var clickTs = new Date().toISOString().substring(0, 19) + 'Z';

  function phoneDigits(h) {
    var s = h;
    try { s = decodeURIComponent(s); } catch (e) {}
    s = s.replace(/^[\s\S]*?tel:/i, '').split(/[;?,#]/)[0];
    var d = s.replace(/\D/g, '');
    return d.length > 11 ? d.slice(-11) : d;
  }

  function adGranted() {
    try {
      var e = window.google_tag_data.ics.entries.ad_storage;
      var v = (e.update !== undefined) ? e.update : e.default;
      return v === true || v === 'granted';
    } catch (x) { return false; }
  }

  function readClientId() {
    try {
      var c = document.cookie.match(/(?:^|; )rngst=([^;]*)/);
      if (!c) { return ''; }
      var o = JSON.parse(decodeURIComponent(c[1]));
      return (o && o.clientId) ? String(o.clientId) : '';
    } catch (e) { return ''; }
  }

  function deviceClass(ua) {
    if (/iPad|Tablet|Android(?!.*Mobi)/i.test(ua)) { return 'tablet'; }
    if (/Mobi|iPhone|iPod|Android/i.test(ua)) { return 'mobile'; }
    return 'desktop';
  }

  var q = new URLSearchParams(window.location.search);
  var src = 'url';
  var m = {
    gclid: q.get('gclid') || '', gbraid: q.get('gbraid') || '', wbraid: q.get('wbraid') || '',
    utm_source: q.get('utm_source') || '', utm_medium: q.get('utm_medium') || '',
    utm_campaign: q.get('utm_campaign') || '', utm_content: q.get('utm_content') || ''
  };
  // метка из хранилища браузера: запись не старше __DAYS__ дней; нет хранилища или запись битая - false, тег не падает
  function fromStore(key, needClick) {
    try {
      var raw = localStorage.getItem(key);
      var o = raw ? JSON.parse(raw) : null;
      if (!o || !o._ts || !((Date.now() - o._ts) < __DAYS__ * 24 * 3600 * 1000)) { return false; }
      if (needClick && !(o.gclid || o.gbraid || o.wbraid)) { return false; }
      m.gclid = o.gclid || ''; m.gbraid = o.gbraid || ''; m.wbraid = o.wbraid || '';
      m.utm_source = o.utm_source || ''; m.utm_medium = o.utm_medium || '';
      m.utm_campaign = o.utm_campaign || ''; m.utm_content = o.utm_content || '';
      return true;
    } catch (e) { return false; }
  }
  // сохранённую метку берём, только если в адресе нет ни клика Google, ни utm_source: иначе свежий заход (например, с Facebook)
  // получил бы старый клик Google
  if (!m.gclid && !m.gbraid && !m.wbraid && !m.utm_source) {
__SAVED_MARK__
  }
  var click = m.gclid || m.gbraid || m.wbraid;
  __ONLY_CLICKS__
  if (!click && !m.utm_source) { src = 'none'; }
  var ua = String((navigator && navigator.userAgent) || '');

  var body = JSON.stringify({
    click_ts: clickTs,
    phone_norm: phoneDigits(href),
    phone_href: href.substring(0, 100),
    rngst_client_id: readClientId(),
    click_key: click,
    gclid: m.gclid, gbraid: m.gbraid, wbraid: m.wbraid,
    utm_source: m.utm_source, utm_medium: m.utm_medium, utm_campaign: m.utm_campaign, utm_content: m.utm_content,
    page_url: String(window.location.href || '').substring(0, 300),
    consent: adGranted() ? 'granted' : 'denied',
    mark_source: src,
    click_type: '__CLICK_TYPE__',
    device_class: deviceClass(ua),
    user_agent: ua.substring(0, 150)
  });
  try {
    fetch(SB_URL + '/rest/v1/__TABLE__', {
      method: 'POST', keepalive: true,
      headers: { 'Content-Type': 'application/json', 'apikey': SB_KEY, 'Authorization': 'Bearer ' + SB_KEY, 'Prefer': 'return=minimal' },
      body: body
    }).catch(function() {});
  } catch (e) {}
})();
</script>
"""

# куски тела тега нажатия: откуда брать сохранённую метку
SAVED_WITH_MEMORY = """    if (fromStore('__GCLID_KEY__', true)) { src = 'rb_gclid'; }
    else if (fromStore('rb_utm', false)) { src = 'rb_utm'; }"""
SAVED_NO_MEMORY = """    if (fromStore('rb_utm', false)) { src = 'rb_utm'; }"""

# Тег «память gclid» (All Pages): только запись в localStorage своего ключа, без сети и без ключей Supabase.
MEMORY_HTML = r"""<script>
(function() {
  // Клик Google из адреса -> localStorage.__GCLID_KEY__ (с utm этого захода и временем _ts). Без условия согласия.
  // Пишет, только если в адресе есть gclid, gbraid или wbraid, поэтому запись заменяет только новый клик Google.
  // Ничего никуда не отправляет. Читает эту запись тег нажатия на tel:, он же проверяет срок.
  try {
    var q = new URLSearchParams(window.location.search);
    var take = function(n) { return String(q.get(n) || '').substring(0, __MAXLEN__); };
    var o = { gclid: take('gclid'), gbraid: take('gbraid'), wbraid: take('wbraid') };
    if (!o.gclid && !o.gbraid && !o.wbraid) { return; }
    o.utm_source = take('utm_source'); o.utm_medium = take('utm_medium');
    o.utm_campaign = take('utm_campaign'); o.utm_content = take('utm_content');
    o._ts = Date.now();
    localStorage.setItem('__GCLID_KEY__', JSON.stringify(o));
  } catch (e) {}
})();
</script>
"""

# Сухой прогон тел тегов в node: window/document/localStorage/fetch подменены, сети нет.
SELFTEST_JS = r"""
var body = __BODY__;
var mem = __MEM_BODY__;   // тело тега «память gclid»; пустая строка - память выключена
var KEY = '__GCLID_KEY__';
var DAY = 86400000;
function store(init) {
  var d = {};
  Object.keys(init || {}).forEach(function(k) { if (init[k] !== null) { d[k] = init[k]; } });
  return { data: d, getItem: function(k) { return Object.prototype.hasOwnProperty.call(d, k) ? d[k] : null; },
           setItem: function(k, v) { d[k] = String(v); } };
}
var blocked = { getItem: function() { throw new Error('SecurityError'); }, setItem: function() { throw new Error('QuotaExceededError'); } };
// загрузка страницы: как в браузере, сначала All Pages (тег памяти), нажатия - потом
function load(search, ls) {
  if (mem) { new Function('window', 'localStorage', mem)({ location: { search: search, href: 'https://example.test/p' + search } }, ls); }
}
function tap(c, ls) {
  var calls = [];
  var win = { location: { search: c.search, href: 'https://example.test/p' + c.search } };
  if (c.consent) { win.google_tag_data = { ics: { entries: { ad_storage: { default: false, update: c.consent === 'granted' } } } }; }
  var f = function(u, o) { calls.push({ body: JSON.parse(o.body), keepalive: o.keepalive }); return { 'catch': function() {} }; };
  var src = body.replace("'{{Click URL}}'", JSON.stringify(c.href));
  var fn = new Function('window', 'document', 'localStorage', 'navigator', 'fetch', src);
  for (var i = 0; i < c.clicks; i++) { fn(win, { cookie: c.cookie }, ls, { userAgent: c.ua }, f); }
  return calls;
}
function run(c) {
  var ls = store({ rb_utm: c.rb });
  load(c.search, ls);
  return tap(c, ls);
}
var cookie = 'a=1; rngst=' + encodeURIComponent(JSON.stringify({ clientId: 'test-cid' }));
var rbNew = JSON.stringify({ _ts: Date.now() - 3600000, gclid: 'G_rb', utm_campaign: 'test' });
var rbOld = JSON.stringify({ _ts: Date.now() - (__DAYS__ + 1) * DAY, gclid: 'G_old' });
var iphone = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148';
var desk = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)';
var phone = 'tel:+48%2022%20123-45-67';
var landing = '?utm_source=google&utm_medium=cpc&utm_campaign=test&utm_content=TESTTELCLICK&gclid=TESTTELCLICK_mem';
function rec(ageDays, extra) { return JSON.stringify(Object.assign({ _ts: Date.now() - ageDays * DAY }, extra)); }
function only(key, value) { var o = {}; o[key] = value; return o; }
function parsed(v) { try { return v ? JSON.parse(v) : null; } catch (e) { return null; } }
// визит: страницы по порядку на общем хранилище, нажатие на последней
function visit(init, pages, consent) {
  var ls = init === 'blocked' ? blocked : (init === 'absent' ? null : store(init));
  for (var i = 0; i < pages.length; i++) { load(pages[i], ls); }
  var calls = tap({ search: pages[pages.length - 1], href: phone, cookie: cookie, ua: iphone, consent: consent || '', clicks: 1 }, ls);
  var d = (ls && ls.data) || {};
  return { rows: calls.map(function(c) { return c.body; }), keys: Object.keys(d).sort(),
           saved: parsed(d[KEY]), rb: d.rb_utm || null };
}
var prevRec = only(KEY, rec(1, { gclid: 'G_prev', utm_source: 'google', utm_campaign: 'prev' }));
var expired = only(KEY, rec(__DAYS__ + 1, { gclid: 'G_expired' }));
var longValue = new Array(2001).join('a');
console.log(JSON.stringify({
  url_click: run({ search: '?gclid=TESTTELCLICK_url&utm_campaign=test', href: phone, cookie: cookie, rb: rbNew, ua: iphone, consent: 'granted', clicks: 2 }),
  rb_fallback: run({ search: '', href: 'tel:+7 (999) 123-45-67;ext=12', cookie: cookie, rb: rbNew, ua: desk, consent: 'denied', clicks: 1 }),
  rb_expired_no_cookie: run({ search: '', href: 'tel:123456789', cookie: '', rb: rbOld, ua: desk, consent: '', clicks: 1 }),
  broken: run({ search: '', href: 'tel:123456789', cookie: 'rngst=%7Bbad', rb: '{bad', ua: desk, consent: '', clicks: 1 }),
  not_tel: run({ search: '?gclid=x', href: 'https://example.test/', cookie: cookie, rb: null, ua: desk, consent: '', clicks: 1 }),
  url_utm_over_rb: run({ search: '?utm_source=facebook&utm_campaign=test', href: 'tel:123456789', cookie: cookie, rb: rbNew, ua: desk, consent: '', clicks: 1 }),
  second_granted: visit({}, [landing, ''], 'granted'),
  second_denied: visit({}, [landing, ''], 'denied'),
  second_over_rb: visit({ rb_utm: rbNew }, [landing, '']),
  second_gbraid: visit({}, ['?gbraid=GB_1', '']),
  second_wbraid: visit({}, ['?wbraid=WB_1', '']),
  fresh_edge: visit(only(KEY, rec(__DAYS__ - 1, { gclid: 'G_edge' })), ['']),
  expired: visit(expired, ['']),
  expired_then_rb: visit(Object.assign({ rb_utm: rbNew }, expired), ['']),
  bad_saved_then_rb: visit(Object.assign({ rb_utm: rbNew }, only(KEY, '{bad')), ['']),
  no_click_saved_then_rb: visit(Object.assign({ rb_utm: rbNew }, only(KEY, rec(1, { utm_source: 'x' }))), ['']),
  other_utm: visit(prevRec, ['?utm_source=facebook&utm_campaign=test']),
  other_utm_next_page: visit(prevRec, ['?utm_source=facebook&utm_campaign=test', '']),
  new_click: visit(prevRec, ['?gclid=G_new&utm_campaign=new']),
  new_click_next_page: visit(prevRec, ['?gclid=G_new&utm_campaign=new', '']),
  storage_blocked: visit('blocked', [landing, '']),
  storage_blocked_url: visit('blocked', [landing]),
  storage_absent: visit('absent', [landing, '']),
  long_values: visit({}, ['?gclid=' + longValue + '&utm_content=' + longValue, ''])
}));
"""


def tmpl(key, value):
    return {"type": "template", "key": key, "value": value}


def gen_html(a):
    only = "if (!click) { return; }" if a.only_google_clicks else "// пишутся и нажатия без клика Google"
    saved = SAVED_NO_MEMORY if a.no_gclid_memory else SAVED_WITH_MEMORY.replace("__GCLID_KEY__", a.gclid_key)
    return (GEN_HTML.replace("__SAVED_MARK__", saved).replace("__TABLE__", a.table).replace("__DAYS__", str(a.attrib_days))
            .replace("__CLICK_TYPE__", a.click_type).replace("__ONLY_CLICKS__", only))


def gen_memory_html(a):
    """Тело тега «память gclid»; пустая строка, если память выключена."""
    if a.no_gclid_memory:
        return ""
    return MEMORY_HTML.replace("__GCLID_KEY__", a.gclid_key).replace("__MAXLEN__", str(MARK_MAXLEN))


def script_body(html):
    return re.sub(r"^\s*<script>|</script>\s*$", "", html)


def node_selftest(node, body, mem_body, a):
    """Тела тегов в node без сети. Возвращает (словарь результатов, ошибка)."""
    with tempfile.TemporaryDirectory() as d:
        for name, src in (("tap.js", body), ("memory.js", mem_body)):
            if not src:
                continue
            f = Path(d) / name
            f.write_text(src, encoding="utf-8")
            r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True, encoding="utf-8")
            if r.returncode:
                return None, f"node --check {name}: {r.stderr[:600]}"
        f = Path(d) / "selftest.js"
        f.write_text(SELFTEST_JS.replace("__BODY__", json.dumps(body)).replace("__MEM_BODY__", json.dumps(mem_body))
                     .replace("__GCLID_KEY__", a.gclid_key).replace("__DAYS__", str(a.attrib_days)), encoding="utf-8")
        r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        return None, f"сухой прогон JS: {r.stderr[:800]}"
    return json.loads(r.stdout), None


def selftest_cases(res, a):
    """Список (название, прошло) по результатам node_selftest."""
    only = a.only_google_clicks
    u = [c["body"] for c in res["url_click"]]
    fb = [c["body"] for c in res["rb_fallback"]]
    old = [c["body"] for c in res["rb_expired_no_cookie"]]
    cases = [("два нажатия = две строки", len(u) == 2 and all(c["keepalive"] is True for c in res["url_click"])),
             ("поля тела = колонки таблицы", bool(u) and set(u[0]) == {n for n, _ in GEN_COLS}),
             ("клик из адреса, номер из %20 и дефисов, consent granted, mobile",
              bool(u) and (u[0]["gclid"], u[0]["mark_source"], u[0]["phone_norm"], u[0]["rngst_client_id"], u[0]["consent"],
                           u[0]["device_class"]) == ("TESTTELCLICK_url", "url", "48221234567", "test-cid", "granted", "mobile")),
             ("запас rb_utm, ;ext отрезан, consent denied, desktop",
              bool(fb) and (fb[0]["gclid"], fb[0]["mark_source"], fb[0]["phone_norm"], fb[0]["consent"], fb[0]["device_class"])
              == ("G_rb", "rb_utm", "79991234567", "denied", "desktop")),
             ("время ISO UTC до секунды", bool(u) and bool(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", u[0]["click_ts"]))),
             ("просроченный rb_utm и нет cookie", old == [] if only else
              len(old) == 1 and (old[0]["click_key"], old[0]["rngst_client_id"], old[0]["mark_source"]) == ("", "", "none")),
             ("битые cookie и rb_utm не роняют тег", len(res["broken"]) == (0 if only else 1)),
             ("ссылка не tel: не пишется", res["not_tel"] == []),
             ("utm_source в адресе не перетирается сохранённой меткой", res["url_utm_over_rb"] == [] if only else
              [(c["body"]["utm_source"], c["body"]["click_key"], c["body"]["mark_source"]) for c in res["url_utm_over_rb"]]
              == [("facebook", "", "url")])]

    def got(name, *fields):
        rows = res[name]["rows"]
        return tuple(rows[0][f] for f in fields) if len(rows) == 1 else None

    def empty(name):
        """Нажатие без метки: строка с mark_source none, а с --only-google-clicks строки нет."""
        return res[name]["rows"] == [] if only else got(name, "click_key", "mark_source") == ("", "none")

    blocked = (empty("storage_blocked") and empty("storage_absent")
               and got("storage_blocked_url", "click_key", "mark_source") == ("TESTTELCLICK_mem", "url"))
    if a.no_gclid_memory:
        return cases + [("память выключена: вторая страница без параметров не получает gclid", empty("second_denied")),
                        ("память выключена: тег нажатия не читает свой ключ", empty("fresh_edge")),
                        ("хранилище недоступно: тег нажатия не падает", blocked)]
    full = ("gclid", "click_key", "mark_source", "utm_source", "utm_medium", "utm_campaign", "utm_content", "page_url", "consent")
    want = ("TESTTELCLICK_mem", "TESTTELCLICK_mem", "rb_gclid", "google", "cpc", "test", "TESTTELCLICK", "https://example.test/p")
    saved = res["second_denied"]["saved"] or {}
    new = res["new_click"]["saved"] or {}
    prev = res["other_utm"]["saved"] or {}
    long_rec = res["long_values"]["saved"] or {}
    return cases + [
        ("заход с gclid -> вторая страница без параметров -> tel: (согласие есть): gclid и utm захода, mark_source rb_gclid",
         got("second_granted", *full) == want + ("granted",)),
        ("то же без согласия (denied)", got("second_denied", *full) == want + ("denied",)),
        ("в хранилище появился только свой ключ: gclid, gbraid, wbraid, 4 utm, _ts",
         res["second_denied"]["keys"] == [a.gclid_key]
         and set(saved) == {"gclid", "gbraid", "wbraid", "utm_source", "utm_medium", "utm_campaign", "utm_content", "_ts"}),
        ("своя запись важнее rb_utm, rb_utm не изменён",
         got("second_over_rb", "gclid", "mark_source") == ("TESTTELCLICK_mem", "rb_gclid")
         and json.loads(res["second_over_rb"]["rb"] or "{}").get("gclid") == "G_rb"),
        ("gbraid и wbraid запоминаются", got("second_gbraid", "gbraid", "click_key", "mark_source") == ("GB_1", "GB_1", "rb_gclid")
         and got("second_wbraid", "wbraid", "click_key", "mark_source") == ("WB_1", "WB_1", "rb_gclid")),
        (f"запись возрастом {a.attrib_days - 1} дн. берётся", got("fresh_edge", "gclid", "mark_source") == ("G_edge", "rb_gclid")),
        (f"запись старше {a.attrib_days} дн. не берётся", empty("expired")),
        ("своя запись просрочена -> rb_utm", got("expired_then_rb", "gclid", "mark_source") == ("G_rb", "rb_utm")),
        ("своя запись битая или без клика -> rb_utm", got("bad_saved_then_rb", "gclid", "mark_source") == ("G_rb", "rb_utm")
         and got("no_click_saved_then_rb", "gclid", "mark_source") == ("G_rb", "rb_utm")),
        ("страница с utm_source другого источника: старый gclid не подставляется, запись не перезаписана",
         (res["other_utm"]["rows"] == [] if only else
          got("other_utm", "utm_source", "click_key", "mark_source") == ("facebook", "", "url")) and prev.get("gclid") == "G_prev"),
        ("следующая за ней страница без параметров отдаёт прежний gclid (запись заменяет только новый клик Google)",
         got("other_utm_next_page", "gclid", "utm_campaign", "mark_source") == ("G_prev", "prev", "rb_gclid")),
        ("новый gclid в адресе: берётся он и заменяет запись",
         got("new_click", "gclid", "mark_source") == ("G_new", "url") and new.get("gclid") == "G_new"
         and got("new_click_next_page", "gclid", "utm_campaign", "mark_source") == ("G_new", "new", "rb_gclid")),
        ("хранилище недоступно (исключение или его нет): оба тега не падают, клик из адреса берётся", blocked),
        (f"значения из адреса в записи не длиннее {MARK_MAXLEN} знаков",
         len(long_rec.get("gclid", "")) == MARK_MAXLEN and len(long_rec.get("utm_content", "")) == MARK_MAXLEN)]


def gen_sql(table):
    cols = ",\n".join(f"  {n} {t}" for n, t in GEN_COLS)
    return f"""create table public.{table} (
  id bigint generated always as identity primary key,
  created_at timestamptz not null default now(),
{cols}
);
-- повтор отсекается только при известном посетителе: без cookie rngst два разных человека в одну секунду не должны склеиваться
create unique index {table}_uq on public.{table} (rngst_client_id, click_ts, phone_norm) where rngst_client_id <> '';
create index {table}_click_ts_idx on public.{table} (click_ts);
create index {table}_phone_idx on public.{table} (phone_norm, click_ts);
create index {table}_click_key_idx on public.{table} (click_key) where click_key <> '';
alter table public.{table} enable row level security;
create policy "anon insert" on public.{table} for insert to anon with check (true);
-- чтение, изменение и удаление для anon НЕ открываются; читает скрипт с секретным ключом
"""


def gen_plan(a):
    trigger = {"name": a.trigger_name, "type": "linkClick",
               "filter": [{"type": a.match, "parameter": [tmpl("arg0", "{{Click URL}}"), tmpl("arg1", "tel:")]}],
               "waitForTags": {"type": "boolean", "value": "false"}, "checkValidation": {"type": "boolean", "value": "false"}}
    tag = {"name": a.tag_name, "type": "html", "firingTriggerNames": [a.trigger_name], "tagFiringOption": "oncePerEvent",
           "consentSettings": {"consentStatus": "notSet"},
           "notes": f"Каждое нажатие на tel: -> строка в {a.table} (время до секунды UTC, номер, rngst.clientId, клик Google, utm, "
                    "согласие, устройство). Без условия согласия, consent пишется. Ничего не сохраняет на устройстве. "
                    "Скрипт gtm_tel_click_tag.py. Существующие триггеры и теги не менялись.",
           "parameter": [tmpl("html", gen_html(a)), {"type": "boolean", "key": "supportDocumentWrite", "value": "false"}]}
    new_tags = [tag]
    if not a.no_gclid_memory:
        new_tags.append({"name": a.gclid_tag_name, "type": "html", "firingTriggerId": [ALL_PAGES], "tagFiringOption": "oncePerEvent",
                         "consentSettings": {"consentStatus": "notSet"},
                         "notes": f"All Pages: gclid/gbraid/wbraid из адреса + utm захода + время -> localStorage.{a.gclid_key}. Без условия "
                                  f"согласия; ничего не отправляет; перезаписывает только новый клик Google. Читает тег «{a.tag_name}» "
                                  f"(срок {a.attrib_days} дн.). Скрипт gtm_tel_click_tag.py. rb_utm и существующие теги не менялись.",
                         "parameter": [tmpl("html", gen_memory_html(a)), {"type": "boolean", "key": "supportDocumentWrite", "value": "false"}]})
    # ключи названы не так, как в плане gtm_apply_plan.py, намеренно: в HTML маркеры вместо адреса и ключа
    return {"format": "gtm_tel_click_tag", "note": "План для просмотра; применяется только gtm_tel_click_tag.py --execute "
            f"(маркеры {PH_URL} и {PH_KEY} подставляются в момент записи).",
            "gtm_account": a.account, "gtm_container": a.container, "table": a.table, "workspace_name": a.workspace_name,
            "version_name": a.version_name, "built_in_variables": ["clickUrl"], "new_triggers": [trigger], "new_tags": new_tags}


def check_plan(plan_path, a):
    """Проверка плана и тел тегов без записи и без сети. Возвращает список ошибок."""
    errors = []
    text = plan_path.read_text(encoding="utf-8")
    plan = json.loads(text)
    tags, trg = plan["new_tags"], plan["new_triggers"][0]
    n_tags = 1 if a.no_gclid_memory else 2
    if len(tags) != n_tags:
        return [f"в плане тегов {len(tags)}, ожидалось {n_tags}"]
    html = param(tags[0]["parameter"], "html")
    mem_html = "" if a.no_gclid_memory else param(tags[1]["parameter"], "html")
    if tags[0]["firingTriggerNames"] != [trg["name"]]:
        errors.append("тег нажатия не привязан к новому триггеру")
    if mem_html:
        if tags[1].get("firingTriggerId") != [ALL_PAGES] or tags[1]["consentSettings"] != {"consentStatus": "notSet"}:
            errors.append("тег памяти не на All Pages или с условием согласия")
        if re.findall(r"__[A-Z_]+__", mem_html) or re.search(r"fetch|XMLHttpRequest|supabase", mem_html, flags=re.I):
            errors.append("в теге памяти остались маркеры или есть отправка в сеть")
        if re.findall(r"setItem\('([^']+)'", mem_html) != [a.gclid_key]:
            errors.append("тег памяти пишет не только в свой ключ")
    if any(k.startswith(("update", "delete")) for k in plan):
        errors.append("в плане есть правка или удаление объектов")
    if re.findall(r"__[A-Z_]+__", html) != [PH_URL, PH_KEY]:
        errors.append(f"маркеры в HTML не те: {re.findall(r'__[A-Z_]+__', html)}")
    if re.search(r"sb_(publishable|secret)_|eyJ[A-Za-z0-9_-]{20,}", text):
        errors.append("в файле плана похоже есть ключ")
    print(f"План JSON: читается, 1 новый триггер, новых тегов {n_tags}, правок и удалений нет, ключей нет" if not errors
          else "План JSON: ошибки")

    node = shutil.which("node")
    if not node:
        print("node не найден: синтаксис JS и сухой прогон НЕ проверены")
        return errors
    res, err = node_selftest(node, script_body(html), script_body(mem_html), a)
    if err:
        return errors + [err]
    print(f"node --check тел тегов ({n_tags}): синтаксис в порядке")
    for name, ok in selftest_cases(res, a):
        print(f"  сухой прогон JS: {name}: {'да' if ok else 'НЕТ'}")
        if not ok:
            errors.append(f"сухой прогон JS не прошёл: {name}")
    return errors


def is_secret_key(key):
    if key.startswith("sb_secret_"):
        return True
    parts = key.split(".")
    if len(parts) == 3:
        try:
            return "service_role" in base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)).decode("utf-8", "ignore")
        except ValueError:
            return False
    return False


def public_sb(a, live):
    """(адрес, публичный ключ, ошибка) для HTML тега. Значения не печатать."""
    if a.key_source == "env":
        url, key = os.environ.get(a.sb_url_env, ""), os.environ.get(a.sb_key_env, "")
        if not (url and key):
            return None, None, f"не заданы переменные окружения {a.sb_url_env} / {a.sb_key_env}"
    else:
        tag = next((t for t in live.get("tag", []) if t["name"] == a.sb_tag), None)
        if not tag:
            return None, None, f"нет тега «{a.sb_tag}» - не откуда взять адрес и публичный ключ Supabase"
        h = param(tag["parameter"], "html")
        mu, mk = re.search(r"var supabaseUrl = '([^']+)'", h), re.search(r"var publishableKey = '([^']+)'", h)
        if not (mu and mk):
            return None, None, f"в теге «{a.sb_tag}» не нашёл supabaseUrl / publishableKey"
        url, key = mu.group(1), mk.group(1)
    if is_secret_key(key):
        return None, None, "ключ для тега оказался секретным (service_role / sb_secret_): в тег на сайте его ставить нельзя"
    if "'" in url + key or not url.startswith("https://"):
        return None, None, "адрес или ключ Supabase неожиданного вида"
    return url.rstrip("/"), key, None


def read_schema(a, sb_url):
    """Чтение схемы Supabase (OpenAPI) секретным ключом из yaml. Возвращает (ошибки, колонки образца или None)."""
    if not a.supabase_config:
        return [f"схема Supabase не читалась (нет --supabase-config): таблица {a.table} не проверена"], None
    with open(a.supabase_config, encoding="utf-8") as f:
        sb = yaml.safe_load(f)["supabase"]
    if sb_url and sb["url"].rstrip("/") != sb_url:
        return ["адрес Supabase в --supabase-config и в источнике ключа тега разный (другой проект)"], None
    hd = {"apikey": sb["secret_key"], "Authorization": "Bearer " + sb["secret_key"]}
    r = requests.get(sb["url"].rstrip("/") + "/rest/v1/", headers=hd, timeout=60)
    if r.status_code != 200:
        return [f"схема Supabase не прочитана: HTTP {r.status_code}"], None
    defs = r.json().get("definitions", {})
    ref = None
    if a.ref_table:
        d = defs.get(a.ref_table)
        if d:
            ref = [f"{n} {v.get('format', v.get('type', '?'))}{' not null' if n in d.get('required', []) else ''}"
                   for n, v in d["properties"].items()]
            print(f"Образец {a.ref_table}: колонок {len(ref)}: " + ", ".join(ref))
        else:
            print(f"Образец {a.ref_table}: в схеме не найден")
    have = list(defs.get(a.table, {}).get("properties", {}))
    print(f"Таблица {a.table}: " + (f"есть, колонок {len(have)}" if have else "НЕТ в схеме"))
    if not have:
        return [f"таблицы {a.table} нет в Supabase (SQL в файле; выполняет человек)"], ref
    missing = [n for n, _ in GEN_COLS if n not in have]
    if missing:
        return [f"в таблице {a.table} нет колонок {missing}"], ref
    print("  колонки на месте; индексы и политики RLS через схему API не видны - не проверены")
    return [], ref


def strip_obj(o):
    skip = ("fingerprint", "path", "workspaceId", "tagManagerUrl", "accountId", "containerId", "containerVersionId")
    return {k: v for k, v in o.items() if k not in skip}


def generic_main(a):
    need = {"--account": a.account, "--container": a.container, "--tag-name": a.tag_name, "--trigger-name": a.trigger_name}
    if any(not v for v in need.values()):
        raise SystemExit("общий режим (--table): нужны " + ", ".join(k for k, v in need.items() if not v))
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,45}", a.table):
        raise SystemExit("--table: только латиница в нижнем регистре, цифры и _")
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", a.click_type):
        raise SystemExit("--click-type: латиница, цифры, _ и -")
    a.gclid_key = a.gclid_key or GCLID_KEY
    a.gclid_tag_name = a.gclid_tag_name or GCLID_TAG
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", a.gclid_key) or a.gclid_key == "rb_utm":
        raise SystemExit("--gclid-key: латиница, цифры, _ и -, и не rb_utm (чужой ключ не перезаписываем)")
    if not a.no_gclid_memory and a.gclid_tag_name == a.tag_name:
        raise SystemExit("--gclid-tag-name должно отличаться от --tag-name")
    if not 1 <= a.attrib_days <= 90:
        raise SystemExit("--attrib-days: от 1 до 90")
    if a.execute and a.offline:
        raise SystemExit("--execute вместе с --offline нельзя")
    today = date.today().isoformat()
    a.workspace_name = a.workspace_name or f"tel-click-{a.table}-{today}"
    a.version_name = a.version_name or f"Нажатия tel: -> {a.table} {today}"

    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    plan_path, sql_path = out / f"{a.table}_gtm_plan.json", out / f"{a.table}.sql"
    plan_path.write_text(json.dumps(gen_plan(a), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    head = f"-- Таблица {a.table}. Сгенерировано gtm_tel_click_tag.py {today}. Скрипт этот SQL НЕ выполняет.\n"
    sql_path.write_text(head + gen_sql(a.table), encoding="utf-8")
    print(f"План: {plan_path.resolve()}\nSQL:  {sql_path.resolve()} (не выполнялся)")
    errors = check_plan(plan_path, a)

    s = live = url = key = last = None
    have_builtin = False
    cont = f"accounts/{a.account}/containers/{a.container}"
    if a.offline:
        print("--offline: живой контейнер и Supabase не читались")
    else:
        scopes = SCOPES if a.execute else [READ_SCOPE]
        s = AuthorizedSession(service_account.Credentials.from_service_account_file(str(KEY), scopes=scopes))
        live = call(s, "GET", cont + "/versions:live")
        heads = call(s, "GET", cont + "/version_headers").get("containerVersionHeader", [])
        last = max(int(h["containerVersionId"]) for h in heads)
        tags, trigs = live.get("tag", []), live.get("trigger", [])
        print(f"Живая версия {live.get('containerVersionId')}, последняя {last}; тегов {len(tags)}, триггеров {len(trigs)}")
        if int(live.get("containerVersionId")) != last:
            errors.append(f"живая версия не последняя ({live.get('containerVersionId')} против {last}): в область попадут чужие правки")
        if any(t["name"] == a.tag_name for t in tags):
            errors.append(f"тег «{a.tag_name}» уже есть в живой версии")
        if any(t["name"] == a.trigger_name for t in trigs):
            errors.append(f"триггер «{a.trigger_name}» уже есть в живой версии")
        if not a.no_gclid_memory:
            if any(t["name"] == a.gclid_tag_name for t in tags):
                errors.append(f"тег «{a.gclid_tag_name}» уже есть в живой версии")
            quoted = re.compile("['\"]" + re.escape(a.gclid_key) + "['\"]")
            busy = [t["name"] for t in tags if any(quoted.search(str(p.get("value", ""))) for p in t.get("parameter", []))]
            if busy:
                errors.append(f"ключ localStorage «{a.gclid_key}» уже упоминается в тегах: {', '.join(busy)} (задайте другой --gclid-key)")
            else:
                print(f"Ключ localStorage «{a.gclid_key}»: в тегах живой версии не упоминается (тегов проверено {len(tags)})")
        for t in trigs:
            if "tel:" in json.dumps(t.get("filter", []) + t.get("autoEventFilter", [])):
                used = [x["tagId"] for x in tags if t["triggerId"] in x.get("firingTriggerId", [])]
                print(f"  уже есть триггер с tel: id {t['triggerId']} «{t['name']}» ({t['type']}), теги: {', '.join(used) or 'нет'}"
                      " - не меняется")
        have_builtin = any(b.get("type") == "clickUrl" for b in live.get("builtInVariable", []))
        print(f"Встроенная переменная Click URL: {'включена' if have_builtin else 'выключена, при записи будет включена в новой версии'}")
        url, key, err = public_sb(a, live)
        if err:
            errors.append(err)
        else:
            print("Адрес и публичный ключ Supabase для тега: найдены (значения не печатаются)")
        schema_errors, ref = read_schema(a, url)
        errors += schema_errors
        if ref:
            note = f"-- Колонки образца {a.ref_table} по схеме API (его индексы и политики API не отдаёт):\n"
            sql_path.write_text(head + note + "".join(f"--   {c}\n" for c in ref) + gen_sql(a.table), encoding="utf-8")

    memory = ("память gclid выключена (--no-gclid-memory)" if a.no_gclid_memory else
              f"тег «{a.gclid_tag_name}»: нет -> новый (Custom HTML, All Pages, пишет localStorage.{a.gclid_key})")
    print(f"Было -> станет: триггер «{a.trigger_name}»: нет -> новый (linkClick, Click URL {a.match} tel:); "
          f"тег «{a.tag_name}»: нет -> новый (Custom HTML, на этот триггер); {memory}; существующие объекты: без изменений")
    if errors:
        raise SystemExit("ОСТАНОВКА (запись невозможна): " + "; ".join(errors))
    if not a.execute:
        print("Проверка пройдена. В GTM ничего не изменено (нужен --execute)." if not a.offline
              else "Проверка без чтения контейнера пройдена. Ничего не изменено.")
        return
    generic_execute(a, s, cont, live, last, url, key, have_builtin, gen_plan(a))


def generic_execute(a, s, cont, live, last, url, key, have_builtin, plan):
    """ЗАПИСЬ: новая рабочая область, триггер, теги плана, одна версия. Без публикации."""
    def safe(method, path, **kw):
        try:
            return call(s, method, path, **kw)
        except SystemExit as e:
            raise SystemExit(str(e).replace(key, "<ключ скрыт>"))

    existing = [w for w in safe("GET", cont + "/workspaces").get("workspace", []) if w["name"] == a.workspace_name]
    ws = existing[0] if existing else safe("POST", cont + "/workspaces", json={"name": a.workspace_name})
    wp = ws["path"]
    print("Рабочая область:", ws["name"], ws["workspaceId"])
    if not have_builtin:
        safe("POST", f"{wp}/built_in_variables", params={"type": "clickUrl"})
    want = plan["new_triggers"][0]
    trg = next((t for t in safe("GET", f"{wp}/triggers").get("trigger", []) if t["name"] == a.trigger_name), None)
    if trg and (trg.get("type") != want["type"] or trg.get("filter") != want["filter"]):
        raise SystemExit(f"в области уже есть триггер «{a.trigger_name}» с другими условиями")
    trg = trg or safe("POST", f"{wp}/triggers", json=want)
    print("Триггер:", trg["triggerId"], trg["name"])
    in_ws = safe("GET", f"{wp}/tags").get("tag", [])
    for planned in plan["new_tags"]:
        new_tag = dict(planned)
        if new_tag.pop("firingTriggerNames", None):
            new_tag["firingTriggerId"] = [trg["triggerId"]]
        html = param(new_tag["parameter"], "html").replace(PH_URL, url).replace(PH_KEY, key)
        new_tag["parameter"] = [tmpl("html", html), new_tag["parameter"][1]]
        old = next((t for t in in_ws if t["name"] == new_tag["name"]), None)
        if old:   # область осталась после сбоя прошлого запуска: тот же тег используем, другой - стоп
            if old.get("firingTriggerId") != new_tag["firingTriggerId"] or param(old.get("parameter", []), "html") != html:
                raise SystemExit(f"в области уже есть тег «{new_tag['name']}» с другим кодом или триггером")
            print("Тег уже есть в области:", old["tagId"], old["name"])
            continue
        created = safe("POST", f"{wp}/tags", json=new_tag)
        print("Новый тег:", created["tagId"], created["name"])
    names = [t["name"] for t in plan["new_tags"]]
    ver = safe("POST", f"{wp}:create_version", json={"name": a.version_name, "notes":
               f"База - версия {last}. Новые теги {', '.join(f'«{n}»' for n in names)} и триггер «{a.trigger_name}». "
               f"Откат: опубликовать версию {live.get('containerVersionId')}."})
    cv = ver.get("containerVersion", {})
    print("Версия создана (НЕ опубликована):", cv.get("containerVersionId"), ver.get("compilerError", ""))
    in_version = {t["name"] for t in cv.get("tag", [])}
    for n in names:
        print(f"  тег «{n}» в версии: {'да' if n in in_version else 'НЕТ - проверить вручную'}")
    for kind, idk in (("tag", "tagId"), ("trigger", "triggerId"), ("variable", "variableId")):
        old = {o[idk]: strip_obj(o) for o in live.get(kind, [])}
        new = {o[idk]: strip_obj(o) for o in cv.get(kind, [])}
        changed = [i for i in old if old[i] != new.get(i)]
        print(f"  {kind}: было {len(old)} -> стало {len(new)}; новые id: {sorted(set(new) - set(old))}; "
              f"изменены или пропали: {changed or 'нет'}")
    print("Откат после публикации:", f"gtm_publish_version.py --account {a.account} --container {a.container} "
          f"--version {live.get('containerVersionId')} --execute")


def main():
    ap = argparse.ArgumentParser(description="Тег GTM на нажатие tel: -> Supabase. Без --execute только проверка. "
                                             "Общий режим: --table (и ещё 4 обязательных). Без --table: прежний режим --client.")
    ap.add_argument("--client", choices=list(CLIENTS), help="прежний режим (без --table); по умолчанию EkspertAgro")
    ap.add_argument("--execute", action="store_true", help="ЗАПИСЬ: новая рабочая область и версия GTM, без публикации")
    g = ap.add_argument_group("общий режим")
    g.add_argument("--table", help="таблица Supabase для нажатий; включает общий режим")
    g.add_argument("--account", help="GTM accountId")
    g.add_argument("--container", help="GTM containerId (число, не GTM-XXXX)")
    g.add_argument("--tag-name", help="имя нового тега")
    g.add_argument("--trigger-name", help="имя нового триггера")
    g.add_argument("--match", default="startsWith", choices=["startsWith", "contains"], help="условие триггера на Click URL")
    g.add_argument("--click-type", default="tel_link", help="значение колонки click_type")
    g.add_argument("--attrib-days", type=int, default=30, help="срок годности сохранённой метки (свой ключ и rb_utm), дней")
    g.add_argument("--gclid-tag-name", help=f"имя нового тега памяти gclid на All Pages (по умолчанию «{GCLID_TAG}»)")
    g.add_argument("--gclid-key", help=f"свой ключ localStorage для клика Google (по умолчанию {GCLID_KEY}; rb_utm нельзя)")
    g.add_argument("--no-gclid-memory", action="store_true", help="не создавать тег памяти и не читать свой ключ")
    g.add_argument("--only-google-clicks", action="store_true", help="не писать нажатия без gclid/gbraid/wbraid")
    g.add_argument("--key-source", default="tag", choices=["tag", "env"], help="откуда адрес и публичный ключ Supabase для тега")
    g.add_argument("--sb-tag", default="Supabase - Leads", help="живой тег с supabaseUrl / publishableKey (--key-source tag)")
    g.add_argument("--sb-url-env", default="TEL_CLICK_SB_URL", help="переменная окружения с адресом (--key-source env)")
    g.add_argument("--sb-key-env", default="TEL_CLICK_SB_KEY", help="переменная окружения с публичным ключом (--key-source env)")
    g.add_argument("--supabase-config", default=os.environ.get("GTM_SB_CONFIG"), help="yaml с supabase.url/secret_key (чтение схемы)")
    g.add_argument("--ref-table", help="таблица-образец: показать её колонки")
    g.add_argument("--workspace-name", help="имя новой рабочей области")
    g.add_argument("--version-name", help="имя новой версии")
    g.add_argument("--out-dir", default=".", help="куда писать план JSON и SQL")
    g.add_argument("--offline", action="store_true", help="не читать GTM и Supabase: только план, SQL и проверка JS")
    _runlog.add_arg(ap)
    a = ap.parse_args()
    if a.table:
        if a.client:
            ap.error("--client относится к прежнему режиму, с --table не используется")
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        _runlog.start(a)
        return generic_main(a)
    if a.offline or a.no_gclid_memory or any((a.account, a.container, a.tag_name, a.trigger_name, a.gclid_tag_name, a.gclid_key)):
        ap.error("параметры общего режима заданы без --table")
    a.client = a.client or "EkspertAgro"
    _runlog.start(a)
    c = CLIENTS[a.client]
    cont = f"accounts/{c['account']}/containers/{c['container']}"
    s = AuthorizedSession(service_account.Credentials.from_service_account_file(str(KEY), scopes=SCOPES))

    sb = yaml.safe_load(open(c["cfg"], encoding="utf-8"))["supabase"]
    hd = {"apikey": sb["secret_key"], "Authorization": "Bearer " + sb["secret_key"]}
    r = requests.get(sb["url"] + "/rest/v1/", headers=hd, timeout=60)
    r.raise_for_status()
    defs = r.json().get("definitions", {})
    have = list(defs.get(c["table"], {}).get("properties", {}).keys())
    missing = [x for x in NEED_COLS if x not in have]

    live = call(s, "GET", cont + "/versions:live")
    heads = call(s, "GET", cont + "/version_headers").get("containerVersionHeader", [])
    last = max(int(h["containerVersionId"]) for h in heads)
    sb_tag = next((t for t in live.get("tag", []) if t["name"] == c["sb_tag"]), None)
    trig = next((t for t in live.get("trigger", []) if t["name"] == c["trigger_name"]), None)
    errors = []
    if not have:
        errors.append(f"таблицы {c['table']} нет в Supabase (создать SQL ниже)")
    elif missing:
        errors.append(f"в таблице {c['table']} нет колонок {missing}")
    if not sb_tag:
        errors.append(f"нет тега «{c['sb_tag']}» — не откуда взять адрес и публичный ключ Supabase")
    else:
        h = param(sb_tag["parameter"], "html")
        if not (re.search(r"var supabaseUrl = '([^']+)'", h) and re.search(r"var publishableKey = '([^']+)'", h)):
            errors.append(f"в теге «{c['sb_tag']}» не нашёл supabaseUrl / publishableKey по образцу ProfiMet")
    if not trig:
        errors.append(f"нет триггера «{c['trigger_name']}»")
    if any(t["name"] == TAG_NAME for t in live.get("tag", [])):
        errors.append("тег клика по номеру уже есть в живой версии")
    print(f"живая версия {live.get('containerVersionId')}, последняя {last}; триггер «{c['trigger_name']}»: "
          f"{trig['triggerId'] if trig else '—'}; колонок в {c['table']}: {len(have)}")
    if int(live.get("containerVersionId")) != last:
        errors.append(f"живая версия не последняя ({live.get('containerVersionId')} против {last}): в область попадут чужие неопубликованные правки")
    if errors:
        print("SQL для таблицы (SQL Editor Supabase, создаёт пользователь):\n" + SQL.format(t=c["table"]))
        raise SystemExit("ОСТАНОВКА: " + "; ".join(errors))
    print(f"Добавится новый тег «{TAG_NAME}» на триггер {trig['triggerId']} (чужие объекты не правятся).")
    if not a.execute:
        print("Проверка пройдена. Ничего не изменено (нужен --execute).")
        return

    h117 = param(sb_tag["parameter"], "html")
    surl = re.search(r"var supabaseUrl = '([^']+)'", h117).group(1)
    skey = re.search(r"var publishableKey = '([^']+)'", h117).group(1)
    html = TAG_HTML.replace("__URL__", surl).replace("__KEY__", skey).replace("__TABLE__", c["table"])
    existing = [w for w in call(s, "GET", cont + "/workspaces").get("workspace", []) if w["name"] == c["ws"]]
    ws = existing[0] if existing else call(s, "POST", cont + "/workspaces", json={"name": c["ws"]})
    wp = ws["path"]
    print("Рабочая область:", ws["name"], ws["workspaceId"])
    new_tag = {"name": TAG_NAME, "type": "html", "firingTriggerId": [trig["triggerId"]], "tagFiringOption": "oncePerEvent",
               "consentSettings": {"consentStatus": "notSet"},
               "notes": "Каждое нажатие на tel: -> строка в " + c["table"] + " (время мс, rngst.clientId, клик Google, utm, номер из href), "
                        "чтобы сопоставить звонок статического пула с нажатием по окну в секунды. Без согласия, consent пишется. "
                        "Ничего не сохраняет на устройстве. Скрипт gtm_tel_click_tag.py. Триггер «Клики tel» и тег 17 не менялись.",
               "parameter": [{"type": "template", "key": "html", "value": html},
                             {"type": "boolean", "key": "supportDocumentWrite", "value": "false"}]}
    created = call(s, "POST", f"{wp}/tags", json=new_tag)
    print("Новый тег:", created["tagId"], created["name"])
    ver = call(s, "POST", f"{wp}:create_version",
               json={"name": "Клик по номеру: rngst + клик → Supabase 2026-11-12",
                     "notes": f"База — версия {last}. Новый тег клика по номеру на триггер «{c['trigger_name']}». "
                              f"Откат: опубликовать версию {live.get('containerVersionId')}."})
    cv = ver.get("containerVersion", {})
    print("Версия создана (НЕ опубликована):", cv.get("containerVersionId"), ver.get("compilerError", ""))
    print("Откат после публикации:", f"gtm_publish_version.py --account {c['account']} --container {c['container']} "
          f"--version {live.get('containerVersionId')} --execute")


if __name__ == "__main__":
    main()
