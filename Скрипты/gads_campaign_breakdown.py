#!/usr/bin/env python
# coding: utf-8
"""Универсальный разрез кампании Google Ads (Search, PMax, Demand Gen, Display, Video, Shopping) — ТОЛЬКО ЧТЕНИЕ.

Зачем: одним прогоном ответить «куда и когда уходит расход и что приносит» по любой кампании. Тип кампании
(advertising_channel_type) определяется сам, для каждого разреза выбирается подходящий ресурс GAQL; если разрез
для типа не поддерживается API - печатается одна строка «не поддерживается для <тип>: <причина>». Каждый разрез в
своём try/except (падение одного не рушит остальные, ошибка API печатается дословно). Ключи не печатаются
(secrets/google-ads.yaml через gads_stats.GOOGLE_ADS_YAML, login_customer_id - менеджер). В кабинет ничего не пишет.

Разрезы (--by, через запятую; по умолчанию все, что поддерживает тип):
  day               кампания по дням + итого: расход, показы, клики, CTR, CPC, просмотры видео, конв., all_конв.; бюджет, ставки
  hour              по часу суток (segments.hour)
  dow               по дню недели (segments.day_of_week) и матрица день x час в CSV
  device            по устройствам, включая телевизоры (segments.device)
  network           по сетям (segments.ad_network_type)
  format            формат показа in-stream / in-feed / Shorts (segments.ad_format_type), ролик (video), формат x ролик,
                    формат x устройство
  age, gender       возраст (age_range_view), пол (gender_view)
  income, parental  доход домохозяйства (income_range_view), родительский статус (parental_status_view)
  geo               регионы с названиями (geographic_view + geo_target_constant); уровень --geo-level
  audience          аудитории/сегменты таргета: ad_group_audience_view и campaign_audience_view (не PMax)
  interest          интересы / темы / ключи: что задано в таргетинге (критерии и состав объектов Audience) и что отдают
                    topic_view, display_keyword_view, аудиторные представления по интересам
  reach             охват (уникальные пользователи) и средняя частота за период (API: период не длиннее 92 дней)
  ad_group          группы объявлений (ad_group) или, для PMax, группы ассетов (asset_group)
  asset             ассеты/ролики: ad_group_ad_asset_view (не PMax); для PMax - asset_group_asset (только список, без метрик)
  placement         площадки: group_placement_view + detail_placement_view (Video/Demand Gen/Display),
                    performance_max_placement_view (PMax, только показы); Search - не поддерживается
  conversion_action конверсии по действиям (segments.conversion_action_name)
  change_history    change_event по кампании: кто, когда, что менял (API отдаёт не глубже 30 дней)

Разрезы hour, dow, device, network, format, age, gender, income, parental, geo, audience, placement считаются ПО КАЖДОЙ
кампании отдельно и печатают: долю расхода, CTR и долю просмотров с интервалом Уилсона 95 %, цену клика и 1000 показов,
квартили досмотра p25/p100 (где API отдаёт), конверсии кабинета (интервал цены конверсии по Гарвуду - в CSV), покрытие
(сумма строк против итога кампании) и пометку «выше / ниже остальных» - только при непересекающихся интервалах и не менее
--min-impr показов и у сегмента, и у остатка. Это наблюдение, а не тест: сегменты откручивает алгоритм неслучайно,
сравнений много (часть пометок возможна случайно). Файл breakdown_<метка>_coverage_*.csv - покрытие этих разрезов.

Использование (из папки Скрипты):
    PYTHONUTF8=1 python gads_campaign_breakdown.py --customer-id <ID> --campaign-id <id[,id]> --since <дата> --until <дата>
        [--by format,age,gender,geo] [--csv-dir <папка>] [--tag метка] [--top 30] [--min-impr 1000] [--geo-level region]
    (вместо --campaign-id можно --campaign-name <подстрока>)
Дата создания: 2026-11-18; срезы демографии, географии, формата, интересов, охвата и интервалы - 2026-12-04.
Общее с другими скриптами: gads_stats.GOOGLE_ADS_YAML, campaign_window_breakdown.wilson, campaign_slices.cpa_interval.
Остальные (gads_pmax_channel_split, gads_pmax_placements, state_digest.change_events) печатают внутри функций и
привязаны к одной кампании/типу - не импортируются.
"""
import argparse
import csv
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from google.ads.googleads.client import GoogleAdsClient

from campaign_slices import cpa_interval
from campaign_window_breakdown import wilson
from gads_stats import GOOGLE_ADS_YAML

_CLIENT = None
ALL_CUTS = ["day", "hour", "dow", "device", "network", "format", "age", "gender", "income", "parental", "geo",
            "audience", "interest", "reach", "ad_group", "asset", "placement", "conversion_action", "change_history"]
GEO_LEVELS = ["region", "province", "county", "district", "city", "postal_code", "most_specific_location"]
QUARTILES = ("video_quartile_p25_rate", "video_quartile_p50_rate", "video_quartile_p75_rate", "video_quartile_p100_rate")


class Unsupported(Exception):
    pass


# ---------- утилиты ----------

def en(value, kind):
    """Enum в этой версии клиента приходит числом: переводим в имя через descriptor."""
    if hasattr(value, "name"):
        return value.name
    try:
        return getattr(_CLIENT.enums, kind + "Enum").DESCRIPTOR.enum_types_by_name[kind].values_by_number[int(value)].name
    except Exception:
        return str(value)


def err_text(e):
    try:
        return " | ".join(f"{x.error_code}: {x.message}" for x in e.failure.errors)
    except Exception:
        return f"{type(e).__name__}: {e}"


def run(ga, cid, query):
    for batch in ga.search_stream(customer_id=cid, query=query):
        for r in batch.results:
            yield r


