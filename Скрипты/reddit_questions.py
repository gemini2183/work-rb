#!/usr/bin/env python
# coding: utf-8
"""Сборщик постов Reddit по теме из публичного архива Arctic Shift. ТОЛЬКО ЧТЕНИЕ, только stdlib.

Зачем: увидеть, какими словами люди спрашивают про свои случаи (FAQ, углы объявлений, минус-слова). Это тексты людей,
а НЕ поисковые запросы: объёмов спроса отсюда взять нельзя.

Что делает: по каждому сабреддиту листает посты за окно дат (от новых к старым), отбирает по файлу темы (JSON с
регулярками: обязательные группы, вырезаемые фразы, исключения, теги) и пишет posts.csv и summary.md. Сам Reddit не
запрашивается (с нашей сети отвечает 403, П-088). Имена авторов не запрашиваются у архива и не сохраняются; в тексте
маскируются e-mail, телефоны и u/имя (имена людей и адреса внутри текста не маскируются).

Режимы:
    сбор (по умолчанию)  сеть -> кэш сырых ответов -> отбор -> posts.csv, summary.md
    --check              какие сабреддиты живые: самый свежий пост и постов в сутки (ничего не пишет на диск)
    --offline            пересобрать отбор из кэша без сети (после правки регулярок)
    --dry-run            показать план (окно, сабреддиты, что уже в кэше) без сети и без записи
    --mock               прогнать отбор на примерах из файла темы (mock_posts) без сети; --out необязателен

Продолжение прерванного сбора: повторить ту же команду с тем же --cache и теми же --from/--to (не --days в другие сутки:
окно сдвинется и кэш не совпадёт). Неудачные запросы в кэш не попадают.

Ошибки архива: 422 «Timeout. Maybe slow down a bit», 429 (заголовок X-RateLimit-Reset), 5xx и обрывы сети -
повторы с нарастающей задержкой (--retries).

    python reddit_questions.py --check --subreddits legaladvice Insurance AskALawyer
    python reddit_questions.py --subreddits legaladvice Insurance --days 3 \
        --topic reddit_topics/personal_injury_accident.json --out <папка> --cache <папка>
    python reddit_questions.py --mock --topic reddit_topics/personal_injury_accident.json

Документация API: github.com/ArthurHeitmann/arctic_shift, api/README.md. Добавлен 2026-12-07.
"""
import argparse
import csv
import hashlib
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = "https://arctic-shift.photon-reddit.com/api"
USER_AGENT = "research-collector/0.1"
FIELDS = "id,created_utc,title,selftext,num_comments,score"  # author намеренно не запрашивается
DAY = 86400
CSV_HEADER = ["дата_utc", "сабреддит", "заголовок", "текст", "ссылка", "комментариев", "score", "теги", "что_сработало"]


def ts_str(ts, fmt="%Y-%m-%d %H:%M"):
    return datetime.fromtimestamp(ts, timezone.utc).strftime(fmt)


def day_ts(s):
    return int(datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())


def say(msg=""):
    print(msg, flush=True)


# ---------------------------------------------------------------- сеть и кэш

class FetchError(Exception):
    pass


