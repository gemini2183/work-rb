
(function(){
  "use strict";

  function updateLandverForm() {
    var section = document.getElementById(
      "ldv-form-section"
    );

    if (!section) return;

    var headingRec = section.closest(
      '.r, [id^="rec"]'
    );

    if (!headingRec) return;

    var formRec = headingRec.nextElementSibling;

    if (!formRec || !formRec.querySelector('form.t-form')) {
      return;
    }

    formRec.classList.add("ldv2-native");

    var form = formRec.querySelector('form.t-form');

    if (!form) return;

    /* Update visible field labels */
    var groups = form.querySelectorAll(
      '.t-input-group'
    );

    groups.forEach(function(group) {
      var input = group.querySelector(
        'input:not([type="hidden"])'
      );

      if (!input) return;

      var name = (input.getAttribute('name') || '')
        .toLowerCase();

      var type = (input.getAttribute('type') || '')
        .toLowerCase();

      var label = group.querySelector(
        '.t-input-title'
      );

      if (
        name === 'name' ||
        name === 'firstname' ||
        name === 'first_name'
      ) {
        if(label) label.textContent = 'Your name';
        input.placeholder = 'Enter your name';
      }

      if (
        type === 'tel' ||
        name === 'phone' ||
        name === 'tel'
      ) {
        if(label) label.textContent = 'Phone number';
        input.setAttribute(
          'aria-label',
          'Phone number'
        );
        /* Keep the Tilda phone mask intact */
      }
    });

    /* Change button label */
    var button = form.querySelector('.t-submit');

    if (button) {
      button.textContent = 'Get My Free Case Review';
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener(
      'DOMContentLoaded',
      updateLandverForm
    );
  } else {
    updateLandverForm();
  }

  window.addEventListener('load',updateLandverForm);
})();


/* ===== BLOCK ===== */


(function(){
  "use strict";

  var root = document.getElementById('ldvq5-card');
  if (!root || root.dataset.ready) return;
  root.dataset.ready = '1';

  var PHONE = '(844) 452-9465';

  /* Fallback phone — DO NOT REMOVE */
  var PHONE_URL = 'tel:+18444529465';

  var QUESTIONS = [
    {
      key:'injury_type',
      name:'Injury',
      question:'What was the most serious injury?',
      hint:'Pick the closest one. You can explain details later.',
      options:[
        ['head','Head or brain injury'],
        ['spine','Neck or back (spine)'],
        ['fracture','Broken bone'],
        ['soft','Soft tissue (sprain, whiplash, bruising)'],
        ['other','Other / not sure yet']
      ]
    },
    {
      key:'treatment_status',
      name:'Treatment',
      question:'Where is your treatment right now?',
      hint:'This is not a medical diagnosis.',
      options:[
        ['hospital','Hospital or ER so far'],
        ['ongoing','Ongoing treatment (doctor, therapy)'],
        ['surgery','Surgery recommended or completed'],
        ['none','No treatment yet'],
        ['diagnosing','Still being diagnosed']
      ]
    },
    {
      key:'work_missed',
      name:'Missed work',
      question:'Have you missed work?',
      hint:'Include reduced hours.',
      options:[
        ['none','No'],
        ['days','A few days'],
        ['weeks','Several weeks'],
        ['cant',"I can't return to my job"]
      ]
    },
    {
      key:'fault',
      name:'Fault',
      question:'Who was at fault?',
      hint:'Not sure is a fine answer.',
      options:[
        ['other','The other driver'],
        ['shared','Shared or disputed'],
        ['unsure',"I'm not sure"]
      ]
    },
    {
      key:'insurer_status',
      name:'Insurer',
      question:'Has an insurance company contacted you?',
      hint:"Yours or the other driver's.",
      options:[
        ['none','No, not yet'],
        ['statement','Yes, they asked for a statement'],
        ['offer',"Yes, they made an offer (I haven't signed)"],
        ['signed','I already signed something']
      ]
    }
  ];

  var answers = {};
  var step = 0;
  var started = false;
  var transitioning = false;

  function track(event,extra) {
    var data = extra || {};
    data.event = event;
    (window.dataLayer=window.dataLayer||[]).push(data);
  }

  function make(tag,cls,txt) {
    var el = document.createElement(tag);
    if(cls) el.className=cls;
    if(txt !== undefined) el.textContent=txt;
    return el;
  }

  function add(parent,tag,cls,txt) {
    var e=make(tag,cls,txt);
    parent.appendChild(e);
    return e;
  }

  function getLabel(q,value) {
    var found=q.options.find(function(o){
      return o[0] === value;
    });
    return found ? found[1] : '';
  }

  function getTier(a) {
    if (
      a.treatment_status === 'none' ||
      a.treatment_status === 'diagnosing'
    ) return 'developing';

    if (
      a.treatment_status === 'surgery' ||
      a.injury_type === 'head' ||
      a.work_missed === 'cant' ||
      (
        ['spine','fracture'].indexOf(a.injury_type)>-1 &&
        ['hospital','ongoing'].indexOf(a.treatment_status)>-1
      )
    ) return 'serious';

    return 'moderate';
  }

  function getPersonal(a) {
    if(a.insurer_status==='signed')
      return 'You already signed something. Tell the attorney what you signed, because it may affect your options.';

    if(a.insurer_status==='offer')
      return 'An offer is on the table. Before accepting it, consider whether it accounts for your injuries and future needs.';

    if(a.insurer_status==='statement')
      return 'An insurer asked for a statement. Your obligations may differ depending on which insurer is asking.';

    if(a.treatment_status==='none')
      return "Treatment hasn't started. Consider seeking appropriate medical evaluation and keeping records of your symptoms.";

    return 'An insurer may contact you soon. Understanding your obligations and options can help you prepare.';
  }

  function summary() {
    var parts=[];

    QUESTIONS.forEach(function(q){
      if(answers[q.key]){
        parts.push(
          q.name+': '+getLabel(q,answers[q.key])
        );
      }
    });

    if(parts.length === QUESTIONS.length) {
      parts.push('Result: '+getTier(answers));
    }

    return parts.join(' | ');
  }

  /*
   SYNC ANSWERS WITH NATIVE TILDA FORMS
  */

  function syncForms(source) {
    var values={
      injury_type:'',
      treatment_status:'',
      work_missed:'',
      fault:'',
      insurer_status:'',
      result_tier:'',
      quiz_summary:summary()
    };

    QUESTIONS.forEach(function(q){
      if(answers[q.key]){
        values[q.key]=getLabel(
          q,answers[q.key]
        );
      }
    });

    if(Object.keys(answers).length===QUESTIONS.length){
      values.result_tier=getTier(answers);
    }

    if(source) values.cta_source=source;

    document.querySelectorAll('form.t-form')
      .forEach(function(form){

        Object.keys(values).forEach(function(key){

          var field=form.querySelector(
            '[name="'+key+'"]'
          );

          if(!field) {
            field=document.createElement('input');
            field.type='hidden';
            field.name=key;
            form.appendChild(field);
          }

          field.value=values[key];

          if(field.type!=='hidden'){
            field.dispatchEvent(new Event(
              'input',{bubbles:true}
            ));
            field.dispatchEvent(new Event(
              'change',{bubbles:true}
            ));
          }
        });
      });

    try {
      sessionStorage.setItem(
        'landver_car_quiz',
        JSON.stringify(answers)
      );
    } catch(e) {}
  }

  function progress() {
    var bar=add(root,'div','ldvq5__progress');

    bar.setAttribute(
      'aria-label',
      'Question '+(step+1)+' of 5'
    );

    for(var i=0;i<5;i++){
      add(
        bar,'span',
        i<=step?'active':''
      );
    }
  }

  function focusQuestion() {
    var h=root.querySelector(
      '.ldvq5__question,.ldvq5__result-title'
    );

    if(h){
      h.setAttribute('tabindex','-1');

      try {
        h.focus({preventScroll:true});
      } catch(e) {
        h.focus();
      }
    }
  }

  function renderQuestion() {
    root.innerHTML='';

    var q=QUESTIONS[step];

    progress();

    add(
      root,'p','ldvq5__step',
      'Question '+(step+1)+' of 5'
    );

    add(
      root,'h3','ldvq5__question',
      q.question
    );

    add(
      root,'p','ldvq5__hint',
      q.hint
    );

    var group=add(
      root,'div','ldvq5__options'
    );

    group.setAttribute('role','group');
    group.setAttribute('aria-label',q.question);

    q.options.forEach(function(opt){

      var btn=add(
        group,'button',
        'ldvq5__option',
        opt[1]
      );

      btn.type='button';

      if(answers[q.key]===opt[0]){
        btn.classList.add('selected');
      }

      btn.addEventListener(
        'click',
        function(){
          choose(opt[0],btn);
        }
      );
    });

    if(step>0){
      var back=add(
        root,'button',
        'ldvq5__back',
        '← Back'
      );

      back.type='button';

      back.addEventListener(
        'click',
        function(){
          step--;
          renderQuestion();
          focusQuestion();
        }
      );
    }
  }

  function choose(value,btn) {
    if(transitioning) return;
    transitioning=true;

    var q=QUESTIONS[step];

    if(!started){
      started=true;
      track('quiz_start',{
        quiz_name:'landver_car'
      });
    }

    answers[q.key]=value;

    root.querySelectorAll('.ldvq5__option')
      .forEach(function(b){
        b.classList.remove('selected');
      });

    btn.classList.add('selected');

    track('quiz_step',{
      quiz_step:step+1,
      quiz_question:q.key,
      quiz_answer:value
    });

    syncForms();

    setTimeout(function(){

      if(step<QUESTIONS.length-1){
        step++;
        renderQuestion();
      } else {
        step=QUESTIONS.length;
        renderResult();
      }

      transitioning=false;
      focusQuestion();

    },170);
  }

  /*
   RINGOSTAT PHONE SYNC
   Reads current phone and text from hero_call.
   Preserves the fallback PHONE_URL.
  */

  function syncCallButton(call) {
    var live=document.querySelector(
      'a[data-ldv-cta="hero_call"]'
    );

    if(live){
      call.href=live.getAttribute('href');
      call.textContent=live.textContent
        .replace(/\s+/g,' ').trim();
    }else{
      call.href=PHONE_URL;
    }
  }

  function renderResult() {
    root.innerHTML='';

    var tier=getTier(answers);

    var titles={
      serious:'Your answers suggest a potentially serious injury situation.',
      moderate:'Your answers suggest a situation worth reviewing with an attorney.',
      developing:'Your injury picture is still developing.'
    };

    track('quiz_complete',{
      quiz_name:'landver_car',
      result_tier:tier,
      insurer_status:answers.insurer_status,
      treatment_status:answers.treatment_status
    });

    syncForms();

    add(
      root,'h3','ldvq5__result-title',
      titles[tier]
    );

    add(
      root,'p','ldvq5__text',
      'These answers cannot determine the legal value of your claim, diagnose an injury, or establish liability. An attorney can review your individual circumstances.'
    );

    var chips=add(
      root,'div','ldvq5__chips'
    );

    QUESTIONS.forEach(function(q){
      var chip=add(
        chips,'span','ldvq5__chip'
      );

      add(
        chip,'b','',q.name+': '
      );

      chip.appendChild(
        document.createTextNode(
          getLabel(q,answers[q.key])
        )
      );
    });

    add(
      root,'h3','ldvq5__subhead',
      '3 things to be careful about after a crash'
    );

    var mistakes=add(
      root,'ol','ldvq5__mistakes'
    );

    [
      'Giving an inaccurate or incomplete recorded statement without understanding your obligations.',
      'Failing to document symptoms, treatment and how the injuries affect your daily life.',
      'Accepting a settlement and signing a release without understanding what claims it resolves.'
    ].forEach(function(item){
      add(mistakes,'li','',item);
    });

    add(
      root,'p','ldvq5__personal',
      getPersonal(answers)
    );

    add(
      root,'h3','ldvq5__subhead',
      'Get a free review of your case with an attorney'
    );

    add(
      root,'p','ldvq5__text',
      'Call or leave your number. An attorney can explain the issues relevant to your case and possible next steps.'
    );

    var ticks=add(
      root,'ul','ldvq5__ticks'
    );

    [
      'What applies to your individual situation',
      'What information and documents may matter',
      'Possible next steps under California law',
      'What to consider before accepting an offer'
    ].forEach(function(t){
      add(ticks,'li','',t);
    });

    add(
      root,'p','ldvq5__fee',
      'No fee unless we win.'
    );

    var btns=add(
      root,'div','ldvq5__buttons'
    );

    /* FORM CTA */

    var form=add(
      btns,'a',
      'ldvq5__button ldvq5__button--main',
      'Get my free case review'
    );

    form.href='#ldv-form';

    form.addEventListener(
      'click',
      function(){
        syncForms('quiz_result');

        track('quiz_cta',{
          cta:'form',
          result_tier:tier
        });
      }
    );

    /* PHONE CTA — DYNAMIC RINGOSTAT NUMBER */

    var call=add(
      btns,'a',
      'ldvq5__button ldvq5__button--call',
      'Call '+PHONE+' · 24/7'
    );

    /* NEW: Copy current number and text
       from the hero call button */

    syncCallButton(call);

    call.addEventListener(
      'click',
      function(){
        /* Refresh immediately before the call
           in case Ringostat changed the number */
        syncCallButton(call);

        track('quiz_cta',{
          cta:'call',
          result_tier:tier
        });
      }
    );

    add(
      root,'p','ldvq5__fine',
      'Free. No obligation. This is general information, not legal or medical advice, a settlement prediction, or a guarantee of representation. Submitting a form does not by itself create an attorney-client relationship.'
    );

    var restart=add(
      root,'button',
      'ldvq5__restart',
      'Change my answers'
    );

    restart.type='button';

    restart.addEventListener(
      'click',
      function(){
        track('quiz_restart',{
          quiz_name:'landver_car'
        });

        step=0;
        renderQuestion();
        focusQuestion();
      }
    );
  }

  /*
   RESTORE ANSWERS
  */

  try {
    var saved=sessionStorage.getItem(
      'landver_car_quiz'
    );

    if(saved){
      var parsed=JSON.parse(saved);

      if(parsed && typeof parsed==='object'){

        QUESTIONS.forEach(function(q){
          if(q.options.some(function(o){
            return o[0]===parsed[q.key];
          })){
            answers[q.key]=parsed[q.key];
          }
        });
      }
    }
  } catch(e) {}

  function restoreForms() {
    syncForms();
  }

  renderQuestion();

  if(document.readyState==='loading'){
    document.addEventListener(
      'DOMContentLoaded',
      restoreForms
    );
  } else {
    restoreForms();
  }

  window.addEventListener(
    'pageshow',
    restoreForms
  );

  window.landverQuizSync=syncForms;

})();


/* ===== BLOCK ===== */


(function () {
  "use strict";

  /* =====================================
     IMAGE URLS FROM TILDA
  ===================================== */

  var IMAGES = {
    accident:
      "https://static.tildacdn.net/tila6530-3335-4137-b936-666438363966/landver_accident_no_.webp",

    legal:
      "https://static.tildacdn.net/tila3935-6566-4461-b235-326364613238/landver_legal_office.webp",

    insurance:
      "https://static.tildacdn.net/tila3838-3533-4565-a532-303733633138/landver_insurance_no.webp",

    california:
      "https://static.tildacdn.net/tila6434-3533-4135-a433-626566353864/landver_california_n.webp"
  };

  /* =====================================
     CREATE IMAGE ELEMENT
  ===================================== */

  function createPhoto(url, alt, priority) {
    var figure = document.createElement("figure");
    figure.className = "ldvmedia__photo";

    var img = document.createElement("img");
    img.src = url;
    img.alt = alt;
    img.loading = priority ? "eager" : "lazy";
    img.decoding = "async";
    img.width = 768;
    img.height = 512;

    figure.appendChild(img);

    return figure;
  }

  /* =====================================
     CREATE TWO-COLUMN LAYOUT

     The existing HTML elements are MOVED,
     not cloned, so buttons and IDs remain
     intact.
  ===================================== */

  function createSplit(section, elements, photo, photoFirst) {
    if (!section || !elements.length) return;

    if (section.querySelector(".ldvmedia__split")) {
      return;
    }

    var split = document.createElement("div");
    split.className = "ldvmedia__split";

    var content = document.createElement("div");
    content.className = "ldvmedia__content";

    var first = elements[0];

    first.parentNode.insertBefore(split, first);

    elements.forEach(function(el) {
      if (el) content.appendChild(el);
    });

    if (photoFirst) {
      split.appendChild(photo);
      split.appendChild(content);
    } else {
      split.appendChild(content);
      split.appendChild(photo);
    }
  }

  /* =====================================
     SECTION 1 — INSURANCE COMPANIES
  ===================================== */

  function setupInsurance() {
    var section = document.getElementById("ldv-insurers");
    if (!section) return;

    var cards = section.querySelector(".ldv3__insurance");
    if (!cards) return;

    var photo = createPhoto(
      IMAGES.insurance,
      "Insurance claim paperwork and car accident documentation"
    );

    createSplit(
      section,
      [cards],
      photo,
      true
    );
  }

  /* =====================================
     SECTION 2 — HOW IT WORKS
  ===================================== */

  function setupHow() {
    var section = document.getElementById("ldv-how");
    if (!section) return;

    var steps = section.querySelector(".ldv3__steps");
    var buttons = section.querySelector(".ldv3__buttons");

    if (!steps || !buttons) return;

    var photo = createPhoto(
      IMAGES.legal,
      "Professional California law office with legal documents and scales of justice"
    );

    createSplit(
      section,
      [steps, buttons],
      photo,
      false
    );
  }

  /* =====================================
     SECTION 3 — CAR ACCIDENT CASES
  ===================================== */

  function setupCases() {
    var section = document.getElementById("ldv-situations");
    if (!section) return;

    var cases = section.querySelector(".ldv4__cases");
    var note = section.querySelector(".ldv4__note");
    var buttons = section.querySelector(".ldv4__buttons");

    if (!cases) return;

    var elements = [cases];

    if (note) elements.push(note);
    if (buttons) elements.push(buttons);

    var photo = createPhoto(
      IMAGES.accident,
      "Two damaged vehicles following a California car collision"
    );

    createSplit(
      section,
      elements,
      photo,
      true
    );
  }

  /* =====================================
     SECTION 4 — FINAL CTA
  ===================================== */

  function setupFinal() {
    var section = document.getElementById("ldv-final");
    if (!section) return;

    var inner = section.querySelector(".ldv6__inner");
    if (!inner) return;

    var title = inner.querySelector(".ldv6__title");
    var lead = inner.querySelector(".ldv6__lead");
    var ticks = inner.querySelector(".ldv6__ticks");
    var fee = inner.querySelector(".ldv6__fee");
    var buttons = inner.querySelector(".ldv6__buttons");
    var fine = inner.querySelector(".ldv6__fine");

    if (!title || !lead || !buttons) return;

    var elements = [title,lead];

    if (ticks) elements.push(ticks);
    if (fee) elements.push(fee);
    elements.push(buttons);
    if (fine) elements.push(fine);

    var photo = createPhoto(
      IMAGES.california,
      "Los Angeles California skyline at golden hour with palm trees"
    );

    createSplit(
      section,
      elements,
      photo,
      false
    );
  }

  /* =====================================
     INITIALIZATION
  ===================================== */

  function initializePhotos() {
    setupInsurance();
    setupHow();
    setupCases();
    setupFinal();
  }

  if (document.readyState === "loading") {
    document.addEventListener(
      "DOMContentLoaded",
      initializePhotos
    );
  } else {
    initializePhotos();
  }

})();
