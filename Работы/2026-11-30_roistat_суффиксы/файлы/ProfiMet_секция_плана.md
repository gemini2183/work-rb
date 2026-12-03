## Аккаунт ProfiMet (7552781705, Profimet Теплицы Польша, EUR)

Чтение: 30.11 11:59, Google Ads API, запросов GAQL: 16. Отбор: с 2026-09-01. Автотегирование (gclid): включено.
Кампаний всего 106: взято 21, отсечено 85 (из них REMOVED 5). Список отсечённых: `D:\GitHub\work-rb\Работы\2026-11-30_roistat_суффиксы\файлы\ProfiMet_отсечённые_кампании.csv`.

### Что прочитано и где найден Roistat

| Уровень | Прочитано объектов | С Roistat в отборе | из них реально включены | вне отбора с Roistat |
|---|---|---|---|---|
| аккаунт | 1 | 0 | 0 | - |
| кампания | 21 | 0 | 0 | не читались |
| группа | 63 | 0 | 0 | не читались |
| ассет | 1247 | 0 | 0 | 0 |
| ключ/критерий | 1090 | 0 | 0 | не читались |
| объявление | 126 | 57 | 23 | не читались |
| группа объектов PMax | 27 | 0 | 0 | не читались |
| настройка Smart | 0 | 0 | 0 | не читались |

Поля: аккаунт - tracking_url_template, final_url_suffix; кампания и группа - те же и url_custom_parameters; объявление - те же, final_urls, final_mobile_urls, final_app_urls, url_collections; ключ/критерий - final_urls, final_mobile_urls, суффикс, шаблон, custom parameters; ассет - те же и URL внутри цен, фида страниц, акций, лид-форм, диплинков; PMax - только final_urls, final_mobile_urls (суффикса и шаблона у asset_group в API нет); привязки ассетов своих URL-полей не имеют.

Контроль по факту показов, expanded_landing_page_view.expanded_final_url с 2026-09-01 (клики по строкам отчёта): всего 107202, с utm_source в адресе 77454, с roistat 6308.

| Кампания | Клики | с utm_source | с roistat | с обоими | utm после якоря # | последний день с roistat |
|---|---|---|---|---|---|---|
| Search \| Poliweglan \| Pl [ENABLED] | 5803 | 5387 | 4729 | 4313 | 313 | 2026-11-30 |
| Search \| Brand \| Pl [ENABLED] | 1464 | 1283 | 1023 | 842 | 111 | 2026-11-30 |
| search / szklarnia/tunel (excl. poliweglan) [PAUSED] | 499 | 499 | 499 | 499 | 83 | 2026-11-24 |
| pmax1_test [ENABLED] | 70912 | 51721 | 57 | 57 | 84 | 2026-10-09 |
| search / montaz [ENABLED] | 110 | 110 | 0 | 0 | 0 | - |
| dg_lookalike25 [ENABLED] | 2596 | 0 | 0 | 0 | 0 | - |
| dg_lookalike3 [ENABLED] | 212 | 0 | 0 | 0 | 0 | - |

Контроль по факту показов, landing_page_view.unexpanded_final_url с 2026-09-01 (клики по строкам отчёта): всего 107246, с utm_source в адресе 13910, с roistat 6059.

| Кампания | Клики | с utm_source | с roistat | с обоими | utm после якоря # | последний день с roistat |
|---|---|---|---|---|---|---|
| Search \| Poliweglan \| Pl [ENABLED] | 5812 | 264 | 4550 | 0 | 0 | 2026-11-30 |
| Search \| Brand \| Pl [ENABLED] | 1465 | 135 | 958 | 0 | 0 | 2026-11-30 |
| search / szklarnia/tunel (excl. poliweglan) [PAUSED] | 499 | 0 | 494 | 0 | 0 | 2026-11-24 |
| pmax1_test [ENABLED] | 70932 | 13083 | 57 | 0 | 0 | 2026-10-09 |

### Было -> станет

| Объект | Действие | Было -> Станет | Откуда факт |
|---|---|---|---|
| Search \| Brand \| Pl [ENABLED]: объявление, объектов 9, включены 6 | очистить поле целиком. тот же объект объявления есть в кампании вне отбора: Search \| Brand \| Pl Макс клики и Макс конв [PAUSED, начата 2025-11-19]. validate_only: прошло 9, ошибок 0 | final_url_suffix: `roistat=google4_{network}_{adgroupid}_{creative}_{keyword}&roistat_referrer={placement}&roistat_pos={adposition}` -> (пусто) | GAQL ad.final_url_suffix, 30.11 11:59 |
| Search \| Poliweglan \| Pl [ENABLED]: объявление, объектов 28, включены 17 | очистить поле целиком. тот же объект объявления есть в кампании вне отбора: Search \| Poliweglan \| Pl  Экспериментальная группа 116 [PAUSED, начата 2025-02-10]; тот же объект объявления есть в кампании вне отбора: Search \| Poliweglan \| Pl Макс клики и Макс конв2 [PAUSED, начата 2025-11-19]. validate_only: прошло 28, ошибок 0 | final_url_suffix: `roistat=google4_{network}_{adgroupid}_{creative}_{keyword}&roistat_referrer={placement}&roistat_pos={adposition}` -> (пусто) | GAQL ad.final_url_suffix, 30.11 11:59 |
| search / szklarnia/tunel (excl. poliweglan) [PAUSED]: объявление, объектов 20, включены 0 | очистить поле целиком. validate_only: прошло 20, ошибок 0 | final_url_suffix: `roistat=google4_{network}_{adgroupid}_{creative}_{keyword}&roistat_referrer={placement}&roistat_pos={adposition}` -> (пусто) | GAQL ad.final_url_suffix, 30.11 11:59 |

