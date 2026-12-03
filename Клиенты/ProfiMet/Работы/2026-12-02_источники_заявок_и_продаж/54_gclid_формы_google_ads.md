---
status: готово
updated: 2026-12-02
---
# 54. gclid у форм Google Ads (ProfiMet, 02.11-01.12.2026)

## Вердикт

- **gclid есть не у всех.** Из 46 форм канала «Google Ads» (по `forms_funnel_2026-11-02_2026-12-01.csv`) в Supabase `profimet_leads` gclid есть у **36 (78%)**. gbraid у 28 (все они уже с gclid), wbraid - 0. Любой из трёх (клик Google опознан): **36 из 46**. Измерено.
- **В Supabase есть не все:** 43 из 46. Трёх форм нет совсем: 21.11 11:06, 24.11 20:24, 30.11 16:46 UTC; других строк рядом по времени (±10 мин) нет, кроме чужой формы № 45 у третьей. Измерено.
- **Без идентификатора клика в Supabase 10 форм:** 3 отсутствующих + 7 найденных (№ 1, 8, 13, 14, 22, 28, 36).
- У 6 из этих 7 `mark_source = tildautm`, `page_url` без параметров (главная, карточка товара, якорь), а gclid лежит только в `utm_content` в нижнем регистре (Tilda приводит utm к нижнему регистру; у строк с gclid в колонке `utm_content` совпадает с ним по регистру точно, 33 из 33). Такой gclid для загрузки конверсий не годится (gclid зависит от регистра - общеизвестное свойство, в нашем кабинете не проверял). Седьмая (№ 1): нет ни utm, ни gclid, `page_url` = `/#akcesoria`.
- **В других источниках gclid с верным регистром есть почти везде.** CRM-лист (колонка gclid): 36 из 46, в том числе все 3 формы, которых нет в Supabase, и № 36. В Tilda-листе в поле `cookies` есть `gclid_<значение>` с верным регистром у № 8, 13, 14, 22. Итого пригодный gclid есть хотя бы в одном источнике у **44 из 46**; нигде нет у № 1 и № 28. Измерено; сами значения не печатал и не записывал.
- **Расхождение в обратную сторону:** у № 16, 20, 21, 45 gclid и gbraid есть в Supabase, а в CRM gclid пустой.
- Причины (гипотезы, не проверено): для `tildautm` - скрипт сайта не нашёл параметров в URL текущей страницы (возврат, переход внутри сайта; измерено только то, что у всех 7 `page_url` без `?`, а у 33 из 36 строк с gclid `?` есть); для 3 отсутствующих - тег записи в Supabase не сработал (у № 46 GA4-событие есть, у № 27 и 35 нет ни GA4-пары, ни ga_cid).

## Как считал

- 46 форм: колонка `ch = Google Ads` в CSV. Телефон - последние 9 цифр. Строка Supabase: ближайшая по времени среди строк того же телефона (разница 0-9 с; телефон № 34 и 37 встречается дважды за период, взята ближайшая). Время в таблицах - UTC (в листе Tilda `sent` идёт со сдвигом +3 ч).
- Supabase `profimet_leads` читалась с 01.11.2026 (1412 строк): gclid, gbraid, wbraid, utm_source/medium/campaign/content, page_url, mark_source, created_at.
- CRM-колонка gclid и метка - лист «mocnaszklarnia.pl» через `load_crm`; Tilda-поле `cookies` - Лист1 (читал наличие подстроки `gclid`, длину и регистр).
- По `mark_source` для всех google-строк Supabase с 02.11 (40 строк, не только среди 46): `url` 25 из 25 с gclid; `rb_utm` 3 из 3; пусто (03-04.11) 5 из 5; `tildautm` 1 из 7.
- Колонка gbraid у № 2-7 (03-04.11) пустая, хотя в `page_url` есть `gbraid=`: колонка заполнялась не с самого начала (измерено; когда заработала - между 04.11 и 06.11, точнее не определял).
- **Пробел: нет сохранённого среза** «по каждой форме канала: gclid/gbraid/wbraid и mark_source в Supabase + gclid в CRM + gclid в Tilda cookies». Разбор сделан разовым кодом только на чтение (в Скрипты/ не сохранён), ядро взято из `forms_funnel_reconcile.py` (`last9`, `load_crm`, константы). Если проверка нужна регулярно - бриф `script-builder`: параметризованный срез по клиенту и периоду, расширение `forms_funnel_reconcile.py` колонками gclid/gbraid/wbraid/mark_source/crm_gclid.

