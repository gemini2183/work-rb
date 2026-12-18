## Аккаунт ProfiMet (7552781705, Profimet Теплицы Польша, EUR)

Чтение: 16.12 14:59, Google Ads API, запросов GAQL: 16. Отбор: с 2026-09-17. Автотегирование (gclid): включено.
Кампаний всего 107: взято 2, отсечено 105 (из них REMOVED 5). Список отсечённых: `D:\GitHub\work-rb\Клиенты\ProfiMet\Работы\2026-12-16_roistat_brand_poliweglan\ProfiMet_отсечённые_кампании.csv`.
Отсечённые кампании на паузе без показов с датой начала за последние 180 дней: pmax01_call_test (2026-10-08); dg_lookalike_test (2026-10-08); dspl_rtg_engage_mid (2026-10-07); search / szklarnia generic (2026-10-09); dg_interest_nodiscover (2026-10-09); yt_warm (2026-11-03); yt_cold (2026-11-13); pmax01_competitors (2026-11-19); dg_test (2026-11-25); dg_lookalike2 (2026-11-25); dg_lookalike3 (2026-11-26); dg_search_intent_test (2026-12-15).

### Что прочитано и где найден Roistat

| Уровень | Прочитано объектов | С Roistat в отборе | из них реально включены | вне отбора с Roistat |
|---|---|---|---|---|
| аккаунт | 1 | 0 | 0 | - |
| кампания | 2 | 0 | 0 | не читались |
| группа | 21 | 0 | 0 | не читались |
| ассет | 1258 | 0 | 0 | 0 |
| ключ/критерий | 373 | 0 | 0 | не читались |
| объявление | 57 | 36 | 21 | не читались |
| группа объектов PMax | 0 | 0 | 0 | не читались |
| настройка Smart | 0 | 0 | 0 | не читались |

Поля: аккаунт - tracking_url_template, final_url_suffix; кампания и группа - те же и url_custom_parameters; объявление - те же, final_urls, final_mobile_urls, final_app_urls, url_collections; ключ/критерий - final_urls, final_mobile_urls, суффикс, шаблон, custom parameters; ассет - те же и URL внутри цен, фида страниц, акций, лид-форм, диплинков; PMax - только final_urls, final_mobile_urls (суффикса и шаблона у asset_group в API нет); привязки ассетов своих URL-полей не имеют.

Контроль по факту показов, expanded_landing_page_view.expanded_final_url с 2026-09-17 (клики по строкам отчёта): всего 105200, с utm_source в адресе 83574, с roistat 5429.

| Кампания | Клики | с utm_source | с roistat | с обоими | utm после якоря # | последний день с roistat |
|---|---|---|---|---|---|---|
| Search \| Poliweglan \| Pl [ENABLED] | 5447 | 4680 | 4094 | 3327 | 271 | 2026-12-16 |
| Search \| Brand \| Pl [ENABLED] | 1683 | 1314 | 1093 | 724 | 105 | 2026-12-16 |
| search / szklarnia/tunel (excl. poliweglan) [PAUSED] | 237 | 237 | 192 | 192 | 32 | 2026-11-24 |
| pmax1_test [ENABLED] | 66550 | 58368 | 50 | 50 | 77 | 2026-10-09 |

Контроль по факту показов, landing_page_view.unexpanded_final_url с 2026-09-17 (клики по строкам отчёта): всего 105268, с utm_source в адресе 25884, с roistat 5152.

| Кампания | Клики | с utm_source | с roistat | с обоими | utm после якоря # | последний день с roistat |
|---|---|---|---|---|---|---|
| Search \| Poliweglan \| Pl [ENABLED] | 5457 | 532 | 3895 | 0 | 0 | 2026-12-16 |
| Search \| Brand \| Pl [ENABLED] | 1686 | 276 | 1020 | 0 | 0 | 2026-12-16 |
| search / szklarnia/tunel (excl. poliweglan) [PAUSED] | 237 | 0 | 187 | 0 | 0 | 2026-11-24 |
| pmax1_test [ENABLED] | 66584 | 24557 | 50 | 0 | 0 | 2026-10-09 |

### Было -> станет

