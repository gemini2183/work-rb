#!/usr/bin/env python
# coding: utf-8
"""Сводка семантики по темам: объёмы Keyword Planner по группам фраз без двойного счёта кластеров.

Зачем: Planner объединяет близкие варианты, поэтому простая сумма объёмов по списку фраз завышает
спрос. Скрипт сопоставляет каждую входную фразу с результатом API (result.text / close_variants),
даёт фразам одного кластера общий cluster_id и считает объём кластера в суммах один раз.

Режим: ТОЛЬКО ЧТЕНИЕ (KeywordPlanIdeaService.generate_keyword_historical_metrics и GAQL
geo_target_constant). В кабинет ничего не пишет, пишет только новый xlsx на диск.
    --dry-run  проверить входные CSV и конфликты минусов с фразами без обращения к API
               (ничего не пишет).

Вход:
    --keywords-csv  колонки keyword, group (обязательные), match_type, note;
    --negatives-csv колонки negative, match_type (broad|phrase|exact), scope (группа, пусто = все), reason.

Выход (xlsx): листы «Группы», «Ключи», «Минус-слова», «Конфликты», «О данных».
Существующий файл не перезаписывается (добавляется суффикс времени).

Правила счёта:
    - кластер, попавший в несколько групп, засчитывается первой по порядку строк CSV группе;
    - фраза, не найденная в ответе API, остаётся в таблице как «не сопоставлено» (не 0);
    - пустое поле API = «нет данных», 0 от API = 0;
    - на близкие варианты API отдаёт связанные результаты (метрики обычно только у одного) -
      это один кластер, берётся непустой, при разных объёмах - максимум (пишется в «О данных»);
    - «нет данных» у ходовой фразы - не нулевой спрос: суммы занижены, такие кластеры
      перечисляются в выводе и в «О данных»;
    - медианы ставок - по всем кластерам группы с ненулевой ставкой (по гео страны).
Конфликты минусов: как работают минуса Google - без близких вариантов. Целевая фраза берётся
как поисковый запрос: broad = все слова минуса есть в запросе, phrase = слова подряд в том же
порядке, exact = запрос равен минусу.

Пример:
    python gads_keyword_semantics.py --customer-id XXX-XXX-XXXX --client-folder "<Клиент>" \
        --keywords-csv keywords.csv --negatives-csv negatives.csv --states "California,Texas" --dry-run

Дата: 2026-12-01.
"""
import argparse
import csv
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException
from google.api_core import exceptions as gexc
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from _config import VAULT_ROOT, client_stats_dir
from gads_keyword_ideas import resolve_geo_names
from gads_quota_ledger import record_mutate, wrap_ga   # журнал операций API (П-001); запрос Planner пишем как 1 операцию
from gads_stats import GOOGLE_ADS_YAML

SCRIPT = "gads_keyword_semantics"
MAX_KEYWORDS = 10000          # предел одного запроса GenerateKeywordHistoricalMetrics (docstring библиотеки)
MAX_RETRY_DELAY = 120         # если API просит ждать дольше - это суточный лимит, повторять бессмысленно
MATCH_TYPES = ("broad", "phrase", "exact")
LANGUAGE_NAMES = {"1000": "English", "1003": "Spanish"}
SUSPICIOUS_CHARS = set('!@%,*^()={};~`<>?\\|"[]')
NO_MATCH = "не сопоставлено"
NO_ANSWER = "нет в ответе"
NO_DATA = "нет данных"


# ---------------------------------------------------------------- вход

def norm(text):
    return " ".join(str(text).split()).casefold()


def strip_match_syntax(text):
    """'[фраза]' / '"фраза"' -> ('фраза', 'exact'|'phrase'); иначе (фраза, None)."""
    t = " ".join(str(text).split())
    if len(t) > 2 and t[0] == "[" and t[-1] == "]":
        return t[1:-1].strip(), "exact"
    if len(t) > 2 and t[0] == '"' and t[-1] == '"':
        return t[1:-1].strip(), "phrase"
    return t, None