## Сводка по 46 формам

| Состояние | Формы (№ из таблиц ниже) | Число |
|---|---|---|
| gclid в Supabase (gbraid у 28 из них) | 2-7, 9-12, 15-21, 23-26, 29-34, 37-45 | 36 |
| В Supabase, без gclid/gbraid/wbraid | 1, 8, 13, 14, 22, 28, 36 | 7 |
| Нет в Supabase | 27, 35, 46 | 3 |
| Итого | | 46 |

Если брать любой источник (Supabase, CRM, Tilda cookies): пригодный gclid есть у 44, нет у № 1 и № 28.

## Таблица по 43 формам, найденным в Supabase

Колонки gclid/gbraid/wbraid - из Supabase (да = значение есть). `CRM` - метка источника и наличие gclid в листе CRM. `GA4` - источник/канал парной сессии из CSV. Номер - порядковый в 46 формах канала (по времени).

| № | Время UTC | Форма | gclid | gbraid | wbraid | любой ID | mark_source | utm_source / medium | Кампания | CRM: метка / gclid | GA4 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 11-02 11:39 | Cart | - | - | - | **НЕТ** | (пусто) | - | Search-19153 | Google Ads / нет | нет пары |
| 2 | 11-03 12:10 | Cart | да | - | - | **да** | (пусто) | google / cpc | PMax | Google Ads / да | google / cpc |
| 3 | 11-03 15:25 | Cart | да | - | - | **да** | (пусто) | google / cpc | Search-19158 | Google Ads / да | нет пары |
| 4 | 11-03 16:46 | Cart | да | - | - | **да** | (пусто) | google / cpc | Search-19158 | Google Ads / да | google / cpc |
| 5 | 11-04 10:30 | Cart | да | - | - | **да** | (пусто) | google / cpc | Search-19153 | Google Ads / да | google / cpc |
| 6 | 11-04 11:02 | Cart | да | - | - | **да** | (пусто) | - | - | Нет метки / да | google / cpc |
| 7 | 11-04 15:57 | Cart | да | - | - | **да** | (пусто) | google / cpc | Search-19153 | Google Ads / да | нет пары |
| 8 | 11-06 11:19 | Cart | - | - | - | **НЕТ** | tildautm | google / cpc | Search-19153 | Google Ads / нет | нет пары |
| 9 | 11-06 12:52 | Rabat 100zl | да | да | - | **да** | url | google / cpc | PMax | Google Ads / да | google / cpc |
| 10 | 11-10 07:25 | Cart | да | да | - | **да** | url | google / cpc | Search-19153 | Google Ads / да | нет пары |
| 11 | 11-10 13:38 | Cart | да | да | - | **да** | url | google / cpc | PMax | Google Ads / да | google / cpc |
| 12 | 11-11 17:07 | Cart | да | да | - | **да** | url | google / cpc | Search-19158 | Google Ads / да | google / cpc |
| 13 | 11-11 19:27 | Cart | - | - | - | **НЕТ** | tildautm | google / cpc | Search-19158 | Google Ads / нет | нет пары |
| 14 | 11-12 09:05 | Pytania | - | - | - | **НЕТ** | tildautm | google / cpc | Search-19153 | Google Ads / нет | нет пары |
| 15 | 11-12 19:09 | Pytania | да | да | - | **да** | url | google / cpc | PMax | Google Ads / да | google / cpc |
| 16 | 11-12 20:24 | Cart | да | да | - | **да** | url | google / cpc | PMax | Google Ads / нет | google / cpc |
| 17 | 11-16 09:41 | Cart | да | да | - | **да** | url | google / cpc | PMax | Google Ads / да | google / cpc |
| 18 | 11-16 10:28 | Rabat 100zl | да | да | - | **да** | url | google / cpc | PMax | Google Ads / да | google / cpc |
| 19 | 11-16 11:41 | Cart | да | да | - | **да** | url | google / cpc | Search-19153 | Google Ads / да | нет пары |
| 20 | 11-16 15:42 | Cart | да | да | - | **да** | rb_utm | google / cpc | Search-19153 | Google Ads / нет | google / cpc |
| 21 | 11-17 08:48 | Cart | да | да | - | **да** | rb_utm | google / cpc | Search-19153 | Google Ads / нет | google / cpc |
| 22 | 11-17 12:19 | Cart | - | - | - | **НЕТ** | tildautm | google / cpc | PMax | Google Ads / нет | нет пары |
| 23 | 11-18 13:56 | Cart | да | да | - | **да** | url | google / cpc | Search-19153 | Google Ads / да | google / cpc |
| 24 | 11-19 13:27 | Rabat 100zl | да | да | - | **да** | url | google / cpc | yt_cold | YouTube / да | google / cpc |
| 25 | 11-20 13:25 | Pytania | да | да | - | **да** | url | google / cpc | PMax | Google Ads / да | нет пары |
| 26 | 11-21 08:59 | Cart | да | да | - | **да** | url | google / cpc | Search-19153 | Google Ads / да | google / cpc |
| 28 | 11-22 08:37 | Rabat 100zl | - | - | - | **НЕТ** | tildautm | google / cpc | PMax | Google Ads / нет | нет пары |
| 29 | 11-23 08:28 | Cart | да | - | - | **да** | url | - | - | Нет метки / да | google / cpc |
| 30 | 11-23 09:58 | Cart | да | да | - | **да** | url | google / cpc | PMax | Google Ads / да | нет пары |
| 31 | 11-23 16:51 | Cart | да | да | - | **да** | url | google / cpc | Search-19153 | Google Ads / да | google / cpc |
| 32 | 11-24 10:46 | Rabat 100zl | да | да | - | **да** | url | google / cpc | PMax | Google Ads / да | нет пары |
| 33 | 11-24 11:36 | Cart | да | да | - | **да** | tildautm | google / cpc | Search-19153 | Google Ads / да | google / cpc |
| 34 | 11-24 13:31 | Rabat 100zl | да | да | - | **да** | url | google / cpc | PMax | Google Ads / да | google / cpc |
| 36 | 11-25 11:59 | Cart | - | - | - | **НЕТ** | tildautm | google / cpc | PMax | Google Ads / да | нет пары |
| 37 | 11-26 08:35 | Pytania | да | - | - | **да** | url | google / cpc | PMax | Google Ads / да | google / cpc |
| 38 | 11-26 15:21 | Cart | да | да | - | **да** | url | google / cpc | Search-19153 | Google Ads / да | нет пары |
| 39 | 11-26 21:10 | Cart | да | да | - | **да** | url | google / cpc | Search-19153 | Google Ads / да | google / cpc |
| 40 | 11-27 09:15 | Cart | да | да | - | **да** | url | google / cpc | Search-19158 | Google Ads / да | google / cpc |
| 41 | 11-27 12:33 | Cart | да | да | - | **да** | url | google / cpc | Search-19153 | Google Ads / да | google / cpc |
| 42 | 11-27 13:57 | Rabat 100zl | да | да | - | **да** | url | google / cpc | dg_lookalike25 | Google Ads / да | google / cpc |
| 43 | 11-27 16:09 | Cart | да | да | - | **да** | url | google / cpc | Search-19153 | Google Ads / да | google / cpc |
| 44 | 11-30 14:59 | Cart | да | да | - | **да** | url | google / cpc | Search-19153 | Google Ads / да | нет пары |
| 45 | 11-30 16:38 | Pytania | да | да | - | **да** | rb_utm | google / cpc | Search-19158 | Google Ads / нет | google / cpc |

