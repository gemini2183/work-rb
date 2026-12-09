#!/usr/bin/env python
# coding: utf-8
"""Словарь маркеров по категориям в Google-таблице, стартовые (базисные) фразы для парсера и загрузка CSV листом
(2026-12-08).

Зачем: этапы 1-2 метода `База_знаний/Агенты/Сбор_семантики_маркеры_лог.md` и запись в таблицу готовых CSV (например
разметки подсказок парсера) без разовых скриптов. Категории, слова и разметку делает Claude или человек, скрипт делает
только механику и сам ничего не придумывает. Без привязки к клиенту, нише и таблице: всё задаётся аргументами.

Команды:
  show   ЧТЕНИЕ таблицы. Без --worksheet - список листов с размерами; с ним - каждая колонка одной строкой.
  freq   ЧТЕНИЕ локальных файлов с фразами (поисковые запросы, ключи, идеи Planner): частоты слов и пар соседних слов.
         Считается число РАЗНЫХ фраз со словом (одна фраза из нескольких файлов - один раз). Это словарь людей, а не
         объём спроса.
  build  Маркеры и фразы из spec. Без --execute только план (таблица читается, не меняется). С --execute создаёт два
         листа, пишет (RAW) и читает обратно со сравнением. Лист с таким именем, где что-то есть, - отказ без записи;
         существующий пустой лист заполняется; непустые листы не меняются и не удаляются.
         --json-phrases пишет локальный файл {"серия": [фразы]} для `keywordtool_collect.js` (и без --execute;
         существующий файл не перезаписывается).
  upload Готовый CSV новым листом: utf-8 (с BOM или без), разделитель - запятая, первая строка - шапка, колонки и
         порядок строк как в файле, значения пишутся как текст (RAW: «=», «+», «-» в начале не становятся формулой).
         Без --execute только план: число строк, шапка, 3 первые строки, «было -> станет». С --execute создаёт лист,
         закрепляет строку шапки, читает обратно и сравнивает. Правила для непустого и прочих листов - как у build.

spec (YAML, UTF-8):
  categories:                 # колонка листа маркеров: «номер. категория», слова со строки 2
    - name: "<категория>"
      words: [слово, "два слова"]
  groups:
    - name: "<группа фраз>"
      series: 1               # номер серии парсинга (по умолчанию 1)
      slots:                  # фраза = по одному слову из каждого слота, через пробел
        - [слово, синоним]
        - ["два слова"]
Каждое слово слота должно быть в какой-то категории. Слова yes / no / on / off в YAML брать в кавычки.

Доступ: сервисный аккаунт `_config.SERVICE_ACCOUNT_FILE`; для --execute ему нужна роль «Редактор» в таблице.

Примеры (из папки Скрипты):
    PYTHONUTF8=1 python semantics_markers_sheet.py show --spreadsheet <ID|URL> [--worksheet <лист>]
    PYTHONUTF8=1 python semantics_markers_sheet.py freq --files <A.csv> <B.csv> [--column <имя>] [--match <regex>] [--min 2] [--top 100]
    PYTHONUTF8=1 python semantics_markers_sheet.py build --spreadsheet <ID|URL> --spec <spec.yaml> \
        --markers-sheet <имя> --phrases-sheet <имя> [--json-phrases <файл.json>] [--execute]
    PYTHONUTF8=1 python semantics_markers_sheet.py upload --spreadsheet <ID|URL> --file <файл.csv> --sheet <имя> [--execute]
"""
import argparse
import csv
import io
import itertools
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

import gspread
import yaml
from google.oauth2.service_account import Credentials

from _config import SERVICE_ACCOUNT_FILE
from decision_sheet import col_letter, sheet_id_from

PARSER_TABS = 3            # подсказки, вопросы, предлоги в keywordtool_collect.js
PARSER_PAGES_SEEN = 76     # П-090: на 77-й странице подряд сайт показал проверку «не бот»
MAX_COMBINATIONS = 20000
MAX_CELL_CHARS = 50000     # предел Google Таблиц на одну ячейку
PHRASES_HEADER = ["№", "фраза", "группа", "серия", "из каких категорий"]
# названия колонки с фразой, по убыванию приоритета (после приведения к нижнему регистру, «_» = пробел)
PHRASE_COLUMNS = ["search term", "search query", "поисковый запрос", "keyword", "keyword text", "ключевое слово",
                  "ключевая фраза", "query", "phrase", "фраза", "запрос", "term"]


