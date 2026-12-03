## Аккаунт ProfiMet (7552781705, Profimet Теплицы Польша, EUR)

Чтение: 30.11 12:17, Google Ads API, запросов GAQL: 16. Отбор: с 2026-09-01. Автотегирование (gclid): включено.
Кампаний всего 106: взято 1, отсечено 105 (из них REMOVED 5). Список отсечённых: `C:\Users\infob\AppData\Local\Temp\claude\c77eb020bd0e536e\e279f253-c06d-425c-b36f-19c2a378e1cc\scratchpad\dry1\ProfiMet_отсечённые_кампании.csv`.
Отсечённые кампании на паузе без показов с датой начала за последние 180 дней: dspl_rtg_basket (2026-10-06); pmax01_call_test (2026-10-08); dg_lookalike_test (2026-10-08); dspl_rtg_engage_mid (2026-10-07); search / szklarnia generic (2026-10-09); dg_interest_nodiscover (2026-10-09); yt_warm (2026-11-03); yt_cold (2026-11-13); pmax01_competitors (2026-11-19); dg_test (2026-11-25); dg_lookalike2 (2026-11-25).

### Что прочитано и где найден Roistat

| Уровень | Прочитано объектов | С Roistat в отборе | из них реально включены | вне отбора с Roistat |
|---|---|---|---|---|
| аккаунт | 1 | 0 | 0 | - |
| кампания | 1 | 0 | 0 | не читались |
| группа | 12 | 0 | 0 | не читались |
| ассет | 1247 | 0 | 0 | 0 |
| ключ/критерий | 225 | 0 | 0 | не читались |
| объявление | 20 | 20 | 0 | не читались |
| группа объектов PMax | 0 | 0 | 0 | не читались |
| настройка Smart | 0 | 0 | 0 | не читались |

Поля: аккаунт - tracking_url_template, final_url_suffix; кампания и группа - те же и url_custom_parameters; объявление - те же, final_urls, final_mobile_urls, final_app_urls, url_collections; ключ/критерий - final_urls, final_mobile_urls, суффикс, шаблон, custom parameters; ассет - те же и URL внутри цен, фида страниц, акций, лид-форм, диплинков; PMax - только final_urls, final_mobile_urls (суффикса и шаблона у asset_group в API нет); привязки ассетов своих URL-полей не имеют.

Контроль по факту показов, expanded_landing_page_view.expanded_final_url с 2026-09-01 (клики по строкам отчёта): всего 107230, с utm_source в адресе 77477, с roistat 6309.

| Кампания | Клики | с utm_source | с roistat | с обоими | utm после якоря # | последний день с roistat |
|---|---|---|---|---|---|---|
| Search \| Poliweglan \| Pl [ENABLED] | 5805 | 5388 | 4730 | 4313 | 313 | 2026-11-30 |
| Search \| Brand \| Pl [ENABLED] | 1465 | 1284 | 1023 | 842 | 111 | 2026-11-30 |
| search / szklarnia/tunel (excl. poliweglan) [PAUSED] | 499 | 499 | 499 | 499 | 83 | 2026-11-24 |
| pmax1_test [ENABLED] | 70932 | 51741 | 57 | 57 | 84 | 2026-10-09 |

Контроль по факту показов, landing_page_view.unexpanded_final_url с 2026-09-01 (клики по строкам отчёта): всего 107268, с utm_source в адресе 13927, с roistat 6060.

| Кампания | Клики | с utm_source | с roistat | с обоими | utm после якоря # | последний день с roistat |
|---|---|---|---|---|---|---|
| Search \| Poliweglan \| Pl [ENABLED] | 5814 | 265 | 4551 | 0 | 0 | 2026-11-30 |
| Search \| Brand \| Pl [ENABLED] | 1466 | 136 | 958 | 0 | 0 | 2026-11-30 |
| search / szklarnia/tunel (excl. poliweglan) [PAUSED] | 499 | 0 | 494 | 0 | 0 | 2026-11-24 |
| pmax1_test [ENABLED] | 70947 | 13098 | 57 | 0 | 0 | 2026-10-09 |

