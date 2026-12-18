---
name: google-ads-campaign-total-budget
description: Общий бюджет кампании на период (campaign total budget) — жёсткий потолок расхода без правила «до 2x в день»
status: не протестировано
updated: 2026-12-11
---

# Google Ads: общий бюджет кампании (campaign total budget)

Прочитано 11.12.2026 в справке Google, на наших кампаниях не проверено, доступность в конкретном аккаунте не проверена.

- Сумма задаётся на весь период, дневного лимита и правила «до 2x» нет; «you will never be charged more than your total budget».
- Период 3–90 дней (Demand Gen и YouTube — до года), дата начала и конца обязательны.
- Только при создании кампании: существующую с дневным бюджетом перевести нельзя.
- Типы: Search, Shopping, Performance Max, Demand Gen, YouTube (анонс 15.01.2026 называл открытую бету для Search, PMax, Shopping).
- Стратегии по справке: PMax — Max conversions / tCPA / Max conversion value / tROAS; Shopping — Max clicks, Manual CPC, Max conversion value, tROAS; Search и Demand Gen — также Max clicks и Manual CPC. Справка API по списку расходится.
- Расход по дням неравномерный; потратить всю сумму Google не гарантирует. Поведение при паузе в справке не описано.
- API: `campaign_budget.period = CUSTOM_PERIOD`, `total_amount_micros`, `explicitly_shared = false`; даты — `campaign.start_date_time` / `end_date_time`.
- Перед использованием: наши сборщики и сторож расхода рассчитаны на дневной бюджет — проверить.

Применение: короткие тесты кампаний с жёстким потолком (EkspertAgro, декабрь 2026).

## Источники
- https://support.google.com/google-ads/answer/10486938?hl=en
- https://support.google.com/google-ads/answer/10487143?hl=en
- https://blog.google/products/ads-commerce/campaign-total-budgets/
- https://developers.google.com/google-ads/api/docs/campaigns/budgets/create-budgets