def read_csv_rows(path, required, errors):
    """-> список (номер строки файла, dict с ключами в нижнем регистре)."""
    p = Path(path)
    if not p.is_file():
        errors.append(f"нет файла: {p}")
        return []
    try:
        content = p.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        errors.append(f"{p}: не UTF-8 (сохранить как CSV UTF-8)")
        return []
    lines = content.splitlines()
    if not lines:
        errors.append(f"{p}: пустой файл")
        return []
    delimiter = ";" if (";" in lines[0] and "," not in lines[0]) else ","
    reader = csv.reader(content.splitlines(keepends=True), delimiter=delimiter)
    header = [h.strip().lower() for h in next(reader)]
    missing = [c for c in required if c not in header]
    if missing:
        errors.append(f"{p}: нет колонок {', '.join(missing)} (есть: {', '.join(header)})")
        return []
    rows = []
    for values in reader:
        line = reader.line_num
        if not any(v.strip() for v in values):
            continue
        if any(v.strip() for v in values[len(header):]):
            errors.append(f"{p.name}, строка {line}: полей больше, чем колонок (запятую в тексте взять в кавычки)")
            continue
        rows.append((line, {h: (values[i].strip() if i < len(values) else "") for i, h in enumerate(header)}))
    return rows


def load_keywords(path, errors, warnings):
    out, seen = [], {}
    for line, r in read_csv_rows(path, ["keyword", "group"], errors):
        text, syntax = strip_match_syntax(r["keyword"])
        group = r["group"]
        match_type = r.get("match_type", "").lower()
        if not text or not group:
            errors.append(f"ключи, строка {line}: пустой keyword или group")
            continue
        if match_type and match_type not in MATCH_TYPES:
            errors.append(f"ключи, строка {line}: match_type '{match_type}' (допустимо broad|phrase|exact или пусто)")
            continue
        if syntax:
            if match_type and match_type != syntax:
                warnings.append(f"ключи, строка {line}: скобки/кавычки означают {syntax}, а в колонке {match_type}; взята колонка")
            match_type = match_type or syntax
        bad = sorted(SUSPICIOUS_CHARS & set(text))
        if bad:
            warnings.append(f"ключи, строка {line}: символы {' '.join(bad)} в '{text}' - API может отклонить весь запрос")
        if len(text) > 80 or len(text.split()) > 10:
            warnings.append(f"ключи, строка {line}: '{text}' длиннее лимита ключа (80 знаков / 10 слов)")
        key = (group, norm(text), match_type)
        if key in seen:
            warnings.append(f"ключи, строка {line}: повтор строки {seen[key]} (та же группа, фраза, match_type); оставлена")
        seen.setdefault(key, line)
        out.append({"line": line, "keyword": text, "norm": norm(text), "group": group,
                    "match_type": match_type, "note": r.get("note", "")})
    if not out and not errors:
        errors.append(f"{path}: ни одной фразы")
    return out


def load_negatives(path, groups, errors, warnings):
    out = []
    for line, r in read_csv_rows(path, ["negative", "match_type"], errors):
        text, syntax = strip_match_syntax(r["negative"])
        match_type = r["match_type"].lower()
        scope = r.get("scope", "")
        if not text:
            errors.append(f"минусы, строка {line}: пустой negative")
            continue
        if match_type not in MATCH_TYPES:
            errors.append(f"минусы, строка {line}: match_type '{match_type}' (обязательно broad|phrase|exact)")
            continue
        if syntax and syntax != match_type:
            warnings.append(f"минусы, строка {line}: скобки/кавычки означают {syntax}, а в колонке {match_type}; взята колонка")
        problem = ""
        if scope and scope not in groups:
            problem = "scope не совпадает ни с одной группой из файла ключей - конфликты по нему не проверены"
            warnings.append(f"минусы, строка {line}: scope '{scope}' - {problem}")
        out.append({"line": line, "negative": text, "match_type": match_type, "scope": scope,
                    "reason": r.get("reason", ""), "problem": problem})
    return out


# ---------------------------------------------------------------- конфликты

def tokens(text):
    return norm(text.replace(".", "")).split()


def negative_blocks(negative, match_type, query):
    n, q = tokens(negative), tokens(query)
    if not n:
        return False
    if match_type == "exact":
        return n == q
    if match_type == "phrase":
        return any(q[i:i + len(n)] == n for i in range(len(q) - len(n) + 1))
    return set(n) <= set(q)


def find_conflicts(keywords, negatives):
    conflicts, checked = [], 0
    for neg in negatives:
        for kw in keywords:
            if neg["scope"] and neg["scope"] != kw["group"]:
                continue
            checked += 1
            if not negative_blocks(neg["negative"], neg["match_type"], kw["keyword"]):
                continue
            if neg["match_type"] != "exact":
                effect = "блокирует запрос с текстом фразы и более длинные запросы, где эта фраза целиком"
            elif kw["match_type"] == "exact":
                effect = "блокирует запрос, равный точной фразе"
            else:
                effect = "блокирует только запрос, равный фразе; более длинные запросы этим минусом не режутся"
            conflicts.append({"neg": neg, "kw": kw, "effect": effect})
    return conflicts, checked


