## Аккаунт EkspertAgro (8826134558, TIG, PLN)

Чтение: 30.11 11:59, Google Ads API, запросов GAQL: 15. Отбор: с 2026-09-01. Автотегирование (gclid): включено.
Кампаний всего 24: взято 18, отсечено 6 (из них REMOVED 1). Список отсечённых: `D:\GitHub\work-rb\Работы\2026-11-30_roistat_суффиксы\файлы\EkspertAgro_отсечённые_кампании.csv`.

### Что прочитано и где найден Roistat

| Уровень | Прочитано объектов | С Roistat в отборе | из них реально включены | вне отбора с Roistat |
|---|---|---|---|---|
| аккаунт | 1 | 0 | 0 | - |
| кампания | 18 | 0 | 0 | не читались |
| группа | 24 | 0 | 0 | не читались |
| ассет | 470 | 0 | 0 | 0 |
| ключ/критерий | 520 | 0 | 0 | не читались |
| объявление | 37 | 0 | 0 | не читались |
| группа объектов PMax | 13 | 0 | 0 | не читались |
| настройка Smart | 0 | 0 | 0 | не читались |

Поля: аккаунт - tracking_url_template, final_url_suffix; кампания и группа - те же и url_custom_parameters; объявление - те же, final_urls, final_mobile_urls, final_app_urls, url_collections; ключ/критерий - final_urls, final_mobile_urls, суффикс, шаблон, custom parameters; ассет - те же и URL внутри цен, фида страниц, акций, лид-форм, диплинков; PMax - только final_urls, final_mobile_urls (суффикса и шаблона у asset_group в API нет); привязки ассетов своих URL-полей не имеют.

Контроль по факту показов, expanded_landing_page_view.expanded_final_url с 2026-09-01 (клики по строкам отчёта): всего 28256, с utm_source в адресе 26063, с roistat 0.

| Кампания | Клики | с utm_source | с roistat | с обоими | utm после якоря # | последний день с roistat |
|---|---|---|---|---|---|---|
| general_demand_gen / lal25_c [ENABLED] | 20 | 0 | 0 | 0 | 0 | - |
| general_demand_gen / lal25_d [ENABLED] | 90 | 0 | 0 | 0 | 0 | - |

Контроль по факту показов, landing_page_view.unexpanded_final_url с 2026-09-01 (клики по строкам отчёта): всего 31115, с utm_source в адресе 5997, с roistat 0.

### Было -> станет

Объектов с Roistat в отборе не найдено - менять нечего.

### Что будет действовать после (для очищаемых и меняемых суффиксов, шаблонов, адресов)

Изменений нет.

### ГЛАВНЫЙ РИСК: после очистки UTM не останется или utm_campaign неверный

Изменений нет - нечего оценивать.

### Суффиксы и шаблоны нижних уровней БЕЗ roistat, действующие вместо верхних (только отчёт, не меняем)

«UTM адреса» - это final_url + действующий суффикс; UTM из шаблонов сюда не входят.

| Кампания | Уровень, поле | Значение | Единиц / включено | Что выше в этом поле | UTM адреса |
|---|---|---|---|---|---|
| general_demand_gen / lal25_d [ENABLED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=general_demand_gen_lal25_d&utm_content=vid3_16x9_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 1 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| general_demand_gen / lal25_d [ENABLED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=general_demand_gen_lal25_d&utm_content=vid3_9x16_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 1 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| general_demand_gen / lal5_a [ENABLED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=general_demand_gen_lal5_a&utm_content=vid3_16x9_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 1 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| general_demand_gen / lal5_a [ENABLED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=general_demand_gen_lal5_a&utm_content=vid3_9x16_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 1 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| general_demand_gen / lal25_c [ENABLED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=general_demand_gen_lal25_c&utm_content=vid3_16x9_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 1 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| general_demand_gen / lal25_c [ENABLED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=general_demand_gen_lal25_c&utm_content=vid3_9x16_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 1 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| general_demand_gen / themes [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=general_demand_gen_themes&utm_content=vid1_16x9_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 0 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| general_demand_gen / themes [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=general_demand_gen_themes&utm_content=vid1_9x16_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 0 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| general_demand_gen / inmarket [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=general_demand_gen_inmarket&utm_content=vid2_16x9_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 0 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| general_demand_gen / inmarket [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=general_demand_gen_inmarket&utm_content=vid2_9x16_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|plc_{placement}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 0 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| general_demand_gen / lal25_a [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=general_demand_gen_lal25_a&utm_content=vid3_16x9_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 0 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |
| general_demand_gen / lal25_a [PAUSED] | объявление, tracking_url_template | `{lpurl}?utm_source=google&utm_medium=cpc&utm_campaign=general_demand_gen_lal25_a&utm_content=vid3_9x16_rb_cid_{campaignid}\|gid_{adgroupid}\|aid_{creative}\|pos_{adposition}\|dev_{device}\|region_id_{loc_physical_ms}\|targetid_{targetid}\|gclid_{gclid}` | 1 / 0 | выше в этом поле пусто | нет utm_source, utm_medium, utm_campaign (utm есть в действующем шаблоне; смотреть факт показов) |

### Требует решения / не правится

Таких объектов нет (редиректов на Roistat, нестандартных шаблонов, custom parameters, неизменяемых объявлений с roistat в отборе не найдено).

### Результат validate_only (Google проверил, ничего не изменено)

| Уровень | Операций (объектов) | Прошли | С ошибкой |
|---|---|---|---|
| - | 0 | 0 | 0 |

Ошибок validate_only по операциям плана нет.

Файлы: `D:\GitHub\work-rb\Работы\2026-11-30_roistat_суффиксы\файлы\EkspertAgro_объекты.csv`, `D:\GitHub\work-rb\Работы\2026-11-30_roistat_суффиксы\файлы\EkspertAgro_UTM_после.csv`, `D:\GitHub\work-rb\Работы\2026-11-30_roistat_суффиксы\файлы\EkspertAgro_перекрытия_без_roistat.csv`.
