/**
 * Demo data for the Landver Law reviews widget: fills the sheet created by createTemplate() (Code_Sheet.gs).
 * Source: public Google Maps card of Landver Law, read 2026-12-21 (rating 4.9, 44 reviews).
 * Only reviews rated 4-5 are copied (verbatim, not edited); the card also has a 1-star review (Kim Johnson, 3 months ago)
 * that is NOT copied - see ИНСТРУКЦИЯ_демо_через_таблицу.md.
 * Run seedLandver() once after createTemplate().
 */
function seedLandver() {
  var ss = SpreadsheetApp.openById(PropertiesService.getScriptProperties().getProperty('SHEET_ID'));
  var info = ss.getSheetByName('Info');
  info.getRange(2, 2, 7, 1).setValues([
    [4.9],
    [44],
    ['Landver Law'],
    ['Personal injury attorney'],
    ['8730 Wilshire Blvd #416, Beverly Hills, CA 90211, United States'],
    ['(888) 302-5461'],
    ['+18883025461']
  ]);

  var R = [
    ['Alpaka', 5, '5 months ago', "A car hit me while I was walking home from work. I had a broken ankle, two surgeries, and almost five months before I could walk normally again. My sister found Landver Law and made the call on my behalf while I was still in the hospital. By the time I was thinking clearly enough to deal with anything, the law firm already had a plan in place. They handled every detail, the medical liens, helped me get a loan, and handled communications with the insurance company while I focused entirely on getting better. When it was all resolved, the settlement covered my surgeries, rehabilitation, and the income I lost during recovery. I'm genuinely grateful for how Landver Law handled my case and I got an amazing settlement."],
    ['Daxen Thorne', 5, '5 months ago', "I was stopped at a red light when another driver slammed into the back of my SUV. At first, the insurance company acted like my neck pain wasn't that serious and offered a settlement that wouldn't have covered all my treatment. A coworker recommended Landver Law, and I'm glad I listened. They took over every conversation with the insurance adjuster, helped me find the right doctors, and kept me informed throughout the case. About nine months later, we reached a settlement that covered my medical expenses, physical therapy, and the time I missed from work. The entire experience was much less stressful because of their team."],
    ['PARUL TRIPATHI', 5, '5 months ago', "I got rear-ended on I-95 and ended up with a herniated disc. I had no idea what I was doing the other driver's insurance was already calling me within 24 hours trying to get a recorded statement. A friend referred me to Landver Law, and I called that same night. My attorney Alina Landver called me back first thing in the morning. From that point on, I didn't talk to the insurance company and her team handled everything. It took about eight months, but we settled for significantly more than the insurance company’s initial offer. Honestly I didn't know what to expect going in, but I'd recommend Landver Law without hesitation."],
    ['Jarmil Hrubý', 5, '4 months ago', "I was riding my bicycle when a driver opened their car door directly into my path. I suffered a fractured elbow and needed surgery, and I had no idea how complicated the insurance process would become. Landver Law stepped in immediately, gathered witness statements, obtained nearby security camera footage, and built a strong case. Every member of their office treated me with respect and kept me informed from beginning to end. They recovered compensation for my surgery, rehabilitation, lost wages, and future medical care. I’m incredibly thankful I chose them to represent me."],
    ['Bhaskar Kalita', 5, '5 months ago', "I was in an Uber when the driver ran a red light. Landver Law traced the coverage, filed a lawsuit, and kept me updated throughout the entire process. I had soft tissue injuries in my neck and shoulder and missed almost two months of work. Landver Law recovered my lost wages and covered all my medical bills. The whole team was easy to reach and never made me feel like I was bothering them."],
    ['Nureet Cohen', 5, 'a year ago', "Landver Law Personnel, and especially Alina Landver came to my, and my family rescue several times in the past 10 years. No matter if the case is big or small, we always felt we are treated with the best advise. Alina Landver is a smart, knowledgeable and hard working individual. Always ready to listen and act on our behalf."],
    ['A Google User', 5, 'a year ago', "Sincerely, this is an honest review. I have been in an accident before a while back and received a hot pack on my back and minimal compensation. But, Landver law sent me to the best caretakers and specialists in recovery care. Additionally, I received ten times the compensation I have ever received due to their willingness to be honest about my case and do the extra that other attorneys won’t do and I can show proof"],
    ['Elizabeth Buzzini', 5, 'Edited a year ago', "This is a very good law group. I had some issues with understanding personal injury case that I had and they guided me in the care that I needed to receive. In order to feel better and move my case along and heal. Any questions that I had they can you answer through a call or an email which is actually pretty easy and they get back to you. I know all cases are different , whether they’re large or small. They have immediate care in getting your needs , also very professional when taking care of claims with your doctors and getting all of the records that you need"],
    ['Richard Stewart', 5, '2 years ago', "I cannot give enough accolades to Alina and her staff. Alina and Joy are experts when it comes to personal injury. I was rear ended with enough force to push me into the car in front of me. One phone call to Alina and I had the right auto body shop, medical, and therapeutic care I needed. They were always available for questions and know how insurance works. I never had to deal with the insurance companies. My vehicle and my health were the their priorities. By the time my case was resolved I felt great, car was good as new, with a great financial settlement. Thank you Alina for all your hard work."]
  ];
  var rev = ss.getSheetByName('Reviews');
  rev.getRange(2, 1, R.length, 4).setValues(R);
  console.log('Seeded: ' + R.length + ' reviews. ' + ss.getUrl());
}
