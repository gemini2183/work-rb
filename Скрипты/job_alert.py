#!/usr/bin/env python
# coding: utf-8
"""Оповещение в Telegram о сбое ежедневного задания (сейчас - выгрузка звонков в Google Ads). Создан 2026-12-03.

Зачем: задача Планировщика работает без людей; без сообщения сбой виден только в логе.

Режимы (первый аргумент):
  exit    код выхода задания не 0 -> сообщение «не прошла» с последней строкой из лога. Вызывает обёртка run_offline_calls.ps1.
  status  только чтение: запускает существующий `gads_offline_unique_calls.py --status` и сообщает о пачках за --lookback-days:
          FAILED; причина отказа не из списка обычных (--normal-reason, по умолчанию EXPIRED_CLICK); обычной причины много
          (не меньше --normal-max-count штук И не меньше --normal-max-share пачки); статус не читается / формат не распознан.
          Каждая пачка сообщается один раз (файл состояния рядом с логом), PROCESSING проверяется в следующий раз.
  fresh   задание вообще не запускалось: в логе нет удачного боевого запуска (строка «start ... --execute» и «exit 0») за
          --max-age-hours часов. Не чаще раза в день. Обёртка этот режим не вызывает: его должен звать другой процесс.
  test    проверочное сообщение (проверка канала).

Без --execute НИЧЕГО не отправляется и состояние не пишется: печатается текст сообщения и проверяется, что конфиг Telegram найден.
С --execute сообщение уходит в Telegram. Саму выгрузку скрипт не запускает и ничего в Google Ads не пишет.

Telegram - из проекта мониторинга, как в gads_spend_guard_cpa.py (load_monitoring, reports.telegram.send_text); имя конфига -
из `Клиенты/<клиент>/guard_config.yaml` (monitoring_config) или --monitoring-config. Ключи не печатаются.
Весь процесс ограничен --timeout-sec (send_text проекта мониторинга не имеет своего таймаута).
Код выхода: 0 - сообщать нечего / показано / отправлено; 1 - не отправлено; 2 - ошибка аргументов; 3 - превышен --timeout-sec.

Примеры (из папки Скрипты):
    python job_alert.py exit   --client-folder ProfiMet --exit-code 1
    python job_alert.py status --client-folder ProfiMet --customer-id 7552781705
    python job_alert.py fresh  --client-folder ProfiMet --max-age-hours 26
    python job_alert.py test   --client-folder ProfiMet [--execute]
"""
import argparse
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
VAULT = HERE.parent
MON_DIR_FALLBACK = r"E:\PythonProjects\RedBird\monitoring scripts\monitoring"   # если не импортируется gads_spend_guard_cpa

JOBS = {   # новое задание = новая запись; {client} подставляется из --client-folder
    "offline_calls": {
        "title": "ежедневная выгрузка звонков в Google Ads",
        "log": "logs/offline_calls_{client}.log",
        "task": "Offline Calls Upload {client}",
        "status_script": "gads_offline_unique_calls.py",
        "ask": "разбери сбой выгрузки звонков {client}",
        "retry": "Уже отправленные звонки повторно не уйдут, пропущенные подберёт следующий удачный запуск "
                 "(он смотрит звонки за последние 90 дней).",
    },
}
KNOWN_STATUSES = ("SUCCESS", "PARTIAL_SUCCESS", "FAILED", "PROCESSING", "REQUEST_STATUS_UNKNOWN", "HTTP")
STATUS_HEADER = "статус / ошибки обработки"
STATUS_ROW = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s+(\d+)\s+(\S+)(.*)$")
STATUS_SECTION = re.compile(r"^Реестр (\S+):\s*$")
RUN_START = re.compile(r"^\ufeff?\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\] start (.*)$")
RUN_EXIT = re.compile(r"^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\] exit (-?\d+)\s*$")


# ---------- лог и состояние ----------
def read_lines(log):
    lines = []
    for p in (Path(str(log) + ".old"), log):
        try:
            lines += p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            pass
    return lines