# ---------------------------------------------------------------- API

def is_exhausted(ex):
    if isinstance(ex, gexc.ResourceExhausted):
        return True
    if isinstance(ex, GoogleAdsException):
        return ex.error.code().name == "RESOURCE_EXHAUSTED"
    return False


def requested_delay(ex):
    """Пауза, которую просит API (сек), или 0."""
    delay = 0
    if isinstance(ex, GoogleAdsException):
        for err in ex.failure.errors:
            d = err.details.quota_error_details.retry_delay
            seconds = d.total_seconds() if hasattr(d, "total_seconds") else getattr(d, "seconds", 0)
            delay = max(delay, seconds or 0)
    return delay


def call_with_retry(fn, retries, label):
    for attempt in range(retries + 1):
        try:
            return fn()
        except (GoogleAdsException, gexc.ResourceExhausted) as ex:
            if not is_exhausted(ex):
                raise
            asked = requested_delay(ex)
            if asked > MAX_RETRY_DELAY:
                raise SystemExit(f"RESOURCE_EXHAUSTED ({label}): API просит ждать {asked:.0f} с - похоже на суточный "
                                 f"лимит, останавливаюсь; файл не записан (П-001, python gads_quota_ledger.py)")
            if attempt == retries:
                raise SystemExit(f"RESOURCE_EXHAUSTED ({label}): не прошло за {retries} повторов; файл не записан")
            wait = max(asked + 1, 5 * 2 ** attempt)
            print(f"  RESOURCE_EXHAUSTED ({label}): жду {wait:.0f} с, повтор {attempt + 1}/{retries}", flush=True)
            time.sleep(wait)


def resolve_geos(client, cid, country_geo_id, state_names, retries):
    """-> список гео: первое - страна, дальше штаты в порядке --states."""
    rn = f"geoTargetConstants/{country_geo_id}"

    def country_query():
        record_mutate(SCRIPT, 1)   # resolve_geo_names делает один search_stream
        return resolve_geo_names(client, cid, [rn])

    info = call_with_retry(country_query, retries, "гео страны").get(rn)
    if not info:
        raise SystemExit(f"--country-geo-id {country_geo_id}: нет такого geo_target_constant")
    label = "США" if str(country_geo_id) == "2840" else info["name"]
    geos = [{"label": label, "id": str(country_geo_id), "canonical": info["canonical_name"],
             "type": info["target_type"]}]
    if not state_names:
        return geos
    ga = wrap_ga(client.get_service("GoogleAdsService"), SCRIPT)
    query = """
        SELECT geo_target_constant.id, geo_target_constant.name,
               geo_target_constant.canonical_name, geo_target_constant.target_type
        FROM geo_target_constant
        WHERE geo_target_constant.country_code = 'US'
          AND geo_target_constant.target_type = 'State'
          AND geo_target_constant.status = 'ENABLED'
    """

    def states_query():
        found = {}
        for batch in ga.search_stream(customer_id=cid, query=query):
            for row in batch.results:
                g = row.geo_target_constant
                found[norm(g.name)] = {"label": g.name, "id": str(g.id), "canonical": g.canonical_name,
                                       "type": g.target_type}
        return found

    found = call_with_retry(states_query, retries, "список штатов")
    missing = [s for s in state_names if norm(s) not in found]
    if missing:
        raise SystemExit(f"Не найдены штаты: {', '.join(missing)}. В ответе API (US, State): "
                         f"{', '.join(sorted(v['label'] for v in found.values()))}")
    return geos + [found[norm(s)] for s in state_names]


def _opt(msg, field):
    """Значение optional-поля protobuf или None, если API его не заполнил."""
    pb = getattr(msg, "_pb", msg)
    return getattr(pb, field) if pb.HasField(field) else None