| Объект | Действие | Было -> Станет | Откуда факт |
|---|---|---|---|
| Search \| Brand \| Pl [ENABLED]: объявление, объектов 9, включены 6 | очистить поле целиком. тот же объект объявления есть в кампании вне отбора: Search \| Brand \| Pl Макс клики и Макс конв [PAUSED, начата 2025-11-19]. validate_only: прошло 9, ошибок 0 | final_url_suffix: `roistat=google4_{network}_{adgroupid}_{creative}_{keyword}&roistat_referrer={placement}&roistat_pos={adposition}` -> (пусто) | GAQL ad.final_url_suffix, 16.12 14:59 |
| Search \| Poliweglan \| Pl [ENABLED]: объявление, объектов 27, включены 15 | очистить поле целиком. тот же объект объявления есть в кампании вне отбора: Search \| Poliweglan \| Pl  Экспериментальная группа 116 [PAUSED, начата 2025-02-10]; тот же объект объявления есть в кампании вне отбора: Search \| Poliweglan \| Pl Макс клики и Макс конв2 [PAUSED, начата 2025-11-19]. validate_only: прошло 27, ошибок 0 | final_url_suffix: `roistat=google4_{network}_{adgroupid}_{creative}_{keyword}&roistat_referrer={placement}&roistat_pos={adposition}` -> (пусто) | GAQL ad.final_url_suffix, 16.12 14:59 |

### Что будет действовать после (для очищаемых и меняемых суффиксов, шаблонов, адресов)

| Объект | Суффикс после (уровень: значение) | Шаблон после (уровень: значение) | UTM в адресе после (URL + суффикс) |
|---|---|---|---|
| Search \| Brand \| Pl [ENABLED]: объявление, объектов 9, включены 6 | кампания: utm_source=google&utm_medium=cpc&utm_campaign=s_{campaignid}_{ifsearch:search}{ifcontent:context}&utm_content=rb_cid_{campaignid}_{ifsearch:search}{ifcontent:context}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}&utm_term={keyword} | пусто на всех уровнях | в порядке [utm_source=google utm_medium=cpc utm_campaign=s_{campaignid}_{ifsearch:search}{ifcontent:context}] |
| Search \| Poliweglan \| Pl [ENABLED]: объявление, объектов 27, включены 15 | кампания: utm_source=google&utm_medium=cpc&utm_campaign=s_{campaignid}_{ifsearch:search}{ifcontent:context}&utm_content=rb_cid_{campaignid}_{ifsearch:search}{ifcontent:context}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}&utm_term={keyword} | пусто на всех уровнях | в порядке [utm_source=google utm_medium=cpc utm_campaign=s_{campaignid}_{ifsearch:search}{ifcontent:context}] |

### ПОКАЗЫ ПРИ ЗАПИСИ: что уйдёт на проверку

По документации Google (Supported entities) правка URL-полей объявления, ключа и ассета отправляет объект на проверку, и он не показывается до её конца; у аккаунта, кампании и группы показы продолжаются. Сколько длится проверка и так ли это на практике - не проверено. https://developers.google.com/google-ads/api/docs/ads/upgraded-urls/supported-entities

| Кампания | Включённых объявлений | из них меняется | Включённых групп | групп, где меняются ВСЕ включённые |
|---|---|---|---|---|
| Search \| Brand \| Pl | 9 | 6 | 3 | 0 |
| Search \| Poliweglan \| Pl | 27 | 15 | 11 | 0 |

### ГЛАВНЫЙ РИСК: после очистки UTM не останется или utm_campaign неверный

Не найдено. Проверено показываемых единиц, затронутых планом: 36 (включённых 21); у всех есть utm_source, utm_medium, utm_campaign и utm_campaign не расходится с суффиксом кампании.

### Суффиксы и шаблоны нижних уровней БЕЗ roistat, действующие вместо верхних (только отчёт, не меняем)

Не найдено: у групп, объявлений, ключей, ассетов и групп PMax в отборе нет действующих (после плана) нижних суффиксов и шаблонов без roistat.

### Требует решения / не правится

Таких объектов нет (редиректов на Roistat, нестандартных шаблонов, custom parameters, неизменяемых объявлений с roistat в отборе не найдено).

### Результат validate_only (Google проверил, ничего не изменено)

| Уровень | Операций (объектов) | Прошли | С ошибкой |
|---|---|---|---|
| объявление | 36 | 36 | 0 |

Ошибок validate_only по операциям плана нет.

Файлы: `D:\GitHub\work-rb\Клиенты\ProfiMet\Работы\2026-12-16_roistat_brand_poliweglan\ProfiMet_объекты.csv`, `D:\GitHub\work-rb\Клиенты\ProfiMet\Работы\2026-12-16_roistat_brand_poliweglan\ProfiMet_UTM_после.csv`, `D:\GitHub\work-rb\Клиенты\ProfiMet\Работы\2026-12-16_roistat_brand_poliweglan\ProfiMet_перекрытия_без_roistat.csv`.