def save(csv_dir, name, header, rows):
    if not csv_dir:
        return
    p = Path(csv_dir)
    p.mkdir(parents=True, exist_ok=True)
    p = p / name
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    print(f"  (сохранено: {p})")


def pct(a, b):
    return f"{a / b:.2%}" if b else "-"


def div(a, b):
    return f"{a / b:.2f}" if b else "-"


def agg_metrics(ga, cid, query, keyfn):
    """Суммирует метрики по ключу: [расход, показы, клики, конв., all_конв., просмотры видео]."""
    agg = defaultdict(lambda: [0.0, 0, 0, 0.0, 0.0, 0])
    for r in run(ga, cid, query):
        m = r.metrics
        a = agg[keyfn(r)]
        a[0] += m.cost_micros / 1e6
        a[1] += m.impressions
        a[2] += m.clicks
        a[3] += m.conversions
        a[4] += m.all_conversions
        a[5] += m.video_trueview_views
    return agg


def fmt_row(a):
    return f"{a[0]:8.2f} {a[1]:8d} {a[2]:6d} {div(a[0], a[2]):>6} {a[5]:7d} {a[3]:6.1f} {a[4]:7.1f}"


HEAD = f"{'расход':>8} {'показы':>8} {'клики':>6} {'CPC':>6} {'просм.':>7} {'конв.':>6} {'all_кн':>7}"
CSV_HEAD = ["cost", "impressions", "clicks", "conversions", "all_conversions", "video_views"]


def csv_vals(a):
    return [round(a[0], 2), a[1], a[2], round(a[3], 2), round(a[4], 2), a[5]]


def table(title_key, agg, top, csv_dir, fname, keynames):
    rows = sorted(agg.items(), key=lambda kv: -kv[1][0])
    tot = sum(a[0] for _, a in rows)
    print(f"  строк: {len(rows)}, расход {tot:.2f}" + (f"; показаны топ-{top}" if len(rows) > top else ""))
    print(f"  {HEAD}  {title_key}")
    for k, a in rows[:top]:
        print(f"  {fmt_row(a)}  {' | '.join(str(x) for x in (k if isinstance(k, tuple) else (k,)))}"
              f"  (доля просм. {pct(a[5], a[1])})")
    save(csv_dir, fname, keynames + CSV_HEAD + ["view_rate"],
         [((*k,) if isinstance(k, tuple) else (k,)) + tuple(csv_vals(a)) + (round(a[5] / a[1], 5) if a[1] else "",)
          for k, a in rows])


# ---------- общий сегментный отчёт: по каждой кампании, интервалы, покрытие ----------

def empty_acc():
    return {"cost": 0.0, "imp": 0, "clk": 0, "views": 0, "conv": 0.0, "all": 0.0, "q": [0.0] * 4, "qimp": 0}


def add_acc(a, b):
    for k in ("cost", "imp", "clk", "views", "conv", "all", "qimp"):
        a[k] += b[k]
    a["q"] = [x + y for x, y in zip(a["q"], b["q"])]
    return a


def seg_fetch(c, from_, fields, keyfn, quartiles=True, where_extra=""):
    """{(campaign_id, ключ-кортеж): накопитель}. segments.date только в WHERE - API сам суммирует за период.
    Квартили досмотра при слиянии строк взвешиваются по показам; если ресурс их не отдаёт - повтор без них."""
    def go(with_q):
        sel = ["campaign.id"] + list(fields) + ["metrics.cost_micros", "metrics.impressions", "metrics.clicks",
                                               "metrics.video_trueview_views", "metrics.conversions",
                                               "metrics.all_conversions"]
        if with_q:
            sel += ["metrics." + x for x in QUARTILES]
        q = f"SELECT {', '.join(sel)} FROM {from_} WHERE {flt(c)} {where_extra}"
        out = defaultdict(empty_acc)
        for r in run(c["ga"], c["cid"], q):
            m = r.metrics
            if not (m.impressions or m.cost_micros or m.conversions or m.all_conversions):
                continue
            k = keyfn(r)
            rec = {"cost": m.cost_micros / 1e6, "imp": m.impressions, "clk": m.clicks, "views": m.video_trueview_views,
                   "conv": m.conversions, "all": m.all_conversions, "q": [0.0] * 4, "qimp": 0}
            if with_q:
                rec["q"] = [getattr(m, x) * m.impressions for x in QUARTILES]
                rec["qimp"] = m.impressions
            add_acc(out[(r.campaign.id, k if isinstance(k, tuple) else (k,))], rec)
        return out
    if quartiles:
        try:
            return go(True)
        except Exception as e:
            print(f"  (квартили досмотра для {from_} API не отдал: {err_text(e)[:200]}; повтор без них)")
    return go(False)


def campaign_totals(c):
    if "totals" not in c:
        t = {i: empty_acc() for i in c["ids"]}
        for (i, _), a in seg_fetch(c, "campaign", [], lambda r: (), quartiles=False).items():
            add_acc(t[i], a)
        c["totals"] = t
    return c["totals"]


def vs_rest(k, n, kr, nr, min_impr):
    """Сегмент против остатка: различие называем только при непересекающихся интервалах Уилсона 95 % и объёме."""
    if n < min_impr or nr < min_impr:
        return "мало показов"
    lo, hi = wilson(min(k, n), n, 0.95)
    rlo, rhi = wilson(min(kr, nr), nr, 0.95)
    if lo > rhi:
        return "выше"
    if hi < rlo:
        return "ниже"
    return "не отличается"


def ci(k, n):
    if not n:
        return "-"
    lo, hi = wilson(min(k, n), n, 0.95)
    return f"{k / n:.2%} [{lo:.2%}-{hi:.2%}]"