def fetch_geo(client, cid, phrases, geo, language_id, retries):
    """Все фразы одним запросом (иначе близкие варианты из разных пачек не склеятся)."""
    svc = client.get_service("KeywordPlanIdeaService")
    req = client.get_type("GenerateKeywordHistoricalMetricsRequest")
    req.customer_id = cid
    req.keywords.extend(phrases)
    req.geo_target_constants.append(f"geoTargetConstants/{geo['id']}")
    req.keyword_plan_network = client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
    req.language = f"languageConstants/{language_id}"

    def send():
        record_mutate(SCRIPT, 1)   # отклонённые запросы тоже считаются
        return svc.generate_keyword_historical_metrics(request=req)

    results = []
    for r in call_with_retry(send, retries, f"Planner, {geo['label']}").results:
        pb = getattr(r, "_pb", r)
        item = {"text": r.text, "variants": list(r.close_variants), "volume": None, "low": None, "high": None}
        if pb.HasField("keyword_metrics"):
            m = r.keyword_metrics
            low = _opt(m, "low_top_of_page_bid_micros")
            high = _opt(m, "high_top_of_page_bid_micros")
            item["volume"] = _opt(m, "avg_monthly_searches")
            item["low"] = None if low is None else round(low / 1e6, 2)
            item["high"] = None if high is None else round(high / 1e6, 2)
        results.append(item)
    return results


# ---------------------------------------------------------------- кластеры

def build_clusters(keywords, geo_results):
    """Объединяет фразы, которые API хотя бы в одном гео вернул одним результатом.

    geo_results: список (по гео) списков результатов. Возвращает (clusters, cid_by_norm, notes).
    """
    inputs = {k["norm"] for k in keywords}
    parent = {n: n for n in inputs}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    matches = []      # по гео: {норм. фраза: [индексы результатов]}
    orphans = []      # (индекс гео, результат без единой входной фразы)
    for g, results in enumerate(geo_results):
        by_norm = {}
        for i, res in enumerate(results):
            hit = sorted(({norm(res["text"])} | {norm(v) for v in res["variants"]}) & inputs)
            if not hit:
                orphans.append((g, res))
                continue
            for n in hit:
                by_norm.setdefault(n, []).append(i)
                parent[find(n)] = find(hit[0])
        matches.append(by_norm)

    matched = set().union(*[set(m) for m in matches]) if matches else set()
    clusters, cid_by_norm, id_by_root = {}, {}, {}
    for row in keywords:                       # порядок CSV: первая строка кластера - «засчитываемая»
        n = row["norm"]
        if n not in matched:
            continue
        root = find(n)
        if root not in id_by_root:
            cluster_id = f"C{len(id_by_root) + 1:03d}"
            id_by_root[root] = cluster_id
            clusters[cluster_id] = {"id": cluster_id, "owner_group": row["group"], "owner_line": row["line"],
                                    "first_norm": n, "norms": [], "rows": [], "geo": []}
        cluster_id = id_by_root[root]
        c = clusters[cluster_id]
        c["rows"].append(row)
        if n not in c["norms"]:
            c["norms"].append(n)
        cid_by_norm[n] = cluster_id

    notes = []        # (индекс гео, cluster_id, что не так)
    for c in clusters.values():
        for g, results in enumerate(geo_results):
            parts, absent = [], []     # части: результаты этого гео, связанные общей фразой
            ordered = [c["first_norm"]] + [n for n in c["norms"] if n != c["first_norm"]]
            for n in ordered:
                hits = set(matches[g].get(n, []))
                if not hits:
                    absent.append(n)
                    continue
                for part in [p for p in parts if p & hits]:
                    hits |= part
                    parts.remove(part)
                parts.append(hits)
            if not parts:
                c["geo"].append({"answered": False, "volume": None, "low": None, "high": None, "texts": []})
                notes.append((g, c["id"], "кластера нет в ответе"))
                continue
            # внутри части берётся один результат с наибольшим объёмом: рядом обычно лежит дубль без метрик
            best = []
            for part in parts:
                found = [results[i] for i in sorted(part)]
                top = max(found, key=lambda r: (r["volume"] is not None, r["volume"] or 0,
                                                r["high"] is not None))
                best.append(top)
                if len({r["volume"] for r in found if r["volume"] is not None}) > 1:
                    listed = ", ".join(f"'{r['text']}' = {r['volume']}" for r in found if r["volume"] is not None)
                    notes.append((g, c["id"], f"связанные результаты с разными объёмами ({listed}), взят максимум"))
            volumes = [r["volume"] for r in best if r["volume"] is not None]
            if len(parts) > 1:
                notes.append((g, c["id"], f"в этом гео API вернул кластер частями ({len(parts)}), части сложены"))
            if absent:
                notes.append((g, c["id"], f"нет в ответе фраз кластера: {', '.join(absent)}"))
            texts = [r["text"] for r in best]
            texts += [results[i]["text"] for p in parts for i in sorted(p) if results[i]["text"] not in texts]
            c["geo"].append({"answered": True, "volume": sum(volumes) if volumes else None,
                             "low": best[0]["low"], "high": best[0]["high"], "texts": texts})
    return clusters, cid_by_norm, {"clusters": notes, "orphans": orphans}


