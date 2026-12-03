---
status: обходится
updated: 2026-11-25
---

# П-056: `gads_dg_yt_builder.py` создаёт группу ENABLED и не читает `geo_mode`

**Симптом:** сборщик видео-Demand Gen (`gads_dg_yt_builder.py`) создаёт группу со статусом ENABLED (жёстко в коде), хотя кампания создаётся на паузе. Ключ `geo_mode` в конфиге не читается: гео PRESENCE_OR_INTEREST задано в коде. Найдено при создании `general_demand_gen / lal25_a` 25.11.

**Что известно:** в README сборщика и в `10_данные.md` ожидание «группа на паузе» не совпадает с кодом. Вариант, который работает: сразу после создания поставить группу на паузу скриптом `gads_adgroup_plan.py` с ключом `pause_groups` (25.11, шаг 2: ENABLED → PAUSED, чтение обратно PAUSED).

**Что НЕ установлено:** поведение сборщика при другом значении `geo_mode` не проверял. Проверки validate_only для группы на паузе нет (группа не существовала до записи).

**Обход:** `python gads_adgroup_plan.py --customer-id 8826134558 --client-folder EkspertAgro --plan <JSON с "pause_groups"> --execute` сразу после `gads_dg_yt_builder.py`. Сначала без `--execute`.

**Найдено:** 25.11.2026, `D:\GitHub\work-rb\Клиенты\EkspertAgro\Работы\2026-11-25_DG_lal25_yt_и_без_yt\30_план.md`, «Пробелы», п. 4; `40_запись.md`, шаг 2.

**Использовано:** —