def num(v):
    return "" if v is None or v != v or v == float("inf") else round(float(v), 6)


def seg_report(c, name, keynames, data, group_idx=None, top=100):
    """data - из seg_fetch. group_idx: сравнивать сегмент с остатком внутри того же значения ключа (формат x ролик)."""
    totals = campaign_totals(c)
    csv_rows = []
    for i in c["ids"]:
        rows = sorted(((k, a) for (camp_id, k), a in data.items() if camp_id == i), key=lambda kv: -kv[1]["cost"])
        camp, cname = totals[i], c["camps"][i]["name"]
        print(f"\n  -- {cname} ({i}), {name}:")
        tot = empty_acc()
        for _, a in rows:
            add_acc(tot, a)
        c["coverage"].append((name, i, cname, round(tot["cost"], 2), round(camp["cost"], 2), tot["imp"], camp["imp"],
                              tot["clk"], camp["clk"], tot["views"], camp["views"]))
        if not rows:
            print("  строк нет")
            continue
        print(f"  покрытие: расход {tot['cost']:.2f} из {camp['cost']:.2f} ({pct(tot['cost'], camp['cost'])}), показы "
              f"{tot['imp']} из {camp['imp']} ({pct(tot['imp'], camp['imp'])}), клики {tot['clk']} из {camp['clk']}, "
              f"просмотры {tot['views']} из {camp['views']}")
        if tot["imp"] < 0.9 * camp["imp"] and camp["clk"] and tot["clk"] / camp["clk"] - tot["imp"] / camp["imp"] > 0.15:
            print("  ВНИМАНИЕ: строки содержат почти все клики, но не все показы - CTR и доли просмотров этого разреза"
                  " смещены вверх, с кампанией их не сравнивать; пометки «выше/ниже» здесь ненадёжны.")
        if len(rows) > top:
            top10 = sum(a["cost"] for _, a in rows[:10])
            print(f"  строк {len(rows)}; крупнейшая - {pct(rows[0][1]['cost'], camp['cost'])} расхода кампании, "
                  f"топ-10 - {pct(top10, camp['cost'])}; показаны топ-{top}")
        print(f"  {'расход':>8} {'доля':>6} {'показы':>7} {'клики':>6} {'CTR [95%]':>22} {'CPC':>6} {'CPM':>6} "
              f"{'просм.':>6} {'доля просм. [95%]':>24} {'p25':>4} {'p100':>4} {'конв.':>5} {'all':>6}  "
              f"CTR к ост. / просм. к ост. | {' | '.join(keynames)}")
        for n, (k, a) in enumerate(rows):
            base = tot
            if group_idx is not None:
                base = empty_acc()
                for k2, a2 in rows:
                    if k2[group_idx] == k[group_idx]:
                        add_acc(base, a2)
            m_ctr = vs_rest(a["clk"], a["imp"], base["clk"] - a["clk"], base["imp"] - a["imp"], c["min_impr"])
            m_vr = vs_rest(a["views"], a["imp"], base["views"] - a["views"], base["imp"] - a["imp"], c["min_impr"])
            qq = [x / a["qimp"] for x in a["q"]] if a["qimp"] else [None] * 4
            cpm = a["cost"] / a["imp"] * 1000 if a["imp"] else None
            if n < top:
                p25 = f"{qq[0]:.0%}" if qq[0] is not None else "-"
                p100 = f"{qq[3]:.0%}" if qq[3] is not None else "-"
                print(f"  {a['cost']:8.2f} {pct(a['cost'], tot['cost']):>6} {a['imp']:7d} {a['clk']:6d} "
                      f"{ci(a['clk'], a['imp']):>22} {div(a['cost'], a['clk']):>6} "
                      f"{('%.2f' % cpm) if cpm is not None else '-':>6} {a['views']:6d} {ci(a['views'], a['imp']):>24} "
                      f"{p25:>4} {p100:>4} {a['conv']:5.1f} {a['all']:6.1f}  {m_ctr} / {m_vr} | "
                      f"{' | '.join(str(x) for x in k)}")
            ctr_i = wilson(min(a["clk"], a["imp"]), a["imp"], 0.95) if a["imp"] else (None, None)
            vr_i = wilson(min(a["views"], a["imp"]), a["imp"], 0.95) if a["imp"] else (None, None)
            cpa_i = cpa_interval(a["cost"], a["conv"], 0.95) if a["cost"] else (None, None)
            csv_rows.append((i, cname, *k, round(a["cost"], 2), num(a["cost"] / tot["cost"] if tot["cost"] else None),
                             a["imp"], a["clk"], num(a["clk"] / a["imp"] if a["imp"] else None), num(ctr_i[0]),
                             num(ctr_i[1]), num(a["cost"] / a["clk"] if a["clk"] else None), num(cpm), a["views"],
                             num(a["views"] / a["imp"] if a["imp"] else None), num(vr_i[0]), num(vr_i[1]),
                             *[num(x) for x in qq], round(a["conv"], 2), round(a["all"], 2), num(cpa_i[0]),
                             num(cpa_i[1]), m_ctr, m_vr))
        print(f"  итого: расход {tot['cost']:.2f}, показы {tot['imp']}, клики {tot['clk']}, CTR {pct(tot['clk'], tot['imp'])}, "
              f"просмотры {tot['views']}, доля просмотров {pct(tot['views'], tot['imp'])}, конв. {tot['conv']:.1f}, "
              f"all_конв. {tot['all']:.1f}")
    save(c["csv"], f"breakdown_{c['tag']}_{name}_{c['since']}_{c['until']}.csv",
         ["campaign_id", "campaign"] + keynames + ["cost", "cost_share", "impressions", "clicks", "ctr", "ctr_lo95",
          "ctr_hi95", "cpc", "cpm", "video_views", "view_rate", "view_rate_lo95", "view_rate_hi95", "p25", "p50", "p75",
          "p100", "conversions", "all_conversions", "cost_per_conv_lo95", "cost_per_conv_hi95", "ctr_vs_rest",
          "view_rate_vs_rest"], csv_rows)


