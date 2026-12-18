#!/usr/bin/env python
# coding: utf-8
"""
client_dashboard_xlsx_to_txt.py - выгрузки xlsx клиентского дашборда «Аналитика New» -> текстовый файл
`клиент_данные.txt` для `sources_scheme_dashboard.py --client-data` (функция `read_client`).

Зачем: клиент выгружает по источникам набор xlsx (Заявки / Продажи / Предзаказы / Продажи из прошлых
периодов / Помог в продажах). Раньше файл секций TOTALS / LEADS / SALES / PREORDERS / PASTSALES / HELPED
собирали руками. Скрипт собирает его сам и печатает проверки.

Режим: только чтение. xlsx не меняются, во внешние системы ничего не пишется, `--execute` не нужен.
Пишется один файл `--out`.

Запуск (любая папка; из папки с данными не запускать, там падает печать в cp1251):
    python -X utf8 client_dashboard_xlsx_to_txt.py --in-dir "D:\\...\\Дашборд Клиента" --out "D:\\...\\клиент_данные_01-15.txt"
        [--year 2026] [--to 2026-12-15] [--spend-file расход.txt] [--known-orders прежний_клиент_данные.txt]
        [--note "расчёт клиента на 15.12"] [--no-verify]

Имена файлов: `<Вид>_<Источник>_<с>_<по>.xlsx` (даты ГГГГ-ММ-ДД). Виды и источники - таблицы KINDS и SOURCES
ниже: новый источник или вид = одна строка. Копия `... (1).xlsx` сравнивается с оригиналом: одинаковое
содержимое - пропускается; отличается - различие печатается, файл не пишется (код выхода 2).

Что означают поля (выяснено по образцу `Клиенты/ProfiMet/Работы/2026-12-14_единая_схема_сверка/клиент_данные.txt`):
- номер заказа в txt = первые 8 символов идентификатора из колонки «Заказы» листа «Заявки» (uuid или число),
  связь с заказом по телефону. В листах продаж этого идентификатора нет, там только «70-2026-12-175». Нет
  связи (заказ без телефона, продажа из прошлого периода) - берётся из `--known-orders` (прежний txt, по
  паре телефон + день заявки); и там нет - псевдо-id `NO` + 6 знаков хеша номера заказа (не пересекается с
  настоящими: они из цифр и a-f), соответствие записано комментарием в секции.
- «без обращений» в дате заявки = заявки нет: телефон `-`, дата заявки = дата заказа.
- SALES / PASTSALES, последнее поле = колонка «Помогли»: `Google Ads, Телефон` -> `Google_Ads/Телефон`, пусто -> `-`.
- платформа = колонка «Площадка» (пробелы -> `_`).
- HELPED: код источника-помощника = источник в имени файла «Помог_в_продажах_<Источник>».

Проверки (печатаются всегда): 1) строк в xlsx и в txt по виду и источнику; 2) повторы телефона в LEADS;
3) `read_client` на созданном файле и его проверка «построчные секции дают суммы TOTALS»; 4) строки с
неразобранной датой, пустым телефоном или номером заказа; плюс: имя файла против колонки «Источник»,
«Помогли» против файлов «Помог в продажах», исход заявки против вида заказа, соответствие id прежнему txt.

Формат `--spend-file`: строки `Источник|расход_eur|клики` (источник по имени или коду, `#` - комментарий).
Без файла расход и клики в TOTALS пустые (read_client читает пустое как None).

Дата создания: 2026-12-15.
"""
import argparse
import hashlib
import importlib.util
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl

