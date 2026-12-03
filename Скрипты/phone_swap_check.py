#!/usr/bin/env python
# coding: utf-8
"""Проверка подмены номера телефона (коллтрекинг) на сайте по UTM-меткам.

Открывает сайт клиента через headless-браузер (Playwright) с тестовой
комбинацией UTM-параметров в URL, снимает номера телефонов со страницы после
полной подгрузки JS (подмена делается на клиенте скриптом коллтрекинга —
Ringostat/Calltouch/CoMagic/Callibri и т.п., в исходном HTML её не видно, см.
`Клиенты/Andverpersonalinjury/Решения.md`, запись 2026-08-18), и сверяет с пулом
допустимых номеров канала.

Номера ищутся в двух источниках: (1) tel:-ссылки по всему HTML, (2) видимый
посетителю текст страницы (page.inner_text — рендеренный текст видимых
элементов, БЕЗ содержимого <script>/<style>/скрытых блоков). Второй источник
нужен, чтобы поймать номер, показанный просто текстом без ссылки. Важно
использовать именно видимый текст, а не искать по всему HTML — иначе ловятся
ложные срабатывания на statичные номера в schema.org JSON-LD разметке и
номера, зашитые как строковые константы внутри кода самого скрипта
коллтрекинга (оба случая найдены на landverpersonalinjury.com, 2026-08-18 —
не место реального показа номера, попадать в сверку не должны).

Сервисы коллтрекинга (проверено на Ringostat, 2026-08-18) отдают номер ИЗ
ПУЛА по сессии/ротации, не жёстко 1 UTM = 1 номер — поэтому сверка идёт не с
одним ожидаемым номером, а со списком номеров пула канала: совпадение с
ЛЮБЫМ из них считается корректным.

ПРОВЕРКА СТРОГАЯ (с 2026-10-06): каждый элемент страницы с номером (tel:-ссылка —
и href, и текст внутри, и текстовые узлы вне ссылок) проверяется отдельно и обязан
показывать номер из пула. Один не подменённый элемент (hero/footer/финальный
блок) = MISMATCH с указанием секции и CSS-класса, куда заводить правило. Каждый
случай прогоняется на десктопе и мобиле (--desktop-only отключает мобилу).
Сравнение по последним 9 цифрам, написание (+1…/(888)…) не важно. Опциональный
ключ `ignore_numbers: [...]` в YAML — номера, которые законно не подменяются.

Пул номеров — ручной YAML в `Клиенты/<client_folder>/Коллтрекинг/Пул_номеров.yaml`
(заполняется по скриншотам из кабинета сервиса коллтрекинга — публичного API
для выгрузки правил подмены и пулов у Ringostat нет), формат:

    url: "https://example.com/"
    default: "+18444529465"          # номер без UTM / вне зоны действия каналов
    channels:
      - name: "Google Ads"
        utm_test: {utm_source: google, utm_medium: cpc}   # конкретная комбинация для прогона
        pool: ["+18883783267", "+18883448725", "+18883025461"]
      - name: "SEO"
        utm_test: {utm_source: google, utm_medium: organic}
        pool: ["+18001234567"]

ВСПЛЫВАЮЩИЕ ОКНА И ВИДЖЕТЫ (с 2026-12-03). Элементы, которых нет в DOM до клика,
обычная проверка не видит. Для них:
  --click "<css>"   (повторяемый) после обычного ожидания кликнуть селекторы по порядку; элемент ждём
                    до 30 с (виджет может грузить данные с внешнего адреса). Не появился / клик не
                    удался (в т.ч. перекрыт cookie-баннером) — статус ERROR, случай не пройден.
                    По tel:-ссылкам и кнопкам отправки форм скрипт не кликает (ошибка прогона).
  --scope "<css>"   (повторяемый) отдельно напечатать все номера внутри контейнера (tel: href и видимый
                    текст) в двух точках: через ~300 мс после кликов и после --wait-ms. Итог случая —
                    по финальной точке (и по обычной страничной проверке), отличие ранней точки —
                    предупреждение. Нет видимого контейнера или номеров в нём — случай не пройден.
  --default "<номер>"  случай без UTM с этим ожидаемым номером (как ключ `default` в YAML).
  --channel "<подстрока имени>"  (повторяемый) только выбранные каналы; случай default остаётся,
                    только если он задан через --default.
  --short-pool      в консоли печатать размер пула вместо всех номеров (в CSV пул полный).
Скрипт только читает сайт: формы не отправляет. Клики по кнопкам сайта (виджет, cookie-баннер)
выполняются в одноразовом контексте браузера.

Использование:
    python phone_swap_check.py --client-folder "Юристы США"
    python phone_swap_check.py --client-folder "Юристы США" --pool-file "Коллтрекинг/Пул_номеров_desert.yaml"
    python phone_swap_check.py --client-folder "ProfiMet" --default "+48794771451" --channel "google_cpc_dyn" \
        --click "#cookieConsentContainer button[onclick='acceptEssentialCookies()']" --click ".pmgr-badge" \
        --scope ".pmgr-ov" --short-pool
"""
import argparse
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import yaml
from playwright.sync_api import sync_playwright