# ---------- кампании ----------

def get_campaigns(ga, cid, name_sub, ids):
    if ids:
        where = "campaign.id IN (" + ",".join(str(int(i)) for i in ids) + ")"
    else:
        s = name_sub.replace("\\", "\\\\").replace("'", "\\'")
        where = f"campaign.name LIKE '%{s}%'"
    q = f"""SELECT campaign.id, campaign.name, campaign.status, campaign.advertising_channel_type,
                   campaign.bidding_strategy_type, campaign.resource_name, campaign_budget.amount_micros
            FROM campaign WHERE {where} AND campaign.status != 'REMOVED'"""
    out = {}
    for r in run(ga, cid, q):
        out[r.campaign.id] = {
            "name": r.campaign.name, "status": en(r.campaign.status, "CampaignStatus"),
            "type": en(r.campaign.advertising_channel_type, "AdvertisingChannelType"),
            "bid": en(r.campaign.bidding_strategy_type, "BiddingStrategyType"),
            "res": r.campaign.resource_name, "budget": r.campaign_budget.amount_micros / 1e6,
        }
    return out


# ---------- разрезы: f(ctx) где ctx = dict(ga,cid,ids,since,until,top,csv,ctype,tag,camps) ----------

def flt(c, seg=True):
    s = f"campaign.id IN ({','.join(str(i) for i in c['ids'])})"
    if seg:
        s += f" AND segments.date BETWEEN '{c['since']}' AND '{c['until']}'"
    return s


def cut_day(c):
    for i in c["ids"]:
        k = c["camps"][i]
        print(f"  {i} {k['name']} | {k['status']} | {k['type']} | ставки: {k['bid']} | дневной бюджет: {k['budget']:.2f}")
    q = f"SELECT campaign.name, segments.date, metrics.cost_micros, metrics.impressions, metrics.clicks, " \
        f"metrics.video_trueview_views, metrics.conversions, metrics.all_conversions FROM campaign WHERE {flt(c)}"
    agg = agg_metrics(c["ga"], c["cid"], q, lambda r: (r.campaign.name, r.segments.date))
    tot = defaultdict(lambda: [0.0, 0, 0, 0.0, 0.0, 0])
    print(f"  {'дата':10} {HEAD} {'CTR':>7} {'view rate':>9}")
    rows = []
    for (n, d), a in sorted(agg.items()):
        for j in range(6):
            tot[n][j] += a[j]
        print(f"  {d:10} {fmt_row(a)} {pct(a[2], a[1]):>7} {pct(a[5], a[1]):>9}   {n}")
        rows.append((n, d, *csv_vals(a)))
    for n, a in tot.items():
        print(f"  ИТОГО {n}: расход {a[0]:.2f}, показы {a[1]}, клики {a[2]}, CTR {pct(a[2], a[1])}, CPC {div(a[0], a[2])}, "
              f"просмотры {a[5]}, view rate {pct(a[5], a[1])}, конв. {a[3]:.1f}, all_конв. {a[4]:.1f}")
        rows.append((n, "ИТОГО", *csv_vals(a)))
    save(c["csv"], f"breakdown_{c['tag']}_day_{c['since']}_{c['until']}.csv", ["campaign", "date"] + CSV_HEAD, rows)
    # потеряно по бюджету/рейтингу (Search/Shopping; для других типов API может не отдавать)
    try:
        q2 = f"SELECT campaign.name, metrics.search_budget_lost_impression_share, metrics.search_rank_lost_impression_share " \
             f"FROM campaign WHERE {flt(c)}"
        vals = defaultdict(list)
        for r in run(c["ga"], c["cid"], q2):
            vals[r.campaign.name].append((r.metrics.search_budget_lost_impression_share,
                                          r.metrics.search_rank_lost_impression_share))
        for n, v in vals.items():
            b = [x[0] for x in v if x[0]]
            rk = [x[1] for x in v if x[1]]
            print(f"  потеряно по бюджету / рейтингу ({n}): {(sum(b) / len(b) if b else 0):.1%} ({len(b)} дн. с данными) / "
                  f"{(sum(rk) / len(rk) if rk else 0):.1%} ({len(rk)} дн.); 0 дн. = API не отдаёт для типа {c['ctype']}")
    except Exception as e:
        print(f"  потеряно по бюджету: запрос не прошёл: {err_text(e)}")


def simple_seg(c, seg, kind, label, fname):
    path = seg.split(".")[1]
    data = seg_fetch(c, "campaign", [seg],
                     lambda r: en(getattr(r.segments, path), kind) if kind else getattr(r.segments, path))
    seg_report(c, fname, [label], data)


def cut_hour(c):
    simple_seg(c, "segments.hour", None, "hour", "hour")


def cut_dow(c):
    simple_seg(c, "segments.day_of_week", "DayOfWeek", "day_of_week", "dow")
    q = f"SELECT campaign.id, segments.day_of_week, segments.hour, metrics.cost_micros FROM campaign WHERE {flt(c)}"
    hd = defaultdict(float)
    for r in run(c["ga"], c["cid"], q):
        hd[(r.campaign.id, en(r.segments.day_of_week, "DayOfWeek"), r.segments.hour)] += r.metrics.cost_micros / 1e6
    save(c["csv"], f"breakdown_{c['tag']}_dow_x_hour_{c['since']}_{c['until']}.csv",
         ["campaign_id", "day_of_week", "hour", "cost"], [(i, d, h, round(v, 2)) for (i, d, h), v in sorted(hd.items())])


