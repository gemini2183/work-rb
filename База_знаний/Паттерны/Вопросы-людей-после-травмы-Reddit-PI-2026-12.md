---
status: не протестировано
updated: 2026-12-08
tags: [паттерн, personal-injury, reddit, семантика, объявления, минус-слова]
---

# Вопросы людей после травмы: Reddit, Personal Injury (США), 2026-12

Что люди спрашивают на Reddit после ДТП и других травм. Материал для гипотез: FAQ на странице, углы объявлений, кандидаты в минус-слова. На наших кампаниях ничего из этого не проверено.

## На чём построено

- Окно постов: 08.09-06.12.2026. Источник: сторонний архив Reddit Arctic Shift, разделы legaladvice, Insurance, CarAccidents, AskLegal, Ask_Lawyers, legal, AskLawyers.
- Получено 34 341 пост, отобрано регулярными выражениями 649. Прочитаны и размечены по смыслу все 649 (разметку делал один агент, второй проверки не было).
- Разных историй 594: одни и те же тексты люди публикуют в нескольких разделах.
- Травма человека есть по тексту: 558 постов, неясно 34, нет 57. Травма может быть у любого участника, не обязательно у автора.
- Типы: ДТП с травмой 513; ДТП, травма неясна 31; ДТП без травмы 33; не ДТП, но травма 21; не по теме 51.
- Ложный отбор (не по теме): 51 из 649 (8%). Если считать всё, где нет подтверждённой травмы по теме, - 115 из 649 (18%). Сколько нужных постов регулярки пропустили, не известно.
- С травмой и по теме: **N = 534 поста**. Без повторов и без постов с подозрением на засев: **454 истории** - это основная база частот ниже.
- Похожи на потенциального клиента PI-фирмы: 321 пост; в основной базе 260 историй из 454 (из них не из США 5). Прямо сказано, что адвоката нет, у 109; у остальных 151 про адвоката не написано, то есть он может быть.
- Адвокат уже есть: 102 из 454.

"Похож на клиента" = есть травма, вина не его или спорная, про своего адвоката по этому делу сказано "нет" или ничего не сказано. Это не оценка перспективности дела.

Разметка по каждому посту: `База_знаний/Источники/reddit_personal_injury_2026-12-07/разметка.csv`.

## Что это НЕ показывает

- Это не поисковые запросы и не объём спроса. Доли на Reddit не переносятся на трафик Google Ads.
- Полнота архива не доказана. Удалённые посты могли остаться, часть постов могла не попасть.
- Тексты обрезаны примерно до 1500 знаков (224 поста упёрлись в этот предел, у 11 текста нет). Главный вопрос и наличие адвоката могли остаться за обрезом.
- Штат часто не назван: нет пометки California - значит штат неизвестен, а не "не California". Постов явно не из США в основной базе 10, они в частотах оставлены.
- Подозрение на засев (рекламные посты под видом вопроса) - 36 постов. Это субъективная оценка по виду: короткий гладкий текст с названиями местных дорог и вопросом "какую фирму выбрать", иногда с названием фирмы. Не доказано. Сильнее всего это влияет на группу "Как найти и выбрать адвоката": 14 из 34 постов под подозрением.
- Один главный вопрос на пост. В посте их часто несколько, поэтому вопросы о гонораре, сроках и страховой встречаются чаще, чем видно по таблице.
- Сами посты и комментарии не являются юридическими фактами.

## Основная таблица: вопросы

Первое число - разные истории с травмой без подозрения на засев (из 454); второе - все посты с травмой, с повторами и засевом (из 534); "похожих на клиента" - из первого числа. Группы по 1-6 историй - это единичные случаи, а не частоты. Цитаты дословные, с опечатками авторов.

Формулировки объявлений в таблице - это идеи углов, а не факты о какой-либо фирме. Обещания, суммы, сроки, "бесплатно" и "no win, no fee" ставить только после подтверждения клиентом, длину проверять по лимитам.

