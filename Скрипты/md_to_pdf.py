#!/usr/bin/env python
# coding: utf-8
"""Markdown -> HTML -> PDF в спокойном минималистичном оформлении (отчёты клиенту и руководителю).

Зачем: отдать готовый текст из вики (*.md) читаемым PDF без ручной вёрстки.
Что делает: читает один markdown-файл, отбрасывает YAML frontmatter, собирает HTML и печатает
PDF A4 (книжная) через Chromium из Playwright. Буквы и цифры текста не меняет: неразрывность
чисел делается стилем (nowrap), а не заменой символов. После печати читает PDF обратно (pypdf)
и сверяет, что все слова источника на месте; код возврата 1, если чего-то не хватает.
Общий скрипт: клиентских значений в коде нет.

Режимы: один - локальная сборка. Читает --in, пишет --out (и по просьбе HTML и PNG-превью).
Во внешние системы ничего не пишет, сеть не использует (все http/https-запросы страницы
отменяются, шрифты системные, сырой HTML в markdown не исполняется).

Оформление:
  - числовые колонки таблиц (по содержимому ячеек) - по правому краю, даты и текст - по левому;
    первая колонка всегда по левому краю; ширины колонок считаются по длине содержимого;
  - строки таблиц не рвутся между страницами; таблица до --keep-rows строк целиком на одной
    странице; заголовок держится вместе со следующим блоком; номера страниц внизу.

Ограничения: заголовки, абзацы, списки, таблицы, цитаты, код; wiki-ссылки [[...]] и callout-ы
Obsidian не преобразуются (останутся текстом, о [[...]] скрипт предупредит). Число вида 17.11
(точка как десятичный разделитель) может быть принято за дату и выровнено влево.

Пример:
  python Скрипты/md_to_pdf.py --in отчет.md --out отчет.pdf
  python Скрипты/md_to_pdf.py --in отчет.md --out отчет.pdf --footer "Подвал" --accent "#1f5c61" \
      --keep-html --preview-dir <папка для PNG страниц>

Зависимости: markdown-it-py, playwright (chromium), pypdf; для --preview-dir - pypdfium2.
Дата: 2026-12-04.
"""
from __future__ import annotations

import argparse
import html
import math
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

from markdown_it import MarkdownIt

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

DEFAULT_ACCENT = "#1f5c61"   # приглушённый тёмный сине-зелёный
DEFAULT_KEEP_ROWS = 18       # таблицу до стольких строк тела не разрывать между страницами
KEEP_LIST_ITEMS = 8          # список до стольких пунктов держать вместе с заголовком
MARGINS = {"top": "17mm", "bottom": "18mm", "left": "17mm", "right": "17mm"}

# --- неразрывные куски текста ---------------------------------------------------------------
_NUM = r"\d+(?:[  ]\d{3}(?!\d))*(?:[.,:]\d+)*"
_SIGN = r"(?:[  ]?[€%$₽])"
_WORD_UNIT = r"(?:[  ](?:тыс\.|млн|млрд|zł|PLN|EUR|USD))"
_DASH_TAIL = r"(?:[  ][-–—](?=\s|$))"
_NUM_CHUNK = rf"{_NUM}{_SIGN}?(?:[-–]{_NUM}{_SIGN}?)*{_WORD_UNIT}?{_DASH_TAIL}?"
NOWRAP_RE = re.compile(rf"(?<![\w.,])(?:{_NUM_CHUNK})|[^\s\d]+{_DASH_TAIL}")

# --- типы колонок ---------------------------------------------------------------------------
_DAY = r"(?:0?[1-9]|[12]\d|3[01])"
_DATE = rf"(?:{_DAY}[-–])?{_DAY}\.(?:0[1-9]|1[0-2])(?:\.\d{{2,4}})?"
DATE_CELL_RE = re.compile(rf"{_DATE}(?:\s?[-–]\s?{_DATE})?")
NUMERIC_CELL_RE = re.compile(
    r"(?:(?:около|примерно|более|менее|до|от|и|тыс\.|млн|млрд|шт\.|zł|PLN|EUR|USD"
    r"|\d+(?:[.,:  ]\d+)*|[~≈<>≤≥€%$₽/+×\-–—()])\s*)+"
)
EMPTY_CELLS = {"", "-", "–", "—"}