# ---------------------------------------------------------------- таблица
def open_spreadsheet(arg, write=False):
    scope = "https://www.googleapis.com/auth/spreadsheets" + ("" if write else ".readonly")
    creds = Credentials.from_service_account_file(str(SERVICE_ACCOUNT_FILE), scopes=[scope])
    try:
        return gspread.authorize(creds).open_by_key(sheet_id_from(arg))
    except (gspread.exceptions.SpreadsheetNotFound, PermissionError):
        raise SystemExit("Таблица не найдена или не открыта сервисному аккаунту.")


def read_all(ss, worksheets, render="FORMATTED_VALUE"):
    """Значения нескольких листов одним запросом: {id листа: строки}."""
    if not worksheets:
        return {}
    ranges = ["'" + ws.title.replace("'", "''") + "'" for ws in worksheets]
    got = ss.values_batch_get(ranges, params={"valueRenderOption": render})["valueRanges"]
    return {ws.id: part.get("values", []) for ws, part in zip(worksheets, got)}


def trimmed(values):
    """Матрица строк без пустых хвостов - для сравнения «записано / прочитано»."""
    out = []
    for row in values:
        row = [str(x) for x in row]
        while row and row[-1] == "":
            row.pop()
        out.append(row)
    while out and not out[-1]:
        out.pop()
    return out


def filled_size(values):
    t = trimmed(values)
    return len(t), max((len(r) for r in t), default=0)


# ---------------------------------------------------------------- show
def cmd_show(a):
    ss = open_spreadsheet(a.spreadsheet)
    sheets = ss.worksheets()
    if not a.worksheet:
        data = read_all(ss, sheets)
        print(f"Таблица «{ss.title}»: листов {len(sheets)}")
        for ws in sheets:
            rows, cols = filled_size(data[ws.id])
            print(f"  «{ws.title}»: заполнено строк {rows}, колонок {cols}; сетка {ws.row_count} x {ws.col_count}")
        return
    ws = next((w for w in sheets if w.title == a.worksheet), None)
    if ws is None:
        raise SystemExit(f"Листа «{a.worksheet}» нет. Есть: " + ", ".join(f"«{w.title}»" for w in sheets))
    values = ws.get_all_values()
    rows, cols = filled_size(values)
    print(f"Таблица «{ss.title}», лист «{ws.title}»: заполнено строк {rows}, колонок {cols}")
    for c in range(cols):
        column = [" ".join(str(r[c]).split()) if c < len(r) else "" for r in values]
        words = [w for w in column[1:] if w]
        if not column[0] and not words:
            continue
        print(f"{col_letter(c)} [{column[0] or 'без заголовка'}] ({len(words)}): {' | '.join(words)}")


# ---------------------------------------------------------------- freq
def decode(path):
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"
    if b"\x00" in raw[:200]:
        return raw.decode("utf-16-le"), "utf-16-le"
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1251"), "cp1251"


def norm_header(x):
    return " ".join(str(x).replace("_", " ").split()).lower()


def read_phrases(path, column):
    """(фразы, пометка о том, как прочитан файл). Строка заголовка ищется среди первых 20 (у выгрузок бывает преамбула)."""
    text, encoding = decode(path)
    wanted = [norm_header(column)] if column else PHRASE_COLUMNS
    for delimiter, label in (("\t", "таб"), (",", "запятая"), (";", "точка с запятой")):
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
        for i, row in enumerate(rows[:20]):
            names = [norm_header(x) for x in row]
            hit = next((w for w in wanted if w in names), None)
            if hit is None:
                continue
            c = names.index(hit)
            phrases = [r[c] for r in rows[i + 1:] if c < len(r)]
            return phrases, f"{encoding}, разделитель {label}, колонка «{row[c]}», строка заголовка {i + 1}"
    lines = [x for x in text.splitlines() if x.strip()]
    if not column and lines and not any("\t" in x or "," in x or ";" in x for x in lines):
        return lines, f"{encoding}, одна колонка без заголовка - каждая строка считается фразой"
    first = lines[0][:200] if lines else "(файл пуст)"
    what = f"колонки «{column}» нет" if column else "колонку с фразой определить не удалось, задайте --column"
    raise SystemExit(f"{path}: {what}. Первая строка файла: {first}")


