---
name: П-111
description: Выгрузка офлайн-звонков ProfiMet 21.12 10:30 упала (код 1): Supabase profimet_visits HTTP 500, 57014 statement timeout; повторное чтение через час быстрое, причина не установлена. До этого 19.12 и 20.12 падала с ModuleNotFoundError 'sources'
status: открыта
updated: 2026-12-21
---

# П-111. Сбой выгрузки звонков ProfiMet 21.12 (таймаут Supabase) и 19-20.12 (`sources`)

## Симптом (дословно)
- `Скрипты/logs/offline_calls_ProfiMet.log`, запуск 21.12 10:30:01 (`gads_offline_unique_calls.py --customer-id 7552781705 --client-folder ProfiMet --upload --days 90 --unique-rule window --window-days 60 --recover visits --repeat-fallback --execute`): прочитано 10 877 звонков Ringostat, затем `Supabase, таблица profimet_visits: HTTP 500 {"code":"57014","details":null,"hint":null,"message":"canceling statement due to statement timeout"}`, `exit 1` в 10:30:51. Задача Windows «Offline Calls Upload ProfiMet»: Ready, LastTaskResult 1.
- 19.12 12:21 и 20.12 13:26: `ModuleNotFoundError: No module named 'sources'` (`gads_spend_guard_cpa.py:291`, `from sources import ringostat`, вызов из `client_context`, `gads_offline_unique_calls.py:196`), `exit 1`.
- Запуски с 03.12 по 18.12 - `exit 0`. Таймаут за весь лог один.

## Что известно
- До записи в Google Ads запуск 21.12 не дошёл; пачка не отправлена. Окно выгрузки 90 дней, так что неотправленные звонки уйдут при следующем успешном запуске (вывод из логики окна, не проверен прогоном).
- Замер 21.12 (чтение тем же кодом `sb_rows`, фильтр `created_at >= 2026-06-23`): в `profimet_visits` 37 782 строки; страницы по 1000 строк отдаются за 0,4-1,6 с, смещения 0, 5000, 10000, 20000 без ошибок. Таймаут не воспроизведён.
- Чтение идёт страницами `Range` со смещением и `order=created_at.asc,id.asc` (`sb_rows`, `gads_offline_unique_calls.py:279-295`).
- Имя `sources` занято пакетом проекта мониторинга `E:\PythonProjects\RedBird\monitoring scripts\monitoring` и модулем `campaign_analyzer/sources.py` (комментарий в `gads_spend_guard_cpa.py:529`).

## Что НЕ установлено
- Почему был таймаут: пик нагрузки Supabase в 10:30 или нет индекса по `created_at`/`id` для сортировки со смещением - обе версии не проверены (схема таблицы не читалась).
- Почему 19-20.12 падал импорт `sources` и почему 21.12 прошёл эту точку; связь с коммитом 18.12 `550c224b` не проверялась.

## Как проверить
- Запуск без `--execute` (только проверка), убедиться, что чтение `profimet_visits` проходит; смотреть плановый запуск 22.12 10:30 в `offline_calls_ProfiMet.log` и `Get-ScheduledTaskInfo`.
- Индексы: в панели Supabase SQL `select indexname, indexdef from pg_indexes where tablename = 'profimet_visits'`.

## Обход
- Повторный запуск с `--execute` - только по «да» пользователя (запись в Google Ads). Если таймаут повторится - предложить постраничное чтение по `id` (keyset) вместо смещения; правка скрипта через `script-builder`.