class Api:
    def __init__(self, pause, retries, cache_dir=None, offline=False):
        self.pause = pause
        self.retries = retries
        self.cache = Path(cache_dir) if cache_dir else None
        self.offline = offline
        self.last = 0.0
        self.stats = Counter()  # net / cache / failed / retried

    def cache_path(self, sub, url):
        if not self.cache:
            return None
        return self.cache / sub.lower() / (hashlib.sha1(url.encode("utf-8")).hexdigest()[:20] + ".json")

    def get(self, path, params, sub, use_cache=True):
        """Возвращает data из ответа. Бросает FetchError, если не вышло после всех повторов."""
        url = f"{BASE}/{path}?{urllib.parse.urlencode(params, safe=',/')}"
        cp = self.cache_path(sub, url) if use_cache else None
        if cp and cp.exists():
            try:
                data = json.loads(cp.read_text(encoding="utf-8"))["data"]
                self.stats["cache"] += 1
                return data
            except (ValueError, KeyError):
                cp.unlink()  # битый файл - запросить заново
        if self.offline:
            raise FetchError("нет в кэше (режим --offline)")
        err = ""
        for attempt in range(self.retries + 1):
            wait = self.pause - (time.time() - self.last)
            if wait > 0:
                time.sleep(wait)
            backoff = min(180, 5 * 2 ** attempt) + random.uniform(0, 1.5)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    body = json.loads(r.read().decode("utf-8"))
                self.last = time.time()
                if body.get("error") or body.get("data") is None:
                    err = f"ответ с ошибкой: {body.get('error')}"
                else:
                    self.stats["net"] += 1
                    if cp:
                        cp.parent.mkdir(parents=True, exist_ok=True)
                        tmp = cp.with_suffix(".tmp")
                        tmp.write_text(json.dumps({"url": url, "data": body["data"]}, ensure_ascii=False),
                                       encoding="utf-8")
                        os.replace(tmp, cp)
                    return body["data"]
            except urllib.error.HTTPError as e:
                self.last = time.time()
                text = e.read().decode("utf-8", "replace")[:200]
                err = f"HTTP {e.code}: {text}"
                if e.code == 429:
                    try:
                        backoff = max(backoff, float(e.headers.get("X-RateLimit-Reset") or 0) + 1)
                    except ValueError:
                        pass
                elif e.code < 500 and not (e.code == 422 and ("slow down" in text.lower() or "timeout" in text.lower())):
                    break  # ошибка запроса, повтор не поможет
            except (urllib.error.URLError, OSError, ValueError) as e:
                self.last = time.time()
                err = f"{type(e).__name__}: {e}"
            if attempt < self.retries:
                self.stats["retried"] += 1
                say(f"    повтор {attempt + 1}/{self.retries} через {backoff:.0f} с ({err[:90]})")
                time.sleep(backoff)
        self.stats["failed"] += 1
        raise FetchError(err)


def archive_daily_counts(api, sub, start, end, use_cache=True):
    """Число постов по дням по счётчику самого архива (/time_series), для сверки полноты. None, если не получено."""
    try:
        data = api.get("time_series", {"key": f"r/{sub}/posts/count", "precision": "day",
                                       "after": start, "before": end - 1}, sub, use_cache)
    except FetchError:
        return None
    return {ts_str(d["date"], "%Y-%m-%d"): d["value"] for d in data if start <= d["date"] < end}


def collect_sub(api, sub, start, end, max_posts):
    """Листает посты окна [start, end) от новых к старым. Возвращает (посты, причина остановки).

    Параметр after намеренно не передаётся: на узком или пустом отрезке after..before архив отвечает 422 Timeout
    (проверено 2026-12-07). Начало окна отсекается здесь, по первой странице, ушедшей старее start.
    """
    posts, before = {}, end
    while True:
        params = {"subreddit": sub, "limit": "auto", "sort": "desc", "before": before, "fields": FIELDS}
        try:
            page = api.get("posts/search", params, sub)
        except FetchError as e:
            return list(posts.values()), f"ОБРЫВ на {ts_str(before)} (старее не получено): {str(e)[:120]}"
        if not page:
            return list(posts.values()), "архив старее ничего не отдаёт (начало окна не достигнуто)"
        new = [p for p in page if p.get("id") not in posts and start <= int(p.get("created_utc", 0)) < end]
        for p in sorted(new, key=lambda x: -int(x["created_utc"])):
            posts[p["id"]] = p
            if max_posts and len(posts) >= max_posts:
                return list(posts.values()), f"СТОП по --max-posts {max_posts} (старая часть окна не собрана)"
        oldest = min(int(p.get("created_utc", 0)) for p in page)
        nxt = oldest + 1 if new else oldest  # +1: не потерять посты той же секунды
        if nxt >= before:
            nxt = before - 1
        before = nxt
        if oldest < start or before <= start:
            return list(posts.values()), "окно пройдено до начала"
        say(f"  r/{sub}: {len(posts)} постов, дошли до {ts_str(oldest)}")


# ---------------------------------------------------------------- отбор

