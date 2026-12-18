Событие `situation_select` в живой версии 17 не ловится ни одним тегом GA4; план: 1 переменная + 1 триггер + 1 GA4-тег в новой рабочей области, без публикации, ничего не применено.

# GTM: план отслеживания situation_select (копия Car)

- Кто: gtm-checker (режим чтения и план; записи не делал).
- Дата: 2026-12-18.
- Клиент: Andverpersonalinjury (Landver). Аккаунт GTM 6353362488, контейнер GTM-KVLHDKJJ (числовой 261134482), живая версия 17 («topic pages: триггер формы + ldv-moto-form (Motorcycle)», по выводу gtm_apply_plan и gtm_read_container, 18.12).
- GA4: ресурс 549802233, поток G-JPLC4Q41PS.
- Страница: https://landverpersonalinjury.tilda.ws/page456397803.html (копия Car, блок 02 «ситуации»). Canonical копии указывает на живую `california-car-accident-lawyer`; код на живой не проверял.
- Файл плана (черновик, не применён): `D:\GitHub\work-rb\Клиенты\Andverpersonalinjury\Работы\2026-12-08_страница_Car\файлы\gtm_plan_situation_select_2026-12-18.json`.

## Резюме
- Страница пушит `situation_select` с полем `situation` (значение = `data-situation` карточки). Проверено по коду HTML и по браузерному клику на «offer» (18.12, 12:17).
- Значения: offer, insurer, need_lawyer, case_worth, have_case, other, и no_injury (кнопка «нет»). В задании не было no_injury; добавлено по коду.
- GA4 не получает событие: в списке событий, которые ушли бы с текущим контейнером (40 записей), `situation_select` нет.
- Существующий образец: тег 62 «GA4 - lead_form_start» (gaawe, триггер 53 customEvent по `ldv_form_start`), без параметров события, согласие notSet.
- План: новая переменная `dlv situation` (dataLayer `situation`), новый триггер `ldv event situation_select`, новый тег `GA4 - situation_select` (gaawe, G-JPLC4Q41PS, параметр `situation` = `{{dlv situation}}`).
- Проверка плана `gtm_apply_plan.py` без --execute: «Проверка пройдена», живая версия 17, новых тегов 1, правок 0.
- Шаг после публикации: регистрация `situation` как пользовательского измерения GA4. Скрипта чтения нет (Пробел), запись не запускалась.
- Записи в GTM, GA4 и Tilda не делались; форма не отправлялась.

## Что проверено (команды, 18.12)
1. Скачивание HTML копии: `curl` → HTTP 200, 194 634 байт. Файл: `D:\GitHub\work-rb\Клиенты\Andverpersonalinjury\Работы\2026-12-08_страница_Car\файлы\copy_page456397803_2026-12-18.html`.
2. Поиск в HTML (чтение своего скачанного файла): `situation_select` в строках 520 (клик по карточке, `{event:'situation_select', situation: current}`) и 532 (кнопка «нет», `situation:'no_injury'`). Значения `data-situation` в строке 426: offer, insurer, need_lawyer, case_worth, have_case, other. Функция `setSit` (строки 432–437) пишет значение в скрытое поле `input[name="situation"]` формы, если форма открыта.
3. `page_tracking_check.py --url https://landverpersonalinjury.tilda.ws/page456397803.html --client-folder Andverpersonalinjury --click '.lv-card[data-situation="offer"] .lv-card-btn' --no-mobile` (12:17, только чтение, пиксели заблокированы, формы не отправлялись). Результат: после клика в dataLayer есть `situation_select`; события GA4 с текущим контейнером: `situation_select` отсутствует (список из 40 событий); `ldv_form_start` тоже без GA4-имени. Отчёт: `D:\GitHub\work-rb\Клиенты\Andverpersonalinjury\Статистика\page_tracking_check_landverpersonalinjury_tilda_ws_page456397803.html_2026-12-18.md`. Значение параметра `situation` скрипт не печатает; подтверждено только по коду.
4. `gtm_read_container.py --account 6353362488 --container 261134482 --find lead_form_start` (живая 17): тег 62 «GA4 - lead_form_start», тип gaawe, paused не задан, `eventName` = `lead_form_start`, `measurementIdOverride` = G-JPLC4Q41PS, `eventSettingsTable` = None, `sendEcommerceData` = false, `consentStatus` = notSet; триггер 53 «ldv event form_start» (customEvent, `{{_event}}` equals `ldv_form_start`).
5. `gtm_apply_plan.py --plan …gtm_plan_situation_select_2026-12-18.json --log-file …files\gtm_apply_plan_check_2026-12-18.log` (БЕЗ --execute, без --publish): «Живая версия до: 17, тегов 35, триггеров 26; План: переменных 1, триггеров 1, новых тегов 1, правок тегов 0; + тег GA4 - situation_select <- ['ldv event situation_select']; Проверка пройдена. Ничего не изменено.»
6. Из 12_gtm.md (18.12, gtm-checker, `--summary` на v17: 35 тегов, 26 триггеров; `--find situation` дал только тег 34). Не перезапускал в этой сессии.
- Объекты, которые ловят situation_select сейчас: 0 из 35 тегов и 0 из 26 триггеров (по 12_gtm.md и выводу п. 3). Сколько элементов на странице ловит клик: 1 карточка (offer) проверена браузером; остальные 5 значений и «нет» проверены только по коду.
- Формы: на копии 3 формы (form6683338903, form6972466303, form6683339103), во всех скрытое поле `situation` (page_tracking_check 18.12). Заявка не отправлялась.