def cell_value(cluster, geo_index, field):
    if cluster is None:
        return NO_MATCH
    data = cluster["geo"][geo_index]
    if not data["answered"]:
        return NO_ANSWER
    return NO_DATA if data[field] is None else data[field]


def sum_volume(counted, geo_index, has_phrases_matched):
    """Сумма по засчитанным кластерам. 0 только если это настоящий 0 или всё засчитано в других группах."""
    if not counted:
        return 0 if has_phrases_matched else NO_DATA
    values = [c["geo"][geo_index]["volume"] for c in counted if c["geo"][geo_index]["volume"] is not None]
    return sum(values) if values else NO_DATA


def median_bid(clusters, geo_index, field):
    values = [c["geo"][geo_index][field] for c in clusters if c["geo"][geo_index][field]]
    return round(statistics.median(values), 2) if values else NO_DATA


def group_summaries(keywords, clusters, cid_by_norm, geos):
    groups = list(dict.fromkeys(k["group"] for k in keywords))
    out = []
    for group in groups + [None]:            # None = итог по всем группам
        rows = [k for k in keywords if group is None or k["group"] == group]
        ids = list(dict.fromkeys(cid_by_norm[k["norm"]] for k in rows if k["norm"] in cid_by_norm))
        present = [clusters[i] for i in ids]
        counted = [c for c in present if group is None or c["owner_group"] == group]
        unmatched = sum(1 for k in rows if k["norm"] not in cid_by_norm)
        marks = []
        if group is not None:
            foreign = [f"{c['id']} -> {c['owner_group']}" for c in present if c["owner_group"] != group]
            shared = [c["id"] for c in counted if any(r["group"] != group for r in c["rows"])]
            if foreign:
                marks.append(f"засчитаны в более ранней группе ({len(foreign)}): {', '.join(foreign)}")
            if shared:
                marks.append(f"есть и в других группах, засчитаны здесь ({len(shared)}): {', '.join(shared)}")
        if unmatched:
            marks.append(f"не сопоставлено фраз: {unmatched} - объём неполный")
        partial = [geo["label"] for g, geo in enumerate(geos)
                   if any(c["geo"][g]["volume"] is None for c in counted)]
        if partial:
            marks.append(f"есть засчитанные кластеры без объёма: {', '.join(partial)}")
        row = ["ИТОГО без двойного счёта" if group is None else group, len(rows), len(present), len(counted),
               unmatched, sum(1 for c in counted if c["geo"][0]["volume"] is None)]
        row += [sum_volume(counted, g, bool(present)) for g in range(len(geos))]
        row += [median_bid(present, 0, "low"), median_bid(present, 0, "high"),
                sum(1 for c in present if c["geo"][0]["low"] or c["geo"][0]["high"]), "; ".join(marks)]
        out.append(row)
    return out[:-1], out[-1]


# ---------------------------------------------------------------- xlsx

def write_sheet(wb, title, header, rows, total=None):
    ws = wb.create_sheet(title)
    ws.append(header)
    for row in rows:
        ws.append(row)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(header))}{max(len(rows) + 1, 1)}"
    if total:
        ws.append([])                       # пустая строка: итог вне автофильтра
        ws.append(total)
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=True)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDEBF7")
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for i, name in enumerate(header, 1):
        longest = max((len(str(r[i - 1])) for r in rows + ([total] if total else [])
                       if i <= len(r) and r[i - 1] is not None), default=0)
        width = min(max(longest, min(len(str(name)), 18), 8) + 2, 70)
        ws.column_dimensions[get_column_letter(i)].width = width
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"        # текст, начинающийся с «=», не должен стать формулой
                cell.alignment = Alignment(wrap_text=True, vertical="top")
            else:
                cell.alignment = Alignment(vertical="top")
    return ws


def free_path(path):
    if not path.exists():
        return path
    stamp = datetime.now().strftime("%H%M%S")
    candidate, n = path.with_name(f"{path.stem}_{stamp}{path.suffix}"), 2
    while candidate.exists():
        candidate, n = path.with_name(f"{path.stem}_{stamp}_{n}{path.suffix}"), n + 1
    print(f"Файл {path.name} уже есть - не перезаписываю, пишу в {candidate.name}")
    return candidate


