---
name: П-086
description: rel=canonical на страницах ekspertagro.pl (/szklarnia-ekspert-tunel-40-20, /szklarnia-mini-ekspert-tunel, /szklarnia-ekspert-tunel-tytan) указывает на darza-siltumnica.lv
status: открыта
updated: 2026-12-07
---

# П-086: canonical трёх страниц ekspertagro.pl указывает на darza-siltumnica.lv

- **Симптом (дословно):** в HTML трёх страниц `<link rel="canonical">` = `https://darza-siltumnica.lv/...` (другой домен). На остальных проверенных адресах canonical совпадает с адресом. Проверено 07.12 11:31-11:40: `page_tracking_check.py` (11 адресов) и curl по canonical. Источник: `Клиенты\EkspertAgro\Работы\2026-12-07_перезапуск_poliweglan\11_страница.md`.
- **Где стоит:** ссылки 78 (`/szklarnia-ekspert-tunel-40-20`) и 79 (`/szklarnia-mini-ekspert-tunel`) добавлены к кампании 23337339547 07.12 (кампания на паузе); резерв 83 (`/szklarnia-ekspert-tunel-tytan`) в кампании не стоит.
- **Что известно:** canonical указывает на другой домен. Решение пользователя 07.12: ссылки 78 и 79 оставить.
- **НЕ установлено:** причина (шаблон Tilda, копия страницы, дубль проекта); влияние на показ и качество страницы в Google не проверено.
- **Обход:** нет. Ссылки 78 и 79 оставлены по решению пользователя.
- **Как проверить:** админка Tilda, страницы 78, 79, 83: поле SEO / canonical; сравнить с 77, 80-82. После правки - Search Console по адресу 78 (индексация, «альтернативная страница с правильным тегом canonical»). До правки влияние не утверждать.