## Образец и структура плана
| Объект | Тип | Значение | Источник |
|---|---|---|---|
| Тег 62 «GA4 - lead_form_start» | gaawe, без параметров | eventName lead_form_start, G-JPLC4Q41PS, consent notSet | gtm_read_container --find lead_form_start, 18.12 |
| Триггер 53 «ldv event form_start» | customEvent | `{{_event}}` equals ldv_form_start | там же |
| Образец полного плана с GA4-тегом и параметрами | JSON | `Клиенты\Andverpersonalinjury\Трекинг\gtm_plan_car_2026-10-24.json` (формат: tags/triggers/variables, eventSettingsTable через `list`/`map`) | чтение файла 18.12 |

## План (Объект | Действие | Было → Станет | Откуда факт)
| Объект | Действие | Было → Станет | Откуда факт |
|---|---|---|---|
| Переменная `dlv situation` (тип v, dataLayer `situation`) | создать в новой рабочей области | нет → есть | код HTML строки 520, 532; план, проверка gtm_apply_plan |
| Триггер `ldv event situation_select` (customEvent, `{{_event}}` equals situation_select) | создать | нет → есть | код HTML строка 520; `--find situation` (12_gtm.md) |
| Тег `GA4 - situation_select` (gaawe, eventName situation_select, measurementIdOverride G-JPLC4Q41PS, eventSettingsTable: situation = `{{dlv situation}}`, триггер выше) | создать | нет → есть | образец тег 62; план |
| Тег 62, триггер 53 и все остальные объекты | не менять | — | решение задания: старые объекты не править |
| Рабочая область `situation-select-2026-12-18` от версии 17 | создать (при «да», через gtm_apply_plan --execute) | версия 17 → новая версия, не опубликована | gtm_apply_plan «Живая версия до: 17» |
| Публикация | не делать | живая 17 → 17 | задание: версия без публикации |

Сам план: `D:\GitHub\work-rb\Клиенты\Andverpersonalinjury\Работы\2026-12-08_страница_Car\файлы\gtm_plan_situation_select_2026-12-18.json`.

## Допущения (проверить)
1. Имена `dlv situation`, `ldv event situation_select`, `GA4 - situation_select` свободны. Проверка показала только тег (вывод `gtm_apply_plan` без --execute не перечисляет переменную и триггер); конфликт имён не проверен.
2. Триггер без условия по адресу, как у триггера 53: событие пушит только код копии. Живая страница `california-car-accident-lawyer` может иметь другой код (не проверено).
3. Согласие: как у тега 62 (consentStatus notSet, в плане не задано). Что делает Consent Mode на странице, не проверено.
4. Значение `no_injury` (кнопка «нет») попадёт в `situation`; если не нужно, фильтр в триггере (отдельное решение).
5. Повторный клик по карточке без закрытия не пушит (строка 514 `if (wasOpen) return`), но закрыть и открыть снова пушит ещё раз: в GA4 будут повторы. Не проверено в браузере с несколькими кликами.
6. Параметр `situation` не зарегистрирован как пользовательское измерение GA4: в отчётах он виден только после регистрации (см. «шаг после публикации»). Ретроактивно не появится (общее знание, на нашем ресурсе не проверено).