def build_workbook(keywords, negatives, conflicts, checked, clusters, cid_by_norm, geos, group_rows, total, about):
    wb = Workbook()
    wb.remove(wb.active)
    country = geos[0]["label"]
    states = geos[1:]

    header = ["Группа", "Фраз", "Уникальных кластеров", "Из них засчитано в группе", "Фраз не сопоставлено",
              f"Засчитанных кластеров без данных ({country})", f"Объём в месяц {country} (без двойного счёта)"]
    header += [f"Объём в месяц {s['label']}" for s in states]
    header += [f"Медиана low top-of-page {country}", f"Медиана high top-of-page {country}",
               "Кластеров с ненулевой ставкой", "Пометка"]
    write_sheet(wb, "Группы", header, group_rows, total)

    header = ["Группа", "Фраза", "match_type", "cluster_id", "Учитывается в сумме", f"Объём в месяц {country}",
              f"Ставка low {country}", f"Ставка high {country}"]
    header += [f"Объём в месяц {s['label']}" for s in states]
    header += ["note", "Строка CSV", f"text в ответе API ({country})"]
    rows = []
    for k in keywords:
        c = clusters.get(cid_by_norm.get(k["norm"]))
        if c is None:
            counted = "нет: фразы нет в ответе API"
        elif k["line"] == c["owner_line"]:
            counted = "да" if c["geo"][0]["volume"] is not None else f"да (но по {country} {NO_DATA})"
        elif k["group"] == c["owner_group"]:
            counted = f"нет: дубль кластера, засчитан в строке {c['owner_line']}"
        else:
            counted = f"нет: кластер засчитан в группе «{c['owner_group']}» (строка {c['owner_line']})"
        row = [k["group"], k["keyword"], k["match_type"], c["id"] if c else NO_MATCH, counted,
               cell_value(c, 0, "volume"), cell_value(c, 0, "low"), cell_value(c, 0, "high")]
        row += [cell_value(c, g, "volume") for g in range(1, len(geos))]
        row += [k["note"], k["line"], " | ".join(c["geo"][0]["texts"]) if c else NO_MATCH]
        rows.append(row)
    write_sheet(wb, "Ключи", header, rows)

    rows = [[n["negative"], n["match_type"], n["scope"] or "все группы", n["reason"],
             sum(1 for x in conflicts if x["neg"] is n), n["problem"]] for n in negatives]
    if not rows:
        rows = [["файл минусов не передан или пуст", "", "", "", "", ""]]
    write_sheet(wb, "Минус-слова", ["negative", "match_type", "scope", "reason", "Конфликтов", "Проблема"], rows)

    rows = [[x["neg"]["negative"], x["neg"]["match_type"], x["neg"]["scope"] or "все группы", x["neg"]["reason"],
             x["kw"]["group"], x["kw"]["keyword"], x["kw"]["match_type"], x["effect"], x["neg"]["line"],
             x["kw"]["line"]] for x in conflicts]
    if not rows:
        text = f"конфликтов не найдено, проверено пар минус-фраза: {checked}" if checked else \
            "не проверялось: минусов нет или их scope не совпал ни с одной группой"
        rows = [[text] + [""] * 9]
    write_sheet(wb, "Конфликты", ["Минус", "Тип минуса", "scope", "reason", "Группа фразы", "Фраза", "Тип фразы",
                                  "Что блокируется", "Строка CSV минусов", "Строка CSV ключей"], rows)

    write_sheet(wb, "О данных", ["Параметр", "Значение"], about)
    wb["О данных"].column_dimensions["B"].width = 110
    return wb


