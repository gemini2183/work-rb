#!/usr/bin/env python
# coding: utf-8
"""Заполнить ПУСТЫЕ ячейки листа Google-таблицы готовыми значениями из локального файла (2026-11-30).

Зачем: перенести подготовленные тексты (комментарии и короткие колонки для фильтра) в таблицу, не трогая то, что уже заполнено руками.

Режимы:
  `--snapshot <файл.tsv> --keys 1,2,3` - ЧТЕНИЕ: сохранить дословно все ячейки этих строк (перед заменой чужих значений такой
                   файл годится как `--replace-from`); существующий файл не перезаписывается, длинные номера в консоли скрыты.
  без `--execute` - ЧТЕНИЕ: печатает план «ячейка: было -> станет», что пропущено и почему. Ничего не меняет.
  с `--execute`  - запись: пишет только запланированные пустые ячейки (значения как есть, RAW - формулы не исполняются), потом читает лист
                   заново и сверяет каждую записанную ячейку и то, что остальные ячейки листа не изменились.

Файл (`--file`): TSV в UTF-8 с заголовком. Колонка `--key-header` - ключ строки; каждая другая колонка называется так же, как
колонка листа. Колонки `--verify-header` не пишутся: они сверяются с листом (защита от пересортировки); при несовпадении
скрипт останавливается без записи. Строка заголовка листа - первая, где есть ячейка с ключом. Если нужной колонки в строке
заголовка нет, она добавляется в ближайшую свободную справа от `--anchor-header` в порядке колонок файла (заголовок пишется
только в пустую ячейку и только в колонку, где ниже тоже пусто). Оформление (перенос строк, ширина) не меняется; колонки
в сетку добавляются только с `--add-columns`.

Непустые ячейки без `--replace-from` не перезаписываются никогда. С `--replace-from <старый TSV>` (то, что записали мы раньше, или снимок `--snapshot`)
непустую ячейку можно перезаписать ТОЛЬКО если её текущее значение точно равно значению из старого TSV для того же ключа и той
же колонки (выравниваются лишь переводы строк). Иначе ячейка пропускается и перечисляется. Переименование колонки -
`--rename-header СТАРОЕ НОВОЕ` (можно несколько раз, нужен `--replace-from`): заголовок меняется, только если в ячейке точно
СТАРОЕ и такая колонка есть в старом TSV. Если в этом режиме в листе нет ни старого, ни нового заголовка колонки, а в старом
TSV она была (заголовок правили руками), колонка пропускается целиком, дубль не создаётся. Строки `--skip-keys` не трогаются.

Доступ: сервисный аккаунт из `_config.SERVICE_ACCOUNT_FILE`, для записи ему нужна роль «Редактор».

Пример (из папки Скрипты):
    PYTHONUTF8=1 python gsheet_fill_empty_cells.py --sheet-id <ID> --tab Лист3 --file <файл.tsv> --verify-header Номер \
        --anchor-header Комментарий --skip-keys 1,2,3 [--keys 4,5,6] [--replace-from <старый.tsv>] \
        [--rename-header "<старый заголовок>" "<новый заголовок>"] [--execute]
"""
import argparse
import csv
import re
import sys
from pathlib import Path

import gspread
from google.oauth2.service_account import Credentials
from gspread.utils import rowcol_to_a1

from _config import SERVICE_ACCOUNT_FILE


def open_ws(sheet_id, tab, write):
    scope = "https://www.googleapis.com/auth/spreadsheets" + ("" if write else ".readonly")
    creds = Credentials.from_service_account_file(str(SERVICE_ACCOUNT_FILE), scopes=[scope])
    return gspread.authorize(creds).open_by_key(sheet_id).worksheet(tab)


def cell(values, r, c):
    """r, c с нуля."""
    return values[r][c] if r < len(values) and c < len(values[r]) else ""


def norm(x):
    return str(x).replace("\r\n", "\n").replace("\r", "\n")


def digits(x):
    return "".join(ch for ch in str(x) if ch.isdigit())


def mask_long(x):
    """В консоль длинные номера (9+ цифр) выводятся только последними четырьмя."""
    return re.sub(r"\+?\d{9,}", lambda m: "…" + m.group(0)[-4:], str(x))


def find_head(values, key_header):
    head = next((i for i, row in enumerate(values) if key_header in [str(x).strip() for x in row]), None)
    if head is None:
        raise SystemExit(f"В листе нет строки заголовка с «{key_header}»")
    return head