def cmd_freq(a):
    try:
        match = re.compile(a.match, re.IGNORECASE) if a.match else None
    except re.error as e:
        raise SystemExit(f"--match: неверное регулярное выражение: {e}")
    unique, total_rows = set(), 0
    for name in a.files:
        path = Path(name)
        if not path.is_file():
            raise SystemExit(f"Файла нет: {path}")
        phrases, how = read_phrases(path, a.column)
        phrases = [" ".join(p.split()).lower() for p in phrases]
        phrases = [p for p in phrases if p and p != "--" and not p.startswith(("total:", "итого:"))]
        total_rows += len(phrases)
        unique.update(phrases)
        print(f"{path.name}: строк с фразой {len(phrases)} ({how})")
    chosen = [p for p in unique if not match or match.search(p)]
    words, pairs = Counter(), Counter()
    for p in chosen:
        tokens = re.findall(r"[^\W_]+(?:['’\-][^\W_]+)*", p)
        words.update(set(tokens))
        pairs.update({f"{x} {y}" for x, y in zip(tokens, tokens[1:])})
    print(f"Всего строк {total_rows}, разных фраз {len(unique)}" + (f", подходят под --match {len(chosen)}" if match else "")
          + f". Число = в скольких разных фразах встречается; порог --min {a.min}, не больше --top {a.top}.")
    for title, counter in (("СЛОВА", words), ("ПАРЫ СЛОВ", pairs)):
        items = sorted(((k, n) for k, n in counter.items() if n >= a.min), key=lambda kv: (-kv[1], kv[0]))
        shown = items[:a.top]
        print(f"\n{title}: всего разных {len(counter)}, прошли порог {len(items)}, показано {len(shown)}")
        for i in range(0, len(shown), 8):
            print("  " + " | ".join(f"{k} {n}" for k, n in shown[i:i + 8]))


# ---------------------------------------------------------------- build: spec и фразы
def clean_word(x, where):
    if isinstance(x, bool) or x is None or isinstance(x, (list, dict)):
        raise SystemExit(f"spec, {where}: «{x}» не строка. Слова yes / no / on / off / null берите в кавычки.")
    word = " ".join(str(x).split())
    if not word:
        raise SystemExit(f"spec, {where}: пустое слово")
    return word


def load_spec(path):
    try:
        spec = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as e:
        raise SystemExit(f"spec не прочитан: {e}")
    if not isinstance(spec, dict) or not spec.get("categories") or not spec.get("groups"):
        raise SystemExit("spec: нужны непустые разделы categories и groups")
    categories, notes, seen_names = [], [], set()
    for n, cat in enumerate(spec["categories"], 1):
        if not isinstance(cat, dict) or not cat.get("name") or not isinstance(cat.get("words"), list) or not cat["words"]:
            raise SystemExit(f"spec, категория {n}: нужны name и непустой список words")
        name = " ".join(str(cat["name"]).split())
        if name.lower() in seen_names:
            raise SystemExit(f"spec: категория «{name}» повторяется")
        seen_names.add(name.lower())
        words = {}
        for x in cat["words"]:
            w = clean_word(x, f"категория «{name}»")
            if w.lower() in words:
                notes.append(f"категория «{name}»: повтор слова «{w}» убран")
            else:
                words[w.lower()] = w
        categories.append((name, words))
    groups = []
    for n, g in enumerate(spec["groups"], 1):
        if not isinstance(g, dict) or not g.get("name") or not isinstance(g.get("slots"), list) or not g["slots"]:
            raise SystemExit(f"spec, группа {n}: нужны name и непустой список slots")
        name = " ".join(str(g["name"]).split())
        series = g.get("series", 1)
        if isinstance(series, bool) or not isinstance(series, int):
            raise SystemExit(f"spec, группа «{name}»: series должен быть целым числом")
        slots = []
        for k, slot in enumerate(g["slots"], 1):
            if not isinstance(slot, list) or not slot:
                raise SystemExit(f"spec, группа «{name}», слот {k}: нужен непустой список слов в квадратных скобках")
            slots.append([clean_word(x, f"группа «{name}», слот {k}") for x in slot])
        groups.append((name, series, slots))
    return categories, groups, notes


