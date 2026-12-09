#!/usr/bin/env python
# coding: utf-8
"""Какие фразы из нашего списка уже есть в кабинете Google Ads (ТОЛЬКО ЧТЕНИЕ).

Зачем: перед сборкой новой кампании из собранной семантики понять, что из списка уже
стоит ключами (где и показывается ли), и что люди уже искали такими же словами.

Что делает:
  1) читает все позитивные ключи аккаунта из ad_group_criterion (не keyword_view: он
     пропускает ключи без статистики), кампании / группы / ключи кроме REMOVED, включая paused;
  2) для каждой фразы списка ищет такой же ключ (без регистра, лишних пробелов и знаков),
     отдельно помечает «те же слова в другом порядке»; «показывается сейчас» = кампания,
     группа и ключ все ENABLED;
  3) берёт поисковые запросы за --days (search_term_view, функция из gads_semantics.py),
     точно совпадающие с фразой: показы, клики, расход, конверсии, кампании;
  4) пишет xlsx (Сводка по group, Фразы, Кампании, Ключи_совпадения, Запросы, О_данных) и
     короткую сводку в консоль. Существующий файл не перезаписывает.

НЕ вычисляет: близкие варианты (мн. число, опечатки, синонимы) и охват широким / фразовым
соответствием. «Нет ключом» не значит, что по фразе нет показов.

Режимы: только чтение, записи в кабинет нет. Операций API: 5 на запуск
(журнал gads_quota_ledger.py, П-001).

Запускать из папки Скрипты (путь к secrets/google-ads.yaml относительный):
    python gads_keywords_overlap.py --customer-id 123-456-7890 --client-folder "Клиент" \
        --keywords-csv список.csv --days 180 --out-xlsx пересечение.xlsx
CSV: колонка keyword, необязательная group.

Создан 2026-12-08.
"""
import argparse
import csv
import re
import sys
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
from google.ads.googleads.client import GoogleAdsClient
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from _config import VAULT_ROOT, client_stats_dir
from gads_quota_ledger import wrap_ga
from gads_semantics import _enum_name, fetch_search_terms
from gads_stats import GOOGLE_ADS_YAML, get_ads_service

SCRIPT = "gads_keywords_overlap"
NO_GROUP = "(без группы)"
CELL_LIMIT = 32000

CAVEATS = [
    "Совпадение: без регистра, знаков и лишних пробелов (апостроф убирается, прочие знаки = пробел).",
    "Близкие варианты (мн. число, опечатки, синонимы) НЕ вычислялись.",
    "Охват фразы широким / фразовым соответствием других ключей НЕ вычислялся: "
    "«нет ключом» не значит, что по фразе нет показов.",
    "«Показывается сейчас» = кампания, группа и ключ все ENABLED. Объявления, расписание, гео, "
    "минус-слова, бюджет и «мало запросов» в это условие не входят.",
    "Поисковые запросы: только search_term_view (PMax не входит, скрытые Google редкие запросы не видны), "
    "кампании кроме REMOVED; конверсии = metrics.conversions кабинета, с заявками / CRM не сверялись.",
    "Не читались ключи удалённых кампаний, групп и сами удалённые ключи.",
]


def normalize(text) -> str:
    s = unicodedata.normalize("NFKC", str(text)).lower()
    s = re.sub(r"['’`]", "", s)
    return " ".join(re.findall(r"[^\W_]+", s))


def word_key(norm: str) -> tuple:
    return tuple(sorted(norm.split()))