def cut_device(c):
    simple_seg(c, "segments.device", "Device", "device", "device")


def cut_network(c):
    simple_seg(c, "segments.ad_network_type", "AdNetworkType", "network", "network")


def cut_format(c):
    def fmt(r):
        return en(r.segments.ad_format_type, "AdFormatType")
    seg_report(c, "format", ["format"], seg_fetch(c, "campaign", ["segments.ad_format_type"], fmt))
    print("\n  Внимание: клик и «просмотр» в разных форматах возникают по-разному (в in-feed доля просмотров и квартили"
          " считаются на другой базе) - форматы между собой сравнивать с этой оговоркой.")
    vid = ["video.id", "video.title"]
    seg_report(c, "video", ["video_id", "video_title"], seg_fetch(c, "video", vid, lambda r: (r.video.id, r.video.title)))
    seg_report(c, "format_x_video", ["format", "video_id", "video_title"],
               seg_fetch(c, "video", vid + ["segments.ad_format_type"], lambda r: (fmt(r), r.video.id, r.video.title)),
               group_idx=0)
    seg_report(c, "format_x_device", ["format", "device"],
               seg_fetch(c, "campaign", ["segments.ad_format_type", "segments.device"],
                         lambda r: (fmt(r), en(r.segments.device, "Device"))), group_idx=0)


def demo_cut(c, view, field, kind, label):
    data = seg_fetch(c, view, [f"ad_group_criterion.{field}.type"],
                     lambda r: en(getattr(r.ad_group_criterion, field).type_, kind))
    seg_report(c, label, [label], data)


def cut_age(c):
    demo_cut(c, "age_range_view", "age_range", "AgeRangeType", "age")


def cut_gender(c):
    demo_cut(c, "gender_view", "gender", "GenderType", "gender")


def cut_income(c):
    demo_cut(c, "income_range_view", "income_range", "IncomeRangeType", "income")


def cut_parental(c):
    demo_cut(c, "parental_status_view", "parental_status", "ParentalStatusType", "parental")


def geo_names(c, resources):
    names = {}
    res = sorted(r for r in resources if r)
    for j in range(0, len(res), 200):
        lst = ",".join(f"'{x}'" for x in res[j:j + 200])
        q = f"SELECT geo_target_constant.resource_name, geo_target_constant.name, geo_target_constant.country_code " \
            f"FROM geo_target_constant WHERE geo_target_constant.resource_name IN ({lst})"
        for r in run(c["ga"], c["cid"], q):
            g = r.geo_target_constant
            names[g.resource_name] = f"{g.name} ({g.country_code})"
    return names


def cut_geo(c):
    level = c["geo_level"]
    data = seg_fetch(c, "geographic_view", ["geographic_view.location_type", f"segments.geo_target_{level}"],
                     lambda r: (getattr(r.segments, f"geo_target_{level}"),
                                en(r.geographic_view.location_type, "GeoTargetingType")), quartiles=False)
    names = geo_names(c, {k[0] for _, k in data})
    named = {(i, (names.get(k[0], k[0] or "(не определено)"), k[1])): a for (i, k), a in data.items()}
    seg_report(c, f"geo_{level}", [level, "location_type"], named, top=c["top"])


def cut_audience(c):
    if c["ctype"] == "PERFORMANCE_MAX":
        raise Unsupported("в PMax сигналы аудиторий (asset_group_signal) не имеют метрик, показы/расход по аудиториям API не отдаёт")
    for view, crit in (("ad_group_audience_view", "ad_group_criterion"), ("campaign_audience_view", "campaign_criterion")):
        fields = [f"{crit}.type", f"{crit}.display_name", f"{view}.resource_name"]
        if view == "ad_group_audience_view":
            fields.append("ad_group.name")
        try:
            data = seg_fetch(c, view, fields, lambda r: (
                r.ad_group.name if view == "ad_group_audience_view" else "(кампания)",
                en(getattr(r, crit).type_, "CriterionType"),
                getattr(r, crit).display_name or getattr(r, view).resource_name.split("~")[-1]))
        except Exception as e:
            print(f"  {view}: ошибка API: {err_text(e)}")
            continue
        if data:
            seg_report(c, view, ["ad_group", "type", "segment"], data, top=c["top"])
        else:
            print(f"  {view}: строк нет")


