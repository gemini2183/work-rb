#!/usr/bin/env python
"""Полный интервал CPA (Гарвуд, 80 % и 95 %, двусторонний) для кампании и срезов.

Только чтение входных файлов и расчёт. Расход фиксирован, интервал строится для числа
конверсий (Пуассон, точный метод Гарвуда), границы пересчитываются в CPA:
  CPA_нижняя = расход / N_верх,  CPA_верхняя = расход / N_нижн (при N_нижн = 0 -> бесконечность).

Аргументы:
  --input    md-отчёт campaign_slices (берётся строка кампании «Все дни окна»)
  --csv-dir  каталог срезов (*.csv с колонками: <имя>,[Статус],imp,clk,cost,conv,mark)
  --out      файл результата (md, utf-8)
"""
import argparse
import csv
import math
import re
from pathlib import Path

LEVELS = (0.80, 0.95)


def _pois_cdf(k, lam):
    """P(X <= k) для Пуассона, k целое >= 0."""
    term = math.exp(-lam)
    s = term
    for i in range(1, k + 1):
        term *= lam / i
        s += term
    return s


def _bisect(f, lo, hi):
    for _ in range(300):
        mid = (lo + hi) / 2
        if f(mid) > 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def garwood(n, level):
    """Двусторонний точный интервал для среднего Пуассона при наблюдении n (целое)."""
    a = 1 - level
    if n == 0:
        low = 0.0
    else:
        # P(X >= n | lam) = 1 - cdf(n-1) = a/2 ; растёт по lam
        low = _bisect(lambda lam: (a / 2) - (1 - _pois_cdf(n - 1, lam)), 0.0, n + 10.0 * math.sqrt(n + 1) + 50)
    # P(X <= n | lam) = a/2 ; убывает по lam
    high = _bisect(lambda lam: _pois_cdf(n, lam) - (a / 2), 0.0, n + 10.0 * math.sqrt(n + 1) + 50)
    return low, high


def cpa_interval(cost, conv, level):
    if abs(conv - round(conv)) > 1e-9:
        return None  # дробные конверсии: Гарвуд не определён, не округляем молча
    n = int(round(conv))
    nl, nh = garwood(n, level)
    lo = cost / nh if nh > 0 else float("inf")
    hi = cost / nl if nl > 0 else float("inf")
    return nl, nh, lo, hi


def fmt(x):
    return "∞" if x == float("inf") else repr(float(x))


def row_text(name, cost, conv):
    cells = [name, repr(cost), repr(conv)]
    for lv in LEVELS:
        r = cpa_interval(cost, conv, lv)
        if r is None:
            cells += ["дробные конв.: не считалось"] * 2
            continue
        nl, nh, lo, hi = r
        cells.append(f"{fmt(nl)} – {fmt(nh)}")
        cells.append(f"{fmt(lo)} – {fmt(hi)}")
    return "| " + " | ".join(cells) + " |"


def read_campaign_total(md_path):
    text = Path(md_path).read_text(encoding="utf-8")
    m = re.search(r"\|\s*Все дни окна\s*\|\s*([\d\s]+)\|\s*([\d\s]+)\|\s*([\d.]+)\s*\|\s*([\d.]+)\s*\|", text)
    if not m:
        raise SystemExit("не найдена строка «Все дни окна» в md")
    return float(m.group(3)), float(m.group(4))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--csv-dir", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    try:
        import sys
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    cost_c, conv_c = read_campaign_total(a.input)
    lines = [
        "# Полный интервал CPA (Гарвуд), расход фиксирован",
        "",
        f"Источник: {a.input}; срезы: {a.csv_dir}. Метод: точный Пуассон (Гарвуд), двусторонний.",
        "Расход в валюте кабинета (€), конверсии кабинета. CPA нижняя = расход / верх. число конв.; "
        "CPA верхняя = расход / нижн. число конв.; при нуле конверсий верхняя граница CPA = ∞.",
        "",
    ]
    head = ("| Строка | Расход | Конв. | N 80 % (нижн – верх) | CPA 80 % (нижн – верх) "
            "| N 95 % (нижн – верх) | CPA 95 % (нижн – верх) |")
    sep = "|---|---|---|---|---|---|---|"
    lines += ["## Кампания", "", head, sep, row_text("shop_pmax (все дни окна)", cost_c, conv_c), ""]

    for p in sorted(Path(a.csv_dir).glob("*.csv")):
        with open(p, encoding="utf-8", newline="") as f:
            rd = csv.DictReader(f)
            rows = list(rd)
        if not rows:
            continue
        lines += [f"## Срез {p.stem}", "", head, sep]
        key = rd.fieldnames[0]
        for r in rows:
            lines.append(row_text(r[key], float(r["cost"]), float(r["conv"])))
        lines.append("")

    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
