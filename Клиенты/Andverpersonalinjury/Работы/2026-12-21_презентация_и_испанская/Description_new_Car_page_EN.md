---
status: English translation of the user-edited text, 21.12.2026
updated: 2026-12-21
---

# New Car page (california-car-accident-lawyer): what changed and what we are checking

## In short

The old page for car accidents was rebuilt completely. The address stayed the same, and the old version is kept at a backup address (/california-car-accident-lawyer-old). The new page is built around two types of visitors. Those who have already decided to call see the call button right away. Those who are not ready to call choose their situation, see what they will learn in a free case review, and then call or leave their number. This also lets us see, for the first time, what questions people come with. To build trust, we added a Google reviews widget and a short video in which Alina introduces herself.

## What we assumed before and what did not work

We built the first version of the page on the assumption that visitors need detailed blocks and a five-question quiz that leads them to a call. In practice, this did not work as we expected:

- Almost nobody used the quiz. It was started in 6 sessions out of 198, and after November 19 by no one.
- According to GA4 for 15.10-07.12, the page had 43 sessions from Google, and nobody started the form.
- The main thing we do not know is why the conversion was low. A query like "car accident lawyer" tells us nothing about the person. We cannot tell whether they were injured, whether they are looking for a lawyer now or only browsing, or what their situation is. So we could not tell whether the page answers the query badly or the wrong traffic came.

That is why the new version was made not only to convert better, but also to answer this question.

## What is on the new page and why

1. **First screen.** A headline that matches the query, "California Car Accident Lawyer", the lawyer with a photo, three reasons to choose us (knows how insurers undervalue claims, 20+ years of practice, no fee unless we win), the $38.5M result, a 4.9 Google rating, and award badges. On a computer there is a two-field form on the right, and on a phone there are two buttons: "Call now" and "Call me back". Reason: within a few seconds a person should understand who the lawyer is, why to trust them, and how to get in touch. On a phone, the form fields do not fit together with everything else.
2. **Situation choice ("Not ready to call yet?").** Six cards: I got a settlement offer, the insurance company called me, I am not sure I need a lawyer, I want to know what my case is worth, I am not sure I have a case, something else. Each one says what the person will learn in a free case review, and has "call" and "call me back" buttons. The questions come from Reddit research (454 stories of people after accidents). People most often ask whether they need a lawyer, whether they have a case, whether to accept a settlement, and what to say to the insurer. For someone who is unsure, this is a path to a call without pressure.
   Below the cards there is a separate line, "No one was hurt, only the car was damaged". It works as a traffic check. A general query like "car accident lawyer" does not show whether the person was injured. Sometimes only the car was damaged in the accident, and the firm takes cases with injuries. This line lets a person say "no one was hurt", and lets us see what share of visitors come without an injury. If there are many of them, it is a signal that the queries or ads attract the wrong audience. Then we can change the ads, negative keywords, or keywords. The subheading "If you or someone in your car was hurt" works the same way: it speaks directly to injured people. Some people may simply have read the query or the ad carelessly, and a click alone does not tell us the reason, but the share will show whether there is a problem.
3. **What happens after the call and how the fee works.** Three steps and a short explanation of the fee. Reason: people's main fears are how much it costs and what happens next. Law firm website practices put this block right after the first screen.
4. **Case results.** Three cards: $38.5M (car), $35.2M (truck), $18.5M (motorcycle), and one line saying that past results do not guarantee similar outcomes.
5. **Lawyer, team, awards.** Alina Landver, Bar number, year of admission, the video (item 7), the team photo, and six badges in one place.
6. **Reviews and widget.** A 4.9 rating without the number of reviews (competitors have more reviews, and 44-45 looks small). Next to it there is a "4.9 on Google" badge. Clicking it opens a window with Google reviews, shown three at a time, with a "show more" button, author names, and links to profiles. The window shows the page phone number, which matches the number substituted by Ringostat. The window contains 43 five-star reviews, and the data is stored in a Google table and updated manually. Why: a person choosing a lawyer needs proof from real clients and should see it without leaving the page. On a phone, the badge is raised above the bottom bar so it does not cover the buttons. For the live version we plan to connect the Google API so that reviews update automatically. This requires access to the Google Business Profile and a Google Cloud project.
7. **Alina's video.** In the lawyer block, after the paragraph about her practice and before the team photo, there is a short 20-second video in which Alina talks about herself and how the firm works. Subtitles are built into the video, so it can be watched without sound. The video does not start by itself and plays on click. Mentions of offices and "co-founder" were left out of the clip, because we did not find confirmation for them on the client's websites. Why: on law firm pages, people want to see and hear the person they will trust with their case.
8. **Questions and answers.** Eight questions. Two were added: what to do if the at-fault driver has no insurance or drove away, and what happens to medical bills. These come up often on Reddit.
9. **Final call to action.** A form and a call button for those who read to the end.
10. **Bottom bar on the phone.** A call button and "call me back", which appears after scrolling.

## What we are checking

Three questions:

1. **Do people come with an injury?** The subheading of the situation block is addressed to people who were hurt. The "No one was hurt" line shows what share of those who click something in this block came without an injury. This is a signal, not a conclusion. It will help us decide whether to change the ads and keywords.
2. **What situations do people come with?** The clicks on the cards show what concerns them: payout, insurer, whether they need a lawyer, the value of the case. We did not know this before: a broad query does not show what is behind it.
3. **Does the situation choice help those who are not ready to call right away?** We compare the share of visitors who started the form, called, or left a request with the figures of the old page.

## How we track it

- Clicks on the situation cards: which situation people choose (settlement offer, insurer call, need for a lawyer, case value, whether there is a case, something else).
- Clicks on "No one was hurt, only the car was damaged": it shows what share of visitors came without an injury.
- Form starts and form submissions. The chosen situation is sent with the request, so a request can be linked to a situation.
- Phone clicks and Ringostat calls, split by source.
- Reviews widget: how many people open the reviews window and how many of them then call or leave a request.
- Alina's video: how many people start the video and how far they watch.
- Overall picture for the page: block views, time on the page, and the share of visitors who reached the form.
