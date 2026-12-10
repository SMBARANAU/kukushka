/* Кукушка — отрывной календарь анекдотов. Без зависимостей.
   Данные лежат рядом: data/latest.json (свежие листки и список дней) и
   data/days/ГГГГ-ММ-ДД.json (архив по дням). Все часы — по московскому времени. */
(() => {
  'use strict';

  const HOUR = 3600e3;
  const MSK = 3 * HOUR;
  const MONTHS = ['январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь'];
  const MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];
  const WEEKDAYS = ['Воскресенье', 'Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота'];
  const TITLE = document.title;

  const $ = id => document.getElementById(id);
  const pad2 = n => String(n).padStart(2, '0');
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };

  const store = {
    get(key, fallback) {
      try {
        const raw = localStorage.getItem('kukushka:' + key);
        return raw === null ? fallback : JSON.parse(raw);
      } catch { return fallback; }
    },
    set(key, value) {
      try { localStorage.setItem('kukushka:' + key, JSON.stringify(value)); } catch { /* приватный режим */ }
    },
  };

  const state = {
    jokes: new Map(),        // id листка -> листок
    index: {},               // день -> сколько листков
    loadedDays: new Set(),   // дни, архив которых уже загружен
    total: 0,
    since: null,
    slot: null,              // какой листок сейчас на календаре (мс, начало часа)
    follow: true,            // показывать ли свежий листок, как только он выйдет
    view: 'pad',
    latest: undefined,       // самый свежий открытый листок
    hourSeen: 0,
    ready: false,
    failed: false,
    favs: store.get('favs', []),
    sound: store.get('sound', false),
  };

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

  // ------------------------------------------------------------ время

  const msk = ms => new Date(ms + MSK);                       // читать через getUTC*
  const dayKey = ms => msk(ms).toISOString().slice(0, 10);
  const dayStart = key => Date.parse(key + 'T00:00:00Z') - MSK;
  const slotId = ms => msk(ms).toISOString().slice(0, 13).replace(/[-T]/g, '');
  const idSlot = id => Date.UTC(+id.slice(0, 4), +id.slice(4, 6) - 1, +id.slice(6, 8), +id.slice(8, 10)) - MSK;
  const nowSlot = () => Math.floor(Date.now() / HOUR) * HOUR;
  const todayKey = () => dayKey(Date.now());
  const hourOf = ms => msk(ms).getUTCHours();
  const clock = ms => pad2(hourOf(ms)) + ':00';
  const dateWords = ms => `${msk(ms).getUTCDate()} ${MONTHS_GEN[msk(ms).getUTCMonth()]}`;

  const opened = slot => slot <= Date.now() && state.jokes.has(slotId(slot));

  function latestOpenedSlot() {
    for (let s = nowSlot(), stop = s - 96 * HOUR; s > stop; s -= HOUR) {
      if (state.jokes.has(slotId(s))) return s;
    }
    return null;
  }

  function latestOpenedIn(key) {
    for (let s = dayStart(key) + 23 * HOUR, stop = dayStart(key); s >= stop; s -= HOUR) {
      if (opened(s)) return s;
    }
    return null;
  }

  // ------------------------------------------------------------ данные

  async function getJSON(url, fresh) {
    const res = await fetch(url, fresh ? { cache: 'no-store' } : undefined);
    if (!res.ok) throw Object.assign(new Error('HTTP ' + res.status), { status: res.status });
    return res.json();
  }

  function ingest(data) {
    for (const joke of data.jokes || []) state.jokes.set(joke.id, joke);
    if (data.days) state.index = data.days;
    if (data.total != null) state.total = data.total;
    if (data.since) state.since = data.since;
  }

  async function sync() {
    try {
      ingest(await getJSON('data/latest.json?t=' + Math.floor(Date.now() / 20000), true));
      state.ready = true;
      state.failed = false;
    } catch (err) {
      if (err.status === 404) { state.ready = true; state.failed = false; }   // календарь ещё пуст
      else if (!state.ready) state.failed = true;
    }
  }

  async function ensureDay(key) {
    if (key === todayKey() || state.loadedDays.has(key) || !(key in state.index)) return;
    const recent = dayStart(key) > Date.now() - 49 * HOUR;
    try {
      ingest({ jokes: (await getJSON(`data/days/${key}.json${recent ? '?t=' + Math.floor(Date.now() / 60000) : ''}`, recent)).jokes });
      state.loadedDays.add(key);
    } catch { /* покажем то, что уже есть */ }
  }

  // ------------------------------------------------------------ избранное

  const isFav = id => state.favs.some(j => j.id === id);
  const findJoke = id => state.jokes.get(id) || state.favs.find(j => j.id === id);

  function toggleFav(id) {
    const joke = findJoke(id);
    if (!joke) return;
    const on = !isFav(id);
    state.favs = on
      ? [{ id: joke.id, slot: joke.slot, text: joke.text, source: joke.source, url: joke.url }, ...state.favs]
      : state.favs.filter(j => j.id !== id);
    store.set('favs', state.favs);
    document.querySelectorAll(`[data-act="fav"][data-id="${id}"]`).forEach(btn => paintFav(btn, on));
    renderFavCount();
    toast(on ? 'Добавлено в избранное' : 'Убрано из избранного');
  }

  function paintFav(btn, on) {
    btn.setAttribute('aria-pressed', String(on));
    btn.textContent = on ? 'В избранном' : 'В избранное';
  }

  function renderFavCount() {
    $('fav-count').textContent = state.favs.length ? String(state.favs.length) : '';
  }

  // ------------------------------------------------------------ части листка

  function jokeBlock(joke, sized) {
    const box = el('div', 'joke');
    const lines = joke.text.split('\n');
    if (sized) {
      const n = joke.text.length;
      box.classList.add(n <= 150 && lines.length <= 3 ? 'joke--xl' : n <= 330 ? 'joke--l' : 'joke--m');
    }
    for (const line of lines) box.append(el('p', '', line));
    return box;
  }

  function sourceLink(joke) {
    const wrap = el('span', 'src', 'Источник: ');
    if (/^https?:\/\//.test(joke.url || '')) {
      const a = el('a', '', joke.source);
      a.href = joke.url;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      wrap.append(a);
    } else {
      wrap.append(joke.source || 'интернет');
    }
    return wrap;
  }

  function actions(joke, cls) {
    const make = (act, text) => {
      const btn = el('button', cls, text);
      btn.type = 'button';
      btn.dataset.act = act;
      btn.dataset.id = joke.id;
      return btn;
    };
    const fav = make('fav', '');
    paintFav(fav, isFav(joke.id));
    return [make('copy', 'Скопировать'), make('share', 'Поделиться'), fav];
  }

  function statusText(slot) {
    if (state.failed) return 'Не удалось загрузить листки. Проверьте соединение и обновите страницу.';
    if (!state.total) return 'Календарь только что повесили. Первый листок появится в течение часа.';
    if (slot > Date.now()) return `Этот листок ещё не оторван. Он откроется в ${clock(slot)} по московскому времени.`;
    if (slot === nowSlot()) return `Кукушка ищет анекдот на ${clock(slot)}. Обычно это занимает несколько минут, листок появится сам.`;
    return 'В этот час листок не вышел.';
  }

  function leafNode(slot) {
    const joke = slot <= Date.now() ? state.jokes.get(slotId(slot)) : null;
    const d = msk(slot);
    const leaf = el('article', 'leaf' + (slot === nowSlot() ? ' leaf--live' : ''));

    const face = el('div', 'leaf__face');
    const month = el('p', 'leaf__month');
    month.append(el('span', '', MONTHS[d.getUTCMonth()]), el('span', '', String(d.getUTCFullYear())));
    const hour = el('p', 'leaf__hour', pad2(d.getUTCHours()));
    hour.append(el('small', '', ':00'));
    const weekday = el('p', 'leaf__weekday', `${WEEKDAYS[d.getUTCDay()]}, ${dateWords(slot)}`);
    const notes = el('dl', 'leaf__notes');
    const count = el('div');
    count.append(el('dt', '', 'Листок'), el('dd', '', `${d.getUTCHours() + 1} из 24`));
    const next = el('div');
    next.append(el('dt', 'js-next-label'), el('dd', 'js-next-value'));
    notes.append(count, next);
    face.append(month, hour, weekday, notes);

    const back = el('div', 'leaf__back');
    if (joke) {
      const foot = el('div', 'leaf__foot');
      const acts = el('div', 'acts');
      acts.append(...actions(joke, 'btn'));
      foot.append(acts, sourceLink(joke));
      back.append(jokeBlock(joke, true), foot);
    } else {
      back.append(el('p', 'leaf__status', statusText(slot)));
      if (state.failed) {
        const retry = el('button', 'btn', 'Обновить страницу');
        retry.type = 'button';
        retry.style.marginTop = '1.25rem';
        retry.style.alignSelf = 'flex-start';
        retry.addEventListener('click', () => location.reload());
        back.append(retry);
      }
    }
    leaf.append(face, back);
    return leaf;
  }

  function itemNode(joke, withDate) {
    const slot = Date.parse(joke.slot);
    const li = el('li', 'item');
    const when = el('a', 'item__hour', clock(slot));
    when.href = '#' + joke.id;
    when.title = 'Открыть этот листок на календаре';
    if (withDate) when.append(el('small', '', dateWords(slot)));
    const body = el('div');
    const foot = el('div', 'item__foot');
    foot.append(sourceLink(joke), ...actions(joke, 'link'));
    body.append(jokeBlock(joke, false), foot);
    li.append(when, body);
    return li;
  }

  // ------------------------------------------------------------ отрисовка

  function renderLeaf(dir) {
    const box = $('leaves');
    box.querySelectorAll('.leaf--torn').forEach(n => n.remove());
    const old = box.querySelector('.leaf');
    const fresh = leafNode(state.slot);
    const animate = old && !old.classList.contains('leaf--blank') && !reducedMotion.matches;
    if (animate && dir > 0) {
      old.classList.add('leaf--torn');
      old.setAttribute('aria-hidden', 'true');
      old.querySelectorAll('button, a').forEach(n => { n.tabIndex = -1; });
      old.addEventListener('animationend', () => old.remove(), { once: true });
      box.append(fresh);
    } else {
      if (animate && dir < 0) fresh.classList.add('leaf--drop');
      box.replaceChildren(fresh);
    }
    $('stack').style.setProperty('--left', String(23 - hourOf(state.slot)));
    renderCountdown();
  }

  function renderCountdown() {
    const leaf = $('leaves').querySelector('.leaf:not(.leaf--torn)');
    if (!leaf) return;
    const label = leaf.querySelector('.js-next-label');
    const value = leaf.querySelector('.js-next-value');
    if (!label) return;
    const cur = nowSlot();
    if (state.total && !state.jokes.has(slotId(cur))) {
      label.textContent = `Листок на ${clock(cur)}`;
      value.textContent = 'в пути';
      return;
    }
    const left = Math.max(0, Math.ceil((cur + HOUR - Date.now()) / 1000));
    label.textContent = 'Следующий через';
    value.textContent = `${pad2(Math.floor(left / 60))}:${pad2(left % 60)}`;
  }

  function renderStrip() {
    const key = dayKey(state.slot);
    const start = dayStart(key);
    const now = Date.now();
    const cur = nowSlot();
    const tabs = [];
    let openedCount = 0;
    for (let h = 0; h < 24; h++) {
      const slot = start + h * HOUR;
      const li = el('li');
      const btn = el('button', 'tab', String(h));
      btn.type = 'button';
      if (slot === cur) btn.classList.add('tab--live');
      if (slot > now) {
        btn.disabled = true;
        btn.title = `Откроется в ${pad2(h)}:00`;
      } else if (!state.jokes.has(slotId(slot))) {
        btn.disabled = true;
        btn.title = slot === cur ? 'Кукушка ищет анекдот' : 'Листок не вышел';
      } else {
        openedCount++;
        btn.dataset.slot = String(slot);
        btn.title = `Листок на ${pad2(h)}:00`;
        btn.setAttribute('aria-pressed', String(slot === state.slot));
      }
      btn.setAttribute('aria-label', `${pad2(h)}:00. ${btn.title}`);
      li.append(btn);
      tabs.push(li);
    }
    $('strip').replaceChildren(...tabs);

    const today = todayKey();
    const first = state.since || today;
    const d = msk(start);
    const name = key === today ? 'Сегодня' : key === dayKey(dayStart(today) - HOUR) ? 'Вчера' : WEEKDAYS[d.getUTCDay()];
    const year = d.getUTCFullYear() === msk(now).getUTCFullYear() ? '' : ` ${d.getUTCFullYear()}`;
    $('day-label').textContent = `${name}, ${dateWords(start)}${year}`;
    const input = $('day-input');
    input.min = first;
    input.max = today;
    input.value = key;
    $('day-prev').disabled = key <= first;
    $('day-next').disabled = key >= today;
    $('btn-fresh').hidden = state.follow || state.latest == null;
    $('btn-random').hidden = state.total < 3;
    $('day-hint').textContent = state.total
      ? `${key === today ? 'Оторвано листков' : 'Вышло листков за день'}: ${openedCount} из 24. Время московское.`
      : '';
  }

  function renderRest() {
    const key = dayKey(state.slot);
    const start = dayStart(key);
    const items = [];
    for (let s = start + 23 * HOUR; s >= start; s -= HOUR) {
      if (s !== state.slot && opened(s)) items.push(itemNode(state.jokes.get(slotId(s)), false));
    }
    $('rest-title').textContent = key === todayKey() ? 'Ещё сегодня' : `Ещё за ${dateWords(start)}`;
    $('rest-list').replaceChildren(...items);
    $('rest').hidden = items.length === 0;
  }

  function renderStats() {
    if (!state.total || !state.since) { $('stats').textContent = ''; return; }
    let waiting = 0;                       // листки, приготовленные на будущие часы
    for (const joke of state.jokes.values()) if (Date.parse(joke.slot) > Date.now()) waiting++;
    const shown = state.total - waiting;
    const first = dayStart(state.since);
    $('stats').textContent =
      `Календарь висит с ${dateWords(first)} ${msk(first).getUTCFullYear()} года. Оторвано листков: ${shown}.`;
  }

  function renderFavs() {
    $('favs-list').replaceChildren(...state.favs.map(j => itemNode(j, true)));
    $('favs-empty').hidden = state.favs.length > 0;
  }

  function render(dir = 0) {
    renderLeaf(dir);
    renderStrip();
    renderRest();
    renderStats();
  }

  // ------------------------------------------------------------ навигация

  function go(slot, { follow = false, scroll = false } = {}) {
    const dir = state.slot == null ? 0 : Math.sign(slot - state.slot);
    state.slot = slot;
    state.follow = follow;
    const want = follow ? '' : '#' + slotId(slot);
    if (location.hash !== want) history.replaceState(null, '', want || location.pathname + location.search);
    render(dir);
    if (scroll) $('view-pad').scrollIntoView({ block: 'start' });
  }

  function goFresh(opts) {
    const latest = latestOpenedSlot();
    go(latest == null ? nowSlot() : latest, { ...opts, follow: true });
  }

  async function goDay(key) {
    const today = todayKey();
    if (key > today) key = today;
    if (state.since && key < state.since) key = state.since;
    if (key === today) { goFresh(); return; }
    await ensureDay(key);
    const slot = latestOpenedIn(key);
    go(slot == null ? dayStart(key) : slot);
  }

  async function stepLeaf(dir) {
    let s = state.slot;
    for (let i = 0; i < 72; i++) {
      s += dir * HOUR;
      if (s > nowSlot()) return;
      const key = dayKey(s);
      if (key !== todayKey() && !(key in state.index)) return;
      await ensureDay(key);
      if (opened(s)) { go(s, { follow: s === latestOpenedSlot() }); return; }
    }
  }

  async function goRandom() {
    const keys = Object.keys(state.index).filter(key => key <= todayKey());
    if (!keys.length) return;
    for (let attempt = 0; attempt < 6; attempt++) {
      let pick = Math.random() * keys.reduce((sum, k) => sum + state.index[k], 0);
      const key = keys.find(k => (pick -= state.index[k]) < 0) || keys[keys.length - 1];
      await ensureDay(key);
      const pool = [];
      for (let h = 0; h < 24; h++) {
        const s = dayStart(key) + h * HOUR;
        if (s !== state.slot && opened(s)) pool.push(s);
      }
      if (pool.length) { go(pool[Math.floor(Math.random() * pool.length)], { scroll: true }); return; }
    }
  }

  function setView(view) {
    state.view = view;
    $('view-pad').hidden = view !== 'pad';
    $('view-favs').hidden = view !== 'favs';
    $('btn-favs').setAttribute('aria-pressed', String(view === 'favs'));
    if (view === 'favs') renderFavs();
  }

  async function route() {
    const hash = location.hash.slice(1);
    if (hash === 'izbrannoe') { setView('favs'); window.scrollTo(0, 0); return; }
    setView('pad');
    if (/^\d{10}$/.test(hash)) {
      const slot = idSlot(hash);
      if (!Number.isNaN(slot) && slot <= nowSlot()) {
        await ensureDay(dayKey(slot));
        go(slot, { follow: slot === latestOpenedSlot(), scroll: state.slot != null });
        return;
      }
    }
    goFresh();
  }

  // ------------------------------------------------------------ свежий листок

  function checkFresh(announce) {
    const latest = latestOpenedSlot();
    if (latest === state.latest) return;
    const prev = state.latest;
    state.latest = latest;
    if (latest == null) return;
    const isNew = announce && (prev == null || latest > prev);
    if (state.follow && state.view === 'pad') {
      go(latest, { follow: true });
      if (isNew) toast(`Ку-ку! Новый листок на ${clock(latest)}`);
    } else {
      if (state.follow) go(latest, { follow: true }); else render();
      if (isNew) toast(`Ку-ку! Новый листок на ${clock(latest)}`, 'Показать', () => { location.hash = ''; setView('pad'); goFresh({ scroll: true }); });
    }
    if (isNew) {
      if (state.sound) cuckoo();
      if (document.hidden) document.title = '(1) ' + TITLE;
    }
  }

  function tick() {
    renderCountdown();
    const cur = nowSlot();
    if (cur === state.hourSeen) return;
    state.hourSeen = cur;
    if (state.jokes.has(slotId(cur))) {
      checkFresh(true);
      renderStrip();
      renderStats();
    } else {
      render();
      sync().then(() => checkFresh(true));
    }
  }

  function poll() {
    if (document.hidden) return;
    const cur = nowSlot();
    const minute = new Date().getUTCMinutes();
    const missingNow = !state.jokes.has(slotId(cur));
    const missingNext = !state.jokes.has(slotId(cur + HOUR));
    if (missingNow || (missingNext && minute >= 11 && minute % 3 === 0) || minute % 15 === 7) {
      sync().then(() => { checkFresh(true); if (state.failed === false && state.slot != null) { renderStrip(); renderStats(); } });
    }
  }

  // ------------------------------------------------------------ мелочи

  function toast(text, actionText, action) {
    const node = el('div', 'toast');
    node.append(el('span', '', text));
    if (actionText) {
      const btn = el('button', '', actionText);
      btn.type = 'button';
      btn.addEventListener('click', () => { node.remove(); action(); });
      node.append(btn);
    }
    const box = $('toasts');
    while (box.children.length > 1) box.firstChild.remove();
    box.append(node);
    setTimeout(() => node.remove(), actionText ? 12000 : 3200);
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      const area = el('textarea');
      area.value = text;
      area.style.cssText = 'position:fixed;opacity:0';
      document.body.append(area);
      area.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch { /* нет доступа к буферу */ }
      area.remove();
      return ok;
    }
  }

  async function share(joke) {
    const url = location.href.split('#')[0] + '#' + joke.id;
    if (navigator.share) {
      try { await navigator.share({ title: 'Кукушка', text: joke.text, url }); } catch { /* передумали */ }
      return;
    }
    toast(await copyText(`${joke.text}\n\n${url}`) ? 'Текст и ссылка скопированы' : 'Не получилось скопировать');
  }

  let audio = null;
  function wakeAudio() {
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      if (audio.state === 'suspended') audio.resume();
    } catch { audio = null; }
    return audio;
  }

  function cuckoo() {
    const ctx = wakeAudio();
    if (!ctx) return;
    const start = ctx.currentTime + 0.05;
    const note = (at, freq) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(freq, at);
      gain.gain.setValueAtTime(0.0001, at);
      gain.gain.exponentialRampToValueAtTime(0.25, at + 0.03);
      gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.3);
      osc.connect(gain).connect(ctx.destination);
      osc.start(at);
      osc.stop(at + 0.35);
    };
    for (const pause of [0, 0.95]) {       // «ку-ку» дважды
      note(start + pause, 740);
      note(start + pause + 0.33, 587);
    }
  }

  function paintSound() {
    $('btn-sound').setAttribute('aria-pressed', String(state.sound));
  }

  function currentTheme() {
    return document.documentElement.dataset.theme ||
      (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  }

  function paintTheme() {
    $('btn-theme').textContent = currentTheme() === 'dark' ? 'Светлая тема' : 'Тёмная тема';
  }

  // ------------------------------------------------------------ события

  function bind() {
    document.addEventListener('click', event => {
      const tab = event.target.closest('.tab[data-slot]');
      if (tab) {
        const slot = Number(tab.dataset.slot);
        go(slot, { follow: slot === latestOpenedSlot() });
        const again = document.querySelector(`.tab[data-slot="${slot}"]`);
        if (again) again.focus();
        return;
      }
      const act = event.target.closest('[data-act]');
      if (!act) return;
      const joke = findJoke(act.dataset.id);
      if (!joke) return;
      if (act.dataset.act === 'fav') toggleFav(joke.id);
      else if (act.dataset.act === 'share') share(joke);
      else if (act.dataset.act === 'copy') copyText(joke.text).then(ok => toast(ok ? 'Скопировано' : 'Не получилось скопировать'));
    });

    $('day-prev').addEventListener('click', () => goDay(dayKey(dayStart(dayKey(state.slot)) - HOUR)));
    $('day-next').addEventListener('click', () => goDay(dayKey(dayStart(dayKey(state.slot)) + 25 * HOUR)));
    $('day-input').addEventListener('change', event => { if (event.target.value) goDay(event.target.value); });
    $('btn-fresh').addEventListener('click', () => goFresh());
    $('btn-random').addEventListener('click', goRandom);
    $('btn-favs').addEventListener('click', () => { location.hash = state.view === 'favs' ? '' : 'izbrannoe'; });
    $('btn-back').addEventListener('click', () => { location.hash = ''; });
    $('home').addEventListener('click', event => { event.preventDefault(); location.hash = ''; setView('pad'); goFresh(); window.scrollTo(0, 0); });

    $('btn-sound').addEventListener('click', () => {
      state.sound = !state.sound;
      store.set('sound', state.sound);
      paintSound();
      if (state.sound) { cuckoo(); toast('Кукушка будет куковать, когда выйдет новый листок'); }
      else toast('Звук выключен');
    });

    $('btn-theme').addEventListener('click', () => {
      const next = currentTheme() === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset.theme = next;
      store.set('theme', next);
      paintTheme();
    });

    document.addEventListener('pointerdown', () => { if (state.sound) wakeAudio(); }, { passive: true });

    document.addEventListener('keydown', event => {
      if (state.view !== 'pad' || event.altKey || event.ctrlKey || event.metaKey) return;
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName)) return;
      if (event.key === 'ArrowLeft') stepLeaf(-1);
      else if (event.key === 'ArrowRight') stepLeaf(1);
    });

    window.addEventListener('hashchange', route);

    document.addEventListener('visibilitychange', () => {
      if (document.hidden) return;
      document.title = TITLE;
      sync().then(() => { checkFresh(true); renderCountdown(); });
    });
  }

  async function boot() {
    bind();
    renderFavCount();
    paintSound();
    paintTheme();
    await sync();
    state.latest = latestOpenedSlot();
    state.hourSeen = nowSlot();
    await route();
    setInterval(tick, 1000);
    setInterval(poll, 60000);
  }

  boot();
})();