def about_rows(args, cid, keywords, phrases, clusters, cid_by_norm, geos, notes):
    unmatched = list(dict.fromkeys(k["keyword"] for k in keywords if k["norm"] not in cid_by_norm))
    rows = [
        ["Дата и время выгрузки", datetime.now().strftime("%Y-%m-%d %H:%M")],
        ["Клиент / customer_id", f"{args.client_folder} / {cid}"],
        ["Файл ключей", str(Path(args.keywords_csv).resolve())],
        ["Файл минусов", str(Path(args.negatives_csv).resolve()) if args.negatives_csv else "не передан"],
        ["Источник", "Google Ads API, KeywordPlanIdeaService.GenerateKeywordHistoricalMetrics, сеть GOOGLE_SEARCH"],
        ["Язык (language constant)", f"{args.language_id} {LANGUAGE_NAMES.get(args.language_id, '')}".strip()],
    ]
    rows += [["Гео", f"{g['label']}: id {g['id']}, {g['canonical']} ({g['type']})"] for g in geos]
    rows += [
        ["Строк в файле ключей", len(keywords)],
        ["Уникальных фраз отправлено в API", len(phrases)],
        ["Кластеров", len(clusters)],
        ["Не сопоставлено фраз (уникальных)", len(unmatched)],
    ]
    rows += [["Фраза без сопоставления", u] for u in unmatched]
    rows += [[f"Кластер без объёма ({geos[0]['label']})",
              f"{c['id']}: {', '.join(dict.fromkeys(r['keyword'] for r in c['rows']))}"]
             for c in clusters.values() if c["geo"][0]["volume"] is None]
    for g, cluster_id, text in notes["clusters"]:
        rows.append(["Расхождение кластеризации", f"{geos[g]['label']}, {cluster_id}: {text}"])
    for g, res in notes["orphans"]:
        rows.append(["Результат API без входной фразы",
                     f"{geos[g]['label']}: text='{res['text']}', close_variants={res['variants']}, "
                     f"объём {NO_DATA if res['volume'] is None else res['volume']}"])
    rows += [["Оговорка", t] for t in [
        "Planner округляет объёмы; это среднее число поисков в месяц (по описанию API - за 12 месяцев), не точное число.",
        "Объём по штату - не прогноз показов кампании; сумма по штатам не обязана сходиться с итогом по стране.",
        "Объём группы не равен охвату кампании: типы соответствия не расширяют и не сужают цифру, она по самим фразам.",
        "Кластер склеивает API (text и close_variants). Разные кластеры всё равно могут пересекаться по людям и запросам.",
        "На близкие варианты API обычно отдаёт связанные результаты, метрики есть только у одного: они объединены "
        "в кластер, берётся непустой. Состав кластера и цифра могут зависеть от набора фраз в запросе.",
        f"«{NO_DATA}» у ходовой фразы не означает нулевой спрос: API иногда не отдаёт метрики вовсе. Такие кластеры "
        "в суммы не вошли (суммы занижены) - проверить в интерфейсе Keyword Planner.",
        "Кластер из нескольких групп засчитан первой по порядку CSV: от порядка строк зависят суммы групп, но не итог.",
        "Объём в строке листа «Ключи» - объём всего кластера: колонку не суммировать без фильтра «Учитывается в сумме» = да.",
        "Ставки top-of-page: low и high - диапазон Planner (20-й и 80-й перцентиль), не прогноз цены клика; "
        "медиана по всем кластерам группы с ненулевой ставкой, только по гео страны.",
        f"«{NO_DATA}» - API не заполнил поле; 0 - API вернул 0; «{NO_MATCH}» - фразы нет ни в одном ответе.",
        "Конфликты минусов проверены по тексту фраз без близких вариантов; запросы, которые фраза соберёт сверх своего "
        "текста, и минуса, уже заведённые в кабинете, не проверялись.",
    ]]
    return rows


# ---------------------------------------------------------------- main