def make_phrases(categories, groups):
    """([(№, фраза, группа, серия, категории)], число убранных дублей). Дубль остаётся в более ранней серии."""
    where = {}                       # слово в нижнем регистре -> (написание из категории, [категории])
    for name, words in categories:
        for key, w in words.items():
            where.setdefault(key, (w, []))[1].append(name)
    missing = [f"«{w}» (группа «{g}»)" for g, _, slots in groups for slot in slots for w in slot if w.lower() not in where]
    if missing:
        raise SystemExit("spec: слова слотов, которых нет ни в одной категории: " + ", ".join(dict.fromkeys(missing))
                         + ". Ничего не записано.")
    total = sum(math.prod(len(s) for s in slots) for _, _, slots in groups)
    if total > MAX_COMBINATIONS:
        raise SystemExit(f"Сочетаний {total}, больше предела {MAX_COMBINATIONS}. Разделите или сократите слоты.")
    rows, seen, dups = [], set(), 0
    for name, series, slots in sorted(groups, key=lambda g: g[1]):
        for combo in itertools.product(*slots):
            phrase = " ".join(where[w.lower()][0] for w in combo)
            if phrase.lower() in seen:
                dups += 1
                continue
            seen.add(phrase.lower())
            cats = " + ".join("/".join(where[w.lower()][1]) for w in combo)
            rows.append((len(rows) + 1, phrase, name, series, cats))
    return rows, dups


def marker_matrix(categories):
    columns = [[f"{n}. {name}"] + list(words.values()) for n, (name, words) in enumerate(categories, 1)]
    return [list(r) for r in itertools.zip_longest(*columns, fillvalue="")]


def print_plan(categories, groups, rows, dups, notes):
    print(f"КАТЕГОРИИ ({len(categories)}):")
    for n, (name, words) in enumerate(categories, 1):
        print(f"  {n}. {name}: слов {len(words)}")
    for note in notes:
        print("  внимание: " + note)
    used = {w.lower() for _, _, slots in groups for slot in slots for w in slot}
    unused = [name for name, words in categories if not used & set(words)]
    if unused:
        print("  категории без единого слова во фразах: " + ", ".join(unused))
    print(f"\nФРАЗЫ: {len(rows)}, убрано дублей {dups}")
    empty = [name for name, _, _ in groups if not any(r[2] == name for r in rows)]
    if empty:
        print("  группы, где все фразы оказались дублями: " + ", ".join(empty))
    last = None
    for no, phrase, group, series, cats in rows:
        if (series, group) != last:
            last = (series, group)
            print(f"-- серия {series}, группа «{group}»")
        print(f"{no}. {phrase}  [{cats}]")
    print("\nПО СЕРИЯМ:")
    for series, count in sorted(Counter(r[3] for r in rows).items()):
        pages = count * PARSER_TABS
        warn = f" - больше {PARSER_PAGES_SEEN} подряд, возможна проверка «не бот» (П-090)" if pages > PARSER_PAGES_SEEN else ""
        print(f"  серия {series}: фраз {count}, страниц парсера {pages}{warn}")
    print(f"  всего: фраз {len(rows)}, страниц парсера {len(rows) * PARSER_TABS}")


# ---------------------------------------------------------------- запись и сверка (build и upload)
def check_targets(ss, targets):
    """Состояние до записи: печатает «было -> станет» по целевым листам [(имя, матрица)]; непустой лист - отказ."""
    sheets = ss.worksheets()
    by_title = {ws.title.lower(): ws for ws in sheets}
    # FORMULA: формула с пустым результатом тоже считается содержимым
    before = read_all(ss, sheets, render="FORMULA")
    print(f"\nТАБЛИЦА «{ss.title}», было -> станет:")
    busy = []
    for title, matrix in targets:
        ws = by_title.get(title.lower())
        size = f"строк {len(matrix)}, колонок {max(len(r) for r in matrix)}"
        if ws is None:
            print(f"  «{title}»: листа нет -> новый лист, {size}")
        elif not any(str(x) != "" for r in before[ws.id] for x in r):
            print(f"  «{ws.title}»: лист есть и пуст -> будет заполнен, {size}")
        else:
            r_, c_ = filled_size(before[ws.id])
            print(f"  «{ws.title}»: лист есть и НЕ пуст (строк {r_}, колонок {c_}) -> отказ")
            busy.append(ws.title)
    if busy:
        raise SystemExit("ОТКАЗ: лист не пуст: " + ", ".join(f"«{t}»" for t in busy)
                         + ". В таблицу ничего не записано. Задайте другое имя листа.")
    return sheets, by_title, before