### Что будет действовать после (для очищаемых и меняемых суффиксов, шаблонов, адресов)

| Объект | Суффикс после (уровень: значение) | Шаблон после (уровень: значение) | UTM в адресе после (URL + суффикс) |
|---|---|---|---|
| Search \| Brand \| Pl [ENABLED]: объявление, объектов 9, включены 6 | кампания: utm_source=google&utm_medium=cpc&utm_campaign=s_{campaignid}_{ifsearch:search}{ifcontent:context}&utm_content=rb_cid_{campaignid}_{ifsearch:search}{ifcontent:context}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}&utm_term={keyword} | пусто на всех уровнях | в порядке [utm_source=google utm_medium=cpc utm_campaign=s_{campaignid}_{ifsearch:search}{ifcontent:context}] |
| Search \| Poliweglan \| Pl [ENABLED]: объявление, объектов 28, включены 17 | кампания: utm_source=google&utm_medium=cpc&utm_campaign=s_{campaignid}_{ifsearch:search}{ifcontent:context}&utm_content=rb_cid_{campaignid}_{ifsearch:search}{ifcontent:context}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}&utm_term={keyword} | пусто на всех уровнях | в порядке [utm_source=google utm_medium=cpc utm_campaign=s_{campaignid}_{ifsearch:search}{ifcontent:context}] |
| search / szklarnia/tunel (excl. poliweglan) [PAUSED]: объявление, объектов 20, включены 0 | пусто на всех уровнях | кампания: {lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=s_{campaignid}_{ifsearch:search}{ifcontent:context}&utm_content=rb_cid_{campaignid}_{ifsearch:search}{ifcontent:context}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}&utm_term={keyword} | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) [меток нет] |

### ПОКАЗЫ ПРИ ЗАПИСИ: что уйдёт на проверку

По документации Google (Supported entities) правка URL-полей объявления, ключа и ассета отправляет объект на проверку, и он не показывается до её конца; у аккаунта, кампании и группы показы продолжаются. Сколько длится проверка и так ли это на практике - не проверено. https://developers.google.com/google-ads/api/docs/ads/upgraded-urls/supported-entities

| Кампания | Включённых объявлений | из них меняется | Включённых групп | групп, где меняются ВСЕ включённые |
|---|---|---|---|---|
| Search \| Brand \| Pl | 9 | 6 | 3 | 0 |
| Search \| Poliweglan \| Pl | 29 | 17 | 12 | 0 |

### ГЛАВНЫЙ РИСК: после очистки UTM не останется или utm_campaign неверный

Затронутых планом показываемых единиц 57, из них не в порядке после 20 (ухудшений 0).

| Оценка | Кампания, что показывается | Всего / включено | UTM до | UTM после | Суффикс после |
|---|---|---|---|---|---|
| не в порядке и сейчас, и после (без изменений) | search / szklarnia/tunel (excl. poliweglan) [PAUSED], объявление | 20 / 0 | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) | пусто |

Вариант (новые метки не придуманы, решает пользователь): задать суффикс на уровне кампании по образцу уже действующих в этом аккаунте или поправить его там, где он неверный. Образцы:
- `utm_source=google&utm_medium=cpc&utm_campaign=s_{campaignid}_{ifsearch:search}{ifcontent:context}&utm_content=rb_cid_{campaignid}_{ifsearch:search}{ifcontent:context}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}&utm_term={keyword}` - кампаний 3: Search \| Brand \| Pl; Search \| Poliweglan \| Pl; search / montaz
- `utm_source=google&utm_medium=cpc&utm_campaign=pmax1_{campaignid}_{ifsearch:search}{ifcontent:context}&utm_content=rb_cid_{campaignid}_{ifsearch:search}{ifcontent:context}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}&utm_term={keyword}` - кампаний 1: pmax1_test
- `utm_source=google&utm_medium=cpc&utm_campaign=dspl_rtg_basket&utm_content=rb\|cid\|{campaignid}\|{ifsearch:search}{ifcontent:context}\|gid\|{adgroupid}\|aid\|{creative}\|position\|{adposition}\|placement\|{placement}\|device\|{device}\|placement\|{placement}\|region_id\|{loc_physical_ms}\|targetid\|{targetid}\|gclid\|{gclid}&utm_term={keyword}` - кампаний 1: dspl_rtg_basket
- `utm_source=google&utm_medium=cpc&utm_campaign=pmax01_competitors&utm_content=rb_cid_{campaignid}_{ifsearch:search}{ifcontent:context}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}&utm_term={keyword}` - кампаний 1: pmax01_competitors