def strip_frontmatter(text: str) -> str:
    """Убирает YAML frontmatter в начале файла."""
    text = text.lstrip("﻿")
    match = re.match(r"---[ \t]*\r?\n.*?\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)", text, re.S)
    return text[match.end():] if match else text


def wrap_unbreakable(content: str) -> str:
    """Экранирует текст и оборачивает числа с единицами и «слово -» в nowrap."""
    out, pos = [], 0
    for match in NOWRAP_RE.finditer(content):
        out.append(html.escape(content[pos:match.start()], quote=False))
        out.append(f'<span class="nw">{html.escape(match.group(0), quote=False)}</span>')
        pos = match.end()
    out.append(html.escape(content[pos:], quote=False))
    return "".join(out)


def make_parser() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": False}).enable("table").enable("strikethrough")
    md.add_render_rule("text", lambda self, tokens, idx, options, env: wrap_unbreakable(tokens[idx].content))
    return md


def inline_text(token) -> str:
    """Видимый текст inline-токена без markdown-разметки."""
    parts = []
    for child in token.children or []:
        if child.type in ("text", "code_inline"):
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
    return "".join(parts).strip()


def top_blocks(tokens: list) -> list:
    """Делит поток токенов на блоки верхнего уровня."""
    blocks, current, depth = [], [], 0
    for token in tokens:
        current.append(token)
        depth += token.nesting
        if depth == 0:
            blocks.append(current)
            current = []
    return blocks


def table_rows(block: list) -> tuple[list, list]:
    """Возвращает (шапка, строки тела) как списки текстов ячеек."""
    head, body, row, in_head = [], [], None, False
    for token in block:
        if token.type == "thead_open":
            in_head = True
        elif token.type == "thead_close":
            in_head = False
        elif token.type == "tr_open":
            row = []
        elif token.type == "tr_close":
            if in_head:
                head = row
            else:
                body.append(row)
        elif token.type == "inline" and row is not None:
            row.append(inline_text(token))
    return head, body


def column_kind(values: list) -> str:
    filled = [v for v in values if v not in EMPTY_CELLS]
    if not filled:
        return "text"
    if all(DATE_CELL_RE.fullmatch(v) for v in filled):
        return "date"
    if all(re.search(r"\d", v) and NUMERIC_CELL_RE.fullmatch(v) for v in filled):
        return "num"
    return "text"


def longest_chunk(text: str) -> int:
    """Длина самого длинного куска, который нельзя перенести."""
    glued = NOWRAP_RE.sub(lambda m: m.group(0).replace(" ", " ").replace(" ", " "), text)
    return max((len(part) for part in glued.split(" ")), default=0)


def column_widths(head: list, body: list, kinds: list) -> list:
    """Ширины колонок в процентах.

    Колонка получает минимум под самое длинное неразрывное слово, остаток делится по объёму текста
    (корень из средней и наибольшей длины ячейки), чтобы длинные колонки не раздавливали короткие.
    """
    capacity = 100.0   # примерно столько знаков таблицы помещается в строку A4
    columns = len(head)
    mins, weights = [], []
    for i in range(columns):
        cells = [row[i] for row in body] or [""]
        everything = cells + [head[i]]
        if kinds[i] == "date":
            width = max(len(v) for v in cells) + 4
            mins.append(max(width, longest_chunk(head[i]) + 4))
            weights.append(0.0)
            continue
        mins.append(max(longest_chunk(v) for v in everything) * 1.1 + 3)
        average = sum(len(v) for v in cells) / len(cells)
        longest = max(len(v) for v in cells)
        if kinds[i] == "num":
            weights.append(math.sqrt(max(longest, len(head[i]) * 0.6, 6)))
        else:
            weights.append(math.sqrt((average + longest) / 2 + len(head[i]) * 0.3 + 1) * 1.15)
    # числовые колонки одной таблицы - одинаковой ширины, так их легче сравнивать
    numeric = [i for i in range(columns) if kinds[i] == "num"]
    if numeric:
        top_min = max(mins[i] for i in numeric)
        top_weight = max(weights[i] for i in numeric)
        for i in numeric:
            mins[i], weights[i] = top_min, top_weight
    # таблица «подпись + числа»: подписи строк по возможности в одну строку, но не шире 45%
    if numeric and len(numeric) == columns - 1 and kinds[0] == "text":
        wanted = min(max(len(row[0]) for row in body) * 1.08 + 3, 45.0)
        if wanted + sum(mins[i] for i in numeric) <= capacity:
            mins[0] = max(mins[0], wanted)
    widths = [0.0] * columns
    fixed: set = {i for i in range(columns) if weights[i] == 0.0}
    for i in fixed:
        widths[i] = mins[i]
    while True:
        free = capacity - sum(widths[i] for i in fixed)
        total_weight = sum(weights[i] for i in range(columns) if i not in fixed) or 1.0
        short = []
        for i in range(columns):
            if i not in fixed:
                widths[i] = free * weights[i] / total_weight
                if widths[i] < mins[i]:
                    short.append(i)
        if not short:
            break
        for i in short:
            widths[i] = mins[i]
            fixed.add(i)
    total = sum(widths) or 1.0
    return [100.0 * w / total for w in widths]