def write_and_verify(ss, targets, state, freeze_rows=0):
    """Пишет матрицы (RAW), читает обратно, сравнивает их и прочие листы. Расхождение - код выхода 1."""
    sheets, by_title, before = state
    written = {}
    try:
        for title, matrix in targets:
            n_rows, n_cols = len(matrix), max(len(r) for r in matrix)
            ws = by_title.get(title.lower())
            if ws is None:
                ws = ss.add_worksheet(title, rows=n_rows + 20, cols=max(n_cols, 8))
            elif ws.row_count < n_rows or ws.col_count < n_cols:
                ws.resize(rows=max(ws.row_count, n_rows), cols=max(ws.col_count, n_cols))
            written[ws.id] = (ws, matrix)
            ws.update(range_name="A1", values=matrix, value_input_option="RAW")
            if freeze_rows:
                ws.freeze(rows=freeze_rows)
    except gspread.exceptions.APIError as e:
        done = ", ".join(f"«{ws.title}»" for ws, _ in written.values()) or "ни одного"
        raise SystemExit(f"Ошибка записи: {e}\nЗатронутые листы: {done}. Проверьте их командой show.")

    bad = 0
    print("\nПРОЧИТАНО ОБРАТНО:")
    for ws, matrix in written.values():
        want, have = trimmed(matrix), trimmed(ws.get_all_values())
        diff = sum(1 for x, y in itertools.zip_longest(want, have, fillvalue=[])
                   for p, q in itertools.zip_longest(x, y, fillvalue="") if p != q)
        bad += diff
        print(f"  «{ws.title}»: строк {len(have)} из {len(want)}, несовпавших ячеек {diff}")
    others = [ws for ws in sheets if ws.id not in written]
    now = {ws.id: ws for ws in ss.worksheets()}
    gone = [ws.title for ws in others if ws.id not in now]
    after = read_all(ss, [ws for ws in others if ws.id in now], render="FORMULA")
    changed = [ws.title for ws in others if ws.id in after and trimmed(after[ws.id]) != trimmed(before[ws.id])]
    print(f"  прочие листы: {len(others)}, исчезли {len(gone)}, изменились значения у {len(changed)}"
          + (f": {', '.join(gone + changed)}" if gone or changed else ""))
    if freeze_rows:
        for ws_id in written:
            frozen = now[ws_id].frozen_row_count if ws_id in now else 0
            print(f"  «{written[ws_id][0].title}»: закреплено строк {frozen} (нужно {freeze_rows})")
            bad += frozen != freeze_rows
    if bad or gone or changed:
        sys.exit(1)


