/*
 * keywordtool_collect.js - сбор подсказок с https://keywordtool.io/ (бесплатная версия).
 * Только чтение. Запускается в консоли / javascript_tool на любой странице keywordtool.io.
 * Регион и язык берутся из формы сайта: перед запуском один раз выберите их и сделайте любой поиск.
 * Поиск идёт настоящей формой сайта внутри скрытого iframe (отправка копии формы из родительской
 * страницы не работает: возвращается прежняя выдача), вкладки переключаются кликом, "Load More"
 * нажимается до конца. Итог копится в localStorage, повторный запуск пропускает собранное.
 * При проверке "не бот", капче, лимите, входе или непонятной странице сбор останавливается,
 * ничего не обходит (08.12: проверка появилась на 77-й странице подряд).
 *
 * Запуск (после вставки этого файла):
 *   KT.start({ phrases: ['фраза 1', 'фраза 2'], types: [1, 3, 6] });  // 1 подсказки, 3 вопросы, 6 предлоги
 *   KT.start({ phrases: ['фраза 3'], types: [1] });                   // добавить в ту же копилку
 *   KT.status();          // ход сбора (опрашивать короткими вызовами, ожидания не длиннее ~60 с на вызов)
 *   KT.stop();            // остановить после текущей страницы
 *   KT.exportFile('kt_raw.json');  // выгрузить всё одним файлом (скачивание из страницы)
 *   KT.clear();           // очистить копилку
 *
 * Особенности выдачи:
 *   - первой строкой таблицы идёт сама стартовая фраза и она входит в счётчик "Total ...";
 *     подсказка ли это Google, по странице не видно;
 *   - в таблице есть одна пустая служебная строка;
 *   - к части фраз прилипает ставка "$..." - чистится, исходные строки складываются в dollars;
 *   - после работы проверить, что status().mismatch пуст.
 * Вкладку держать видимой: в фоновой Chrome замедляет таймеры.
 */