from _config import VAULT_ROOT

TEL_RE = re.compile(r"tel:([0-9+%]+)")
# видимый текст: разрешаем пробелы/скобки/дефисы между цифрами (написание
# "+1 844 452 9465" или "(888) 352-9465"), не только слитную запись
# любой номер из 9–13 цифр с пробелами/скобками/дефисами (США 10 цифр, Польша +48 + 9 = 11); прежний шаблон 3-3-4 цифры
# обрезал 11-значный польский номер до 10 цифр и давал ложный MISMATCH (ProfiMet, 2026-10-20)
VISIBLE_PHONE_RE = re.compile(r"\+?\d[\d\s().\-]{7,18}\d")
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


def normalize_phone(raw: str) -> str:
    """Пробелы/скобки/дефисы/%20 убираем, оставляем только цифры и ведущий +."""
    decoded = raw.replace("%20", "").replace("%2B", "+")
    digits = re.sub(r"[^\d+]", "", decoded)
    return digits


def canon(raw: str) -> str | None:
    """Канонический вид номера для сравнения: последние 10 цифр.

    "+18883025461", "(888) 302-5461", "8883025461" -> "8883025461". Раньше
    сравнивали строки как есть, из-за чего один номер в разных написаниях
    считался разными. Артефакты незавершённого JS-рендера ("tel:+1+1") — None.
    """
    digits = re.sub(r"\D", "", normalize_phone(raw))
    return digits[-9:] if len(digits) >= 9 else None  # последние 9 цифр: США (10), Польша (9 + код 48), Латвия


# Собирает КАЖДЫЙ элемент страницы с номером отдельно (а не общее множество
# номеров): tel:-ссылки (и href, и текст внутри) + текстовые узлы с номером вне
# tel:-ссылок. <script>/<style>/<noscript>/<template> пропускаются — там
# статичные номера из JSON-LD и кода самого коллтрекинга, не место показа.
# Скрытые элементы (напр. mobile-bar на десктопе) НЕ пропускаются: на другом
# экране они видны, и их номер так же обязан быть подменён.
COLLECT_JS = r"""() => {
  const out = [];
  const rx = /\+?\d[\d\s().\-]{7,18}\d/g;
  const sec = el => { const s = el.closest('[id]'); return s ? s.id : ''; };
  const vis = el => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden';
  };
  document.querySelectorAll('a[href^="tel:"]').forEach(a => {
    out.push({kind: 'tel', href: a.getAttribute('href') || '',
              text: (a.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 80),
              cls: String(a.className || '').slice(0, 80), section: sec(a), visible: vis(a)});
  });
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n;
  while ((n = w.nextNode())) {
    const el = n.parentElement;
    if (!el || ['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE'].includes(el.tagName)) continue;
    if (el.closest('a[href^="tel:"]')) continue;
    const hits = n.textContent.match(rx);
    if (hits) out.push({kind: 'text', href: '', text: hits.join(' | ').slice(0, 80),
                        cls: String(el.className || '').slice(0, 80), section: sec(el), visible: vis(el)});
  }
  // Номер, разбитый тегами на куски (напр. «+48 <span>794</span> 771 451»): ни один текстовый узел целиком его не содержит,
  // поэтому обход узлов выше его пропускает. Ищем по textContent элемента: берём самый глубокий элемент, внутри которого
  // номер ещё целиком, и только если нет ни одного своего текстового узла и ни одного дочернего элемента с тем же номером.
  const digitsOf = s => (s || '').replace(/\D/g, '');
  document.body.querySelectorAll('*').forEach(el => {
    if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE'].includes(el.tagName.toUpperCase())) return;
    if (el.closest('a[href^="tel:"]')) return;
    const full = el.textContent || '';
    if (full.length > 1500) return;  // большие контейнеры не сканируем: номер, разбитый тегами, лежит в коротком блоке (иначе прогон зависает)
    const hits = full.match(rx);
    if (!hits) return;
    for (const h of hits) {
      const d = digitsOf(h);
      if (d.length < 9) continue;
      const own = Array.from(el.childNodes).filter(x => x.nodeType === 3).some(x => digitsOf(x.textContent).includes(d));
      const inChild = Array.from(el.children).some(c => digitsOf(c.textContent).includes(d));
      if (own || inChild) continue;
      out.push({kind: 'split', href: '', text: h.replace(/\s+/g, ' ').trim().slice(0, 80),
                cls: String(el.className || '').slice(0, 80), section: sec(el), visible: vis(el)});
    }
  });
  // Ссылки на мессенджеры и т.п. с номером в адресе (wa.me, viber:, sms:): подменить нельзя, это справочно, не ошибка.
  document.querySelectorAll('a[href]').forEach(a => {
    const h = a.getAttribute('href') || '';
    if (/^tel:/i.test(h)) return;
    if (/^(whatsapp:|viber:|sms:|callto:|skype:|tg:)/i.test(h) || /^https?:\/\/(wa\.me|api\.whatsapp\.com|t\.me|viber\.click)/i.test(h)) {
      out.push({kind: 'link-other', href: h.slice(0, 100), text: (a.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 40),
                cls: String(a.className || '').slice(0, 60), section: sec(a), visible: vis(a)});
    }
  });
  return out;
}"""