def cut_interest(c):
    """Что в таргетинге про интересы и отдаёт ли API по ним метрики."""
    ids = ",".join(str(i) for i in c["ids"])
    crit = defaultdict(int)
    audiences = defaultdict(set)
    q = f"""SELECT campaign.id, ad_group_criterion.type, ad_group_criterion.negative, ad_group_criterion.audience.audience
            FROM ad_group_criterion WHERE campaign.id IN ({ids}) AND ad_group_criterion.status != 'REMOVED'"""
    for r in run(c["ga"], c["cid"], q):
        t = en(r.ad_group_criterion.type_, "CriterionType")
        crit[(r.campaign.id, t, "исключение" if r.ad_group_criterion.negative else "таргет")] += 1
        if r.ad_group_criterion.audience.audience:
            audiences[r.ad_group_criterion.audience.audience].add(r.campaign.id)
    print("  критерии групп объявлений (кампания | тип | роль | штук):")
    for (i, t, role), n in sorted(crit.items()):
        print(f"    {c['camps'][i]['name']} | {t} | {role} | {n}")
    rows = [(i, c["camps"][i]["name"], "criterion", t, role, n) for (i, t, role), n in sorted(crit.items())]
    for res, camps in audiences.items():
        q = f"SELECT audience.name, audience.dimensions FROM audience WHERE audience.resource_name = '{res}'"
        try:
            for r in run(c["ga"], c["cid"], q):
                kinds = defaultdict(int)
                for d in r.audience.dimensions:
                    kind = getattr(d, "_pb", d).WhichOneof("dimension")
                    if kind == "audience_segments":
                        for sg in d.audience_segments.segments:
                            kinds[getattr(sg, "_pb", sg).WhichOneof("segment")] += 1
                    else:
                        kinds[kind] += 1
                print(f"  объект Audience «{r.audience.name}», состав: {dict(kinds)}")
                for i in camps:
                    rows += [(i, c["camps"][i]["name"], "audience_dimension", k, r.audience.name, n)
                             for k, n in kinds.items()]
        except Exception as e:
            print(f"  audience {res}: ошибка API: {err_text(e)}")
    checks = [("topic_view", "", "темы"), ("display_keyword_view", "", "ключевые слова"),
              ("ad_group_audience_view",
               "AND ad_group_criterion.type IN ('USER_INTEREST','CUSTOM_AUDIENCE','CUSTOM_AFFINITY')",
               "интересы и пользовательские сегменты в аудиторном отчёте")]
    for view, extra, label in checks:
        try:
            data = seg_fetch(c, view, [], lambda r: (), quartiles=False, where_extra=extra)
            n = sum(a["imp"] for a in data.values())
            print(f"  {view} ({label}): " + (f"показы {n}" if data else "строк с показами нет"))
            rows.append(("", "", "report", view, label, n))
        except Exception as e:
            print(f"  {view} ({label}): ошибка API: {err_text(e)}")
    save(c["csv"], f"breakdown_{c['tag']}_interest_{c['since']}_{c['until']}.csv",
         ["campaign_id", "campaign", "kind", "type", "detail", "count_or_impressions"], rows)


def cut_reach(c):
    q = f"SELECT campaign.id, metrics.unique_users, metrics.average_impression_frequency_per_user, metrics.impressions " \
        f"FROM campaign WHERE {flt(c)}"
    rows = []
    for r in run(c["ga"], c["cid"], q):
        m = r.metrics
        name = c["camps"][r.campaign.id]["name"]
        rows.append((r.campaign.id, name, m.unique_users, round(m.average_impression_frequency_per_user, 2), m.impressions))
        print(f"  {name}: охват (уникальные пользователи, оценка Google) {m.unique_users}, "
              f"средняя частота {m.average_impression_frequency_per_user:.2f}, показы {m.impressions}")
    if not rows:
        print("  строк нет")
    save(c["csv"], f"breakdown_{c['tag']}_reach_{c['since']}_{c['until']}.csv",
         ["campaign_id", "campaign", "unique_users", "avg_frequency", "impressions"], rows)


def cut_ad_group(c):
    if c["ctype"] == "PERFORMANCE_MAX":
        q = f"SELECT asset_group.name, asset_group.status, metrics.cost_micros, metrics.impressions, metrics.clicks, " \
            f"metrics.conversions, metrics.all_conversions FROM asset_group WHERE {flt(c)}"
        agg = agg_metrics(c["ga"], c["cid"], q, lambda r: (r.asset_group.name, en(r.asset_group.status, "AssetGroupStatus")))
        table("группа ассетов | статус", agg, c["top"], c["csv"],
              f"breakdown_{c['tag']}_asset_group_{c['since']}_{c['until']}.csv", ["asset_group", "status"])
        return
    q = f"SELECT campaign.name, ad_group.name, ad_group.status, metrics.cost_micros, metrics.impressions, metrics.clicks, " \
        f"metrics.video_trueview_views, metrics.conversions, metrics.all_conversions FROM ad_group WHERE {flt(c)}"
    agg = agg_metrics(c["ga"], c["cid"], q, lambda r: (r.campaign.name, r.ad_group.name, en(r.ad_group.status, "AdGroupStatus")))
    table("кампания | группа | статус", agg, c["top"], c["csv"],
          f"breakdown_{c['tag']}_ad_group_{c['since']}_{c['until']}.csv", ["campaign", "ad_group", "status"])


def cut_asset(c):
    if c["ctype"] == "PERFORMANCE_MAX":
        q = f"""SELECT asset_group.name, asset_group_asset.field_type, asset_group_asset.status, asset_group_asset.asset
                FROM asset_group_asset WHERE campaign.id IN ({','.join(str(i) for i in c['ids'])})
                  AND asset_group_asset.status = 'ENABLED'"""
        rows = []
        for r in run(c["ga"], c["cid"], q):
            rows.append((r.asset_group.name, en(r.asset_group_asset.field_type, "AssetFieldType"),
                         en(r.asset_group_asset.status, "AssetLinkStatus"), r.asset_group_asset.asset))
        print("  PMax: метрик по ассетам API не отдаёт (performance_label в v23 недоступен); список активных ассетов:")
        print(f"  строк: {len(rows)}")
        for x in rows[:c["top"]]:
            print("  " + " | ".join(str(v) for v in x))
        save(c["csv"], f"breakdown_{c['tag']}_asset_labels_{c['since']}_{c['until']}.csv",
             ["asset_group", "field", "status", "asset"], rows)
        return
    q = f"""SELECT ad_group.name, ad_group_ad_asset_view.field_type, asset.id, asset.name, asset.type, asset.text_asset.text,
                   asset.youtube_video_asset.youtube_video_id, asset.youtube_video_asset.youtube_video_title,
                   metrics.cost_micros, metrics.impressions, metrics.clicks, metrics.video_trueview_views,
                   metrics.conversions, metrics.all_conversions
            FROM ad_group_ad_asset_view WHERE {flt(c)}"""
    agg = agg_metrics(c["ga"], c["cid"], q, lambda r: (
        r.asset.id, en(r.asset.type_, "AssetType"), en(r.ad_group_ad_asset_view.field_type, "AssetFieldType"),
        r.asset.youtube_video_asset.youtube_video_id, r.asset.youtube_video_asset.youtube_video_title or r.asset.text_asset.text or r.asset.name))
    table("asset.id | тип | поле | youtube id | название", agg, c["top"], c["csv"],
          f"breakdown_{c['tag']}_assets_{c['since']}_{c['until']}.csv",
          ["asset_id", "asset_type", "field_type", "youtube_video_id", "title"])