def rx(patterns):
    return [re.compile(p, re.IGNORECASE) for p in patterns or []]


class Topic:
    def __init__(self, path):
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        self.name = d.get("name") or Path(path).stem
        self.strip = rx(d.get("strip"))
        self.require = [(g["name"], rx(g["patterns"])) for g in d.get("require", [])]
        self.max_distance = d.get("max_distance")
        self.exclude = [(g["name"], g.get("scope", "any"), rx(g["patterns"]), rx(g.get("unless")))
                        for g in d.get("exclude", [])]
        self.tags = [(name, rx(t.get("patterns")), rx(t.get("weak_patterns")), rx(t.get("weak_unless")),
                      {s.lower() for s in t.get("subreddits", [])}) for name, t in d.get("tags", {}).items()]
        self.mock = d.get("mock_posts", [])
        if not self.require:
            sys.exit(f"В файле темы {path} нет секции require")

    def match(self, title, body):
        """(прошёл, причина отказа, что сработало)."""
        title_n, body_n = normalize(title), normalize(body)
        full = f"{title_n}\n{body_n}"
        clean_title, clean = title_n, full
        for r in self.strip:
            clean_title, clean = r.sub(" ~ ", clean_title), r.sub(" ~ ", clean)
        hits, spans = [], []
        for name, patterns in self.require:
            found = [m for r in patterns for m in r.finditer(clean)]
            if not found:
                return False, f"нет группы {name}", "; ".join(hits)
            spans.append([m.start() for m in found])
            first = min(found, key=lambda m: m.start())
            hits.append(f"{name}: {first.group(0).strip()[:50]}")
        if self.max_distance and len(spans) > 1:
            if not any(all(any(abs(a - b) <= self.max_distance for b in other) for other in spans[1:])
                       for a in spans[0]):
                return False, "группы слишком далеко друг от друга", "; ".join(hits)
        for name, scope, patterns, unless in self.exclude:
            target = {"title": clean_title, "text": clean}.get(scope, clean)
            for r in patterns:
                m = r.search(target)
                if m and not any(u.search(clean) for u in unless):
                    return False, f"исключение {name}: {m.group(0).strip()[:50]}", "; ".join(hits)
        return True, "", "; ".join(hits)

    def tag(self, title, body, sub):
        full = normalize(f"{title}\n{body}")
        out = []
        for name, strong, weak, weak_unless, subs in self.tags:
            if (sub.lower() in subs or any(r.search(full) for r in strong)
                    or (any(r.search(full) for r in weak) and not any(r.search(full) for r in weak_unless))):
                out.append(name)
        return out