CLICK_APPEAR_MS = 30000  # сколько ждём появления элемента для --click (виджет может грузить данные с внешнего адреса)
SCOPE_EARLY_MS = 300     # ранняя точка снимка --scope: сразу после открытия окна


class ClickError(Exception):
    """--click не выполнен: прогон случая считается ошибкой, а не OK."""


# Что нельзя нажимать: tel:-ссылка (в самом элементе или в точке клика) и кнопка отправки формы.
FORBIDDEN_CLICK_JS = r"""el => {
  const r = el.getBoundingClientRect();
  const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  const targets = [el].concat(hit && el.contains(hit) ? [hit] : []);
  for (const t of targets) {
    if (t.closest('a[href^="tel:" i]')) return 'tel:-ссылка';
    const b = t.closest('button, input');
    if (b && b.form && ['submit', 'image'].includes(b.type)) return 'кнопка отправки формы';
  }
  return '';
}"""

# Кто лежит поверх центра элемента (для понятной ошибки клика: cookie-баннер, чат и т.п.).
COVER_JS = r"""el => {
  const r = el.getBoundingClientRect();
  const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  if (!hit || el.contains(hit)) return '';
  const name = e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') +
    (typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\s+/).join('.') : '');
  const box = hit.closest('[id]');
  return name(hit) + (box && box !== hit ? ' внутри ' + name(box) : '');
}"""

# Содержимое контейнеров --scope: только отрисованные контейнеры; tel:-ссылки (href и видимый текст) и видимый текст целиком.
SCOPE_JS = r"""(sel) => {
  const all = Array.from(document.querySelectorAll(sel));
  const shown = el => el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
  const roots = all.filter(shown);
  const links = [];
  const texts = [];
  for (const root of roots) {
    const tels = Array.from(root.querySelectorAll('a[href^="tel:" i]'));
    if (root.matches('a[href^="tel:" i]')) tels.unshift(root);
    for (const a of tels) {
      const r = a.getBoundingClientRect();
      const vis = shown(a) && r.width > 0 && r.height > 0;
      links.push({href: a.getAttribute('href') || '', text: vis ? (a.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 80) : '',
                  visible: vis});
    }
    texts.push(root.innerText || '');
  }
  return {found: all.length, shown: roots.length, links: links, texts: texts};
}"""