def render_table(md: MarkdownIt, block: list, keep_rows: int) -> str:
    head, body = table_rows(block)
    kinds = [column_kind([row[i] for row in body]) for i in range(len(head))]
    if kinds and kinds[0] == "num":
        kinds[0] = "text"
    column, row_index, in_body = 0, -1, False
    for token in block:
        if token.type == "tbody_open":
            in_body = True
        elif token.type == "tr_open":
            column = 0
            if in_body:
                row_index += 1
                row = body[row_index]
                # пустая первая ячейка - продолжение группы предыдущей строки
                if row_index and row and row[0] == "":
                    token.attrSet("class", "cont")
        elif token.type in ("th_open", "td_open"):
            token.attrs.pop("style", None)
            token.attrSet("class", kinds[column])
            column += 1
    rendered = md.renderer.render(block, md.options, {})
    cols = "".join(f'<col style="width:{w:.2f}%">' for w in column_widths(head, body, kinds))
    classes = ["keep"] if len(body) <= keep_rows else []
    return re.sub(r"<table>", f'<table class="{" ".join(classes)}"><colgroup>{cols}</colgroup>', rendered, count=1)


def is_small(block: list, keep_rows: int) -> bool:
    kind = block[0].type
    if kind == "table_open":
        return len(table_rows(block)[1]) <= keep_rows
    if kind in ("bullet_list_open", "ordered_list_open"):
        return sum(1 for t in block if t.type == "list_item_open") <= KEEP_LIST_ITEMS
    return True


def build_body(md: MarkdownIt, source: str, keep_rows: int) -> tuple[str, str, list]:
    """Возвращает (html тела, заголовок документа, видимые строки текста для проверки)."""
    blocks = top_blocks(md.parse(source))
    title, visible = "", []
    for block in blocks:
        for i, token in enumerate(block):
            if token.type == "inline":
                visible.append(inline_text(token))
                if not title and i and block[i - 1].type == "heading_open":
                    title = inline_text(token)
            elif token.type in ("fence", "code_block"):
                visible.append(token.content)

    rendered = [
        render_table(md, b, keep_rows) if b[0].type == "table_open" else md.renderer.render(b, md.options, {})
        for b in blocks
    ]
    out, i = [], 0
    while i < len(blocks):
        if blocks[i][0].type != "heading_open":
            out.append(rendered[i])
            i += 1
            continue
        j = i
        while j < len(blocks) and blocks[j][0].type == "heading_open":
            j += 1
        # короткий вводный абзац идёт вместе с таблицей или списком после него
        if (j + 1 < len(blocks) and blocks[j][0].type == "paragraph_open"
                and blocks[j + 1][0].type in ("table_open", "bullet_list_open", "ordered_list_open")
                and is_small(blocks[j + 1], keep_rows)):
            j += 2
        elif j < len(blocks) and is_small(blocks[j], keep_rows):
            j += 1
        out.append('<div class="keep">\n' + "".join(rendered[i:j]) + "</div>\n")
        i = j
    return "".join(out), title, visible