def parse_runs(lines):
    """Запуски из лога обёртки: [{start, args, end, code, body}]; end/code = None - запуск не дописал «exit»."""
    runs, cur = [], None
    for line in lines:
        s, e = RUN_START.match(line), RUN_EXIT.match(line)
        if s:
            cur = {"start": datetime.fromisoformat(s.group(1)), "args": s.group(2), "end": None, "code": None, "body": []}
            runs.append(cur)
        elif e and cur is not None and cur["end"] is None:
            cur["end"], cur["code"] = datetime.fromisoformat(e.group(1)), int(e.group(2))
        elif cur is not None and cur["end"] is None:
            cur["body"].append(line)
    return runs


def redact(text):
    """Строка лога для сообщения: без параметров ссылок, длинных ключей и номеров телефонов."""
    text = re.sub(r"(https?://[^\s?'\"]+)\?\S+", r"\1?...", text)
    text = re.sub(r"bot\d+:[A-Za-z0-9_\-]+", "bot...", text)
    text = re.sub(r"[A-Za-z0-9_\-+=]{32,}", "...", text)
    text = re.sub(r"(?<!\d)\+?\d{8,}(?!\d)", "...", text)
    return text.strip()[:200]


def error_line(log, code):
    """Последняя содержательная строка только что закончившегося запуска с этим кодом; иначе пусто (чужую старую не берём)."""
    runs = parse_runs(read_lines(log))
    if not runs:
        return ""
    r = runs[-1]
    if r["code"] != code or datetime.now() - r["end"] > timedelta(hours=1):
        return ""
    body = [x for x in r["body"] if x.strip()]
    return redact(body[-1]) if body else ""


def load_state(path):
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(path) + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as ex:
        print(f"состояние не записано ({type(ex).__name__}): {path}")


def when_ru(t):
    return t.strftime("%d.%m %H:%M")


# ---------- Telegram ----------
def load_telegram(a):
    """→ (модуль reports.telegram, конфиг клиента, имя файла конфига). Основной путь - load_monitoring сторожа."""
    import yaml
    name = a.monitoring_config
    if not name:
        guard = VAULT / "Клиенты" / a.client_folder / "guard_config.yaml"
        if guard.exists():
            name = (yaml.safe_load(guard.read_text(encoding="utf-8")) or {}).get("monitoring_config")
    if not name:
        raise RuntimeError("нет monitoring_config: ни в guard_config.yaml клиента, ни в --monitoring-config")
    try:
        import gads_spend_guard_cpa as G
        mon_dir = a.monitoring_dir or G.MONITORING_DIR
        _r, _s, tg, cfg = G.load_monitoring(mon_dir, str(Path(mon_dir) / "config" / name))
    except Exception as ex:   # оповещение должно работать и тогда, когда сломана одна из библиотек выгрузки
        print(f"load_monitoring не сработал ({type(ex).__name__}), беру только reports.telegram и конфиг")
        mon_dir = a.monitoring_dir or MON_DIR_FALLBACK
        if mon_dir not in sys.path:
            sys.path.insert(1, mon_dir)
        from reports import telegram as tg
        cfg = yaml.safe_load((Path(mon_dir) / "config" / name).read_text(encoding="utf-8"))
    t = cfg.get("telegram") or {}
    if not (t.get("bot_token") and t.get("chat_id")):
        raise RuntimeError(f"в конфиге {name} нет telegram.bot_token / telegram.chat_id")
    return tg, cfg, name


def send_once(tg, cfg, text):
    """→ (отправлено?, пояснение). send_text не бросает исключение на отказ Telegram, а печатает его; текст исключения сети
    не выводится: в нём адрес с токеном."""
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            tg.send_text(cfg["telegram"]["bot_token"], cfg["telegram"]["chat_id"], text)
    except Exception as ex:
        return False, f"сбой отправки: {type(ex).__name__}"
    out = buf.getvalue()
    if "Ошибка" in out:
        code = re.search(r"Telegram: (\d{3})", out)
        return False, "Telegram отказал" + (f", HTTP {code.group(1)}" if code else "")
    return True, "отправлено в Telegram"