def do_click(page, css: str) -> None:
    """Дождаться появления видимого элемента (до CLICK_APPEAR_MS) и кликнуть по первому видимому."""
    try:
        target = page.locator(f"{css} >> visible=true").first
        try:
            target.wait_for(state="visible", timeout=CLICK_APPEAR_MS)
        except Exception:
            n = page.locator(css).count()
            what = f"в DOM есть ({n}), но ни один не виден" if n else "не появился в DOM"
            raise ClickError(f"--click {css!r}: элемент {what} за {CLICK_APPEAR_MS // 1000} с")
        target.scroll_into_view_if_needed(timeout=10000)
        forbidden = target.evaluate(FORBIDDEN_CLICK_JS)
        if forbidden:
            raise ClickError(f"--click {css!r}: клик запрещён, это {forbidden}")
        try:
            target.click(timeout=10000)
        except Exception as e:
            cover = target.evaluate(COVER_JS)
            why = f"элемент перекрыт: {cover}" if cover else str(e).splitlines()[0][:120]
            raise ClickError(f"--click {css!r}: клик не удался, {why}")
    except ClickError:
        raise
    except Exception as e:
        raise ClickError(f"--click {css!r}: {str(e).splitlines()[0][:120]}")


def scope_snapshot(page, css: str, pool_norm: set, ignore: set) -> dict:
    """Все номера внутри контейнеров --scope в данный момент: tel: href и видимый текст."""
    raw = page.evaluate(SCOPE_JS, css)
    items = []
    for link in raw["links"]:
        num = canon(link["href"])
        if num and num not in ignore:
            items.append({"source": "tel href", "raw": link["href"], "text": link["text"], "num": num, "visible": link["visible"]})
    for text in raw["texts"]:
        for line in text.splitlines():  # построчно, чтобы цифры соседних блоков не склеивались в «номер»
            for hit in VISIBLE_PHONE_RE.findall(line):
                num = canon(hit)
                if num and num not in ignore:
                    items.append({"source": "текст", "raw": " ".join(hit.split()), "text": "", "num": num, "visible": True})
    unique = list({(i["source"], i["raw"], i["text"], i["visible"]): i for i in items}.values())
    for i in unique:
        i["in_pool"] = i["num"] in pool_norm
    return {"found": raw["found"], "shown": raw["shown"], "items": unique,
            "ok": bool(unique) and all(i["in_pool"] for i in unique)}


def scope_to_str(snap: dict) -> str:
    """Снимок --scope одной строкой (консоль и CSV)."""
    if not snap["items"]:
        if not snap["found"]:
            return "контейнер не найден"
        if not snap["shown"]:
            return f"контейнер в DOM ({snap['found']}), но не виден"
        return "номеров нет"
    parts = []
    for i in snap["items"]:
        mark = "в пуле" if i["in_pool"] else "НЕ в пуле"
        extra = f" текст={i['text']!r}" if i["source"] == "tel href" else ""
        hidden = "" if i["visible"] else ", ссылка скрыта"
        parts.append(f"{i['source']} {i['raw']!r}{extra} [{mark}{hidden}]")
    return "; ".join(parts)


def grab_elements(page, url: str, wait_ms: int, clicks: tuple = (), scopes: tuple = (),
                  pool_norm: set | None = None, ignore: set | None = None, scope_results: list | None = None) -> list[dict]:
    # `networkidle` на сайтах с фоновой сетевой активностью (чат, трекеры) не наступает никогда (ekspertagro.pl, 2026-10-02):
    # ждём `load`, затем пробуем `networkidle` ограниченное время и в любом случае даём паузу на подмену.
    page.goto(url, wait_until="load", timeout=45000)
    try:
        page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:
        pass
    page.wait_for_timeout(wait_ms)
    for css in clicks:
        do_click(page, css)
    if scopes:
        page.wait_for_timeout(SCOPE_EARLY_MS)
        early = [scope_snapshot(page, css, pool_norm or set(), ignore or set()) for css in scopes]
        page.wait_for_timeout(max(wait_ms - SCOPE_EARLY_MS, 0))
        for css, first in zip(scopes, early):
            scope_results.append({"scope": css, "early": first,
                                  "final": scope_snapshot(page, css, pool_norm or set(), ignore or set())})
    elif clicks:
        page.wait_for_timeout(wait_ms)
    return page.evaluate(COLLECT_JS)