def build_css(accent: str) -> str:
    return f"""
:root {{ --accent: {accent}; --text: #2f3739; --muted: #66767a; --line: #dde4e5; --soft: #f2f6f6; }}
* {{ box-sizing: border-box; }}
html {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
body {{ margin: 0; font-family: "Segoe UI", "Noto Sans", Arial, sans-serif; font-size: 10.25pt;
       line-height: 1.48; color: var(--text); font-variant-numeric: lining-nums tabular-nums; }}
.nw {{ white-space: nowrap; }}
h1, h2, h3, h4 {{ font-weight: 600; line-height: 1.25; break-after: avoid; }}
h1 {{ font-size: 17.5pt; color: var(--accent); margin: 0 0 6pt; padding-bottom: 9pt;
     border-bottom: 1pt solid var(--accent); }}
h2 {{ font-size: 12.75pt; color: var(--accent); margin: 17pt 0 7pt; }}
h3 {{ font-size: 10.75pt; color: var(--text); margin: 11pt 0 5pt; }}
h4 {{ font-size: 10.25pt; color: var(--muted); margin: 9pt 0 4pt; }}
p {{ margin: 0 0 7pt; orphans: 3; widows: 3; }}
ul, ol {{ margin: 0 0 8pt; padding-left: 15pt; }}
li {{ margin: 0 0 3.2pt; padding-left: 2pt; break-inside: avoid; orphans: 2; widows: 2; }}
li::marker {{ color: var(--accent); }}
li > p {{ margin: 0; }}
a {{ color: var(--accent); text-decoration: none; }}
div.keep {{ break-inside: avoid; }}
table {{ width: 100%; border-collapse: collapse; table-layout: fixed; margin: 4pt 0 11pt;
        font-size: 9.25pt; line-height: 1.38; }}
table.keep {{ break-inside: avoid; }}
thead {{ display: table-header-group; }}
tr {{ break-inside: avoid; }}
th, td {{ padding: 4.4pt 6pt; vertical-align: top; text-align: left; border: 0;
         border-bottom: 0.6pt solid var(--line); }}
th {{ font-weight: 600; color: var(--accent); background: var(--soft); vertical-align: bottom;
     border-bottom: 0.9pt solid var(--accent); }}
th.num, td.num {{ text-align: right; }}
td.date {{ white-space: nowrap; }}
tr.cont td:first-child {{ border-top: 0; }}
tbody tr:has(+ tr.cont) td:first-child {{ border-bottom-color: transparent; }}
blockquote {{ margin: 0 0 8pt; padding: 0 0 0 10pt; border-left: 1.5pt solid var(--accent); color: var(--muted); }}
code {{ font-family: Consolas, monospace; font-size: 0.94em; }}
pre {{ background: var(--soft); padding: 7pt 9pt; white-space: pre-wrap; font-size: 8.8pt; }}
hr {{ border: 0; border-top: 0.6pt solid var(--line); margin: 12pt 0; }}
img {{ max-width: 100%; }}
@media screen {{ body {{ width: 176mm; margin: 0 auto; padding: 12mm 0; }} }}
"""


def build_html(body: str, title: str, accent: str, base_uri: str) -> str:
    return (
        '<!doctype html>\n<html lang="ru">\n<head>\n<meta charset="utf-8">\n'
        f'<base href="{html.escape(base_uri)}">\n<title>{html.escape(title)}</title>\n'
        f"<style>{build_css(accent)}</style>\n</head>\n<body>\n{body}</body>\n</html>\n"
    )


def footer_template(text: str) -> str:
    return (
        '<div style="width:100%; padding:0 17mm; display:flex; justify-content:space-between;'
        " font-family:'Segoe UI',Arial,sans-serif; font-size:8pt; color:#8b979a;\">"
        f"<span>{html.escape(text)}</span>"
        '<span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>'
    )


def print_pdf(html_path: Path, out_path: Path, footer: str) -> None:
    from playwright.sync_api import sync_playwright

    blocked: list = []

    def guard(route):
        if route.request.url.startswith(("file:", "data:", "about:")):
            route.continue_()
        else:
            blocked.append(route.request.url)
            route.abort()

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.route("**/*", guard)
            page.goto(html_path.as_uri(), wait_until="load")
            page.pdf(
                path=str(out_path), format="A4", margin=MARGINS, print_background=True,
                display_header_footer=True, header_template="<span></span>",
                footer_template=footer_template(footer),
            )
        finally:
            browser.close()
    if blocked:
        print(f"Предупреждение: отменено сетевых запросов: {len(blocked)} (внешние ресурсы в PDF не попали)")