# ============================================================ таблицы настройки
# (код в txt, название как в колонке «Источник» и в TOTALS, фрагмент имени файла). Порядок = порядок строк в txt.
SOURCES = [
    ("GA", "Google Ads", "Google_Ads"),
    ("SEO", "Google SEO", "Google_SEO"),
    ("FB", "Facebook", "Facebook"),
    ("YT", "YouTube", "YouTube"),
    ("NM", "Нет метки", "Нет_метки"),
    ("TEL", "Телефон", "Телефон"),
    ("TIG", "Маркетплейс Allegro TIG", "Маркетплейс_Allegro_TIG"),
    ("ALG", "Маркетплейс Allegro", "Маркетплейс_Allegro"),
    ("OLX", "Маркетплейс OLX", "Маркетплейс_OLX"),
    ("ERLI", "Маркетплейс Erli", "Маркетплейс_Erli"),
    ("CEN", "Маркетплейс Ceneo", "Маркетплейс_Ceneo"),
]
# (секция txt, префикс имени файла, имя листа). Длинный префикс раньше короткого.
KINDS = [
    ("PASTSALES", "Продажи_из_прошлых_периодов", "Продажи из прошлых периодов"),
    ("HELPED", "Помог_в_продажах", "Помог в продажах"),
    ("PREORDERS", "Предзаказы", "Предзаказы"),
    ("SALES", "Продажи", "Продажи"),
    ("LEADS", "Заявки", "Заявки"),
]
LEAD_COLS = ["Дата заявки", "Телефон", "Обращение", "Источник", "Кампания", "Обращений в истории", "Последнее обращение", "Исход", "Заказы"]
ORDER_COLS = ["Заказ", "Статус", "Площадка", "Товары", "Теплиц", "Дата заказа", "Дата покупки", "Дата заявки", "Телефон",
              "Источник продажи", "Кампания", "Помогли"]
SECTIONS = ["LEADS", "SALES", "PREORDERS", "PASTSALES", "HELPED"]
# TOTALS: колонка -> (секция, фильтр)
TOTAL_HEAD = "# источник|заявки|звонки|формы|продажи|предзаказы|прошлых_периодов|помог|расход_eur|клики"

CODE2NAME = {c: n for c, n, _ in SOURCES}
NAME2CODE = {n: c for c, n, _ in SOURCES}
FILE2CODE = {f: c for c, _, f in SOURCES}
FILE_RE = re.compile(r"^(?P<body>.+)_(?P<from>\d{4}-\d{2}-\d{2})_(?P<to>\d{4}-\d{2}-\d{2})(?: \((?P<copy>\d+)\))?\.xlsx$")
DATE_RE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})")

REPORT = []          # строки раздела «проблемы» итогового отчёта


def say(s=""):
    print(s)


def problem(kind, where, text):
    REPORT.append((kind, where, text))


# ============================================================ разбор файлов
def parse_name(name):
    """-> (секция, код источника, с, по, номер копии) или None"""
    m = FILE_RE.match(name)
    if not m:
        return None
    body = m["body"]
    for sec, prefix, _ in KINDS:
        if body.startswith(prefix + "_"):
            src = body[len(prefix) + 1:]
            if src in FILE2CODE:
                return sec, FILE2CODE[src], m["from"], m["to"], m["copy"]
            return sec, "?" + src, m["from"], m["to"], m["copy"]
    return None


def read_sheet(path, sheet_name, cols):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    if ws.title != sheet_name:
        problem("лист", path.name, f"лист «{ws.title}», ожидался «{sheet_name}»")
    rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
    wb.close()
    if not rows or list(rows[0][:len(cols)]) != cols:
        problem("колонки", path.name, f"заголовок {rows[0] if rows else '(пусто)'} не совпал с ожидаемым")
        return None
    return [r for r in rows[1:] if any(c not in (None, "") for c in r)]


def norm_phone(v):
    """9 последних цифр; '-' если телефона нет"""
    s = re.sub(r"\D", "", str(v or ""))
    if len(s) == 11 and s.startswith("48"):
        s = s[2:]
    return s if len(s) == 9 else None