def cut_placement(c):
    t = c["ctype"]
    if t in ("SEARCH", "SHOPPING"):
        raise Unsupported("площадочных представлений для Search/Shopping нет (есть search_term_view, это другой разрез)")
    if t == "PERFORMANCE_MAX":
        q = f"""SELECT campaign.id, performance_max_placement_view.placement, performance_max_placement_view.display_name,
                       performance_max_placement_view.placement_type, segments.date, metrics.impressions
                FROM performance_max_placement_view WHERE {flt(c)}"""
        agg = agg_metrics(c["ga"], c["cid"], q, lambda r: (
            en(r.performance_max_placement_view.placement_type, "PlacementType"),
            r.performance_max_placement_view.placement, r.performance_max_placement_view.display_name))
        print("  PMax: только показы (расход и клики API не отдаёт)")
        rows = sorted(agg.items(), key=lambda kv: -kv[1][1])
        print(f"  площадок: {len(rows)}, показов {sum(a[1] for _, a in rows)}")
        for k, a in rows[:c["top"]]:
            print(f"  {a[1]:8d}  {' | '.join(k)}")
        save(c["csv"], f"breakdown_{c['tag']}_pmax_placements_{c['since']}_{c['until']}.csv",
             ["type", "placement", "name", "impressions"], [(*k, a[1]) for k, a in rows])
        return
    for view in ("group_placement_view", "detail_placement_view"):
        try:
            data = seg_fetch(c, view, [f"{view}.placement_type", f"{view}.placement", f"{view}.display_name"],
                             lambda r: (en(getattr(r, view).placement_type, "PlacementType"), getattr(r, view).placement,
                                        getattr(r, view).display_name), quartiles=False)
        except Exception as e:
            print(f"  {view}: ошибка API: {err_text(e)}")
            continue
        print(f"  {view} (покрытие ниже 100 % = API отдаёт площадки не по всему инвентарю):")
        seg_report(c, view, ["type", "placement", "name"], data, top=c["top"])


def cut_conversion_action(c):
    q = f"""SELECT campaign.name, segments.conversion_action_name, segments.conversion_action_category, metrics.conversions,
                   metrics.all_conversions, metrics.view_through_conversions
            FROM campaign WHERE {flt(c)}"""
    agg = defaultdict(lambda: [0.0, 0.0, 0])
    for r in run(c["ga"], c["cid"], q):
        m = r.metrics
        a = agg[(r.campaign.name, r.segments.conversion_action_name, en(r.segments.conversion_action_category, "ConversionActionCategory"))]
        a[0] += m.conversions
        a[1] += m.all_conversions
        a[2] += m.view_through_conversions
    rows = [(k, a) for k, a in agg.items() if a[0] or a[1] or a[2]]
    if not rows:
        print("  конверсий нет ни по одному действию (conversions, all_conversions, view-through = 0)")
        return
    print(f"  {'конв.':>7} {'all_конв.':>9} {'view-thr.':>9}  кампания | действие | категория")
    for (cn, n, cat), a in sorted(rows, key=lambda kv: (kv[0][0], -kv[1][1])):
        print(f"  {a[0]:7.1f} {a[1]:9.1f} {a[2]:9d}  {cn} | {n} | {cat}")
    save(c["csv"], f"breakdown_{c['tag']}_conversion_action_{c['since']}_{c['until']}.csv",
         ["campaign", "action", "category", "conversions", "all_conversions", "view_through"],
         [(cn, n, cat, round(a[0], 2), round(a[1], 2), a[2]) for (cn, n, cat), a in rows])


def cut_change_history(c):
    lo = max(datetime.strptime(c["since"], "%Y-%m-%d").date(), date.today() - timedelta(days=29))
    if str(lo) != c["since"]:
        print(f"  change_event отдаёт не глубже 30 дней: начало сдвинуто {c['since']} -> {lo}")
    hi = datetime.strptime(c["until"], "%Y-%m-%d").date() + timedelta(days=1)
    res = ",".join(f"'{c['camps'][i]['res']}'" for i in c["ids"])
    q = f"""SELECT change_event.change_date_time, change_event.user_email, change_event.client_type,
                   change_event.change_resource_type, change_event.resource_change_operation, change_event.changed_fields,
                   change_event.change_resource_name, change_event.old_resource, change_event.new_resource
            FROM change_event
            WHERE change_event.change_date_time >= '{lo} 00:00:00' AND change_event.change_date_time <= '{hi} 00:00:00'
              AND change_event.campaign IN ({res})
            ORDER BY change_event.change_date_time DESC LIMIT 1000"""
    rows = []
    for r in run(c["ga"], c["cid"], q):
        e = r.change_event
        rt = en(e.change_resource_type, "ChangeEventResourceType")
        paths = list(e.changed_fields.paths)
        extra = ""
        if rt == "CAMPAIGN" and "status" in paths:
            extra = f"статус {en(e.old_resource.campaign.status, 'CampaignStatus')} -> {en(e.new_resource.campaign.status, 'CampaignStatus')}"
        if rt == "CAMPAIGN_BUDGET" and "amount_micros" in paths:
            extra = f"бюджет {e.old_resource.campaign_budget.amount_micros / 1e6:.2f} -> {e.new_resource.campaign_budget.amount_micros / 1e6:.2f}"
        rows.append((e.change_date_time[:19], e.user_email, en(e.client_type, "ChangeClientType"), rt,
                     en(e.resource_change_operation, "ResourceChangeOperation"), extra, ", ".join(paths)))
    print(f"  событий: {len(rows)}")
    for t, u, ct, rt, op, extra, ff in rows[:200]:
        print(f"  {t} | {u} | {ct} | {rt} {op} | {extra} | поля: {ff[:100]}")
    save(c["csv"], f"breakdown_{c['tag']}_changes_{c['since']}_{c['until']}.csv",
         ["time", "user", "client", "resource_type", "operation", "detail", "changed_fields"], rows)