def normalize(s):
    s = (s or "").replace("&amp;", "&").replace("&gt;", ">").replace("&lt;", "<").replace("&#x200B;", " ")
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').replace("​", " ")
    s = re.sub(r"https?://\S+", " ", s)
    s = re.sub(r"[*_`\\]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def redact(s):
    s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[email]", s)
    s = re.sub(r"(?<![\w$])(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\w)", "[phone]", s)
    return re.sub(r"(?<![\w/])/?u/[\w-]{3,}", "u/[user]", s)


def safe_cell(s):
    """Чужой текст не должен исполняться как формула в Excel."""
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


def short(body, limit):
    body = redact(normalize(body))
    return body if len(body) <= limit else body[:limit].rstrip() + " ..."


def select(topic, sub, posts, text_limit, seen):
    rows, rejected, dups = [], [], 0
    for p in sorted(posts, key=lambda x: -int(x["created_utc"])):
        title, body = p.get("title") or "", p.get("selftext") or ""
        if body.strip() in ("[removed]", "[deleted]"):
            body = ""
        ok, why, hits = topic.match(title, body)
        row = [ts_str(int(p["created_utc"])), sub, safe_cell(redact(normalize(title))),
               safe_cell(short(body, text_limit)),
               f"https://www.reddit.com/r/{sub}/comments/{p['id']}/",
               p.get("num_comments", ""), p.get("score", ""),
               ", ".join(topic.tag(title, body, sub)) if ok else "", hits if ok else why]
        if not ok:
            rejected.append(row)
            continue
        key = normalize(f"{title} {body}").lower()[:400]
        if key in seen:
            dups += 1
            continue
        seen.add(key)
        rows.append(row)
    return rows, rejected, dups


# ---------------------------------------------------------------- вывод

def write_csv(path, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        w.writerows(rows)


def write_summary(path, topic, start, end, info, rows, dups, api, argv, mode):
    now = datetime.now(timezone.utc)
    L = ["---", "status: сырой источник (не обработан)", f"updated: {now:%Y-%m-%d}", "---", "",
         f"# Сбор Reddit: {topic.name}", "",
         f"Снято {now:%Y-%m-%d %H:%M} UTC, режим: {mode}. Источник: архив Arctic Shift (не сам Reddit).",
         f"Запрошенное окно (UTC): {ts_str(start, '%Y-%m-%d')} .. {ts_str(end - 1, '%Y-%m-%d')} включительно.",
         f"Команда: `{argv}`", "",
         "| Сабреддит | Получено | Покрытый диапазон дат | Дней с постами / в окне | Счётчик архива за окно | Отобрано | "
         "% отбора | Неудачных запросов | Чем кончилось |", "|---|---|---|---|---|---|---|---|---|"]
    for s in info:
        rng = f"{s['first']} .. {s['last']}" if s["got"] else "-"
        exp = "не получен" if s["expected"] is None else f"{s['expected']} (за {s['expected_days']} дн.)"
        share = f"{100 * s['sel'] / s['got']:.1f}" if s["got"] else "-"
        L.append(f"| r/{s['sub']} | {s['got']} | {rng} | {s['days_got']} / {s['days']} | {exp} | {s['sel']} | {share} | "
                 f"{s['failed']} | {s['stop']} |")
    tags = Counter(t for r in rows for t in r[7].split(", ") if t)
    L += ["", f"Всего получено {sum(s['got'] for s in info)}, отобрано {len(rows)}; точных повторов текста убрано {dups}.",
          f"Запросов по сети {api.stats['net']}, из кэша {api.stats['cache']}, повторов {api.stats['retried']}, "
          f"неудачных {api.stats['failed']}.", "",
          "Теги среди отобранных: " + (", ".join(f"{k} {v}" for k, v in tags.most_common()) or "нет") + ".", "",
          "## Что это не показывает",
          "- Полнота не доказана: архив сторонний. «Окно пройдено» значит только, что листание дошло до начала окна; "
          "«Счётчик архива» - его же статистика, неточная и с отставанием, не независимая проверка.",
          "- Отбор сделан регулярками: есть ложные и пропущенные. Перед выводами читать тексты.",
          "- score и число комментариев у постов моложе примерно 36 часов на момент архивации не обновлены (1 и 0).",
          "- Посты, позже удалённые на Reddit, в архиве могут остаться; ссылка тогда покажет удалённый пост.",
          "- Это не поисковые запросы и не объём спроса. Тег штата ставится только по словам в тексте или по сабреддиту: "
          "без тега - штат неизвестен, а не «не этот штат».", ""]
    path.write_text("\n".join(L), encoding="utf-8")


# ---------------------------------------------------------------- режимы

def run_check(a):
    api = Api(a.pause, a.retries)
    now = int(time.time())
    say(f"Проверка доступности, {ts_str(now)} UTC. Постов/сутки: по выборке из последних постов и по счётчику архива "
        "за 30 дней (с отставанием).")
    say(f"{'сабреддит':<24}{'самый свежий':<18}{'в выборке':>10}{'/сутки выб.':>12}{'/сутки 30д':>12}  статус")
    for sub in a.subreddits:
        try:
            page = api.get("posts/search", {"subreddit": sub, "limit": 100, "sort": "desc",
                                            "fields": "id,created_utc"}, sub, use_cache=False)
        except FetchError as e:
            say(f"r/{sub:<22}НЕ ПОЛУЧЕНО: {str(e)[:90]}")
            continue
        if not page:
            say(f"r/{sub:<22}{'-':<18}{0:>10}{'-':>12}{'-':>12}  постов нет")
            continue
        stamps = [int(p["created_utc"]) for p in page]
        newest, span = max(stamps), (max(stamps) - min(stamps)) / DAY
        rate = f"{(len(stamps) - 1) / span:.1f}" if span > 0 and len(stamps) >= 20 else "-"
        counts = archive_daily_counts(api, sub, (now // DAY - 30) * DAY, (now // DAY) * DAY, use_cache=False)
        avg = "-" if counts is None else f"{sum(counts.values()) / 30:.1f}"
        age = (now - newest) / DAY
        status = "живой" if age <= 3 else ("редкий/отстаёт" if age <= 30 else f"не обновляется {age:.0f} дн.")
        say(f"r/{sub:<22}{ts_str(newest):<18}{len(page):>10}{rate:>12}{avg:>12}  {status}")
    say(f"Запросов: {api.stats['net']}, повторов {api.stats['retried']}, неудачных {api.stats['failed']}")


def run_mock(a, topic):
    if not topic.mock:
        sys.exit("В файле темы нет mock_posts")
    wrong, rows = 0, []
    for i, m in enumerate(topic.mock):
        sub = m.get("subreddit", "mock")
        ok, why, hits = topic.match(m["title"], m.get("text", ""))
        tags = topic.tag(m["title"], m.get("text", ""), sub)
        bad = ok != m["expect"] or ("tags" in m and sorted(tags) != sorted(m["tags"]))
        wrong += bad
        say(f"{'ОШИБКА' if bad else 'ок    '} ждали {'да ' if m['expect'] else 'нет'} получили {'да ' if ok else 'нет'} "
            f"| {m['title'][:60]} | {', '.join(tags) if ok else why}")
        if ok:
            rows.append([f"MOCK-{i}", sub, m["title"], short(m.get("text", ""), a.text_limit), "mock", "", "",
                         ", ".join(tags), hits])
    say(f"Примеров {len(topic.mock)}, расхождений с ожиданием {wrong} (без сети)")
    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        write_csv(out / "mock_posts.csv", rows)
        say(f"Записано: {out / 'mock_posts.csv'}")
    sys.exit(1 if wrong else 0)


def window(a):
    today = int(time.time()) // DAY * DAY
    if a.date_from:
        start = day_ts(a.date_from)
        end = day_ts(a.date_to) + DAY if a.date_to else today
    else:
        if a.date_to:
            sys.exit("--to используется только вместе с --from")
        start, end = today - a.days * DAY, today  # полные сутки UTC, без сегодняшних
    if end <= start:
        sys.exit("Пустое окно дат: проверьте --from/--to/--days")
    return start, end


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Посты Reddit по теме из архива Arctic Shift (только чтение).")
    ap.add_argument("--subreddits", nargs="+", help="имена без r/")
    ap.add_argument("--topic", help="JSON-файл темы (require, strip, exclude, tags, mock_posts)")
    ap.add_argument("--days", type=int, default=3, help="последние N полных суток UTC (по умолчанию 3)")
    ap.add_argument("--from", dest="date_from", help="начало окна ГГГГ-ММ-ДД (UTC), вместо --days")
    ap.add_argument("--to", dest="date_to", help="конец окна ГГГГ-ММ-ДД включительно (по умолчанию вчера)")
    ap.add_argument("--out", help="папка для posts.csv и summary.md")
    ap.add_argument("--cache", help="папка сырых ответов (повторный запуск продолжает сбор)")
    ap.add_argument("--max-posts", type=int, default=1000, help="предел постов на сабреддит, 0 = без предела")
    ap.add_argument("--pause", type=float, default=3.0, help="пауза между запросами, с")
    ap.add_argument("--retries", type=int, default=6, help="повторов на запрос (задержка 5, 10, 20 ... до 180 с)")
    ap.add_argument("--text-limit", type=int, default=1500, help="сколько знаков текста поста сохранять")
    ap.add_argument("--rejected-sample", type=int, default=0,
                    help="записать rejected_sample.csv: N случайных отброшенных (проверка пропусков)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="проверить, какие сабреддиты живые")
    mode.add_argument("--offline", action="store_true", help="только из кэша, без сети")
    mode.add_argument("--dry-run", action="store_true", help="план без сети и без записи")
    mode.add_argument("--mock", action="store_true", help="отбор на примерах из файла темы, без сети")
    a = ap.parse_args()
    if a.subreddits:
        a.subreddits = [re.sub(r"^/?r/", "", s.strip(",")) for s in a.subreddits]
        for s in a.subreddits:
            if not re.fullmatch(r"\w{2,30}", s):
                sys.exit(f"Странное имя сабреддита: {s!r}")

    if a.check:
        if not a.subreddits:
            ap.error("для --check нужен --subreddits")
        return run_check(a)
    if not a.topic:
        ap.error("нужен --topic")
    topic = Topic(a.topic)
    if a.mock:
        return run_mock(a, topic)
    if not a.subreddits:
        ap.error("нужен --subreddits")
    start, end = window(a)
    days = (end - start) // DAY

    if a.dry_run:
        say(f"ПЛАН (сеть не используется). Тема: {topic.name}. Окно {ts_str(start, '%Y-%m-%d')} .. "
            f"{ts_str(end - 1, '%Y-%m-%d')} ({days} дн.), предел на сабреддит {a.max_posts or 'нет'}, пауза {a.pause} с.")
        for sub in a.subreddits:
            d = Path(a.cache) / sub.lower() if a.cache else None
            n = len(list(d.glob("*.json"))) if d and d.exists() else 0
            say(f"  r/{sub}: файлов в кэше {n} (любые окна)")
        say(f"Выход: {a.out or '(не задан --out)'}")
        return
    if not a.out or not a.cache:
        ap.error("для сбора нужны --out и --cache")

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    api = Api(a.pause, a.retries, a.cache, a.offline)
    rows, rejected, info, seen, dups = [], [], [], set(), 0
    argv = "python reddit_questions.py " + " ".join(f'"{x}"' if " " in x else x for x in sys.argv[1:])
    t0 = time.time()
    for sub in a.subreddits:
        say(f"r/{sub}: сбор ...")
        failed_before = api.stats["failed"]
        posts, stop = collect_sub(api, sub, start, end, a.max_posts)
        counts = archive_daily_counts(api, sub, start, end)
        r, rej, d = select(topic, sub, posts, a.text_limit, seen)
        rows += r
        rejected += rej
        dups += d
        stamps = [int(p["created_utc"]) for p in posts]
        info.append({"sub": sub, "got": len(posts), "sel": len(r), "days": days,
                     "first": ts_str(min(stamps)) if stamps else "", "last": ts_str(max(stamps)) if stamps else "",
                     "days_got": len({t // DAY for t in stamps}),
                     "expected": None if counts is None else sum(counts.values()),
                     "expected_days": 0 if counts is None else sum(1 for v in counts.values() if v),
                     "failed": api.stats["failed"] - failed_before, "stop": stop.replace("|", "/")})
        say(f"r/{sub}: получено {len(posts)}, отобрано {len(r)}; {stop}")
        # пишем после каждого сабреддита, чтобы прерванный сбор не пропадал
        rows.sort(key=lambda x: x[0], reverse=True)
        write_csv(out / "posts.csv", rows)
        write_summary(out / "summary.md", topic, start, end, info, rows, dups, api, argv,
                      "из кэша (--offline)" if a.offline else "сбор")
    if a.rejected_sample:
        sample = random.Random(1).sample(rejected, min(a.rejected_sample, len(rejected)))
        write_csv(out / "rejected_sample.csv", sample)
    say(f"\nГотово за {time.time() - t0:.0f} с. Отобрано {len(rows)} из {sum(s['got'] for s in info)}. "
        f"Запросов по сети {api.stats['net']}, из кэша {api.stats['cache']}, повторов {api.stats['retried']}, "
        f"неудачных {api.stats['failed']}.")
    say(f"Выход: {out / 'posts.csv'} ; {out / 'summary.md'}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nПрервано. Кэш сохранён: повторите ту же команду, чтобы продолжить.")