def parse_day(v):
    """'01.12.2026, 10:13' / '07.12.2026' -> date; иначе None"""
    m = DATE_RE.match(str(v or "").strip())
    if not m:
        return None
    try:
        return date(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        return None


def mmdd(d):
    return f"{d.month:02d}{d.day:02d}"


def helped_text(v):
    parts = [p.strip().replace(" ", "_") for p in str(v or "").split(",") if p.strip()]
    return "/".join(parts) if parts else "-"


def pseudo_id(order_no):
    return "NO" + hashlib.md5(order_no.encode("utf-8")).hexdigest()[:6]


# ============================================================ основной сбор
def collect(in_dir):
    """-> files {(секция, код): [(путь, строки)]}, период, список пропущенных"""
    files, periods, skipped = defaultdict(list), set(), []
    names = sorted(p for p in in_dir.glob("*.xlsx") if not p.name.startswith("~$"))
    parsed = {}
    for p in names:
        info = parse_name(p.name)
        if not info:
            problem("имя файла", p.name, "имя не подошло под `<Вид>_<Источник>_<с>_<по>.xlsx`, пропущен")
            continue
        parsed[p] = info
    originals = {(i[0], i[1], i[2], i[3]): p for p, i in parsed.items() if not i[4]}
    stop = False
    for p, (sec, code, d1, d2, copy) in parsed.items():
        if code.startswith("?"):
            problem("источник", p.name, f"источник «{code[1:]}» не в таблице SOURCES, добавьте строку; файл пропущен")
            continue
        sheet, cols = next((k[2], LEAD_COLS if k[0] == "LEADS" else ORDER_COLS) for k in KINDS if k[0] == sec)
        if copy:
            orig = originals.get((sec, code, d1, d2))
            if orig is None:
                problem("копия", p.name, "оригинала с таким именем нет, копия обработана как основной файл")
            else:
                a, b = read_sheet(p, sheet, cols), read_sheet(orig, sheet, cols)
                if a == b:
                    say(f"Копия {p.name}: содержимое идентично {orig.name}, пропущена")
                    skipped.append(p.name)
                    continue
                say(f"Копия {p.name} ОТЛИЧАЕТСЯ от {orig.name}:")
                sa, sb = set(a or []), set(b or [])
                for r in sorted(sa - sb, key=str):
                    say(f"  только в копии: {r}")
                for r in sorted(sb - sa, key=str):
                    say(f"  только в оригинале: {r}")
                problem("копия", p.name, "отличается от оригинала, разбор остановлен")
                stop = True
                continue
        rows = read_sheet(p, sheet, cols)
        if rows is None:
            continue
        periods.add((d1, d2))
        files[(sec, code)].append((p, rows))
    return files, periods, stop, skipped


def build(files, year, known):
    """строки секций txt + журнал. known: {(phone, ММДД заявки): order8} из прежнего txt"""
    out = {s: [] for s in SECTIONS}
    order_lines = {s: [] for s in SECTIONS}      # (код, строка)
    # id заказа по телефону из «Заявки»
    lead_ids, lead_kind = {}, {}
    leads, seen_phone = [], {}
    # 1. заявки
    for code in [c for c, _, _ in SOURCES]:
        for path, rows in files.get(("LEADS", code), []):
            for r in rows:
                where = f"{path.name} / {r[0]} / {r[1]}"
                d, ph = parse_day(r[0]), norm_phone(r[1])
                if code != NAME2CODE.get(str(r[3]).strip()):
                    problem("источник", where, f"имя файла {CODE2NAME[code]}, колонка «Источник» «{r[3]}»")
                if d is None:
                    problem("дата", where, f"дата заявки не разобрана: {r[0]!r}")
                if ph is None:
                    problem("телефон", where, f"телефон не 9 цифр: {r[1]!r}, заявка пропущена")
                if d is None or ph is None:
                    continue
                typ = {"звонок": "з", "форма": "ф"}.get(str(r[2]).strip().lower())
                if typ is None:
                    problem("тип", where, f"тип обращения {r[2]!r}, заявка пропущена")
                    continue
                try:
                    n = int(r[5])
                except (TypeError, ValueError):
                    problem("число обращений", where, f"{r[5]!r}, принято 1")
                    n = 1
                if ph in seen_phone:
                    problem("повтор телефона", where, f"телефон уже есть в {seen_phone[ph]}, эта строка пропущена (в read_client один номер = одна заявка)")
                    continue
                seen_phone[ph] = path.name
                leads.append((code, ph, d, typ, n))
                lid = str(r[8] or "").strip()
                if lid:
                    lead_ids[ph] = lid[:8]
                lead_kind[ph] = str(r[7] or "")
    for code, ph, d, typ, n in leads:
        out["LEADS"].append((code, f"{ph} {mmdd(d)} {typ} {code} {n}"))
    # 2. заказы
    id_src = Counter()
    check_ids = []      # сверка с прежним txt: (order_no, id из «Заявки», id из прежнего)

    def resolve(order_no, ph, lead_day, kind, where):
        by_lead = lead_ids.get(ph) if ph else None
        by_known = known.get((ph or "-", mmdd(lead_day))) if lead_day else None
        if by_lead and by_known and by_lead != by_known:
            problem("id заказа", where, f"id из «Заявки» {by_lead}, в прежнем txt {by_known}; взят из «Заявки»")
        if by_lead:
            exp = {"SALES": "Продажа", "PASTSALES": "Продажа", "PREORDERS": "Предзаказ"}.get(kind)
            if exp and lead_kind.get(ph) and lead_kind[ph] != exp:
                problem("id заказа", where, f"исход заявки «{lead_kind[ph]}», а заказ лежит в «{kind}»; id {by_lead} всё равно взят по телефону")
            if by_known:
                check_ids.append(by_lead == by_known)
            id_src["из листа «Заявки» (колонка «Заказы»)"] += 1
            return by_lead
        if by_known:
            id_src["из прежнего txt (--known-orders)"] += 1
            return by_known
        id_src["псевдо-id"] += 1
        problem("id заказа", where, f"id заказа в xlsx нет (нет заявки с этим телефоном): псевдо-id {pseudo_id(order_no)}")
        return pseudo_id(order_no)

    used = {}
    for sec in ("SALES", "PREORDERS", "PASTSALES", "HELPED"):
        for code in [c for c, _, _ in SOURCES]:
            for path, rows in files.get((sec, code), []):
                for r in rows:
                    order_no = str(r[0] or "").strip()
                    where = f"{path.name} / {order_no}"
                    if not order_no:
                        problem("номер заказа", where, "пустой номер заказа, строка пропущена")
                        continue
                    od, pd_, ld = parse_day(r[5]), parse_day(r[6]), parse_day(r[7])
                    ph = norm_phone(r[8])
                    if sec != "HELPED" and sec != "PREORDERS" and pd_ is None:
                        problem("дата", where, f"дата покупки не разобрана: {r[6]!r}")
                        continue
                    if od is None:
                        problem("дата", where, f"дата заказа не разобрана: {r[5]!r}, строка пропущена")
                        continue
                    if ld is None:
                        if "без обращений" in str(r[7]).lower() or ph is None:
                            ld = od           # заявки нет: день заявки = день заказа
                        else:
                            problem("дата", where, f"дата заявки не разобрана: {r[7]!r}, строка пропущена")
                            continue
                    if ph is None and str(r[8]).strip() not in ("—", "-", ""):
                        problem("телефон", where, f"телефон не 9 цифр: {r[8]!r}, записан «-»")
                    elif ph is None:
                        problem("телефон пустой", where, "телефона нет (заказ без обращения), записан «-»")
                    if sec != "HELPED":
                        src = NAME2CODE.get(str(r[9]).strip())
                        if src != code:
                            problem("источник", where, f"имя файла {CODE2NAME[code]}, колонка «Источник продажи» «{r[9]}»")
                    o8 = resolve(order_no, ph, ld, sec, where)
                    if o8 in used and used[o8][0] != order_no and sec != "HELPED":
                        problem("id заказа", where, f"id {o8} уже у заказа {used[o8][0]}")
                    used.setdefault(o8, (order_no, sec))
                    phone = ph or "-"
                    plat = str(r[2] or "-").strip().replace(" ", "_") or "-"
                    if sec == "SALES":
                        out[sec].append((code, f"{o8} {phone} {mmdd(ld)} {mmdd(od)} {mmdd(pd_)} {code} {plat} {helped_text(r[11])}", order_no, o8))
                    elif sec == "PREORDERS":
                        out[sec].append((code, f"{o8} {phone} {mmdd(ld)} {code}", order_no, o8))
                    elif sec == "PASTSALES":
                        out[sec].append((code, f"{o8} {phone} {mmdd(ld)} {mmdd(pd_)} {code} {plat} {helped_text(r[11])}", order_no, o8))
                    else:
                        out[sec].append((code, f"{code} {o8} {phone}", order_no, o8))
    return out, check_ids, id_src


def read_known(path):
    """{(phone9, ММДД заявки): order8} из прежнего txt"""
    res, sec = {}, None
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line in SECTIONS or line == "TOTALS":
            sec = line
        elif line and not line.startswith("#") and sec in ("SALES", "PREORDERS", "PASTSALES"):
            p = line.split()
            key = (p[1], p[2])
            res[key] = "" if key in res and res[key] != p[0] else p[0]      # два разных заказа на ключ - не берём
    return {k: v for k, v in res.items() if v}


def read_spend(path):
    res = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        p = line.split("|")
        code = NAME2CODE.get(p[0].strip()) or (p[0].strip() if p[0].strip() in CODE2NAME else None)
        if not code:
            problem("расход", line, "источник не распознан, строка пропущена")
            continue
        res[code] = (p[1].strip() if len(p) > 1 else "", p[2].strip() if len(p) > 2 else "")
    return res


def totals_rows(out, spend):
    cnt = defaultdict(Counter)
    for code, line in out["LEADS"]:
        cnt[code]["з" if line.split()[2] == "з" else "ф"] += 1
        cnt[code]["лид"] += 1
    for sec, key in (("SALES", "прод"), ("PREORDERS", "пред"), ("PASTSALES", "прош"), ("HELPED", "пом")):
        for x in out[sec]:
            cnt[x[0]][key] += 1
    rows = []
    for code, name, _ in SOURCES:
        c = cnt.get(code)
        if not c and code not in spend:
            continue
        c = c or Counter()
        sp = spend.get(code, ("", ""))
        rows.append((code, f"{name}|{c['лид']}|{c['з']}|{c['ф']}|{c['прод']}|{c['пред']}|{c['прош']}|{c['пом']}|{sp[0]}|{sp[1]}", c))
    return rows


# ============================================================ запись
def write_txt(path, out, trows, header):
    L = [f"# {h}" for h in header]
    L += ["TOTALS", TOTAL_HEAD] + [r[1] for r in trows]
    L += ["LEADS", "# телефон9 дата_заявки(ММДД) тип(з=звонок,ф=форма) источник обращений_в_истории. "
          + " ".join(f"{c}={n}" for c, n, _ in SOURCES)]
    L += [x[1] for x in out["LEADS"]]
    L += ["SALES", "# заказ8 телефон9(может отсутствовать) дата_заявки дата_заказа дата_продажи источник площадка помогали"]
    L += [x[1] for x in out["SALES"]]
    L += ["PREORDERS", "# заказ8 телефон9 дата_заявки источник"]
    L += [x[1] for x in out["PREORDERS"]]
    L += ["PASTSALES", "# заказ8 телефон9 дата_заявки дата_продажи источник площадка помогали"]
    L += [x[1] for x in out["PASTSALES"]]
    L += ["HELPED", "# источник_помощник заказ8 телефон9"]
    L += [x[1] for x in out["HELPED"]]
    pseudo = [(x[3], x[2]) for s in ("SALES", "PREORDERS", "PASTSALES", "HELPED") for x in out[s] if x[3].startswith("NO")]
    if pseudo:
        L.append("# псевдо-id (id заказа в xlsx не было) -> номер заказа клиента: "
                 + ", ".join(f"{a}={b}" for a, b in sorted(set(pseudo))))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


def txt_counts(path):
    sec, cnt = None, Counter()
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s in SECTIONS or s == "TOTALS":
            sec = s
        elif s and not s.startswith("#") and sec in SECTIONS:
            p = s.split()
            code = p[3] if sec == "LEADS" else (p[0] if sec == "HELPED" else (p[5] if sec == "SALES" else p[4] if sec == "PASTSALES" else p[3]))
            cnt[(sec, code)] += 1
    return cnt


# ============================================================ main
def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--in-dir", required=True, help="папка с xlsx клиентского дашборда")
    ap.add_argument("--out", required=True, help="файл txt (клиент_данные.txt)")
    ap.add_argument("--year", type=int, default=None, help="год для ММДД (по умолчанию - из имён файлов)")
    ap.add_argument("--to", default=None, help="конец периода ГГГГ-ММ-ДД для read_client (по умолчанию - из имён файлов)")
    ap.add_argument("--spend-file", default=None, help="строки `Источник|расход_eur|клики`; без файла расход и клики пустые")
    ap.add_argument("--known-orders", default=None, help="прежний клиент_данные.txt: id заказов, которых нет в xlsx (по паре телефон + день заявки)")
    ap.add_argument("--note", default=None, help="текст в заголовке; по умолчанию «расчёт клиента на <дата последнего файла>»")
    ap.add_argument("--no-verify", action="store_true", help="не запускать read_client (проверка 3)")
    a = ap.parse_args()

    in_dir, out_path = Path(a.in_dir), Path(a.out)
    files, periods, stop, skipped = collect(in_dir)
    if stop:
        say("\nОСТАНОВ: есть копия файла с отличающимся содержимым, txt не создан.")
        sys.exit(2)
    if not files:
        say("В папке нет подходящих xlsx.")
        sys.exit(1)
    if len(periods) != 1:
        problem("период", str(in_dir), f"в именах файлов разные периоды: {sorted(periods)}")
    d1, d2 = sorted(periods)[0]
    to = date.fromisoformat(a.to or d2)
    year = a.year or to.year
    if year != to.year:
        problem("год", "параметры", f"--year {year} не равен году конца периода {to.year}: read_client возьмёт год от --to")
    known = read_known(a.known_orders) if a.known_orders else {}
    spend = read_spend(a.spend_file) if a.spend_file else {}

    out, check_ids, id_src = build(files, year, known)
    trows = totals_rows(out, spend)

    mt = [datetime.fromtimestamp(p.stat().st_mtime) for fl in files.values() for p, _ in fl]
    t1, t2 = min(mt), max(mt)
    note = a.note or f"расчёт клиента на {t2:%d.%m}"
    header = [f"Клиентский дашборд «Аналитика New» (app.profimetpl.com/analytics-new), выгрузки xlsx по источникам из папки {in_dir}",
              f"Период {d1} - {d2}; файлы выгружены {t1:%d.%m.%Y %H:%M} - {t2:%d.%m.%Y %H:%M} (по времени файлов); {note}",
              f"Собрано скриптом client_dashboard_xlsx_to_txt.py {datetime.now():%Y-%m-%d %H:%M}; расход и клики: "
              + (f"из {a.spend_file}" if a.spend_file else "не заданы (пусто)")]
    write_txt(out_path, out, trows, header)
    say(f"Файл записан: {out_path}")
    say(f"Период {d1} - {d2}, файлы {t1:%d.%m.%Y %H:%M} - {t2:%d.%m.%Y %H:%M}, пропущено копий: {len(skipped)}")

    # ---------- проверка 1
    say("\n[1] Строк в xlsx и в txt (вид, источник, xlsx, txt)")
    got = txt_counts(out_path)
    bad1 = 0
    sec_names = {k[0]: k[1] for k in KINDS}
    for sec in SECTIONS:
        for code, name, _ in SOURCES:
            src = sum(len(rows) for _, rows in files.get((sec, code), []))
            have = got.get((sec, code), 0)
            if not src and not have:
                continue
            flag = "" if src == have else "  <-- РАЗНИЦА"
            bad1 += src != have
            say(f"  {sec:<10} {code:<4} {src:>4} {have:>4}{flag}")
    say(f"  итого разниц: {bad1}")

    # ---------- проверка 2
    say("\n[2] Повторы телефона в LEADS")
    dups = [p for k, w, p in REPORT if k == "повтор телефона"]
    say(f"  повторов: {len(dups)}" + ("" if not dups else " (в txt оставлена первая строка по порядку источников)"))
    for x in dups:
        say(f"  {x}")
    phones = [l[1].split()[0] for l in out["LEADS"]]
    say(f"  телефонов в LEADS {len(phones)}, уникальных {len(set(phones))}")

    # ---------- проверка 3
    say("\n[3] read_client на созданном файле")
    if a.no_verify:
        say("  пропущено (--no-verify)")
    else:
        try:
            spec = importlib.util.spec_from_file_location("ssd", Path(__file__).with_name("sources_scheme_dashboard.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            res = mod.read_client(out_path, to)
            say(f"  прочитано: заявок {len(res['leads'])}, заказов {len(res['orders'])}, помог {len(res['helped'])}, строк TOTALS {len(res['totals'])}")
            say("  проверка «построчные секции дают суммы TOTALS»: " + ("расхождений нет" if not res["check"] else f"РАСХОЖДЕНИЯ {len(res['check'])}"))
            for x in res["check"]:
                say(f"    {x}")
            n_sales = sum(1 for x in out["SALES"]) + len(out["PREORDERS"]) + len(out["PASTSALES"])
            if len(res["orders"]) != n_sales:
                say(f"  ВНИМАНИЕ: заказов в txt {n_sales}, read_client сохранил {len(res['orders'])} (повтор номера заказа в секциях)")
        except Exception as e:                      # noqa
            say(f"  read_client не запустился: {type(e).__name__}: {e}")

    # ---------- проверка 4
    say("\n[4] Строки с неразобранной датой, пустым телефоном, номером заказа и прочее")
    cnt = Counter(k for k, _, _ in REPORT)
    if not REPORT:
        say("  нет")
    for kind, where, text in REPORT:
        if kind != "повтор телефона":
            say(f"  [{kind}] {where}: {text}")
    say("  источник id заказа (строк, включая «Помог»): " + ", ".join(f"{k} {v}" for k, v in id_src.items()))
    if known:
        ok = sum(check_ids)
        say(f"\n  id заказа из «Заявки» против прежнего txt: совпало {ok} из {len(check_ids)}")

    # ---------- дополнительно: «Помогли» против файлов «Помог в продажах»
    side = Counter()
    for sec in ("SALES", "PASTSALES"):
        for code, line, order_no, o8 in out[sec]:
            for h in line.split()[-1].split("/"):
                if h != "-":
                    side[(NAME2CODE.get(h.replace("_", " ")), o8, sec)] += 1
    from_files = {(x[0], x[3]) for x in out["HELPED"]}
    from_col = {(h, o8) for (h, o8, sec) in side if sec == "SALES"}
    from_col_past = {(h, o8) for (h, o8, sec) in side if sec == "PASTSALES"}
    say("\n[5] «Помогли» в листах продаж против файлов «Помог в продажах»")
    say(f"  в файлах {len(from_files)}, в колонке «Помогли» (продажи периода) {len(from_col)}, "
        f"в колонке у продаж прошлых периодов {len(from_col_past)} (в HELPED не входят)")
    say(f"  только в файлах: {sorted(from_files - from_col) or 'нет'}")
    say(f"  только в колонке: {sorted(from_col - from_files) or 'нет'}")

    say("\n[6] TOTALS (источник | заявки | звонки | формы | продажи | предзаказы | прошлых | помог | расход | клики)")
    for _, line, _ in trows:
        say("  " + line)
    say(f"  проблем в журнале: {len(REPORT)} ({dict(cnt)})")


if __name__ == "__main__":
    main()