CUTS = {"day": ("Кампания по дням и итого", cut_day), "hour": ("По часам суток", cut_hour),
        "dow": ("По дням недели", cut_dow), "device": ("По устройствам", cut_device), "network": ("По сетям", cut_network),
        "format": ("Формат показа и ролики", cut_format), "age": ("Возраст", cut_age), "gender": ("Пол", cut_gender),
        "income": ("Доход домохозяйства", cut_income), "parental": ("Родительский статус", cut_parental),
        "geo": ("География", cut_geo), "audience": ("Аудитории / сегменты таргета", cut_audience),
        "interest": ("Интересы / темы / ключи", cut_interest), "reach": ("Охват и частота", cut_reach),
        "ad_group": ("Группы объявлений / ассетов", cut_ad_group),
        "asset": ("Ассеты / ролики", cut_asset), "placement": ("Площадки", cut_placement),
        "conversion_action": ("Конверсии по действиям", cut_conversion_action),
        "change_history": ("История изменений", cut_change_history)}


def main():
    global _CLIENT
    ap = argparse.ArgumentParser(description="Универсальный разрез кампании Google Ads (только чтение)")
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--campaign-name", help="подстрока имени кампании")
    ap.add_argument("--campaign-id", help="id кампании (или несколько через запятую)")
    ap.add_argument("--since", required=True)
    ap.add_argument("--until", required=True)
    ap.add_argument("--by", default=",".join(ALL_CUTS), help="разрезы через запятую: " + ", ".join(ALL_CUTS))
    ap.add_argument("--csv-dir", default=None)
    ap.add_argument("--top", type=int, default=30)
    ap.add_argument("--tag", default=None, help="метка в именах CSV (по умолчанию подстрока имени или id кампаний)")
    ap.add_argument("--min-impr", type=int, default=1000,
                    help="минимум показов у сегмента и у остатка, чтобы называть различие (по умолчанию 1000)")
    ap.add_argument("--geo-level", default="region", choices=GEO_LEVELS, help="уровень географии для разреза geo")
    a = ap.parse_args()
    if not a.campaign_name and not a.campaign_id:
        ap.error("нужен --campaign-name или --campaign-id")
    by = [x.strip() for x in a.by.split(",") if x.strip()]
    bad = [x for x in by if x not in CUTS]
    if bad:
        ap.error(f"неизвестные разрезы: {bad}; допустимо: {ALL_CUTS}")
    cid = a.customer_id.replace("-", "")
    _CLIENT = GoogleAdsClient.load_from_storage(GOOGLE_ADS_YAML)
    ga = _CLIENT.get_service("GoogleAdsService")
    try:
        camps = get_campaigns(ga, cid, a.campaign_name, a.campaign_id.split(",") if a.campaign_id else None)
    except Exception as e:
        print(f"Список кампаний не получен: {err_text(e)}")
        sys.exit(1)
    if not camps:
        print("Кампаний не найдено")
        sys.exit(1)
    by_type = defaultdict(list)
    for i, k in camps.items():
        by_type[k["type"]].append(i)
    print(f"=== разрез: аккаунт {cid}, {a.since} - {a.until}; кампаний {len(camps)}, типы: "
          f"{', '.join(f'{t} x{len(v)}' for t, v in by_type.items())} ===")
    status = []
    coverage = []
    base_tag = a.tag or a.campaign_name or "id" + "-".join(str(i) for i in sorted(camps))
    base_tag = base_tag.replace(" ", "_").replace("|", "")[:64]
    for ctype, ids in by_type.items():
        tag = base_tag + ("" if len(by_type) == 1 else "_" + ctype)
        ctx = dict(ga=ga, cid=cid, ids=ids, since=a.since, until=a.until, top=a.top, csv=a.csv_dir,
                   ctype=ctype, tag=tag, camps=camps, coverage=coverage, min_impr=a.min_impr, geo_level=a.geo_level)
        for key in by:
            title, fn = CUTS[key]
            print(f"\n[{key}] {title} ({ctype}):")
            try:
                fn(ctx)
                status.append((key, ctype, "ok"))
            except Unsupported as e:
                print(f"  не поддерживается для {ctype}: {e}")
                status.append((key, ctype, f"не поддерживается: {e}"))
            except Exception as e:
                msg = err_text(e)
                print(f"  ОШИБКА API (разрез пропущен): {msg}")
                status.append((key, ctype, "ошибка: " + msg[:200]))
    if coverage:
        save(a.csv_dir, f"breakdown_{base_tag}_coverage_{a.since}_{a.until}.csv",
             ["cut", "campaign_id", "campaign", "cost_rows", "cost_campaign", "impressions_rows", "impressions_campaign",
              "clicks_rows", "clicks_campaign", "views_rows", "views_campaign"], coverage)
    print("\n=== Итог по разрезам ===")
    for k, t, s in status:
        print(f"  {k} ({t}): {s}")


if __name__ == "__main__":
    main()
