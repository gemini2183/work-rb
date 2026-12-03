---
status: скрипт написан, проверен без записи; --execute не запускался; на боевой задаче не проверен
updated: 2026-12-03
---

# 50. Скрипт: формы сайта → Google Ads по gclid

Путь: `D:\GitHub\work-rb\Скрипты\gads_offline_forms_gclid.py`. Режимы: `--upload`, `--create-action`, `--status`; запись только `--execute` с одним из первых двух. Цифры, «было → станет», команды, откат и допущения - в `D:\GitHub\work-rb\Клиенты\ProfiMet\Работы\2026-12-03_цель_poliweglan\30_формы_gclid.md`.

Образец и импорт: `gads_offline_unique_calls.py`, `offline_streams.py`, `forms_funnel_reconcile.py`, `leads_standard.py`. Эти файлы и `run_offline_calls.ps1` я не менял.

## Проверки (03.12, из `D:\GitHub\work-rb\Скрипты`)

| Команда | Результат |
|---|---|
| `python -m py_compile gads_offline_forms_gclid.py`, `--help` | прошли |
| `--upload --days 90 --window-days 60 --format-check-action-id 7832373577` (15:09) | exit 0; реальных заявок 107, с gclid 40, к отправке 31; validateOnly принял 31 |
| `--create-action` (15:08) | validate_only пройден, CONTACT |
| `--create-action --category SUBMIT_LEAD_FORM`; `--action-name form_submit_gtm`; чужой `--customer-id` | отказ, отказ, СТОП |
| `--status` | реестр форм: 0 строк |
| независимый пересчёт своим кодом | 32 до проверки клика, минус 1 ненайденный = 31 |
| поиск номеров телефонов в выводе (регулярное выражение) | 0 совпадений |
| реестр звонков до и после | md5 81880359c099ded99b3827fa128258c6, не изменён; реестр форм не создан |

## Не проверено

`--execute`; validateOnly по самому действию форм (его нет); обработка событий Google; ежедневный запуск звонков с непустым реестром форм; другие клиенты. Полный список - раздел 10 файла 30.

## Обновлено

`D:\GitHub\work-rb\Скрипты\README.md` (новый раздел), `D:\GitHub\work-rb\База_знаний\Агенты\Каталог_операций.md` (одна новая строка). Карточки области Google Ads в `База_знаний\Агенты\Зоны` нет (есть `GTM.md`, `Вики.md`) - не создавал.
