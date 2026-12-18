#!/usr/bin/env python
# coding: utf-8
"""Проверка очереди Telegram и распознавания сетевых ошибок сторожа (П-023, 2026-12-18) без сети и Google Ads.
Запуск из папки Скрипты:  python test_guard_tg_queue.py"""
from datetime import datetime, timedelta

import gads_spend_guard_cpa as G

NOW = datetime(2026, 12, 18, 14, 0, 0)


def test_queue_delivery():
    sent, fail = [], [True]

    def send(t):
        if fail[0]:
            raise ConnectionError("нет сети")
        sent.append(t)

    q = []
    G.tg_enqueue(q, "[X] событие 1", NOW - timedelta(minutes=20))
    G.tg_enqueue(q, "[X] событие 2", NOW - timedelta(minutes=10))
    assert G.tg_flush(q, send, NOW) == 0 and len(q) == 2 and not sent      # сеть пропала: ничего не потеряно
    fail[0] = False
    assert G.tg_flush(q, send, NOW) == 2 and not q                          # сеть вернулась: по порядку
    assert sent[0].startswith("[X] событие 1") and "событие в 13:40" in sent[0]
    assert "событие в 13:50" in sent[1]
    assert G.tg_flush(q, send, NOW) == 0 and len(sent) == 2                 # дубля нет


def test_fresh_message_no_late_note():
    sent = []
    q = []
    G.tg_enqueue(q, "[X] срочно", NOW)
    G.tg_flush(q, sent.append, NOW)
    assert sent == ["[X] срочно"]


def test_limits():
    q = []
    for i in range(G.TG_QUEUE_MAX + 10):
        G.tg_enqueue(q, f"m{i}", NOW)
    assert len(q) == G.TG_QUEUE_MAX and q[0]["text"] == "m10"
    q = [{"ts": (NOW - timedelta(hours=25)).isoformat(), "text": "старое"}, {"ts": "мусор", "text": "x"},
         {"ts": NOW.isoformat(), "text": "свежее"}]
    sent = []
    G.tg_flush(q, sent.append, NOW)
    assert sent == ["свежее"]


def test_flush_never_raises():
    q = [{"nokey": 1}]
    assert G.tg_flush(q, lambda t: 1 / 0, NOW) == 0


def test_network_markers():
    for s in ("ServiceUnavailable: failed", "OSError: [Errno 101] Network is unreachable", "DNS errors resolving host",
              "Connection timed out", "ConnectionError: x", "Connection aborted", "Connection reset by peer"):
        assert G.is_network_error(s), s
    for s in ("ResourceExhausted: quota", "AuthenticationError", "", None):
        assert not G.is_network_error(s), s


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