def snapshot(ws, a):
    """ЧТЕНИЕ: сохранить дословно все ячейки строк `--keys` в TSV (годится как `--replace-from`). Существующий файл не перезаписывается."""
    path = Path(a.snapshot)
    if path.exists():
        raise SystemExit(f"Файл уже есть, не перезаписываю: {path}")
    values = ws.get_all_values()
    formulas = ws.get_all_values(value_render_option="FORMULA")
    head = find_head(values, a.key_header)
    only = [x.strip() for x in a.keys.split(",") if x.strip()]
    if not only:
        raise SystemExit("Для --snapshot нужен --keys")
    width = max(len(r) for r in values)
    names = [str(cell(values, head, c)) for c in range(width)]
    key_col = [n.strip() for n in names].index(a.key_header)
    found = {}
    for i in range(head + 1, len(values)):
        k = str(cell(values, i, key_col)).strip()
        if k in only:
            found.setdefault(k, []).append(i)
    for k in only:
        if len(found.get(k, [])) != 1:
            raise SystemExit(f"Ключ {k}: строк в листе {len(found.get(k, []))}, нужна ровно одна. Файл не создан.")
    # колонки: все с заголовком и те без заголовка, где в выбранных строках что-то есть
    cols = [c for c in range(width) if names[c].strip() or any(cell(values, found[k][0], c) != "" for k in only)]
    labels = [names[c].strip() or f"(без заголовка, колонка {rowcol_to_a1(1, c + 1)[:-1]})" for c in cols]
    if len(labels) != len(set(labels)):
        raise SystemExit("В заголовке листа повторяются названия колонок. Файл не создан.")
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter="\t")
        w.writerow(labels)
        for k in only:
            w.writerow([cell(values, found[k][0], c) for c in cols])
    back, _ = read_input(path, a.key_header)
    bad = [(k, lab) for r, k in zip(back, only) for lab, c in zip(labels, cols) if norm(r[lab]) != norm(cell(values, found[k][0], c))]
    print(f"Лист «{ws.title}»: в сетке строк {ws.row_count}, колонок {ws.col_count}; заголовок в строке {head + 1}.")
    print("Заголовки: " + "; ".join(f"{rowcol_to_a1(head + 1, c + 1)} «{names[c]}»" for c in range(width) if names[c]))
    for k in only:
        i = found[k][0]
        print(f"\nКлюч {k}, строка листа {i + 1}:")
        for c in range(width):
            v = cell(values, i, c)
            if v != "":
                f_ = cell(formulas, i, c)
                note = " [ФОРМУЛА: " + mask_long(f_) + "]" if str(f_).startswith("=") else ""
                print(f"  {rowcol_to_a1(i + 1, c + 1)} «{names[c]}»: {mask_long(v)!r}{note}")
        empty = [rowcol_to_a1(i + 1, c + 1) + f" «{names[c]}»" for c in range(width) if names[c] and cell(values, i, c) == ""]
        print("  пустые с заголовком: " + (", ".join(empty) or "-"))
    loose = [rowcol_to_a1(i + 1, c + 1) for i in range(head, len(values)) for c in range(width) if not names[c] and cell(values, i, c) != ""]
    print(f"\nЯчейки с данными в колонках без заголовка (весь лист ниже заголовка): {', '.join(loose[:30]) or 'нет'}.")
    print(f"Снимок: {path.resolve()}; проверка чтением файла: расхождений {len(bad)}.")
    if bad:
        sys.exit(1)


def read_input(path, key):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows:
        raise SystemExit("Файл пуст")
    if key not in rows[0]:
        raise SystemExit(f"В файле нет колонки ключа «{key}»")
    keys = [r[key].strip() for r in rows]
    if len(keys) != len(set(keys)):
        raise SystemExit("В файле повторяются ключи")
    return rows, list(rows[0])