(() => {
  const STORE = 'kt_collect_v1';
  const TABS = { 1: 'подсказки', 3: 'вопросы', 6: 'предлоги' };
  const LABEL = { 1: 'Keywords', 3: 'Questions', 6: 'Prepositions' };
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const load = () => JSON.parse(localStorage.getItem(STORE) || '{"pages":{}}');
  const save = s => localStorage.setItem(STORE, JSON.stringify(s));
  const state = { running: false, stopAsked: false, queue: 0, done: 0, current: '', error: null };
  const clean = t => t.replace(/\s+/g, ' ').replace(/(\s*\$\s?\d[\d.,]*(\s*-\s*\$?\s?\d[\d.,]*)?)+\s*$/, '').trim();

  function getFrame() {
    let f = document.getElementById('kt_frame');
    if (!f) {
      f = document.createElement('iframe');
      f.id = f.name = 'kt_frame';
      f.style.cssText = 'position:fixed;left:-3000px;top:0;width:1400px;height:900px;';
      document.body.appendChild(f);
    }
    return f;
  }
  function doc() {
    try { return getFrame().contentDocument; }
    catch (e) { throw new Error('страница ушла на другой домен'); }
  }

  const totalOf = (d, type) => {
    const m = d.body.innerText.match(new RegExp('Total ' + LABEL[type] + '\\s*([\\d,]+)'));
    return m ? Number(m[1].replace(/,/g, '')) : null;
  };
  const isEmpty = d => /Sorry, Google does not provide/i.test(d.body.innerText);
  const rawRows = d => [...d.querySelectorAll('tbody tr')]
    .map(r => (r.cells[1] ? r.cells[1].innerText.replace(/\s+/g, ' ').trim() : '')).filter(Boolean);
  const moreButton = d => [...d.querySelectorAll('button, a')]
    .find(e => /^\s*load more/i.test(e.textContent) && e.textContent.trim().length < 40 && e.offsetParent);
  const val = (d, n) => { const e = d.querySelector('form input[name="' + n + '"]'); return e ? e.value : null; };
  const formOf = d => d && d.querySelector('form[action$="/google"]');
  const forSeed = (d, seed) => d.title.toLowerCase().includes('"' + seed.toLowerCase() + '"');
  const shown = (d, type) => val(d, 'search_type') === String(type) &&
    (isEmpty(d) || (totalOf(d, type) !== null && rawRows(d).length > 0));

  async function waitFor(ready) {
    for (let i = 0; i < 80; i++) {           // до ~40 с
      await sleep(500);
      const d = doc();
      if (d && d.body && d.readyState === 'complete' && ready(d)) { await sleep(1500); return doc(); }
    }
    const d = doc();
    throw new Error('нет ожидаемой выдачи (проверка "не бот"/капча/лимит/вход?): ' +
      (d && d.body ? d.title + ' | ' + d.body.innerText.slice(0, 300) : 'пусто'));
  }

  async function open(seed, type) {
    let d = doc();
    if (!(formOf(d) && d.readyState === 'complete')) {
      getFrame().src = '/';
      d = await waitFor(x => !!formOf(x));
    }
    if (!forSeed(d, seed)) {
      const form = formOf(d);
      const input = form.querySelector('input[name="keyword"]');
      input.value = seed;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      const st = form.querySelector('input[name="search_type"]');
      if (st) st.value = String(type);
      form.querySelector('button[type="submit"]').click();
      d = await waitFor(x => forSeed(x, seed) && (isEmpty(x) || x.querySelectorAll('tbody tr').length > 0));
    }
    if (!shown(d, type)) {
      const link = d.querySelector('a.nav-link[data-search-type="' + type + '"]');
      if (!link) throw new Error('нет вкладки ' + type);
      link.click();
      d = await waitFor(x => forSeed(x, seed) && shown(x, type));
    }
    return d;
  }

  async function page(seed, type) {
    const d = await open(seed, type);
    const location = (d.querySelector('select[name="location"]') || {}).value;
    const language = (d.querySelector('select[name="language"]') || {}).value;
    if (isEmpty(d)) return { total: 0, rows: [], location, language };
    let clicks = 0;
    for (let btn = moreButton(d); btn && clicks < 60; btn = moreButton(d)) {
      const before = d.querySelectorAll('tbody tr').length;
      btn.click();
      clicks++;
      let grown = false;
      for (let i = 0; i < 30 && !grown; i++) {
        await sleep(500);
        grown = doc().querySelectorAll('tbody tr').length > before;
      }
      if (!grown) break;
      await sleep(700);
    }
    const last = doc();
    const total = totalOf(last, type);
    let raw = rawRows(last);
    if (raw.length > total && raw[0].toLowerCase() === seed.toLowerCase()) raw = raw.slice(1);
    return { total, rows: raw.map(clean).filter(Boolean), clicks, dollars: raw.filter(t => t.includes('$')), location, language };
  }

  async function start({ phrases, types = [1, 3, 6], pauseMs = 2000 }) {
    if (state.running) return 'уже идёт';
    const store = load();
    const jobs = [];
    for (const seed of phrases) for (const t of types) if (!store.pages[seed + '|' + t]) jobs.push([seed, t]);
    Object.assign(state, { running: true, stopAsked: false, queue: jobs.length, done: 0, error: null });
    (async () => {
      for (const [seed, type] of jobs) {
        if (state.stopAsked) break;
        state.current = seed + ' | ' + TABS[type];
        try {
          const res = await page(seed, type);
          const s = load();
          s.pages[seed + '|' + type] = Object.assign({ seed, tab: TABS[type], at: new Date().toISOString() }, res);
          save(s);
          state.done++;
        } catch (e) {
          state.error = state.current + ': ' + e.message;
          break;
        }
        await sleep(pauseMs + Math.random() * 800);
      }
      state.running = false;
    })();
    return 'запущено страниц: ' + jobs.length;
  }

  function status() {
    const p = Object.values(load().pages);
    return JSON.stringify({
      running: state.running, done: state.done, queue: state.queue, current: state.current,
      error: state.error && state.error.replace(/[?&=]/g, ' ').slice(0, 300),
      stored: p.length, rows: p.reduce((n, x) => n + x.rows.length, 0),
      clicks: p.reduce((n, x) => n + (x.clicks || 0), 0),
      mismatch: p.filter(x => x.rows.length !== x.total).map(x => x.seed + '|' + x.tab + ' ' + x.rows.length + '/' + x.total),
      loc: [...new Set(p.map(x => x.location + ' ' + x.language))],
      hidden: document.hidden
    });
  }

  function exportFile(name = 'kt_raw.json') {
    const blob = new Blob([JSON.stringify(load())], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    return name + ', байт: ' + blob.size;
  }

  window.KT = {
    start, status, exportFile,
    stop: () => { state.stopAsked = true; return 'остановлю после текущей страницы'; },
    clear: () => { localStorage.removeItem(STORE); return 'очищено'; }
  };
  return 'KT готов; страниц в копилке: ' + Object.keys(load().pages).length;
})();
