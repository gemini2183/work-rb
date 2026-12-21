#!/usr/bin/env python
# coding: utf-8
"""
transcribe_video.py - локальная транскрибация видео/аудио (faster-whisper).

Зачем: получить текст с таймкодами и слова с таймкодами для нарезки роликов
(интервью, отзывы, показания). Без привязки к клиенту или кампании.

Что делает (режим: только чтение исходника, во внешние системы не пишет):
  на каждый файл создаёт рядом (или в --out-dir)
    <имя>.transcript.txt  - сегменты: [мм:сс-мм:сс] текст
    <имя>.words.json      - {"file","language","duration","segments":[{"s","e","t","words":[{"w","s","e"}]}]}
  в консоль - краткая сводка (язык, длительность, число сегментов, устройство, время).
Исходные файлы не меняются и не удаляются; существующие выходы без --overwrite
пропускаются.

Параметры:
  --input     файл или папка (mp4, mov, mkv, m4a, wav; папка - без подпапок, --recursive для них)
  --language  auto (по умолчанию) или код: en, pl, ru, uk ...
  --model     tiny/base/small/medium (по умолчанию)/large-v3
  --device    auto (cuda, если загрузится, иначе cpu int8) | cuda | cpu
  --out-dir   каталог выхода (по умолчанию рядом с исходником)
  --overwrite перезаписать уже готовые выходы

Если CUDA не загрузилась (нет cublas/cudnn), печатает причину и идёт на cpu int8.

Пример:
  PYTHONUTF8=1 python transcribe_video.py --input "D:\\video\\interview.mp4" --language en
  PYTHONUTF8=1 python transcribe_video.py --input D:\\video --out-dir D:\\video\\_tr

Для звонков Ringostat - отдельный скрипт ringostat_call_transcripts.py.
Дата: 2026-12-21.
"""
import argparse
import json
import sys
import time
from pathlib import Path

EXTS = {".mp4", ".mov", ".mkv", ".m4a", ".wav"}


def mmss(t):
    t = int(t)
    return f"{t // 60:02d}:{t % 60:02d}"


def collect(inp, recursive):
    p = Path(inp)
    if p.is_file():
        return [p]
    if p.is_dir():
        it = p.rglob("*") if recursive else p.glob("*")
        return sorted(f for f in it if f.is_file() and f.suffix.lower() in EXTS)
    return []


def load_model(name, device):
    """Возвращает (model, device_label). cuda -> при ошибке cpu int8."""
    from faster_whisper import WhisperModel
    if device in ("auto", "cuda"):
        try:
            m = WhisperModel(name, device="cuda", compute_type="float16")
            # ошибки cublas/cudnn часто всплывают только при первом прогоне
            import numpy as np
            list(m.transcribe(np.zeros(16000, dtype="float32"))[0])
            return m, "cuda float16"
        except Exception as e:
            print(f"[cuda не загрузилась, иду на cpu int8] {type(e).__name__}: {str(e)[:160]}")
            if device == "cuda":
                print("(--device cuda запрошен явно, но запасной вариант cpu всё равно используется)")
    return WhisperModel(name, device="cpu", compute_type="int8"), "cpu int8"


def main():
    ap = argparse.ArgumentParser(description="Локальная транскрибация видео/аудио (faster-whisper)")
    ap.add_argument("--input", required=True, help="файл или папка (mp4/mov/mkv/m4a/wav)")
    ap.add_argument("--language", default="auto", help="auto или код языка (en, pl, ru ...)")
    ap.add_argument("--model", default="medium")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    ap.add_argument("--out-dir", default=None, help="по умолчанию рядом с исходником")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--recursive", action="store_true", help="для папки: с подпапками")
    a = ap.parse_args()

    files = collect(a.input, a.recursive)
    if not files:
        print(f"Нет подходящих файлов по пути: {a.input}")
        return 1
    out_dir = Path(a.out_dir) if a.out_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)

    todo = []
    for f in files:
        d = out_dir or f.parent
        txt, js = d / f"{f.stem}.transcript.txt", d / f"{f.stem}.words.json"
        if (txt.exists() or js.exists()) and not a.overwrite:
            print(f"[пропуск, выход уже есть; --overwrite чтобы заменить] {f.name}")
            continue
        todo.append((f, txt, js))
    if not todo:
        return 0

    model, dev = load_model(a.model, a.device)
    print(f"Модель {a.model}, устройство {dev}, файлов {len(todo)}")
    lang = None if a.language == "auto" else a.language

    for f, txt, js in todo:
        t0 = time.time()
        segs, info = model.transcribe(str(f), language=lang, word_timestamps=True,
                                      vad_filter=False, beam_size=5)
        out = []
        for s in segs:
            out.append({"s": s.start, "e": s.end, "t": s.text.strip(),
                        "words": [{"w": w.word, "s": w.start, "e": w.end} for w in (s.words or [])]})
        txt.write_text("\n".join(f"[{mmss(x['s'])}-{mmss(x['e'])}] {x['t']}" for x in out) + "\n",
                       encoding="utf-8")
        js.write_text(json.dumps({"file": f.name, "language": info.language, "duration": info.duration,
                                  "segments": out}, ensure_ascii=False), encoding="utf-8")
        print(f"{f.name}: язык {info.language} (p={info.language_probability:.2f}), "
              f"длительность {mmss(info.duration)}, сегментов {len(out)}, "
              f"{dev}, {time.time() - t0:.0f} с -> {txt.name}, {js.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