## 7 форм без идентификатора клика в Supabase: что вместо

| № | Время UTC | mark_source | utm в Supabase | page_url | gclid в utm_content | CRM gclid | Tilda cookies (gclid) | GA4 |
|---|---|---|---|---|---|---|---|---|
| 1 | 11-02 11:39 | пусто | нет | `/#akcesoria` | нет | нет | поле пусто | нет пары, ga_cid пусто |
| 8 | 11-06 11:19 | tildautm | google / cpc, Search-19153 | карточка товара, без `?` | есть, нижний регистр | нет | есть, верный регистр | нет пары |
| 13 | 11-11 19:27 | tildautm | google / cpc, Search-19158 | главная, без `?` | есть, нижний регистр | нет | есть, верный регистр | нет пары |
| 14 | 11-12 09:05 | tildautm | google / cpc, Search-19153 | карточка товара, без `?` | есть, нижний регистр | нет | есть, верный регистр | нет пары |
| 22 | 11-17 12:19 | tildautm | google / cpc, PMax | главная, без `?` | есть, нижний регистр | нет | есть, верный регистр | нет пары |
| 28 | 11-22 08:37 | tildautm | google / cpc, PMax | `/#akcesoria` | есть, нижний регистр | нет | gclid нет | нет пары |
| 36 | 11-25 11:59 | tildautm | google / cpc, PMax | главная, без `?` | есть, нижний регистр | **есть** (регистр верный) | есть, верный регистр (и в referer) | нет пары |