def build_plan(values, rows, columns, a):
    head = find_head(values, a.key_header)
    header = [str(x).strip() for x in values[head]]
    key_col = header.index(a.key_header)
    verify = a.verify_header or []
    for v in verify:
        if v not in header or v not in columns:
            raise SystemExit(f"Колонка проверки «{v}» должна быть и в листе, и в файле")
    targets = [c for c in columns if c != a.key_header and c not in verify]
    old_rows, old_columns, rename = {}, [], {}          # rename: новое название -> старое
    if a.replace_from:
        prev, old_columns = read_input(a.replace_from, a.key_header)
        old_rows = {r[a.key_header].strip(): r for r in prev}
    for was, new_name in a.rename_header or []:
        if not a.replace_from:
            raise SystemExit("--rename-header работает только вместе с --replace-from")
        if was not in old_columns or new_name not in columns:
            raise SystemExit(f"Переименование «{was}» -> «{new_name}»: старое должно быть колонкой старого файла, новое - нового")
        rename[new_name] = was
    col_of, new_headers, renames, blocked, taken = {}, [], [], [], {i for i, h in enumerate(header) if h}
    occupied = []
    if a.anchor_header and a.anchor_header not in header:
        raise SystemExit(f"В заголовке листа нет колонки-якоря «{a.anchor_header}»")
    nxt = (header.index(a.anchor_header) + 1) if a.anchor_header else len(header)
    for name in targets:
        was = rename.get(name)
        if name in header:
            if was and was in header:
                raise SystemExit(f"В листе есть и «{was}», и «{name}». Разберите вручную. Ничего не записано.")
            col_of[name] = header.index(name)
            continue
        if was and was in header:
            c = header.index(was)
            if norm(cell(values, head, c)) == was:
                col_of[name] = c
                renames.append((head, c, name))
            else:
                blocked.append(f"колонка «{name}»: заголовок «{was}» в листе отличается пробелами - колонка пропущена целиком")
            continue
        if a.replace_from and (was or name) in old_columns:
            blocked.append(f"колонка «{name}»: в листе нет заголовка «{was or name}», который мы писали (переименован или удалён) - "
                           "колонка пропущена целиком")
            continue
        if not a.anchor_header:
            raise SystemExit(f"Колонки «{name}» в листе нет; задайте --anchor-header, чтобы добавить её справа")
        while nxt in taken or any(str(cell(values, i, nxt)).strip() for i in range(head, len(values))):
            if nxt not in taken:      # новая колонка берётся только там, где пуста вся колонка начиная со строки заголовка
                occupied.append(f"колонка {rowcol_to_a1(1, nxt + 1)[:-1]}: заголовка нет, но ниже есть данные - под новую колонку не берётся")
                taken.add(nxt)
            nxt += 1
        col_of[name] = nxt
        new_headers.append((head, nxt, name))
        taken.add(nxt)

    by_key = {}
    for i in range(head + 1, len(values)):
        k = str(cell(values, i, key_col)).strip()
        if k:
            by_key.setdefault(k, []).append(i)

    only = {x.strip() for x in a.keys.split(",") if x.strip()} if a.keys else None
    skip = {x.strip() for x in a.skip_keys.split(",") if x.strip()}
    plan, skipped = [], list(blocked) + occupied
    chosen = []
    for r in rows:
        k = r[a.key_header].strip()
        if only is not None and k not in only:
            continue
        if k in skip:
            skipped.append(f"ключ {k}: в списке --skip-keys, строка не трогается")
            continue
        where = by_key.get(k, [])
        if len(where) != 1:
            raise SystemExit(f"Ключ {k}: строк в листе {len(where)}, нужна ровно одна. Ничего не записано.")
        i = where[0]
        for v in verify:
            have, want = cell(values, i, header.index(v)), r[v]
            same = digits(have) == digits(want) if digits(want) and len(digits(want)) >= 9 else str(have).strip() == str(want).strip()
            if not same:
                raise SystemExit(f"Ключ {k}: колонка «{v}» в листе не совпадает с файлом (строка {i + 1}). Лист менялся - пересоберите файл. Ничего не записано.")
        chosen.append(k)
        for name in targets:
            if name not in col_of:
                continue
            new = norm(r[name] or "")
            c = col_of[name]
            old = norm(cell(values, i, c))
            ours = norm(old_rows.get(k, {}).get(rename.get(name, name)) or "")
            a1 = rowcol_to_a1(i + 1, c + 1)
            if not new:
                continue
            if old == new:
                skipped.append(f"{a1} (ключ {k}, «{name}»): уже записано")
            elif not old.strip():
                plan.append({"a1": a1, "r": i, "c": c, "old": old, "new": new, "what": f"ключ {k}, «{name}»"})
            elif ours and old == ours:
                plan.append({"a1": a1, "r": i, "c": c, "old": old, "new": new, "what": f"ключ {k}, «{name}», замена значения, совпавшего с --replace-from",
                             "replace": True})
            else:
                why = ("не совпадает с тем, что писали мы (--replace-from): похоже, правили руками" if ours
                       else "не пусто, не перезаписываю")
                skipped.append(f"{a1} (ключ {k}, «{name}»): {why}; сейчас «{old[:120]}»")
    if only is not None:
        missing = only - set(chosen) - skip
        if missing:
            raise SystemExit(f"В файле нет ключей из --keys: {', '.join(sorted(missing))}. Ничего не записано.")
    head_plan = []
    if plan:   # заголовки новых колонок пишутся только вместе с данными
        used = {p["c"] for p in plan}
        for r_, c, name in new_headers:
            if c in used:
                head_plan.append({"a1": rowcol_to_a1(r_ + 1, c + 1), "r": r_, "c": c, "old": cell(values, r_, c), "new": name, "what": "заголовок колонки"})
    for r_, c, name in renames:   # не зависит от строк: в ячейке точно наше старое название
        head_plan.append({"a1": rowcol_to_a1(r_ + 1, c + 1), "r": r_, "c": c, "old": cell(values, r_, c), "new": name,
                          "what": "заголовок колонки, замена нашего значения", "replace": True})
    return head_plan + plan, skipped, chosen


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Заполнить пустые ячейки листа Google-таблицы значениями из TSV; с --replace-from - "
                                             "заменить и свои прежние значения. Без --execute только план.")
    ap.add_argument("--sheet-id", required=True)
    ap.add_argument("--tab", required=True)
    ap.add_argument("--file", help="TSV с колонкой ключа и колонками с названиями как в листе (обязателен, кроме --snapshot)")
    ap.add_argument("--snapshot", default=None, help="ТОЛЬКО ЧТЕНИЕ: сохранить все ячейки строк --keys в этот TSV (годится как "
                    "--replace-from); существующий файл не перезаписывается")
    ap.add_argument("--add-columns", action="store_true", help="разрешить расширить сетку листа, если колонок не хватает (только с --execute)")
    ap.add_argument("--key-header", default="№")
    ap.add_argument("--verify-header", action="append", help="колонка, которая должна совпасть с листом (можно несколько раз)")
    ap.add_argument("--anchor-header", default=None, help="новые колонки добавлять в свободные справа от этой")
    ap.add_argument("--keys", default="", help="через запятую: писать только эти ключи")
    ap.add_argument("--skip-keys", default="", help="через запятую: эти строки не трогать")
    ap.add_argument("--replace-from", default=None, help="старый TSV с тем, что записали мы: непустую ячейку перезаписывать только "
                    "при точном совпадении с ним")
    ap.add_argument("--rename-header", nargs=2, action="append", metavar=("СТАРОЕ", "НОВОЕ"),
                    help="переименовать колонку, если в листе точно старое название (нужен --replace-from)")
    ap.add_argument("--execute", action="store_true", help="записать (без этого ключа только план)")
    a = ap.parse_args()

    if a.snapshot:
        if a.execute or a.file:
            ap.error("--snapshot - режим чтения: без --file и --execute")
        snapshot(open_ws(a.sheet_id, a.tab, False), a)
        return
    if not a.file:
        ap.error("нужен --file (или --snapshot)")
    rows, columns = read_input(a.file, a.key_header)
    ws = open_ws(a.sheet_id, a.tab, a.execute)
    before = ws.get_all_values()
    plan, skipped, chosen = build_plan(before, rows, columns, a)

    repl = sum(1 for p in plan if p.get("replace"))
    print(f"Лист «{a.tab}», ключи: {', '.join(chosen) or '-'}; ячеек к записи: {len(plan)} "
          f"(в пустые: {len(plan) - repl}, замен по --replace-from: {repl}); пропущено: {len(skipped)}\n")
    for p in plan:
        print(f"{p['a1']} [{p['what']}]: было «{p['old']}» -> станет:")
        print("    " + p["new"].replace("\n", "\n    "))
    if skipped:
        print("\nПропущено:")
        for s in skipped:
            print("  " + s)
    need_cols = max((p["c"] for p in plan), default=-1) + 1
    short_cols = max(0, need_cols - ws.col_count)
    note = ("; не хватает " + str(short_cols) + " - " + ("будут добавлены (--add-columns)" if a.add_columns else
            "без --add-columns запись остановится")) if short_cols else "; хватает"
    print(f"\nСетка листа: колонок {ws.col_count}, для плана нужно {need_cols}{note}.")
    if not a.execute:
        print("\nСУХОЙ ПРОГОН: ничего не записано. Для записи добавьте --execute.")
        return
    if not plan:
        print("\nПисать нечего.")
        return
    if short_cols:
        if not a.add_columns:
            raise SystemExit(f"В листе {ws.col_count} колонок, нужно {need_cols}. Добавьте --add-columns или колонки вручную. Ничего не записано.")
        ws.add_cols(short_cols)
    ws.batch_update([{"range": p["a1"], "values": [[p["new"]]]} for p in plan], value_input_option="RAW")

    after = ws.get_all_values()
    bad = [p for p in plan if norm(cell(after, p["r"], p["c"])) != p["new"]]
    written = {(p["r"], p["c"]) for p in plan}
    other = []
    for i in range(max(len(before), len(after))):
        width = max(len(before[i]) if i < len(before) else 0, len(after[i]) if i < len(after) else 0)
        other += [rowcol_to_a1(i + 1, j + 1) for j in range(width) if (i, j) not in written and cell(before, i, j) != cell(after, i, j)]
    print(f"\nПРОЧИТАНО ОБРАТНО: записано и совпало {len(plan) - len(bad)} из {len(plan)} ячеек.")
    for p in bad:
        print(f"  НЕ СОВПАЛО {p['a1']}: в листе «{cell(after, p['r'], p['c'])[:200]}»")
    print(f"Прочих изменившихся ячеек: {len(other)}" + (f": {', '.join(other[:30])}" if other else "") + ".")
    if bad or other:
        sys.exit(1)


if __name__ == "__main__":
    main()
