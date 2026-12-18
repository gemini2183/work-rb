---
status: обходится
updated: 2026-11-24
---

# П-051: канала Maps нет в `DemandGenSelectedChannels` (google-ads v23)

**Симптом:** при создании Demand Gen через API канал Google Maps не задать. В `DemandGenSelectedChannels` (google-ads v23, `D:\Programs\Python\Lib\site-packages\google\ads\googleads\v23\resources\types\ad_group.py`) есть только youtube_in_stream, youtube_in_feed, youtube_shorts, discover, gmail, display.

**Что известно:** решение пользователя 24.11 «Discover, Gmail, Maps, Display» по Maps исполнимо только вручную в интерфейсе. Для кампании `dg_montaz_warm_lal` (И-115) Maps не задан.

**Проверено 17.12.2026** (`Клиенты\EkspertAgro\Работы\2026-12-17_каналы_DG\10_данные.md`): запрос `...channel_controls.selected_channels.maps` в v23 отвергнут («Unrecognized field»); по официальной документации поле `maps` появилось в v24.2 (по документации, на практике не проверено). Статистика по каналам читается: `segments.ad_network_type` (YOUTUBE, DISCOVER, GMAIL, MAPS) + `segments.ad_sub_network_type` (YouTube: INSTREAM, INFEED, SHORTS), запрос принят; строк MAPS и GMAIL в аккаунте EkspertAgro не было (каналы не включены). Что Maps отдаётся отдельной строкой, на практике не проверено. Аномалия: группа lal25_b настроена только на Gmail, а вся её история помечена DISCOVER (причина не выяснена).

**Что НЕ установлено:** какая версия библиотеки используется по умолчанию (в site-packages v20-v23, `pip show` печатает 29.0.0); появляется ли строка MAPS в статистике после включения канала.

**Обход:** включить Maps вручную в интерфейсе после создания и проверки показов. В API-чтении этот канал не виден (П-031 не закрыт).

**Найдено:** 24.11.2026, `Клиенты\ProfiMet\Работы\2026-11-24_dg_montaz\30_план.md`, Пробел 2.

**Использовано:** —