def deliver(a, text):
    """Показывает текст; с --execute отправляет. → True, если отправлено."""
    print("--- текст сообщения ---")
    print(text)
    print("--- конец текста ---")
    try:
        tg, cfg, name = load_telegram(a)
    except (Exception, SystemExit) as ex:
        print(f"Telegram не настроен: {type(ex).__name__}: {redact(str(ex))}")
        a.failed = True
        return False
    print(f"конфиг Telegram найден: {name} (ключи не печатаются)")
    if not a.execute:
        print("НИЧЕГО не отправлено (режим «показать текст», без --execute).")
        return False
    for n in range(1, a.attempts + 1):
        ok, note = send_once(tg, cfg, text)
        print(f"попытка {n}/{a.attempts}: {note}")
        if ok:
            return True
        if n < a.attempts:
            time.sleep(a.retry_pause)
    a.failed = True
    return False


# ---------- режимы ----------
def run_exit(a, job):
    if a.exit_code == 0:
        print("код выхода 0 - сообщать нечего")
        return
    line = error_line(a.log, a.exit_code)
    text = (f"[{a.label}] Сбой: {job['title']} не прошла.\n"
            f"Что не так: запуск {when_ru(datetime.now())} закончился с ошибкой (код {a.exit_code}).\n"
            + (f"Последняя строка лога: {line}\n" if line else "")
            + f"Что сделать: написать Claude «{job['ask']}» или открыть конец лога. {job['retry']}\n"
            f"Лог: {a.log}")
    deliver(a, text)


def parse_status(output):
    rows, section = [], "основной"
    for line in output.splitlines():
        s, r = STATUS_SECTION.match(line), STATUS_ROW.match(line)
        if s:
            section = s.group(1)
        elif r:
            rest = r.group(4)
            errs = {k: int(v) for k, v in re.findall(r"'([^']+)': (\d+)", rest.split("предупреждения")[0])}
            rows.append({"section": section, "when": datetime.fromisoformat(r.group(1)), "n": int(r.group(2)),
                         "status": r.group(3), "errs": errs, "rest": rest.strip()})
    return rows


def batch_problems(row, a):
    """Список того, что в пачке не так (пусто - обычное дело)."""
    out = []
    if row["status"] == "FAILED":
        why = ", ".join(f"{k} - {v}" for k, v in row["errs"].items())
        out.append("Google не обработал пачку (FAILED)" + (f", причины: {why}" if why else ""))
    if row["status"] not in KNOWN_STATUSES:
        out.append(f"незнакомый статус {row['status']}")
    for reason, count in row["errs"].items():
        if reason not in a.normal_reasons:
            if row["status"] != "FAILED":
                out.append(f"необычная причина отказа {reason} - {count}")
        elif count >= a.normal_max_count and count >= a.normal_max_share * row["n"]:
            out.append(f"слишком много отказов {reason}: {count} из {row['n']}")
    return out


def fetch_status(a, job):
    """→ (вывод `--status`, None) или (вывод, описание, почему проверить не удалось)."""
    if a.status_file:
        return Path(a.status_file).read_text(encoding="utf-8-sig"), None
    cmd = [sys.executable, "-u", str(HERE / job["status_script"]), "--customer-id", a.customer_id,
           "--client-folder", a.client_folder, "--status"]
    try:
        p = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=a.status_timeout, env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    except subprocess.TimeoutExpired:
        return "", f"чтение статуса не уложилось в {a.status_timeout} с"
    if p.returncode != 0:
        tail = [x for x in (p.stdout + "\n" + p.stderr).splitlines() if x.strip()]
        return p.stdout + p.stderr, f"чтение статуса закончилось кодом {p.returncode}: {redact(tail[-1]) if tail else ''}"
    return p.stdout, None