### Было -> станет

| Объект | Действие | Было -> Станет | Откуда факт |
|---|---|---|---|
| search / szklarnia/tunel (excl. poliweglan) [PAUSED]: объявление, объектов 20, включены 0 | очистить поле целиком. validate_only: прошло 20, ошибок 0 | final_url_suffix: `roistat=google4_{network}_{adgroupid}_{creative}_{keyword}&roistat_referrer={placement}&roistat_pos={adposition}` -> (пусто) | GAQL ad.final_url_suffix, 30.11 12:17 |

### Что будет действовать после (для очищаемых и меняемых суффиксов, шаблонов, адресов)

| Объект | Суффикс после (уровень: значение) | Шаблон после (уровень: значение) | UTM в адресе после (URL + суффикс) |
|---|---|---|---|
| search / szklarnia/tunel (excl. poliweglan) [PAUSED]: объявление, объектов 20, включены 0 | пусто на всех уровнях | кампания: {lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=s_{campaignid}_{ifsearch:search}{ifcontent:context}&utm_content=rb_cid_{campaignid}_{ifsearch:search}{ifcontent:context}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}&utm_term={keyword} | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) [меток нет] |

### ПОКАЗЫ ПРИ ЗАПИСИ: что уйдёт на проверку

По документации Google (Supported entities) правка URL-полей объявления, ключа и ассета отправляет объект на проверку, и он не показывается до её конца; у аккаунта, кампании и группы показы продолжаются. Сколько длится проверка и так ли это на практике - не проверено. https://developers.google.com/google-ads/api/docs/ads/upgraded-urls/supported-entities

| Кампания | Включённых объявлений | из них меняется | Включённых групп | групп, где меняются ВСЕ включённые |
|---|---|---|---|---|
| (среди включённых объявлений изменений нет) | | | | |

### ГЛАВНЫЙ РИСК: после очистки UTM не останется или utm_campaign неверный

Затронутых планом показываемых единиц 20, из них не в порядке после 20 (ухудшений 0).

| Оценка | Кампания, что показывается | Всего / включено | UTM до | UTM после | Суффикс после |
|---|---|---|---|---|---|
| не в порядке и сейчас, и после (без изменений) | search / szklarnia/tunel (excl. poliweglan) [PAUSED], объявление | 20 / 0 | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) | пусто |

Вариант (новые метки не придуманы, решает пользователь): задать суффикс на уровне кампании по образцу уже действующих в этом аккаунте или поправить его там, где он неверный. Образцы:
- в аккаунте нет ни одного суффикса кампании с тремя utm.

### Суффиксы и шаблоны нижних уровней БЕЗ roistat, действующие вместо верхних (только отчёт, не меняем)

Не найдено: у групп, объявлений, ключей, ассетов и групп PMax в отборе нет действующих (после плана) нижних суффиксов и шаблонов без roistat.

### Требует решения / не правится

Таких объектов нет (редиректов на Roistat, нестандартных шаблонов, custom parameters, неизменяемых объявлений с roistat в отборе не найдено).

### Результат validate_only (Google проверил, ничего не изменено)

| Уровень | Операций (объектов) | Прошли | С ошибкой |
|---|---|---|---|
| объявление | 20 | 20 | 0 |

Ошибок validate_only по операциям плана нет.

Файлы: `C:\Users\infob\AppData\Local\Temp\claude\c77eb020bd0e536e\e279f253-c06d-425c-b36f-19c2a378e1cc\scratchpad\dry1\ProfiMet_объекты.csv`, `C:\Users\infob\AppData\Local\Temp\claude\c77eb020bd0e536e\e279f253-c06d-425c-b36f-19c2a378e1cc\scratchpad\dry1\ProfiMet_UTM_после.csv`, `C:\Users\infob\AppData\Local\Temp\claude\c77eb020bd0e536e\e279f253-c06d-425c-b36f-19c2a378e1cc\scratchpad\dry1\ProfiMet_перекрытия_без_roistat.csv`.