# ---------------------------------------------------------------- build
def cmd_build(a):
    if a.markers_sheet.strip().lower() == a.phrases_sheet.strip().lower():
        raise SystemExit("--markers-sheet и --phrases-sheet должны различаться")
    json_path = Path(a.json_phrases) if a.json_phrases else None
    if json_path and json_path.exists():
        raise SystemExit(f"Файл уже есть, не перезаписываю: {json_path.resolve()}")
    categories, groups, notes = load_spec(a.spec)
    rows, dups = make_phrases(categories, groups)
    targets = [(a.markers_sheet.strip(), marker_matrix(categories)),
               (a.phrases_sheet.strip(), [PHRASES_HEADER] + [list(r) for r in rows])]
    print_plan(categories, groups, rows, dups, notes)

    ss = open_spreadsheet(a.spreadsheet, write=a.execute)
    state = check_targets(ss, targets)
    if json_path:                    # после проверки листов: отказ не должен оставлять файл, мешающий повторному запуску
        by_series = {}
        for r in rows:
            by_series.setdefault(str(r[3]), []).append(r[1])
        json_path.write_text(json.dumps(by_series, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nФразы по сериям (локальный файл): {json_path.resolve()}")
    if not a.execute:
        print("\nСУХОЙ ПРОГОН: в таблицу ничего не записано. Для записи добавьте --execute.")
        return
    write_and_verify(ss, targets, state)


# ---------------------------------------------------------------- upload
def read_csv_matrix(path):
    """Строки CSV как есть (первая - шапка), дополненные пустыми ячейками до ширины шапки."""
    if not path.is_file():
        raise SystemExit(f"Файла нет: {path}")
    try:
        text = path.read_bytes().decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    except UnicodeDecodeError as e:
        raise SystemExit(f"{path}: файл не в utf-8 ({e}). Пересохраните в utf-8.")
    except csv.Error as e:
        raise SystemExit(f"{path}: CSV не разобран: {e}")
    while rows and not any(rows[-1]):          # пустые строки в конце файла не пишутся
        rows.pop()
    if not rows or not any(rows[0]):
        raise SystemExit(f"{path}: нет шапки в первой строке")
    if len(rows) < 2:
        raise SystemExit(f"{path}: кроме шапки строк нет")
    width = len(rows[0])
    for n, row in enumerate(rows, 1):
        while len(row) > width and row[-1] == "":
            row.pop()
        if len(row) > width:
            raise SystemExit(f"{path}: в записи {n} ячеек {len(row)}, в шапке {width}. Проверьте кавычки и запятые.")
        if any(len(x) > MAX_CELL_CHARS for x in row):
            raise SystemExit(f"{path}: в записи {n} ячейка длиннее {MAX_CELL_CHARS} знаков")
    return [[x.replace("\r\n", "\n") for x in row] + [""] * (width - len(row)) for row in rows]


def cmd_upload(a):
    title = a.sheet.strip()
    if not title:
        raise SystemExit("--sheet: пустое имя листа")
    path = Path(a.file)
    matrix = read_csv_matrix(path)
    data = matrix[1:]
    print(f"ФАЙЛ {path.resolve()}: строк данных {len(data)}, колонок {len(matrix[0])} (разделитель - запятая)")
    print("  шапка: " + json.dumps(matrix[0], ensure_ascii=False))
    for n, row in enumerate(data[:3], 1):
        print(f"  строка {n}: " + json.dumps(row, ensure_ascii=False))
    risky = sum(1 for row in data for x in row if x.startswith(("=", "+", "-")))
    print(f"  значений с «=», «+», «-» в начале: {risky} (пишутся как текст, RAW)")

    ss = open_spreadsheet(a.spreadsheet, write=a.execute)
    targets = [(title, matrix)]
    state = check_targets(ss, targets)
    if not a.execute:
        print("\nСУХОЙ ПРОГОН: в таблицу ничего не записано. Для записи добавьте --execute.")
        return
    write_and_verify(ss, targets, state, freeze_rows=1)


def main():
    ap = argparse.ArgumentParser(description="Маркеры по категориям в Google-таблице, стартовые фразы для парсера и "
                                             "загрузка CSV листом. Запись в таблицу только build / upload с --execute.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("show", help="ЧТЕНИЕ: листы таблицы или колонки одного листа")
    s.add_argument("--spreadsheet", required=True, help="ID или URL таблицы")
    s.add_argument("--worksheet", help="имя листа; без него - список листов")
    s.set_defaults(f=cmd_show)
    f = sub.add_parser("freq", help="ЧТЕНИЕ: частоты слов и пар слов по файлам с фразами")
    f.add_argument("--files", nargs="+", required=True)
    f.add_argument("--column", help="имя колонки с фразой (по умолчанию определяется само)")
    f.add_argument("--match", help="regex без учёта регистра: считать только подходящие фразы")
    f.add_argument("--min", type=int, default=2, help="минимум фраз со словом (по умолчанию 2)")
    f.add_argument("--top", type=int, default=100, help="сколько строк показать (по умолчанию 100)")
    f.set_defaults(f=cmd_freq)
    b = sub.add_parser("build", help="маркеры и фразы из spec; без --execute только план")
    b.add_argument("--spreadsheet", required=True, help="ID или URL таблицы")
    b.add_argument("--spec", required=True, help="YAML с categories и groups")
    b.add_argument("--markers-sheet", required=True, help="имя нового листа со словарём маркеров")
    b.add_argument("--phrases-sheet", required=True, help="имя нового листа со стартовыми фразами")
    b.add_argument("--json-phrases", help="локальный файл {серия: [фразы]} для keywordtool_collect.js")
    b.add_argument("--execute", action="store_true", help="создать листы и записать (без ключа только план)")
    b.set_defaults(f=cmd_build)
    u = sub.add_parser("upload", help="готовый CSV новым листом; без --execute только план")
    u.add_argument("--spreadsheet", required=True, help="ID или URL таблицы")
    u.add_argument("--file", required=True, help="CSV utf-8 (с BOM или без), запятая, первая строка - шапка")
    u.add_argument("--sheet", required=True, help="имя нового листа")
    u.add_argument("--execute", action="store_true", help="создать лист и записать (без ключа только план)")
    u.set_defaults(f=cmd_upload)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