def run_status(a, job):
    if not a.status_file and not a.customer_id:
        raise SystemExit("status: нужен --customer-id (или --status-file)")
    output, failure = fetch_status(a, job)
    print(output.rstrip() or "(вывода --status нет)")
    if not failure and STATUS_HEADER not in output:
        failure = "формат вывода --status не распознан"
    rows = [] if failure else parse_status(output)
    state = load_state(a.state)
    reported = list(state.get("reported", []))
    now = datetime.now()
    recent = [r for r in rows if r["when"] >= now - timedelta(days=a.lookback_days)]
    found = []   # (ключ, строка сообщения)
    for r in recent:
        key = f"{r['section']}|{r['when']:%Y-%m-%d %H:%M:%S}|{r['n']}"
        if key in reported:
            continue
        if r["status"] == "HTTP":
            found.append((key, f"- отправка {when_ru(r['when'])} ({r['n']} шт.): статус не читается, HTTP {redact(r['rest'])[:80]}"))
            continue
        problems = batch_problems(r, a)
        if problems:
            found.append((key, f"- отправка {when_ru(r['when'])} ({r['n']} шт.): " + "; ".join(problems)))
    today = now.date().isoformat()
    if failure and state.get("check_failed") != today:
        found.append(("check_failed", f"- проверить, принял ли Google прошлые отправки, не удалось: {failure}"))
    print(f"проверено отправок за {a.lookback_days} дн.: {len(recent)} (всего в выводе {len(rows)}); "
          f"новых проблем: {len(found)}" + (f"; проверка не удалась: {failure}" if failure else ""))
    if not found:
        return
    shown = [t for _, t in found[:8]] + ([f"- и ещё {len(found) - 8}"] if len(found) > 8 else [])
    if [k for k, _ in found] == ["check_failed"]:
        head = f"[{a.label}] Внимание: {job['title']} - не удалось проверить результат."
        todo = (f"Что сделать: срочного ничего; если такое придёт и завтра, написать Claude "
                f"«проверь статус выгрузки звонков {a.label}».")
    else:
        head = f"[{a.label}] Внимание: {job['title']} - есть проблема с отправленным."
        todo = (f"Что сделать: написать Claude «разбери отказы выгрузки звонков {a.label}». Вручную повторно не отправлять, "
                "пока причина не ясна: отклонённое само повторно не уйдёт.")
    text = head + "\nЧто не так:\n" + "\n".join(shown) + f"\n{todo}\nЛог проверки: {a.alert_log}"
    sent = deliver(a, text)
    new_keys = [k for k, _ in found if k != "check_failed"]
    print(f"состояние {a.state}: было отмечено отправок {len(reported)} -> станет {len(reported) + len(new_keys)}"
          + ("" if sent else " (не отправлено - не записываю)"))
    if sent:
        state["reported"] = (reported + new_keys)[-500:]
        if any(k == "check_failed" for k, _ in found):
            state["check_failed"] = today
        save_state(a.state, state)


def run_fresh(a, job):
    runs = parse_runs(read_lines(a.log))
    real = [r for r in runs if a.any_run or "--execute" in r["args"].split()]
    good = [r for r in real if r["code"] == 0]
    now = datetime.now()
    last = max(good, key=lambda r: r["end"]) if good else None
    kind = "запуск" if a.any_run else "боевой запуск"
    if last and now - last["end"] <= timedelta(hours=a.max_age_hours):
        print(f"в порядке: последний удачный {kind} {when_ru(last['end'])}, {(now - last['end']).total_seconds() / 3600:.1f} ч назад "
              f"(порог {a.max_age_hours:g} ч)")
        return
    seen = (f"последний удачный {kind} был {when_ru(last['end'])} ({(now - last['end']).total_seconds() / 3600:.0f} ч назад)"
            if last else f"удачного запуска ({'любого' if a.any_run else 'боевого'}) в логе нет")
    extra = ""
    if real and (last is None or real[-1]["start"] > last["start"]):
        r = real[-1]
        extra = f" Последняя попытка {when_ru(r['start'])}: " + ("не дошла до конца." if r["code"] is None else f"ошибка, код {r['code']}.")
    text =(f"[{a.label}] Внимание: {job['title']} давно не проходила.\n"
            f"Что не так: {seen} при норме не реже раза в {a.max_age_hours:g} ч.{extra}\n"
            "Что сделать: проверить, что компьютер включён и пользователь вошёл в Windows; в Планировщике заданий открыть "
            f"задачу «{job['task']}» и посмотреть последний результат. Или написать Claude «{job['ask']}».\n"
            f"Лог: {a.log}")
    state = load_state(a.state)
    today = now.date().isoformat()
    if a.execute and state.get("fresh_alerted") == today:
        print("об этом сегодня уже сообщали - повторно не отправляю")
        return
    if deliver(a, text):
        state["fresh_alerted"] = today
        save_state(a.state, state)