def check_pdf(pdf_path: Path, visible: list) -> tuple[int, int, list]:
    """Читает PDF обратно: (страниц, слов в источнике, слова, которых не хватает)."""
    from pypdf import PdfReader

    reader = PdfReader(str(pdf_path))
    joined = re.sub(r"\s+", "", "".join(page.extract_text() or "" for page in reader.pages))
    words = Counter(word for line in visible for word in line.split())
    missing = [word for word, count in words.items() if joined.count(word) < count]
    return len(reader.pages), sum(words.values()), missing


def render_previews(pdf_path: Path, folder: Path, dpi: int) -> list:
    import pypdfium2 as pdfium

    folder.mkdir(parents=True, exist_ok=True)
    document = pdfium.PdfDocument(str(pdf_path))
    paths = []
    try:
        for number in range(len(document)):
            target = folder / f"{pdf_path.stem}_стр{number + 1}.png"
            document[number].render(scale=dpi / 72).to_pil().save(target)
            paths.append(target)
    finally:
        document.close()
    return paths


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Markdown -> PDF (A4, минималистичное оформление). Только локальные файлы, без сети.")
    parser.add_argument("--in", dest="source", required=True, help="исходный .md (frontmatter в PDF не попадает)")
    parser.add_argument("--out", required=True, help="куда писать .pdf (существующий файл будет заменён)")
    parser.add_argument("--footer", default="", help="текст слева в подвале; номер страницы есть всегда")
    parser.add_argument("--accent", default=DEFAULT_ACCENT, help=f"акцентный цвет #RRGGBB (по умолчанию {DEFAULT_ACCENT})")
    parser.add_argument("--keep-html", action="store_true", help="сохранить промежуточный HTML рядом с PDF")
    parser.add_argument("--keep-rows", type=int, default=DEFAULT_KEEP_ROWS,
                        help=f"таблицу до стольких строк не разрывать (по умолчанию {DEFAULT_KEEP_ROWS})")
    parser.add_argument("--preview-dir", help="папка для PNG страниц готового PDF (проверка глазами, нужен pypdfium2)")
    parser.add_argument("--preview-dpi", type=int, default=96, help="разрешение PNG (по умолчанию 96)")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    source_path = Path(args.source).resolve()
    out_path = Path(args.out).resolve()
    if not source_path.is_file():
        print(f"Ошибка: нет файла {source_path}", file=sys.stderr)
        return 2
    if out_path.suffix.lower() != ".pdf":
        print("Ошибка: --out должен оканчиваться на .pdf", file=sys.stderr)
        return 2
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", args.accent):
        print("Ошибка: --accent задаётся как #RRGGBB", file=sys.stderr)
        return 2

    source = strip_frontmatter(source_path.read_text(encoding="utf-8-sig"))
    md = make_parser()
    body, title, visible = build_body(md, source, args.keep_rows)
    document = build_html(body, title or source_path.stem, args.accent, source_path.parent.as_uri() + "/")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    existed = out_path.stat().st_size if out_path.exists() else None
    with tempfile.TemporaryDirectory() as tmp:
        html_path = out_path.with_suffix(".html") if args.keep_html else Path(tmp) / "page.html"
        html_path.write_text(document, encoding="utf-8")
        try:
            print_pdf(html_path, out_path, args.footer)
        except PermissionError:
            print(f"Ошибка: не удаётся записать {out_path} - вероятно, файл открыт в просмотрщике", file=sys.stderr)
            return 1

    pages, words, missing = check_pdf(out_path, visible)
    was = "не было" if existed is None else f"{existed} байт"
    print(f"PDF: {out_path}")
    print(f"Было -> стало: {was} -> {out_path.stat().st_size} байт, страниц: {pages}")
    if args.keep_html:
        print(f"HTML: {out_path.with_suffix('.html')}")
    print(f"Проверка текста: слов в источнике {words}, не найдено в PDF разных слов: {len(missing)}")
    if missing:
        print("  не найдены: " + ", ".join(missing[:20]))
    if "[[" in source:
        print("Предупреждение: в тексте есть [[wiki-ссылки]], они попали в PDF как есть")
    if args.preview_dir:
        for path in render_previews(out_path, Path(args.preview_dir).resolve(), args.preview_dpi):
            print(f"PNG: {path}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