def load_phrases(path: str):
    """CSV -> список {keyword, group, norm}; пустые строки считаются и пропускаются."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fields = {(name or "").strip().lower(): name for name in (reader.fieldnames or [])}
        if "keyword" not in fields:
            sys.exit(f"В {path} нет колонки keyword (есть: {reader.fieldnames})")
        phrases, empty = [], 0
        for row in reader:
            kw = (row.get(fields["keyword"]) or "").strip()
            norm = normalize(kw)
            if not norm:
                empty += 1
                continue
            group = (row.get(fields["group"]) or "").strip() if "group" in fields else ""
            phrases.append({"keyword": kw, "group": group or NO_GROUP, "norm": norm})
    if not phrases:
        sys.exit(f"В {path} нет ни одной фразы")
    return phrases, empty


def _rows(ga, customer_id, query):
    for batch in ga.search_stream(customer_id=customer_id, query=query):
        yield from batch.results


def fetch_campaigns(ga, customer_id):
    query = """
        SELECT customer.currency_code, campaign.id, campaign.name, campaign.status,
            campaign.serving_status, campaign.advertising_channel_type
        FROM campaign
        WHERE campaign.status != 'REMOVED'
    """
    camps, currency = {}, ""
    for r in _rows(ga, customer_id, query):
        currency = r.customer.currency_code
        camps[r.campaign.id] = {
            "id": r.campaign.id,
            "name": r.campaign.name,
            "status": _enum_name("CampaignStatusEnum", "CampaignStatus", r.campaign.status),
            "serving": _enum_name("CampaignServingStatusEnum", "CampaignServingStatus", r.campaign.serving_status),
            "channel": _enum_name("AdvertisingChannelTypeEnum", "AdvertisingChannelType",
                                  r.campaign.advertising_channel_type),
        }
    return camps, currency


def fetch_account_keywords(ga, customer_id):
    """Все позитивные ключи аккаунта (ad_group_criterion), кроме REMOVED на любом уровне."""
    query = """
        SELECT campaign.id, campaign.name, campaign.status, ad_group.id, ad_group.name, ad_group.status,
            ad_group_criterion.criterion_id, ad_group_criterion.keyword.text,
            ad_group_criterion.keyword.match_type, ad_group_criterion.status,
            ad_group_criterion.system_serving_status
        FROM ad_group_criterion
        WHERE ad_group_criterion.type = 'KEYWORD'
            AND ad_group_criterion.negative = FALSE
            AND ad_group_criterion.status != 'REMOVED'
            AND ad_group.status != 'REMOVED'
            AND campaign.status != 'REMOVED'
    """
    out = []
    for r in _rows(ga, customer_id, query):
        crit = r.ad_group_criterion
        kw = {
            "campaign_id": r.campaign.id,
            "campaign": r.campaign.name,
            "campaign_status": _enum_name("CampaignStatusEnum", "CampaignStatus", r.campaign.status),
            "ad_group": r.ad_group.name,
            "ad_group_status": _enum_name("AdGroupStatusEnum", "AdGroupStatus", r.ad_group.status),
            "text": crit.keyword.text,
            "match": _enum_name("KeywordMatchTypeEnum", "KeywordMatchType", crit.keyword.match_type),
            "status": _enum_name("AdGroupCriterionStatusEnum", "AdGroupCriterionStatus", crit.status),
            "system": _enum_name("CriterionSystemServingStatusEnum", "CriterionSystemServingStatus",
                                 crit.system_serving_status),
        }
        kw["live"] = kw["campaign_status"] == kw["ad_group_status"] == kw["status"] == "ENABLED"
        kw["norm"] = normalize(kw["text"])
        out.append(kw)
    return out


def fetch_removed_spend(ga, customer_id, date_from, date_to):
    """Расход удалённых кампаний за период: их запросы в отчёт не входят, число называем."""
    query = f"""
        SELECT campaign.id, metrics.cost_micros
        FROM campaign
        WHERE campaign.status = 'REMOVED' AND segments.date BETWEEN '{date_from}' AND '{date_to}'
    """
    costs = [r.metrics.cost_micros / 1_000_000 for r in _rows(ga, customer_id, query)]
    return sum(1 for c in costs if c > 0), round(sum(costs), 2)


def describe(kw) -> str:
    return (f"{kw['campaign']} / {kw['ad_group']} / {kw['match']} "
            f"[кампания {kw['campaign_status']}, группа {kw['ad_group_status']}, ключ {kw['status']}]")


def sum_terms(rows):
    return {
        "impressions": int(sum(r["Impressions"] for r in rows)),
        "clicks": int(sum(r["Clicks"] for r in rows)),
        "cost": round(float(sum(r["Cost"] for r in rows)), 2),
        "conversions": round(float(sum(r["Conversions"] for r in rows)), 2),
    }


def yes(flag) -> str:
    return "да" if flag else "нет"


def build_report(phrases, camps, keywords, terms_df):
    exact, reorder = {}, {}
    for kw in keywords:
        exact.setdefault(kw["norm"], []).append(kw)
        reorder.setdefault(word_key(kw["norm"]), []).append(kw)

    wanted = {p["norm"] for p in phrases}
    terms = {}
    for row in terms_df.to_dict("records"):
        norm = normalize(row["SearchTerm"])
        if norm in wanted:
            terms.setdefault(norm, []).append(row)

    for p in phrases:
        p["exact"] = exact.get(p["norm"], [])
        p["reorder"] = [k for k in reorder.get(word_key(p["norm"]), []) if k["norm"] != p["norm"]]
        p["live"] = any(k["live"] for k in p["exact"])
        p["terms"] = terms.get(p["norm"], [])

    phrase_rows, match_rows = [], []
    for p in phrases:
        t = sum_terms(p["terms"])
        phrase_rows.append({
            "Группа списка": p["group"],
            "Фраза": p["keyword"],
            "Есть ключом": yes(p["exact"]),
            "Показывается сейчас": yes(p["live"]),
            "Где стоит (кампания / группа / тип / статусы)": "; ".join(map(describe, p["exact"]))[:CELL_LIMIT],
            "Те же слова в другом порядке": yes(p["reorder"]),
            "Другой порядок: где": "; ".join(f"«{k['text']}»: {describe(k)}" for k in p["reorder"])[:CELL_LIMIT],
            "Было в поисковых запросах": yes(p["terms"]),
            "Показы": t["impressions"],
            "Клики": t["clicks"],
            "Расход": t["cost"],
            "Конверсии": t["conversions"],
            "Кампании запросов": "; ".join(sorted({r["Campaign"] for r in p["terms"]}))[:CELL_LIMIT],
        })
        for kind, found in (("точное", p["exact"]), ("другой порядок", p["reorder"])):
            for k in found:
                match_rows.append({
                    "Группа списка": p["group"], "Фраза": p["keyword"], "Совпадение": kind,
                    "Ключ в кабинете": k["text"], "Тип соответствия": k["match"],
                    "ID кампании": str(k["campaign_id"]), "Кампания": k["campaign"],
                    "Статус кампании": k["campaign_status"], "Группа объявлений": k["ad_group"],
                    "Статус группы": k["ad_group_status"], "Статус ключа": k["status"],
                    "Системный статус ключа": k["system"], "Показывается сейчас": yes(k["live"]),
                })

    def summary_row(name, items):
        # запросы суммируются по уникальному тексту, чтобы дубли списка не удвоили расход
        unique = {p["norm"]: p["terms"] for p in items}
        t = sum_terms([r for rows in unique.values() for r in rows])
        return {
            "Группа списка": name,
            "Всего фраз": len(items),
            "Есть ключом": sum(1 for p in items if p["exact"]),
            "Из них показывается сейчас": sum(1 for p in items if p["live"]),
            "Нет ключом, но есть в другом порядке": sum(1 for p in items if not p["exact"] and p["reorder"]),
            "Было в поисковых запросах": sum(1 for p in items if p["terms"]),
            "Показы": t["impressions"], "Клики": t["clicks"], "Расход": t["cost"], "Конверсии": t["conversions"],
        }

    groups = list(dict.fromkeys(p["group"] for p in phrases))
    summary_rows = [summary_row(g, [p for p in phrases if p["group"] == g]) for g in groups]
    summary_rows.append(summary_row("ИТОГО", phrases))

    camp_rows = []
    for c in camps.values():
        own = [k for k in keywords if k["campaign_id"] == c["id"]]
        in_exact = [p for p in phrases if any(k["campaign_id"] == c["id"] for k in p["exact"])]
        live = [p for p in in_exact if any(k["campaign_id"] == c["id"] and k["live"] for k in p["exact"])]
        only_reorder = [p for p in phrases if p not in in_exact
                        and any(k["campaign_id"] == c["id"] for k in p["reorder"])]
        # имена не удалённых кампаний в аккаунте уникальны, поэтому запросы привязываем по имени
        t_rows = {p["norm"]: [r for r in p["terms"] if r["Campaign"] == c["name"]] for p in phrases}
        t = sum_terms([r for rows in t_rows.values() for r in rows])
        camp_rows.append({
            "ID кампании": str(c["id"]), "Кампания": c["name"], "Тип": c["channel"],
            "Статус": c["status"], "Статус показа": c["serving"],
            "Ключей в кампании (не удалённых)": len(own),
            "Фраз списка стоит ключами": len(in_exact),
            "Из них показывается сейчас": len(live),
            "Ещё фраз только в другом порядке": len(only_reorder),
            "Фраз списка в запросах": sum(1 for p in phrases if t_rows[p["norm"]]),
            "Показы": t["impressions"], "Клики": t["clicks"], "Расход": t["cost"], "Конверсии": t["conversions"],
        })
    camp_rows.sort(key=lambda r: (-r["Фраз списка стоит ключами"], -r["Расход"], r["Кампания"]))

    term_rows = []
    group_of = {}
    for p in phrases:
        group_of.setdefault(p["norm"], (p["group"], p["keyword"]))
    for norm, rows in terms.items():
        group, keyword = group_of[norm]
        for r in rows:
            term_rows.append({
                "Группа списка": group, "Фраза": keyword, "Поисковый запрос": r["SearchTerm"],
                "Кампания": r["Campaign"], "Группа объявлений": r["AdGroup"],
                "Показы": r["Impressions"], "Клики": r["Clicks"], "Расход": r["Cost"],
                "Конверсии": r["Conversions"],
            })
    term_rows.sort(key=lambda r: (-r["Расход"], -r["Клики"], -r["Показы"]))

    return {
        "Сводка": pd.DataFrame(summary_rows),
        "Фразы": pd.DataFrame(phrase_rows),
        "Кампании": pd.DataFrame(camp_rows),
        "Ключи_совпадения": pd.DataFrame(match_rows),
        "Запросы": pd.DataFrame(term_rows),
    }


def write_xlsx(path: Path, sheets: dict):
    with open(path, "xb") as fh, pd.ExcelWriter(fh, engine="openpyxl") as writer:
        for name, df in sheets.items():
            if df.empty:
                df = pd.DataFrame({"Результат": ["пусто: совпадений 0"]})
            df.to_excel(writer, sheet_name=name, index=False)
            ws = writer.sheets[name]
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for i, col in enumerate(df.columns, 1):
                longest = max([len(str(col))] + [len(str(v)) for v in df[col].head(300)])
                ws.column_dimensions[get_column_letter(i)].width = min(max(longest + 2, 9), 60)
            for cell in ws[1]:
                cell.font = Font(bold=True)
                cell.alignment = Alignment(wrap_text=True, vertical="top")
            for row in ws.iter_rows(min_row=2):
                for cell in row:
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        cell.data_type = "s"  # текст из кабинета не должен стать формулой


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Какие фразы списка уже есть в кабинете Google Ads (только чтение)")
    ap.add_argument("--customer-id", required=True, help="customer_id (с дефисами или без)")
    ap.add_argument("--client-folder", required=True, help="папка клиента в Клиенты/")
    ap.add_argument("--keywords-csv", required=True, help="CSV с колонкой keyword и необязательной group")
    ap.add_argument("--days", type=int, default=180, help="поисковые запросы за N дней по вчера (180)")
    ap.add_argument("--out-xlsx", help="файл отчёта; по умолчанию в Статистика/ клиента; существующий не перезаписывается")
    args = ap.parse_args()

    cid = args.customer_id.replace("-", "").strip()
    if not (cid.isdigit() and len(cid) == 10):
        sys.exit("--customer-id: нужно 10 цифр")
    if args.days < 1:
        sys.exit("--days: нужно положительное число")
    if not (VAULT_ROOT / "Клиенты" / args.client_folder).is_dir():
        sys.exit(f"Нет папки клиента: {VAULT_ROOT / 'Клиенты' / args.client_folder}")
    out = Path(args.out_xlsx) if args.out_xlsx else (
        client_stats_dir(args.client_folder) / f"keywords_overlap_{datetime.now():%Y%m%d_%H%M%S}.xlsx")
    if out.exists():
        sys.exit(f"Файл уже есть, не перезаписываю: {out}")
    if not out.parent.is_dir():
        sys.exit(f"Нет папки для отчёта: {out.parent}")
    phrases, empty = load_phrases(args.keywords_csv)

    date_to = str(date.today() - timedelta(1))
    date_from = str(date.today() - timedelta(args.days))

    login_customer_id = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML).login_customer_id
    ga = wrap_ga(get_ads_service(login_customer_id), SCRIPT)

    camps, currency = fetch_campaigns(ga, cid)
    keywords = fetch_account_keywords(ga, cid)
    terms_df = fetch_search_terms(ga, cid, date_from, date_to)
    removed_n, removed_cost = fetch_removed_spend(ga, cid, date_from, date_to)
    read_at = f"{datetime.now():%Y-%m-%d %H:%M}"

    sheets = build_report(phrases, camps, keywords, terms_df)
    total_cost = round(float(terms_df["Cost"].sum()), 2) if not terms_df.empty else 0.0
    total_conv = round(float(terms_df["Conversions"].sum()), 2) if not terms_df.empty else 0.0
    duplicates = len(phrases) - len({p["norm"] for p in phrases})

    facts = [
        ("Прочитано из кабинета", read_at),
        ("customer_id", cid),
        ("Клиент (папка)", args.client_folder),
        ("Файл списка", str(Path(args.keywords_csv).resolve())),
        ("Фраз в списке", len(phrases)),
        ("Пустых строк пропущено", empty),
        ("Дублей после нормализации", duplicates),
        ("Период поисковых запросов", f"{date_from} .. {date_to}"),
        ("Валюта", currency),
        ("Кампаний не удалённых", len(camps)),
        ("Позитивных ключей не удалённых", len(keywords)),
        ("Строк запросов (кампания+группа+запрос)", len(terms_df)),
        ("Расход всех видимых запросов", total_cost),
        ("Конверсии всех видимых запросов", total_conv),
        ("Удалённые кампании с расходом за период", removed_n),
        ("Их расход (запросы не учтены)", removed_cost),
    ] + [("Оговорка", c) for c in CAVEATS]
    sheets["О_данных"] = pd.DataFrame(facts, columns=["Параметр", "Значение"])
    write_xlsx(out, sheets)

    pd.set_option("display.width", 250)
    pd.set_option("display.max_colwidth", 70)
    print(f"Аккаунт {cid}, прочитано {read_at}; кампаний {len(camps)}, ключей {len(keywords)}, "
          f"фраз в списке {len(phrases)} (пустых {empty}, дублей {duplicates})")
    print(f"Поисковые запросы {date_from} .. {date_to}, валюта {currency}\n")
    print("СВОДКА ПО ГРУППАМ СПИСКА")
    print(sheets["Сводка"].to_string(index=False))

    cdf = sheets["Кампании"]
    cols = ["ID кампании", "Кампания", "Тип", "Статус", "Статус показа", "Фраз списка стоит ключами",
            "Из них показывается сейчас", "Ещё фраз только в другом порядке", "Фраз списка в запросах",
            "Расход", "Конверсии"]
    if cdf.empty:
        print("\nНе удалённых кампаний 0")
    else:
        hit = cdf[(cdf["Фраз списка стоит ключами"] > 0) | (cdf["Фраз списка в запросах"] > 0)
                  | (cdf["Статус"] == "ENABLED")]
        print(f"\nКАМПАНИИ (с совпадениями или ENABLED: {len(hit)} из {len(cdf)})")
        print(hit[cols].to_string(index=False))

    used = {k["match"] for p in phrases for k in p["exact"]}
    low = sum(1 for p in phrases if p["live"]
              and all(k["system"] == "RARELY_SERVED" for k in p["exact"] if k["live"]))
    matched_cost = sheets["Сводка"].iloc[-1]["Расход"]
    matched_conv = sheets["Сводка"].iloc[-1]["Конверсии"]
    print(f"\nСовпавшие запросы: расход {matched_cost} {currency} из {total_cost} по всем видимым запросам; "
          f"конверсии {matched_conv} из {total_conv}")
    print(f"Типы соответствия у совпавших ключей: {', '.join(sorted(used)) or 'нет совпадений'}")
    print(f"Фраз «показывается сейчас», где все такие ключи RARELY_SERVED: {low}")
    print(f"Удалённые кампании с расходом за период: {removed_n}, расход {removed_cost} {currency} (в запросы не входят)")
    print("\nОГОВОРКИ")
    for c in CAVEATS:
        print(f"- {c}")
    print(f"\nОтчёт: {out.resolve()}")


if __name__ == "__main__":
    main()