## Как проверить после применения (план, не выполнено)
1. До публикации: `gtm_test_version.py` на версию N (новая) с кликом по карточке offer на копии; флаги уточнить по `--help` (карточка GTM: `--click-at`, `--watch-event`; Каталог: `--click --eval`). Ожидание: событие `situation_select` с `situation=offer` у новой версии, у версии 17 нет GA4-события. Запускать только после «да».
2. После публикации (отдельное «да»): GA4 DebugView или Realtime на G-JPLC4Q41PS, клик по карточке, ищем событие `situation_select` и параметр `situation`. В карточке GTM чтения Realtime нет; `ga4_realtime_events.py` есть в `Скрипты\`, в карточку не входит, не запускал.
3. Клик по карточке на копии в тестовом профиле даёт 1 событие на карточку.

## Шаг после публикации: регистрация измерения GA4
- Что: пользовательское измерение события, параметр `situation`, название «Situation» (или по согласованию).
- Скрипт: `Скрипты\ga4_custom_definitions.py --property 549802233 --dim situation "Situation"` (без --execute только печатает; с --execute пишет через Admin API; ключ GA4_KEY_FILE или ключ `ga4-analytics`, роль Редактор). Не запускал: это запись в GA4.
- Нужен доступ GA4 Admin для ключа: для записи роль «Редактор», у сервисного ключа её проверить нельзя без запуска (чтение списка измерений скриптом не сделано, см. Пробел).

## Откат
- До публикации: ничего не публиковать, рабочая область не влияет на живую версию 17. Если создана и не нужна: удалить объекты следующей версией через `gtm_delete_tag.py` (отдельное «да»).
- После публикации: опубликовать версию 17 (`gtm_publish_version.py --version 17 --execute`, только по явному «опубликуй 17»).
- GA4: измерение «Situation» не удаляется автоматически; отключение через интерфейс GA4 (ручное действие).

## Пробел
1. Чтение пользовательских измерений и показателей GA4 (ресурс 549802233): в карточке `База_знаний\Агенты\Зоны\GTM.md` и в `Каталоге_операций` такого скрипта нет. `ga4_custom_definitions.py` только для записи (по умолчанию печатает, но относится к записи по карточке и каталогу; не запускал). Вход: property id; выход: список измерений с parameterName; режим чтения.
2. Безопасный генератор минимального плана на общем контейнере: `gtm_landing_plan.py` по README (`Скрипты\README.md`, строка 1811) перезаписывает списки блоков, места звонка и FAQ общего контейнера, поэтому для одного нового события не применяю. План собран вручную по образцу `gtm_plan_car_2026-10-24.json`.
3. Список переменных контейнера (проверка конфликта имён): в карточке `--summary` выводит теги и триггеры, переменные не выводит.

## Не проверено
- Срабатывание на живой странице `california-car-accident-lawyer` (только копия).
- Значение `situation` в dataLayer в браузере: скрипт не печатает параметры, подтверждено по коду.
- Остальные 5 карточек и кнопка «нет» в браузере (проверены по коду).
- Конфликт имён переменной и триггера в контейнере.
- Consent Mode и согласие на странице.
- Реальная отправка формы и приход `situation` в скрытое поле заявки (тестовая заявка только по «да», Задачи, 📅 2026-12-23).
- Живая GA4-проверка: в этой сессии не делалась (нет записи в GA4, нет чтения Realtime в карточке).
- Для форм: имя события `submit_<id>` выведено по правилу Tilda; живой заявки не было; в этом плане форм нет.

## Расхождения и ошибки по ходу
- Задание перечисляло 6 значений ситуации (offer, insurer, need_lawyer, case_worth, have_case, other); код дополнительно пушит `no_injury` (кнопка «нет», строка 532). Учтено в плане.
- Задание: «параметр ситуации — `situation`»; в коде значение из `data-situation`, поле dataLayer тоже `situation`. Расхождения нет.
- `gtm_apply_plan --execute` не запускался; проверка без --execute прошла, но в её выводе не видно конфликтов по переменным и триггерам (см. допущение 1).
- Ошибок инструментов по существу не было. Один `Bash` с `grep` по файлу `Инфраструктура.md` заблокирован хуком (вне поля чтения агента); повторно не запускал, данные не нужны.

## Заметил по ходу
- Паспорт (строка 45) и 12_gtm.md (18.12) уже фиксируют: `ldv_form_start` в GA4 уходит как `lead_form_start`; в плане для `situation` это не меняю.
- На копии у всех 3 форм скрытое `phone` и `situation`: `phone` назначение не проверено (Паспорт, 18.12).

## Что нужно от пользователя
- «да» на запись плана (gtm-executor: `gtm_apply_plan.py --execute` по файлу `…файлы\gtm_plan_situation_select_2026-12-18.json`, новая рабочая область от версии 17, без публикации). Это запись в GTM, по правилам без «да» не делаю.
- Решение по умолчанию: включать `no_injury` в параметр `situation` (по плану да). Если нет, фильтр в триггере.
- Регистрация измерения GA4 `situation` (`ga4_custom_definitions.py --execute`): отдельное «да» после публикации.

Файлы:
- Этот файл: `D:\GitHub\work-rb\Клиенты\Andverpersonalinjury\Работы\2026-12-08_страница_Car\12_gtm_план_situation_select.md`
- План JSON: `D:\GitHub\work-rb\Клиенты\Andverpersonalinjury\Работы\2026-12-08_страница_Car\файлы\gtm_plan_situation_select_2026-12-18.json`
- Лог проверки: `D:\GitHub\work-rb\Клиенты\Andverpersonalinjury\Работы\2026-12-08_страница_Car\файлы\gtm_apply_plan_check_2026-12-18.log`
- HTML копии: `D:\GitHub\work-rb\Клиенты\Andverpersonalinjury\Работы\2026-12-08_страница_Car\файлы\copy_page456397803_2026-12-18.html`
- Отчёт page_tracking_check: `D:\GitHub\work-rb\Клиенты\Andverpersonalinjury\Статистика\page_tracking_check_landverpersonalinjury_tilda_ws_page456397803.html_2026-12-18.md`