def element_numbers(el: dict) -> set[str]:
    """Номера одного элемента: из href и из видимого текста (канонический вид)."""
    nums = set()
    if el["href"]:
        c = canon(el["href"])
        if c:
            nums.add(c)
    for m in VISIBLE_PHONE_RE.findall(el["text"]):
        c = canon(m)
        if c:
            nums.add(c)
    return nums


def check_one(page, base_url: str, utm: dict, pool: list[str], wait_ms: int, ignore: set[str],
              clicks: tuple = (), scopes: tuple = ()) -> dict:
    """Строгая проверка: КАЖДЫЙ элемент с номером должен показывать номер из пула.

    Раньше успехом считалось, если на странице нашёлся хоть один номер пула —
    поэтому страница, где подмена сработала только в header/mobile-bar, а hero/
    footer остались с дефолтным номером, проходила как OK (найдено 2026-10-06 на
    california-car-truck-accident). Теперь любой элемент с номером вне пула
    (в href или в тексте) — это ошибка, элемент выводится с секцией и классом,
    чтобы сразу было видно, куда заводить правило коллтрекинга.
    ok = нет ни одного "плохого" элемента И хотя бы один элемент совпал с пулом.
    С scopes ok дополнительно требует, чтобы в каждом контейнере в финальной точке были номера и все из пула.
    """
    url = base_url if not utm else f"{base_url}?{urlencode(utm)}"
    pool_norm = {canon(p) for p in pool} - {None}
    scope_results: list[dict] = []
    elements = grab_elements(page, url, wait_ms, clicks, scopes, pool_norm, ignore, scope_results)

    found, matched, bad, info = set(), set(), [], []
    for el in elements:
        if el["kind"] == "link-other":  # мессенджеры: показываем справочно, в проверку не входят
            info.append(el)
            continue
        nums = element_numbers(el) - ignore
        if not nums:
            continue
        found |= nums
        matched |= nums & pool_norm
        outside = nums - pool_norm
        if outside:
            bad.append({**el, "outside": sorted(outside)})

    page_ok = bool(matched) and not bad if pool_norm else False
    ok = page_ok and all(s["final"]["ok"] for s in scope_results)
    return {
        "utm": utm,
        "url": url,
        "pool": pool,
        "found": sorted(found),
        "matched": sorted(matched),
        "bad": bad,
        "info": info,
        "ok": ok,
        "page_ok": page_ok,
        "scopes": scope_results,
    }


def scope_warning(s: dict) -> str:
    """Расхождение ранней точки с финальной: пустая строка, если номера одни и те же."""
    early = {(i["source"], i["num"]) for i in s["early"]["items"]}
    final = {(i["source"], i["num"]) for i in s["final"]["items"]}
    return "" if early == final else "ранняя точка отличается от финальной"