Что говорят CRM и GA4 по этим 7: CRM ставит «Google Ads» всем 7 (по utm, не по gclid). GA4 пары не нашёл ни по одной (0 из 7), тогда как у форм с gclid в Supabase пара есть у 27 из 36. Причину не проверял (гипотеза: у этих сеансов потеряны и параметры URL, и привязка GA4-сеанса к google / cpc).

№ 1: в Tilda нет никаких меток (utm и cookies пусты), а CRM поставил «Google Ads» и кампанию Search-19153; откуда CRM взял utm при пустых utm в Tilda и Supabase, не установлено. № 28: gclid нет нигде, кроме нижнего регистра в utm_content.

## 3 формы, которых нет в Supabase

| № | Время UTC | Форма | Tilda utm_campaign | ga_cid в Tilda | CRM: метка / gclid | GA4 |
|---|---|---|---|---|---|---|
| 27 | 11-21 11:06 | Cart | s_19158580966_search | пусто | Google Ads / да | нет пары |
| 35 | 11-24 20:24 | Cart | s_19158580966_search | пусто | Google Ads / да | нет пары |
| 46 | 11-30 16:46 | Cart | s_19153311519_search | 482681031.1791487100 | Google Ads / да | google / cpc |

- CRM: все три с меткой «Google Ads» и gclid в CRM у всех трёх (длина 55, 55 и 92 символа, регистр смешанный, то есть не потерян). Измерено.
- Tilda: utm_source = google и кампания заполнены у всех трёх; gclid виден в cookies у № 35, в referer у № 27, 35, 46, в utm_content у всех трёх (в cookies у № 46 есть `_gcl_aw`).
- GA4: пара найдена только у № 46 (google / cpc, ga_cid есть). У № 27 и № 35 ga_cid пусто и пары в GA4 нет.
- Гипотеза: форма дошла в Tilda и CRM, а запись в Supabase не сработала (у № 46 при сработавшем GA4); у № 27 и 35 не сработали ни GA4, ни Supabase (блокировщик, отказ от cookie, уход со страницы). Не проверялось.

## Прочее замеченное

- № 6 и № 29: в Supabase gclid есть, utm_source пустой, CRM ставит «Нет метки» (в канал «Google Ads» их вывел GA4: google / cpc). По метке CRM такие формы выпадают из Google Ads.
- № 24: gclid есть, CRM «YouTube», кампания yt_cold (в CSV в «Google Ads» по GA4).
- gbraid всегда идёт вместе с gclid (28 из 28); одного gbraid или wbraid без gclid нет.

## Команды запуска

Готовый скрипт, из `d:\GitHub\work-rb\Скрипты`:

```
PYTHONUTF8=1 python forms_funnel_reconcile.py --client ProfiMet --from 2026-11-02 --to 2026-12-01
```

Он даёт канал и наличие в Supabase/CRM/GA4, но не читает gclid, gbraid, wbraid и mark_source. Эти колонки читались разовым кодом на чтение: REST-запрос к `profimet_leads` с `select=id,phone,gclid,gbraid,wbraid,utm_source,utm_medium,utm_campaign,utm_content,page_url,mark_source,created_at` (конфиг `E:\PythonProjects\RedBird\monitoring scripts\monitoring\config\profimet.yaml`, секция `supabase`), телефон через `last9` из `forms_funnel_reconcile.py`, CRM через `ea_sales_orders_check.load(CRM_SHEET, "mocnaszklarnia.pl")` (колонка `gclid`), лист Tilda через `load_tilda`-подобное чтение (поле `cookies`). Запись нигде не делалась.