### Суффиксы и шаблоны нижних уровней БЕЗ roistat, действующие вместо верхних (только отчёт, не меняем)

«UTM адреса» - это final_url + действующий суффикс; UTM из шаблонов сюда не входят.

| Кампания | Уровень, поле | Значение | Единиц / включено | Что выше в этом поле | UTM адреса |
|---|---|---|---|---|---|
| yt_cold [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=dg_lookalike2&utm_content=lal_16x9_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 0 | выше в этом поле пусто. ЧУЖАЯ МЕТКА: utm_campaign=dg_lookalike2 - имя другой кампании | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| yt_cold [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=dg_lookalike2&utm_content=lal_9x16_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 0 | выше в этом поле пусто. ЧУЖАЯ МЕТКА: utm_campaign=dg_lookalike2 - имя другой кампании | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| dg_test [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=yt_cold&utm_content=yt_16x9_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 2 / 0 | выше в этом поле пусто. ЧУЖАЯ МЕТКА: utm_campaign=yt_cold - имя другой кампании | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| dg_test [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=yt_cold&utm_content=yt_9x16_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 2 / 0 | выше в этом поле пусто. ЧУЖАЯ МЕТКА: utm_campaign=yt_cold - имя другой кампании | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| dg_lookalike3 [ENABLED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=dg_lookalike3&utm_content=lal_16x9_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 1 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| dg_lookalike3 [ENABLED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=dg_lookalike3&utm_content=lal_9x16_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 1 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| dg_lookalike25 [ENABLED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=dg_lookalike25&utm_content=lal_16x9_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 1 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| dg_lookalike25 [ENABLED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=dg_lookalike25&utm_content=lal_9x16_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 1 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| demand_gen [PAUSED] | группа, final_url_suffix | `cm_id={campaignid}_{adgroupid}_{creative}_{targetid}_{device}_{adposition}_{network}_{placement}` | 5 / 0 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| yt_warm [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=yt_warm&utm_content=yt_16x9_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 0 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| yt_warm [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=yt_warm&utm_content=yt_9x16_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 0 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| dg_lookalike2 [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=dg_lookalike2&utm_content=lal_16x9_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 0 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| dg_lookalike2 [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=dg_lookalike2&utm_content=lal_9x16_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 0 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| demand_gen [PAUSED] | группа, final_url_suffix | `cm_id={campaignid}_{adgroupid}_{creative}_{targetid}_{device}_{adposition}_{network}_{placement}` | 25 / 0 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) (в final_url есть якорь #: параметры шаблона могут оказаться после якоря) |
| search / montaz [ENABLED] | ассет, tracking_url_template | `{lpurl}` | 3 / 3 | выше в этом поле пусто | в порядке |
| pmax1_test [ENABLED] | ассет, final_url_suffix | `utm_source=google&utm_medium=cpc&utm_campaign=pmax1_{campaignid}_{ifsearch:search}{ifcontent:context}&utm_content=rb_cid_{campaignid}_{ifsearch:search}{ifcontent:context}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}&utm_term={keyword}` | 1 / 1 | то же значение, что выше | в порядке |
| pmax01_competitors [PAUSED] | ассет, final_url_suffix | `utm_source=google&utm_medium=cpc&utm_campaign=pmax01_competitors&utm_content=rb_cid_{campaignid}_{ifsearch:search}{ifcontent:context}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}&utm_term={keyword}` | 10 / 0 | то же значение, что выше | в порядке |

### Требует решения / не правится

Таких объектов нет (редиректов на Roistat, нестандартных шаблонов, custom parameters, неизменяемых объявлений с roistat в отборе не найдено).

### Результат validate_only (Google проверил, ничего не изменено)

| Уровень | Операций (объектов) | Прошли | С ошибкой |
|---|---|---|---|
| объявление | 57 | 57 | 0 |

Ошибок validate_only по операциям плана нет.

Файлы: `D:\GitHub\work-rb\Работы\2026-11-30_roistat_суффиксы\файлы\ProfiMet_объекты.csv`, `D:\GitHub\work-rb\Работы\2026-11-30_roistat_суффиксы\файлы\ProfiMet_UTM_после.csv`, `D:\GitHub\work-rb\Работы\2026-11-30_roistat_суффиксы\файлы\ProfiMet_перекрытия_без_roistat.csv`.