def csv_cell(value: str) -> str:
    return '"' + str(value).replace('"', '""').replace("\n", " ") + '"'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--client-folder", required=True, help='Папка клиента в Клиенты/, напр. "Юристы США"')
    ap.add_argument("--pool-file", default="Коллтрекинг/Пул_номеров.yaml", help="Путь относительно папки клиента")
    ap.add_argument("--wait-ms", type=int, default=5000, help="Пауза после networkidle для JS-подмены номера")
    ap.add_argument("--desktop-only", action="store_true",
                    help="Не проверять мобильный экран (по умолчанию каждый случай прогоняется на десктопе и мобиле — "
                         "на мобиле показываются элементы, скрытые на десктопе, напр. mobile call bar)")
    ap.add_argument("--sitemap", action="store_true",
                    help="Дополнительно проверить ВСЕ страницы из sitemap.xml сайта (по UTM первого канала): номера на других "
                         "страницах, куда посетитель переходит с рекламной посадочной")
    ap.add_argument("--pages-only", action="store_true", help="Только страницы (из `pages:` в YAML и/или sitemap), без каналов")
    ap.add_argument("--click", action="append", default=[], metavar="CSS",
                    help="Повторяемый: после обычного ожидания кликнуть селекторы по порядку (ждём появления до 30 с); "
                         "не появился или клик не удался — ошибка прогона. По tel: и кнопкам отправки форм не кликает")
    ap.add_argument("--scope", action="append", default=[], metavar="CSS",
                    help="Повторяемый: отдельно напечатать номера внутри контейнера через ~300 мс после кликов и после --wait-ms; "
                         "итог по финальной точке, нет номеров — не OK")
    ap.add_argument("--default", metavar="НОМЕР", help="Добавить случай без UTM с этим ожидаемым номером (как `default` в YAML)")
    ap.add_argument("--channel", action="append", default=[], metavar="ПОДСТРОКА",
                    help="Повторяемый: прогнать только каналы, в имени которых есть подстрока (регистр не важен); "
                         "случай default остаётся только при --default")
    ap.add_argument("--short-pool", action="store_true", help="В консоли печатать размер пула вместо номеров (в CSV пул полный)")
    args = ap.parse_args()
    if args.default and not canon(args.default):
        ap.error(f"--default: {args.default!r} не похоже на номер (нужно не меньше 9 цифр)")

    pool_path = VAULT_ROOT / "Клиенты" / args.client_folder / args.pool_file
    if not pool_path.exists():
        print(f"Файл пула не найден: {pool_path}")
        print("Создай его вручную по формату из docstring этого скрипта.")
        sys.exit(1)

    with open(pool_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    base_url = config["url"]
    default_expected = args.default or config.get("default")
    channels = config.get("channels", [])
    if args.channel:
        names = [str(c.get("name", "")).lower() for c in channels]
        missing = [s for s in args.channel if not any(s.lower() in n for n in names)]
        if missing:
            print(f"--channel: в {pool_path.name} нет каналов с подстрокой: {missing}")
            print("Имена каналов: " + "; ".join(str(c.get("name")) for c in channels))
            sys.exit(1)
        channels = [c for c in channels if any(s.lower() in str(c.get("name", "")).lower() for s in args.channel)]
        if not args.default:
            default_expected = None  # выбраны только каналы
    # номера, которые законно не подменяются (напр. отдельный факс/офис) — игнорируются в строгой проверке
    ignore = {canon(n) for n in config.get("ignore_numbers", [])} - {None}

    cases = []
    if not args.pages_only:
        if default_expected:
            cases.append({"name": "default", "utm": {}, "pool": [default_expected]})
        for ch in channels:
            pool = ch.get("pool") or []
            if not pool:
                print(f"[SKIP] канал '{ch.get('name')}' — пул пуст, пропускаю")
                continue
            # `ua` — свой User-Agent канала (напр. встроенный браузер Facebook), `url` — своя страница для случая
            cases.append({"name": ch.get("name", "?"), "utm": ch["utm_test"], "pool": pool, "ua": ch.get("ua"), "url": ch.get("url")})

    # другие страницы сайта: из `pages:` в YAML и/или из sitemap.xml; номера проверяются по UTM и пулу ПЕРВОГО канала
    extra_pages = list(config.get("pages", []))
    if args.sitemap:
        try:
            import requests
            from urllib.parse import urlsplit
            u = urlsplit(base_url)
            sm = requests.get(f"{u.scheme}://{u.netloc}/sitemap.xml", timeout=30, headers={"User-Agent": UA}).text
            extra_pages += re.findall(r"<loc>([^<]+)</loc>", sm)
        except Exception as e:
            print(f"[WARN] sitemap не прочитан: {e}")
    first = next((c for c in channels if c.get("pool")), None)
    if first and extra_pages:
        for pg_url in dict.fromkeys(extra_pages):  # без повторов, с сохранением порядка
            if pg_url.rstrip("/") == base_url.rstrip("/") and not args.pages_only:
                continue  # главная уже проверена как база каналов
            cases.append({"name": f"страница {pg_url}", "utm": first["utm_test"], "pool": first["pool"], "ua": None, "url": pg_url})

    if not cases:
        print("Нет ни 'default', ни каналов с непустым пулом — нечего проверять.")
        sys.exit(1)

    print(f"Клиент: {args.client_folder} | сайт: {base_url} | случаев: {len(cases)}")

    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        viewports = [("desktop", 1280, 900)] + ([] if args.desktop_only else [("mobile", 390, 844)])
        for case in cases:
            for vp_name, w, h in viewports:
                # новый контекст на каждый прогон: Ringostat помнит UTM-сессию посетителя, иначе следующий прогон
                # получает номер предыдущего (проверено 2026-10-02)
                ctx = browser.new_context(user_agent=case.get("ua") or UA, viewport={"width": w, "height": h})
                page = ctx.new_page()
                try:
                    res = check_one(page, case.get("url") or base_url, case["utm"], case["pool"], args.wait_ms, ignore,
                                    tuple(args.click), tuple(args.scope))
                except Exception as e:
                    res = {"utm": case["utm"], "url": case.get("url") or base_url, "pool": case["pool"], "found": [], "matched": [], "bad": [],
                           "info": [], "ok": False, "page_ok": False, "scopes": [], "click_failed": isinstance(e, ClickError),
                           "error": str(e)[:300 if isinstance(e, ClickError) else 150]}
                    print(f"    ошибка прогона: {res['error']}")
                finally:
                    ctx.close()
                res["name"] = f"{case['name']} [{vp_name}]"
                results.append(res)
                status = "OK" if res["ok"] else "ERROR" if res.get("click_failed") else "MISMATCH"
                label = f"{res['name']} {res['utm'] or '(без UTM)'}"
                pool_shown = f"{len(res['pool'])} номеров" if args.short_pool else res["pool"]
                page_note = ""
                if args.scope and not res.get("error"):
                    page_note = f" | страница целиком: {'OK' if res['page_ok'] else 'MISMATCH'}"
                print(f"[{status}] {label} -> пул {pool_shown}, нашли {res['found']}{page_note}")
                for s in res["scopes"]:
                    print(f"    scope {s['scope']!r} финал ({args.wait_ms} мс): {'OK' if s['final']['ok'] else 'НЕ OK'}: "
                          f"{scope_to_str(s['final'])}")
                    print(f"    scope {s['scope']!r} ранняя (~{SCOPE_EARLY_MS} мс): {scope_to_str(s['early'])}")
                    if scope_warning(s):
                        print(f"    [WARN] scope {s['scope']!r}: {scope_warning(s)}")
                seen_bad = set()
                for b in res["bad"]:
                    key = (b["kind"], b["section"], b["cls"], tuple(b["outside"]))
                    if key in seen_bad:
                        continue
                    seen_bad.add(key)
                    print(f"    !! не из пула {b['outside']}: {b['kind']} section={b['section'] or '-'} "
                          f"class={b['cls'] or '-'} href={b['href'] or '-'} text={b['text']!r} "
                          f"{'видим' if b['visible'] else 'скрыт'}")
                for i in res.get("info", [])[:3]:
                    print(f"    i  справочно (мессенджер, не подменяется): href={i['href']} text={i['text']!r}")
        browser.close()

    mismatches = [r for r in results if not r["ok"]]

    out_dir = VAULT_ROOT / "Клиенты" / args.client_folder / "Статистика"
    out_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    out_path = out_dir / f"phone_swap_check_{timestamp}.csv"
    with open(out_path, "w", encoding="utf-8") as f:
        extended = bool(args.click or args.scope)  # без --click/--scope формат CSV прежний
        extra_header = ",page_ok,scope_early,scope_final,scope_ok,warning,error" if extended else ""
        f.write(f"channel,utm,pool,found,matched,ok{extra_header}\n")
        for r in results:
            utm_str = ";".join(f"{k}={v}" for k, v in r["utm"].items()) or "default"
            pool_str = "|".join(r["pool"])
            found_str = "|".join(r["found"])
            matched_str = "|".join(r["matched"])
            extra = ""
            if extended:
                scopes = r["scopes"]
                early = " || ".join(f"[{s['scope']}] {scope_to_str(s['early'])}" for s in scopes)
                final = " || ".join(f"[{s['scope']}] {scope_to_str(s['final'])}" for s in scopes)
                scope_ok = all(s["final"]["ok"] for s in scopes) if scopes else ""
                warning = " || ".join(f"[{s['scope']}] {scope_warning(s)}" for s in scopes if scope_warning(s))
                extra = (f",{r['page_ok']},{csv_cell(early)},{csv_cell(final)},{scope_ok},"
                         f"{csv_cell(warning)},{csv_cell(r.get('error', ''))}")
            f.write(f'"{r["name"]}","{utm_str}","{pool_str}","{found_str}","{matched_str}",{r["ok"]}{extra}\n')

    print(f"\nСохранено: {out_path}")
    if mismatches:
        print(f"\n{len(mismatches)} из {len(results)} случаев НЕ прошли проверку.")
        sys.exit(1)
    else:
        print("\nВсе случаи прошли проверку.")


if __name__ == "__main__":
    main()