| Вопрос словами людей | Сколько | Куда применить | Что предлагается |
|---|---|---|---|
| **Нужен ли адвокат**<br>"Do I really need a lawyer after a car accident?" ([пост 18](https://www.reddit.com/r/legaladvice/comments/1yc3gm3/)) ; "My family says I should get a lawyer, but idk if it's worth it." ([пост 405](https://www.reddit.com/r/legaladvice/comments/1x5ewte/)) ; "is it a mistake to hand a lawyer a $16,666 cut?" ([пост 445](https://www.reddit.com/r/legaladvice/comments/1x1auye/)) | 47 из 454 (10%); все посты 59 из 534; похожих на клиента 46 | FAQ, объявление | FAQ: когда имеет смысл поговорить с юристом, если травма кажется небольшой или другая страховая уже признала вину; сейчас или после лечения; за что берётся доля. Угол объявления: "Not sure you need a lawyer?" |
| **Есть ли у меня дело, можно ли подать в суд**<br>"Do I have a case in your opinion?" ([пост 519](https://www.reddit.com/r/legaladvice/comments/1wqrzwu/)) ; "Can i still sue despite the hospital saying im ok?" ([пост 568](https://www.reddit.com/r/Ask_Lawyers/comments/1wjgrpt/)) ; "attorneys say they cant help us" ([пост 611](https://www.reddit.com/r/CarAccidents/comments/1webrey/)) | 44 из 454 (10%); все посты 52 из 534; похожих на клиента 36 | FAQ, объявление | FAQ по частым сомнениям: есть своя доля вины, не вызвали полицию, в больнице не нашли серьёзного, другая фирма отказала. Угол: разбор ситуации (бесплатный - только если фирма это подтверждает) |
| **Предложили выплату: соглашаться ли**<br>"if this is a fair offer or if we should counter their offer?" ([пост 355](https://www.reddit.com/r/legaladvice/comments/1xclkaw/)) ; "Can I get a second opinion from another attorney before signing the release?" ([пост 402](https://www.reddit.com/r/AskLawyers/comments/1x5iii8/)) ; "concerned about settling too soon" ([пост 130](https://www.reddit.com/r/legaladvice/comments/1xznwnx/)) | 41 из 454 (9%); все посты 45 из 534; похожих на клиента 31 | FAQ, объявление | FAQ: что проверить до подписания release (отказа от дальнейших требований), что с будущим лечением, можно ли получить второе мнение. Угол: "Got a settlement offer? Have it reviewed before you sign" |
| **Проблема со своим адвокатом**<br>"Can I switch lawyers with out having to pay double?" ([пост 480](https://www.reddit.com/r/AskLawyers/comments/1ww3ckx/)) ; "Now they are ignoring all of my emails." ([пост 356](https://www.reddit.com/r/legaladvice/comments/1xcjb9q/)) ; "no one real is answering mine" ([пост 421](https://www.reddit.com/r/legaladvice/comments/1x43mmu/)) | 37 из 454 (8%); все посты 42 из 534; похожих на клиента 3 | FAQ или минус-слово - решает фирма | Сначала спросить фирму, берёт ли она дела от другого юриста. Берёт - FAQ о смене юриста и гонораре; не берёт - кандидаты в минус. Отсюда же жалоба на связь: кто и как отвечает клиенту (обещать только то, что фирма делает на деле) |
| **Обвиняют или подают в суд на меня**<br>"Do I need to get a lawyer as well aside from my insurance?" ([пост 232](https://www.reddit.com/r/Insurance/comments/1xotxue/)) ; "Is it worth hiring my own personal attorney alongside the one my insurer assigns?" ([пост 80](https://www.reddit.com/r/Ask_Lawyers/comments/1y4sxqh/)) | 37 из 454 (8%); все посты 40 из 534; похожих на клиента 0 | минус-слово | Это сторона ответчика: травмирован обычно другой участник. Кандидаты в минус - ниже |
| **Кто платит медсчета, лиены, возврат своей страховой**<br>"if that's typical to have to repay MedPay from a settlement?" ([пост 45](https://www.reddit.com/r/Insurance/comments/1y9kksa/)) ; "Am I personally responsible for this bill" ([пост 414](https://www.reddit.com/r/legal/comments/1x4kzeg/)) ; "I don't want to be on the hook for thousands in bills" ([пост 329](https://www.reddit.com/r/Insurance/comments/1xfgya1/)) | 28 из 454 (6%); все посты 30 из 534; похожих на клиента 10 | FAQ | FAQ: кто платит счета до конца дела; PIP и MedPay (медпокрытие автостраховки); возврат денег своей страховой и liens (удержания из выплаты); счёт за скорую. Ответы пишет или проверяет юрист |
| **Машина: ремонт, total loss, аренда**<br>"Is that settlement just for the car" ([пост 255](https://www.reddit.com/r/Insurance/comments/1xnclig/)) ; "what should I expect from the insurance process?" ([пост 155](https://www.reddit.com/r/Insurance/comments/1xwoqzs/)) ; "Has anyone successfully negotiated extended rental coverage in a similar situation?" ([пост 119](https://www.reddit.com/r/Insurance/comments/1y0le50/)) | 27 из 454 (6%); все посты 27 из 534; похожих на клиента 17 | FAQ, минус-слово (только имущество) | FAQ: ущерб машине и травма - разные требования (формулировку проверить у юриста); что фирма делает и чего не делает по машине. Запросы только про машину - кандидаты в минус |
| **Сколько может стоить дело**<br>"how much is my car crash injury case worth" ([пост 7](https://www.reddit.com/r/CarAccidents/comments/1ycysew/)) ; "How is the pain and suffering amount determined?" ([пост 345](https://www.reddit.com/r/Insurance/comments/1xdqmwb/)) ; "how much I'll actually take home after attorney fees and medical bills" ([пост 408](https://www.reddit.com/r/Insurance/comments/1x5bmus/)) | 26 из 454 (6%); все посты 29 из 534; похожих на клиента 15 | FAQ, объявление (без сумм) | FAQ: из чего складывается оценка и что вычитается из выплаты. Суммы, "средние выплаты" и калькуляторы не обещать |
| **Что делать сейчас, что говорить страховой**<br>"What should I avoid saying or signing?" ([пост 282](https://www.reddit.com/r/legaladvice/comments/1xkfu8q/)) ; "before giving my insurance company a detailed statement?" ([пост 545](https://www.reddit.com/r/Insurance/comments/1wmy05a/)) ; "Do I supposed to file a claim under my insurance or the other driver" ([пост 144](https://www.reddit.com/r/Insurance/comments/1xyfa0d/)) | 24 из 454 (5%); все посты 40 из 534; похожих на клиента 22 | FAQ, объявление | FAQ "первые дни после ДТП": что говорить страховой, записанное заявление (recorded statement), в чью страховую обращаться, в том числе при Uber/Lyft. Угол: "Before you talk to the insurance company" |
| **Как идёт дело и сколько ждать**<br>"Is taking a year to settle a personal injury claim normal" ([пост 219](https://www.reddit.com/r/Insurance/comments/1xpnb4f/)) ; "how long it usually takes for accident settlements to be over with?" ([пост 444](https://www.reddit.com/r/legaladvice/comments/1x1clvl/)) | 22 из 454 (5%); все посты 23 из 534; похожих на клиента 10 | FAQ | FAQ: этапы дела и от чего зависит срок. Конкретные сроки не называть без подтверждения фирмы. Часто спрашивают те, у кого юрист уже есть |
| **Штраф, полиция, уголовное**<br>"why is it taking them so long to arrest him?" ([пост 173](https://www.reddit.com/r/legaladvice/comments/1xvej54/)) ; "What is the likelihood that I would retroactively be issued a citation / ticket" ([пост 161](https://www.reddit.com/r/legaladvice/comments/1xw4x5h/)) | 21 из 454 (5%); все посты 22 из 534; похожих на клиента 5 | минус-слово | Штрафы, обвинения, уголовная сторона - не PI. Кандидаты в минус - ниже |
| **Прочее (опыт, лечение, рассказ без вопроса)**<br>- | 19 из 454 (4%); все посты 21 из 534; похожих на клиента 7 | - | Опыт, лечение, рассказы без вопроса. Не применяется |
| **Как найти и выбрать адвоката**<br>"How did you find a lawyer you could trust" ([пост 278](https://www.reddit.com/r/AskLegal/comments/1xlcnr5/)) ; "what to look for when comparing them, what questions to ask" ([пост 523](https://www.reddit.com/r/CarAccidents/comments/1wpv8hg/)) ; "do I just need to reach out to more places?" ([пост 426](https://www.reddit.com/r/Ask_Lawyers/comments/1x3fw4r/)) | 18 из 454 (4%); все посты 34 из 534; похожих на клиента 18 | объявление, FAQ | FAQ: какие вопросы задать на первой встрече; кто ведёт дело; ходит ли фирма в суд. В объявлении - только подтверждённые отличия фирмы |
| **Страховки виновника нет или не хватает**<br>"What happens if insurance cannot cover her injuries and losses?" ([пост 123](https://www.reddit.com/r/legaladvice/comments/1y0gdfz/)) ; "Am I basically out the difference?" ([пост 239](https://www.reddit.com/r/Insurance/comments/1xoms6d/)) ; "if a hit-and-run driver is never actually identified?" ([пост 646](https://www.reddit.com/r/CarAccidents/comments/1wb1r8k/)) | 16 из 454 (4%); все посты 16 из 534; похожих на клиента 13 | FAQ, объявление | FAQ: виновник без страховки, с малым лимитом или скрылся; UM/UIM (покрытие своей страховки на этот случай). Угол: "Hit by an uninsured driver?" |
| **Спор о вине, доказательства**<br>"Can an insurer still deny liability despite the citation and independent witness?" ([пост 548](https://www.reddit.com/r/CarAccidents/comments/1wmm8r6/)) ; "How long do trucking companies keep truck black box data" ([пост 126](https://www.reddit.com/r/AskLegal/comments/1y00dwy/)) | 11 из 454 (2%); все посты 15 из 534; похожих на клиента 6 | FAQ | FAQ: какие доказательства сохранить (фото, камеры, свидетели, данные грузовика), что делать, если в отчёте полиции ошибка |
| **Своя страховка: покрытие, взносы**<br>"personal insurer denied my claim, where does this leave me?" ([пост 98](https://www.reddit.com/r/CarAccidents/comments/1y2n5vs/)) ; "Premium Increase for using Underinsured Motorist Coverage" ([пост 507](https://www.reddit.com/r/Insurance/comments/1wsrlnq/)) | 11 из 454 (2%); все посты 11 из 534; похожих на клиента 4 | минус-слово (покупка и цена полиса) | Запросы о покупке полиса и взносах - кандидаты в минус |
| **Работа и увольнение после травмы**<br>"car crash caused me to lose my job" ([пост 30](https://www.reddit.com/r/legaladvice/comments/1ybcso4/)) | 6 из 454 (1%); все посты 6 из 534; похожих на клиента 2 | минус-слово (трудовые споры) | Трудовое право - обычно не PI. Мало данных |
| **Срок подачи: не поздно ли**<br>"Is it too late, and who helps?" ([пост 361](https://www.reddit.com/r/legaladvice/comments/1xbzdwb/)) ; "i'm past the two year mark since the accident" ([пост 464](https://www.reddit.com/r/legaladvice/comments/1wyfy2v/)) | 4 из 454 (1%); все посты 6 из 534; похожих на клиента 3 | FAQ | FAQ о сроках подачи, включая претензии к городу или транспорту. Сроки пишет только юрист фирмы. Мало данных |
| **Workers comp (травма на работе)**<br>"is my job at stake?" ([пост 527](https://www.reddit.com/r/legaladvice/comments/1worso9/)) | 4 из 454 (1%); все посты 4 из 534; похожих на клиента 4 | FAQ или минус-слово - решает фирма | Зависит от того, ведёт ли фирма workers comp. Мало данных |
| **Вопрос не виден (текст обрезан или пуст)**<br>- | 3 из 454 (1%); все посты 4 из 534; похожих на клиента 2 | - | Текст обрезан или пуст |
| **Потерянный доход**<br>"What are the odds of winning an appeal or challenging their decision?" ([пост 292](https://www.reddit.com/r/legaladvice/comments/1xjrvf3/)) ; "chances of recovering ~8 months of documented lost wages" ([пост 468](https://www.reddit.com/r/Insurance/comments/1wy5sii/)) | 3 из 454 (1%); все посты 3 из 534; похожих на клиента 2 | FAQ | FAQ: потерянный доход и чем его подтверждают. Мало данных |
| **Боль появилась позже**<br>"Would it even be coming on this long after the fact?" ([пост 28](https://www.reddit.com/r/CarAccidents/comments/1ybhh0l/)) ; "did you also experience new muscle pains and different symptoms as time passed?" ([пост 53](https://www.reddit.com/r/CarAccidents/comments/1y8olaz/)) | 2 из 454 (0%); все посты 2 из 534; похожих на клиента 2 | FAQ | FAQ: боль проявилась не сразу - зачем показаться врачу. Медицинских утверждений не делать. Мало данных |
| **Страховая тянет, молчит или отказала**<br>"insurer has ignored me for 3 weeks" ([пост 241](https://www.reddit.com/r/Insurance/comments/1xo7nud/)) | 2 из 454 (0%); все посты 2 из 534; похожих на клиента 1 | FAQ, объявление | Угол: страховая не отвечает. Мало данных |
| **Как устроен гонорар (no win no fee)**<br>"attorneys advertise no win, no fee but I'm confused about what that covers" ([пост 393](https://www.reddit.com/r/AskLegal/comments/1x6hx26/)) ; "if the case doesn't result in a recovery, do I owe anything?" ([пост 393](https://www.reddit.com/r/AskLegal/comments/1x6hx26/)) | 1 из 454 (0%); все посты 1 из 534; похожих на клиента 1 | FAQ | FAQ: что покрывает "no win, no fee", кто платит расходы при проигрыше - условиями самой фирмы. Мало данных (вопрос о гонораре чаще идёт внутри "нужен ли адвокат") |

### Что чаще спрашивают похожие на клиента

| Вопрос | Историй |
|---|---|
| Нужен ли адвокат | 46 из 260 |
| Есть ли у меня дело, можно ли подать в суд | 36 из 260 |
| Предложили выплату: соглашаться ли | 31 из 260 |
| Что делать сейчас, что говорить страховой | 22 из 260 |
| Как найти и выбрать адвоката | 18 из 260 |
| Машина: ремонт, total loss, аренда | 17 из 260 |

### Те же 260, сгруппированные по ситуациям (08.12)

Группировка по главному вопросу поста, а не по этапу дела: был ли уже оффер и идёт ли лечение, при разметке отдельно не отмечали.

| Ситуация | Историй из 260 |
|---|---|
| Решает, нужен ли юрист: нужен ли, есть ли дело, как выбрать, срок, гонорар | 104 |
| Деньги: предложили выплату (31), сколько стоит дело (15) | 46 |
| Первые дни и разговоры со страховой, спор о вине, боль позже | 31 |
| Кто заплатит: нет страховки у виновника, медсчета, потерянный доход | 25 |
| Остальное: машина, ход дела, полиция, свой полис, workers comp и прочее | 54 |

Только легковые (без пометок мотоцикл, пешеход, велосипед, rideshare, грузовик) - 197 историй: 68 (35%), 40 (20%), 24 (12%), 22 (11%), остальное 43 (22%) - близко к общему, потому что из них оно в основном и состоит. На PI вообще не переносить: историй не про ДТП всего 12.

Мотоцикл среди этих 260 - только 7 историй: по нему ситуации не ранжируются. Доли не переносятся на запрос в Google: человек на Reddit спрашивает незнакомцев, а ищущий «attorney» уже ищет юриста.

## California

Постов 66, разных историй 59, из них с травмой, по теме и без подозрения на засев 41. Похожих на клиента 19, адвокат уже есть у 15.

| Вопрос | Историй из 41 |
|---|---|
| Проблема со своим адвокатом | 10 |
| Обвиняют или подают в суд на меня | 5 |
| Что делать сейчас, что говорить страховой | 4 |
| Как найти и выбрать адвоката | 4 |
| Как идёт дело и сколько ждать | 4 |
| Нужен ли адвокат | 4 |
| Есть ли у меня дело, можно ли подать в суд | 3 |
| Спор о вине, доказательства | 2 |
| остальные группы, по одной | 5 |

Примеры: "Can I fire my current attorney and hire a new one?" ([пост 621](https://www.reddit.com/r/AskLawyers/comments/1wdo4f1/)) ; "should I sign this or should I be given a ledger before signing?" ([пост 620](https://www.reddit.com/r/legal/comments/1wdq0hi/)) ; "Should I continue with insurance or seek an attorney?" ([пост 605](https://www.reddit.com/r/legaladvice/comments/1wesuj5/)) ; "attorney says I can't pursue an injury claim?" ([пост 477](https://www.reddit.com/r/legaladvice/comments/1wwe971/)).

Выборка малая (41 история, по большинству вопросов 1-5). Видно только, что среди калифорнийских постов заметна тема проблем со своим адвокатом. Говорить, что в California это спрашивают чаще, чем в других штатах, нельзя: у большинства остальных постов штат неизвестен.

## Мотоцикл

Постов 38, разных историй 35, из них с травмой, по теме и без подозрения на засев 26. Похожих на клиента 7, адвокат уже есть у 10.

| Вопрос | Историй из 26 |
|---|---|
| Обвиняют или подают в суд на меня | 6 |
| Проблема со своим адвокатом | 4 |
| Страховки виновника нет или не хватает | 3 |
| Предложили выплату: соглашаться ли | 2 |
| Потерянный доход | 2 |
| Штраф, полиция, уголовное | 2 |
| остальные группы, по одной | 7 |

Примеры: "that's nowhere near enough" ([пост 481](https://www.reddit.com/r/legaladvice/comments/1ww3258/)) ; "Motorcyclist at Fault is Suing Me" ([пост 193](https://www.reddit.com/r/legaladvice/comments/1xstt61/)) ; "Passenger of a motorcycle accident in which I was injured" ([пост 55](https://www.reddit.com/r/legaladvice/comments/1y888t4/)).

Данных мало (26 историй). В группе "обвиняют или подают в суд на меня" из 6 историй 4 написаны водителями машин о пострадавшем мотоциклисте или столкновении с ним, 1 - мотоциклистом, 1 - не из США. Для проверки по search terms: запросы со словом motorcycle могут идти и от стороны ответчика.

## Пешеход

Постов 38, разных историй 32, из них с травмой, по теме и без подозрения на засев 28. Похожих на клиента 20, адвокат уже есть у 3.

| Вопрос | Историй из 28 |
|---|---|
| Есть ли у меня дело, можно ли подать в суд | 7 |
| Что делать сейчас, что говорить страховой | 3 |
| Нужен ли адвокат | 3 |
| Сколько может стоить дело | 3 |
| Проблема со своим адвокатом | 2 |
| Обвиняют или подают в суд на меня | 2 |
| Как найти и выбрать адвоката | 2 |
| остальные группы, по одной | 6 |

Примеры: "How much should I ask for?" ([пост 295](https://www.reddit.com/r/Insurance/comments/1xjov8t/)) ; "Can i still sue despite the hospital saying im ok?" ([пост 568](https://www.reddit.com/r/Ask_Lawyers/comments/1wjgrpt/)) ; "I was hit by a car as a pedestrian and didn't call police" ([пост 519](https://www.reddit.com/r/legaladvice/comments/1wqrzwu/)) ; "I received a citation" ([пост 117](https://www.reddit.com/r/legaladvice/comments/1y0rsmw/)).

Данных мало (28 историй). В вопросах "есть ли у меня дело" встречаются сомнения из-за своих действий или оформления: перебегал не глядя, не вызвал полицию, в больнице сказали, что всё в порядке. Это идеи для FAQ, не вывод о частоте. Пометка "пешеход" стоит и на нескольких постах водителей, сбивших пешехода.

Прочие пометки, без отдельного разбора: велосипед - 26 постов, 18 историй с травмой без подозрения на засев; rideshare - 20 постов, 15 историй с травмой без подозрения на засев; грузовик - 36 постов, 19 историй с травмой без подозрения на засев.

## Минус-слова: кандидаты

Это гипотезы по смыслу постов. Перед записью проверить каждую по отчёту search terms конкретной кампании и по тому, какие дела берёт фирма. Ничего не готово к записи. Люди на Reddit пишут не так, как ищут в Google, поэтому сами фразы придуманы по темам постов.

| Тема (историй из 454) | Кандидаты | Почему | Риск отсечь нужное |
|---|---|---|---|
| Сторона ответчика (37) | "being sued", "sued me", "served papers" | Человека обвиняют, ему нужна защита | "at fault" и "my fault" не брать: заденут "at fault driver" и "not my fault" |
| Штрафы и уголовное (21) | "dui lawyer", "traffic ticket", "plea deal" | Другая специализация | Голое "dui" отсечёт пострадавших от пьяных водителей |
| Только имущество | "diminished value", "actual cash value", "body shop" | Спор о машине без травмы | "total loss" и "rental car" не брать без проверки: об этом спрашивают и травмированные |
| Полис и взносы (11) | "insurance quote", "cheap insurance", "premium increase" | Покупают или меняют страховку | Пострадавшие тоже спрашивают, вырастет ли взнос |
| Трудовые споры (6) | "unemployment lawyer", "wrongful termination", "fmla"; "workers comp" - только если фирма его не ведёт | Трудовое право | ДТП на работе может давать и иск к третьему лицу |
| Семейное и наследство | "divorce", "custody", "probate", "child support", "paternity" | Не PI (идея из постов не по теме) | Низкий; "probate" проверить, если фирма ведёт wrongful death |
| Инвалидность и соцвыплаты | "ssi", "ssdi", "disability lawyer" | Другая практика | Фирма может вести и это |
| Прочее не PI | "legal malpractice", "landlord", "contractor fraud" | Не PI | "legal malpractice" может отсечь тех, кто ищет замену юристу |
| Свидетели, новости | "subpoena witness", "fatal crash video", "gofundme" | Не ищут юриста для себя | Низкий, но семьи погибших проверять отдельно |
| Только животное | "dog hit by car" | Пострадало животное | Хозяин тоже мог пострадать; "dog" отдельно не брать (укусы собак) |
| Не США | термины других стран (FIR, SABS) | Не наша юрисдикция | Лучше решать геотаргетингом, а не минус-словами |

## Сверка с search terms Landver 08.12

Полностью: [[Клиенты/Andverpersonalinjury/Работы/2026-12-08_reddit_vs_search_terms/10_сверка|сверка по запросам Landver]]. Один клиент, видимая часть отчёта запросов (59% расхода за 01.01-07.12, 73% за 06.10-07.12), испанские запросы не учитывались. Статус страницы не меняется.

- Вопросы в духе Reddit в запросах редки: по ДТП-запросам 01.01-07.12 все вопросные группы вместе - 6% видимого расхода. Заметна по деньгам только «сколько стоит дело / settlement».
- «Нужен ли адвокат» есть (13 разных запросов, 5 кликов); «соглашаться ли на выплату» и «проблема со своим адвокатом» почти отсутствуют.
- Из 33 минус-кандидатов 13 уже стояли в минусах, остальные 20 в запросах не встретились ни разу.
- Это не опровергает вопросы людей: ключи и минусы кампаний (`how`, `what`, `can`, `why`) многие такие запросы не пропускали.

## Что с этим делать дальше

1. Проверить по search terms конкретной кампании, есть ли там темы из таблицы и из списка минус-слов.
2. Спросить фирму: берёт ли дела от другого юриста, workers comp, только имущество, виновника без страховки.
3. Ответы FAQ пишет или проверяет юрист фирмы; тексты объявлений проходят обычную сверку фактов.