def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Объёмы Keyword Planner по группам фраз без двойного счёта кластеров "
                                             "(только чтение).")
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--client-folder", required=True, help="папка клиента в Клиенты/")
    ap.add_argument("--keywords-csv", required=True, help="колонки keyword, group; необязательно match_type, note")
    ap.add_argument("--negatives-csv", help="колонки negative, match_type (broad|phrase|exact), scope, reason")
    ap.add_argument("--states", default="", help='штаты США по-английски через запятую: "California,Texas"')
    ap.add_argument("--country-geo-id", default="2840", help="geo_target_constant id страны (2840 = США)")
    ap.add_argument("--language-id", default="1000", help="language constant id (1000 English, 1003 Spanish)")
    ap.add_argument("--out-xlsx", help="по умолчанию Клиенты/<клиент>/Семантика/semantics_<дата>.xlsx")
    ap.add_argument("--pause", type=float, default=1.5, help="пауза между запросами Planner, сек (лимит ~1 в секунду)")
    ap.add_argument("--retries", type=int, default=5, help="повторов при RESOURCE_EXHAUSTED")
    ap.add_argument("--dry-run", action="store_true", help="проверить CSV и конфликты без API, ничего не писать")
    args = ap.parse_args()

    cid = args.customer_id.replace("-", "").strip()
    errors, warnings = [], []
    if not (cid.isdigit() and len(cid) == 10):
        errors.append(f"--customer-id '{args.customer_id}': нужно 10 цифр")
    client_dir = VAULT_ROOT / "Клиенты" / args.client_folder
    if not args.client_folder.strip() or not client_dir.is_dir():
        errors.append(f"нет папки клиента: {client_dir}")
    if args.out_xlsx and not args.out_xlsx.lower().endswith(".xlsx"):
        errors.append("--out-xlsx должен заканчиваться на .xlsx")

    keywords = load_keywords(args.keywords_csv, errors, warnings)
    groups = {k["group"] for k in keywords}
    negatives = load_negatives(args.negatives_csv, groups, errors, warnings) if args.negatives_csv else []
    unique = {}
    for k in keywords:
        unique.setdefault(k["norm"], k["keyword"])
    phrases = list(unique.values())
    if len(phrases) > MAX_KEYWORDS:
        errors.append(f"уникальных фраз {len(phrases)} > {MAX_KEYWORDS} (предел одного запроса) - разделить файл")
    state_names = list({norm(s): s.strip() for s in args.states.split(",") if s.strip()}.values())

    for w in warnings:
        print(f"ВНИМАНИЕ: {w}")
    if errors:
        for e in errors:
            print(f"ОШИБКА: {e}")
        sys.exit(2)

    conflicts, checked = find_conflicts(keywords, negatives)
    print(f"Ключи: строк {len(keywords)}, уникальных фраз {len(phrases)}, групп {len(groups)}")
    print(f"Минусы: {len(negatives)}; проверено пар минус-фраза: {checked}; конфликтов: {len(conflicts)}")
    for x in conflicts:
        print(f"  КОНФЛИКТ: минус '{x['neg']['negative']}' ({x['neg']['match_type']}, "
              f"{x['neg']['scope'] or 'все группы'}) -> '{x['kw']['keyword']}' "
              f"[{x['kw']['group']}, {x['kw']['match_type'] or 'тип не задан'}]: {x['effect']}")

    if args.dry_run:
        print(f"Штаты ({len(state_names)}): {', '.join(state_names) or 'нет'}; страна id {args.country_geo_id}; "
              f"язык id {args.language_id}")
        print(f"DRY-RUN: к API не обращался, файлы не писал. Боевой прогон сделает {1 + len(state_names)} "
              f"запросов Planner. Названия штатов проверяются только в боевом прогоне.")
        return

    client = GoogleAdsClient.load_from_storage(str(Path(__file__).resolve().parent / GOOGLE_ADS_YAML))
    geos = resolve_geos(client, cid, args.country_geo_id, state_names, args.retries)
    geo_results = []
    for i, geo in enumerate(geos):
        if i:
            time.sleep(args.pause)
        results = fetch_geo(client, cid, phrases, geo, args.language_id, args.retries)
        print(f"Planner: {geo['label']} (id {geo['id']}): результатов {len(results)} на {len(phrases)} фраз", flush=True)
        geo_results.append(results)

    clusters, cid_by_norm, notes = build_clusters(keywords, geo_results)
    group_rows, total = group_summaries(keywords, clusters, cid_by_norm, geos)
    about = about_rows(args, cid, keywords, phrases, clusters, cid_by_norm, geos, notes)
    wb = build_workbook(keywords, negatives, conflicts, checked, clusters, cid_by_norm, geos,
                        group_rows, total, about)

    if args.out_xlsx:
        path = Path(args.out_xlsx).resolve()
    else:
        path = client_stats_dir(args.client_folder).parent / "Семантика" / f"semantics_{datetime.now():%Y-%m-%d}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    path = free_path(path)
    wb.save(path)

    print(f"\nКластеров: {len(clusters)}")
    unmatched = [k for k in keywords if k["norm"] not in cid_by_norm]
    print(f"Не сопоставлено строк: {len(unmatched)}")
    for k in unmatched:
        print(f"  стр. {k['line']}: '{k['keyword']}' [{k['group']}]")
    empty = [c for c in clusters.values() if c["geo"][0]["volume"] is None]
    print(f"Кластеров без объёма ({geos[0]['label']}), в суммы не вошли: {len(empty)}")
    for c in empty:
        print(f"  {c['id']}: {', '.join(dict.fromkeys(r['keyword'] for r in c['rows']))}")
    print(f"Расхождений кластеризации: {len(notes['clusters'])}; результатов API без входной фразы: "
          f"{len(notes['orphans'])} (подробности - лист «О данных»)")
    names = " | ".join(g["label"] for g in geos)
    print(f"\nГруппа | фраз | кластеров | объём в месяц: {names}")
    for row in group_rows + [total]:
        print(" | ".join(str(v) for v in [row[0], row[1], row[2]] + row[6:6 + len(geos)]))
    print(f"\nФайл: {path}")


if __name__ == "__main__":
    main()