def run_test(a, job):
    deliver(a, f"[{a.label}] Проверка связи: сюда будут приходить сообщения, если {job['title']} не пройдёт. "
               f"Сейчас это тест, делать ничего не нужно.\nЛог: {a.log}")


def watchdog(seconds):
    def fire():
        print(f"job_alert: превышено {seconds} с, прерываю", flush=True)
        os._exit(3)
    t = threading.Timer(seconds, fire)
    t.daemon = True
    t.start()


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--client-folder", required=True, help="папка в Клиенты/ (guard_config.yaml -> monitoring_config)")
    common.add_argument("--job", choices=sorted(JOBS), default="offline_calls", help="какое задание (по умолчанию offline_calls)")
    common.add_argument("--label", help="метка клиента в сообщении (по умолчанию --client-folder)")
    common.add_argument("--log", help="лог задания (по умолчанию logs/offline_calls_<клиент>.log)")
    common.add_argument("--state", help="файл состояния (по умолчанию <имя лога>_alert_state.json рядом с логом)")
    common.add_argument("--monitoring-config", help="файл конфига мониторинга, если нет в guard_config.yaml клиента")
    common.add_argument("--monitoring-dir", help="папка проекта мониторинга (по умолчанию как у сторожа)")
    common.add_argument("--timeout-sec", type=int, default=360, help="жёсткий предел работы всего скрипта (по умолчанию 360)")
    common.add_argument("--attempts", type=int, default=3, help="попыток отправки (по умолчанию 3)")
    common.add_argument("--retry-pause", type=float, default=30, help="пауза между попытками, с")
    common.add_argument("--execute", action="store_true", help="реально отправить в Telegram; без флага только показать текст")
    ap = argparse.ArgumentParser(description="Оповещение в Telegram о сбое ежедневного задания. Без --execute ничего не отправляет.")
    sub = ap.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("exit", parents=[common], help="задание закончилось с ненулевым кодом")
    p.add_argument("--exit-code", type=int, required=True)
    p = sub.add_parser("status", parents=[common], help="проверить обработку прошлых отправок (только чтение)")
    p.add_argument("--customer-id", help="аккаунт Google Ads для `--status` выгрузки")
    p.add_argument("--lookback-days", type=int, default=7, help="смотреть отправки не старше N дней (по умолчанию 7)")
    p.add_argument("--normal-reason", dest="normal_reasons", action="append",
                   help="обычная причина отказа, можно повторять (по умолчанию EXPIRED_CLICK)")
    p.add_argument("--normal-max-count", type=int, default=10, help="обычной причины много: не меньше стольких штук ...")
    p.add_argument("--normal-max-share", type=float, default=0.2, help="... и не меньше такой доли пачки (по умолчанию 0.2)")
    p.add_argument("--status-timeout", type=int, default=240, help="предел на чтение статуса, с")
    p.add_argument("--status-file", help="проверка разбора: взять вывод `--status` из файла, а не запускать")
    p = sub.add_parser("fresh", parents=[common], help="задание давно не запускалось (по логу)")
    p.add_argument("--max-age-hours", type=float, default=26, help="сколько часов без удачного запуска допустимо (по умолчанию 26)")
    p.add_argument("--any-run", action="store_true", help="считать и запуски без --execute")
    sub.add_parser("test", parents=[common], help="проверочное сообщение")
    a = ap.parse_args()

    watchdog(a.timeout_sec)
    job = {k: v.format(client=a.client_folder) for k, v in JOBS[a.job].items()}
    a.label = a.label or a.client_folder
    a.log = Path(a.log) if a.log else HERE / job["log"]
    a.state = Path(a.state) if a.state else a.log.with_name(a.log.stem + "_alert_state.json")
    a.alert_log = a.log.with_name(a.log.stem + "_alert.log")
    a.failed = False
    if a.mode == "status":
        a.normal_reasons = set(a.normal_reasons or ["EXPIRED_CLICK"])
    print(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S} job_alert {a.mode} | {a.label} | "
          f"{'ОТПРАВКА' if a.execute else 'только показать текст'} ===", flush=True)
    {"exit": run_exit, "status": run_status, "fresh": run_fresh, "test": run_test}[a.mode](a, job)
    sys.stdout.flush()
    sys.exit(1 if a.failed else 0)


if __name__ == "__main__":
    main()
