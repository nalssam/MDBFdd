// The stage: a transparent overlay around the pet. Characters hop out of the logo, do the
// job, and result cards fly out of the "MDBF" mouth. Everything here is driven by what the
// backend plans (see backend/PROTOCOL.md).

import { Troupe, SPRITE_IDS, reach } from './characters/sprites.js';

const api = window.api;
const $ = (s) => document.querySelector(s);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html !== undefined) e.innerHTML = html; return e; };
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const demo = new URLSearchParams(location.search).has('demo');

// The helpers by id, all of them drawings (characters/sprites.js): mongi 몽이 white, dangi 당이
// pink, buni 분이 blue, pili 필이 yellow; rope is 필이 on a spring, pencil is 당이 with a paint
// brush, grad is all four around a painting ("다 같이").
const ACCENT = { mongi: 'var(--mongi)', dangi: 'var(--dangi)', buni: 'var(--buni)', pili: 'var(--pili)', rope: 'var(--rope)', pencil: 'var(--pencil)', grad: 'var(--grad)', qr: 'var(--buni)' };
// also the list of ids the stage accepts
const KNAME = { mongi: '몽이', dangi: '당이', buni: '분이', pili: '필이', rope: '필이', pencil: '당이', grad: '다 같이', qr: '분이' };
const SPARK = {
  mongi: ['#ffffff', '#c9ced6', '#ffd84a'], dangi: ['#f69ab3', '#ffffff', '#ffd84a'], buni: ['#8fd0f8', '#ffffff', '#ffd84a'], pili: ['#ffd84a', '#fff3a8', '#ff8a6b'],
  rope: ['#ffd84a', '#ff9a2e', '#ffffff'], pencil: ['#f37ea0', '#ffd0dc', '#ffffff'], grad: ['#7cc4f2', '#6cc070', '#ffd84a', '#f69ab3'], qr: ['#8fd0f8', '#ffffff', '#3a3f4b'],
};
const MAX_CHIPS = 5;
const BATCH_FROM = 5;          // this many files or more share one card
const MERGE = new Set(['pdf_merge', 'images_to_pdf']);     // many files in, ONE result out: never the batch card
const PLAN_TIMEOUT = 45000;
// a label that depends on how many files it is for (backend/ttukttak/config.py label_for):
// an offer that came with a one-photo result is made for several photos on a batch card
const MANY_LABEL = { images_to_pdf: 'PDF로 모으기' };
// 협동화 (mural) cannot start before it knows its grid: how many pieces across and down
const GRID_QUESTION = '몇 조각으로 나눌까요?';
// what is offered when a plan came without `grids` (an engine older than this page): the
// nine grids of backend/ttukttak/mural.py, without notes and without a recommendation
const PLAIN_GRIDS = [[2, 2], [3, 3], [4, 3], [4, 4], [4, 5], [5, 4], [5, 5], [6, 5], [5, 6]]
  .map(([cols, rows]) => ({ key: `${cols}x${rows}`, cols, rows, label: `${cols}×${rows} · ${cols * rows}조각`, note: '', warn: false, recommended: false }));

let layout = { side: 'right', pet: { x: 24, y: 334, w: 210, h: 206 }, size: { w: 800, h: 580 } };

// the helpers stand in #sprites (pictures: no WebGL needed; a picture that cannot be loaded is
// not shown, and bubbles, cards and questions work all the same)
const troupe = new Troupe($('#sprites'));
const chipsBox = $('#chips'), floatBox = $('#float'), fxBox = $('#fx');
if (demo) document.body.classList.add('demo');

// ---------------------------------------------------------------------------------------
// geometry
// ---------------------------------------------------------------------------------------
const dir = () => (layout.side === 'right' ? 1 : -1);
const floorY = () => layout.pet.y + layout.pet.h * 0.93;
const petEdge = () => (layout.side === 'right' ? layout.pet.x + layout.pet.w : layout.pet.x);
// How much floor each helper needs: its picture reaches further to one side of its feet than
// to the other (a magnifier, a folder, a brush), and the group picture is wide. near = the side
// that faces the logo, far = the side away from it.
const GAP = 10;
function sides(name) {
  const r = reach(name);
  return dir() > 0 ? { near: r.left, far: r.right } : { near: r.right, far: r.left };
}
// feet x of each helper in a row that starts next to the logo, nobody standing on anybody
function lineUp(names) {
  let x = 16;
  return names.map((n) => { const s = sides(n); const feet = x + s.near; x = feet + s.far + GAP; return petEdge() + dir() * feet; });
}
const mouth = () => ({ x: layout.pet.x + layout.pet.w / 2, y: layout.pet.y + layout.pet.h * 0.84 });
// A helper at work stands SOLO px from the logo. The result cards start beyond the widest one
// (the group picture, "다 같이"), with room for it to rock while it works, so a card never
// covers a helper once it has landed.
const SOLO = 22, SWAY = 10, CARD_GAP = 12;
const CARD_X = Math.max(190, Math.ceil(SOLO + Math.max(...SPRITE_IDS.map((n) => { const r = reach(n); return r.left + r.right; })) + SWAY + CARD_GAP));

function applyLayout(next) {
  if (next) layout = next;
  troupe.resize();
  const W = 300;
  chipsBox.style.left = (layout.side === 'right' ? petEdge() + CARD_X : petEdge() - CARD_X - W) + 'px';
  chipsBox.style.bottom = (layout.size.h - floorY() - 12) + 'px';
  if (demo) {
    const g = $('#ghost');
    g.hidden = false;
    Object.assign(g.style, { left: layout.pet.x + 'px', top: layout.pet.y + 'px', width: layout.pet.w + 'px', height: layout.pet.h + 'px' });
  }
  // (a helper that is walking off is left alone: put back home here, it would never be told to turn round when it is called back)
  for (const a of troupe.actors.values()) if (a.homeX !== undefined && !a.leaving) a.place(a.homeX(), floorY());
}
window.addEventListener('resize', () => applyLayout());

// ---------------------------------------------------------------------------------------
// click-through: the overlay only takes the mouse over cards and bubbles
// ---------------------------------------------------------------------------------------
let ignoring = true, holdInteractive = false;
function setIgnore(v) {
  if (holdInteractive) v = false;
  if (v !== ignoring) { ignoring = v; api.setIgnoreMouse(v); }
}
window.addEventListener('mousemove', (e) => setIgnore(!(e.target.closest && e.target.closest('.interactive'))));
document.documentElement.addEventListener('mouseleave', () => setIgnore(true));

let working = 0, idleAgain = null;
const busy = () => !!(working || troupe.actors.size || chipsBox.children.length || floatBox.children.length);
function checkIdle() {
  if (busy()) return;
  setIgnore(true);
  api.stageIdle();
  // Said once more a moment later: the main process does not hide the stage on an "idle" that
  // crossed a message of its own on the way, and that message may have brought nothing to do.
  clearTimeout(idleAgain);
  idleAgain = setTimeout(() => { idleAgain = null; if (!busy()) api.stageIdle(); }, 400);
}

// ---------------------------------------------------------------------------------------
// sparkles
// ---------------------------------------------------------------------------------------
function burst(x, y, n = 10, colors = SPARK.pili, spread = 70) {
  for (let i = 0; i < n; i++) {
    const s = el('div', 'spark');
    const a = Math.random() * Math.PI * 2, d = spread * (0.35 + Math.random() * 0.65);
    s.style.setProperty('--c', colors[i % colors.length]);
    s.style.setProperty('--s', (8 + Math.random() * 10).toFixed(0) + 'px');
    s.style.left = x + 'px'; s.style.top = y + 'px';
    fxBox.appendChild(s);
    s.animate([
      { transform: 'translate(0,0) scale(0.2) rotate(0deg)', opacity: 1 },
      { transform: `translate(${Math.cos(a) * d}px, ${Math.sin(a) * d - 14}px) scale(1) rotate(${90 * (Math.random() > 0.5 ? 1 : -1)}deg)`, opacity: 1, offset: 0.55 },
      { transform: `translate(${Math.cos(a) * d * 1.15}px, ${Math.sin(a) * d * 1.15 + 6}px) scale(0) rotate(180deg)`, opacity: 0 },
    ], { duration: 620 + Math.random() * 380, easing: 'cubic-bezier(.2,.7,.3,1)' }).onfinish = () => s.remove();
  }
}

// ---------------------------------------------------------------------------------------
// characters, bubbles, name tags
// ---------------------------------------------------------------------------------------
const bubbles = new Map();        // actor name -> { node, timer }
const tags = new Map();
const leaveTimers = new Map();

function cancelLeave(name) { clearTimeout(leaveTimers.get(name)); leaveTimers.delete(name); }
function leaveSoon(name, ms = 3000) {
  cancelLeave(name);
  leaveTimers.set(name, setTimeout(async () => {
    leaveTimers.delete(name);
    hush(name); untag(name);
    await troupe.dismiss(name, { to: mouth() });
    checkIdle();
  }, ms));
}

async function enter(name, homeX = null) {
  cancelLeave(name);
  const solo = !homeX;
  if (solo) {
    // one worker at a time stands next to the logo
    homeX = () => petEdge() + dir() * (SOLO + sides(name).near);
    for (const other of [...troupe.actors.keys()]) {
      if (other !== name) { cancelLeave(other); hush(other); untag(other); troupe.dismiss(other, { to: mouth() }).then(checkIdle); }
    }
  }
  const fresh = !troupe.has(name);
  const actor = await troupe.spawn(name, homeX(), floorY(), { from: fresh ? mouth() : null });
  actor.homeX = homeX;
  if (fresh) { const m = mouth(); burst(m.x + dir() * 30, m.y - 30, 7, SPARK[name], 46); await sleep(520); }
  return actor;
}

function placeBubble(name) {
  const b = bubbles.get(name), a = troupe.get(name);
  if (!b || !a) return;
  let x = Math.min(Math.max(a.x, 150), layout.size.w - 150);
  const bottom = Math.max(b.node.offsetHeight + 6, a.y - a.heightPx - 18);
  // The chooser window (the spirits above the logo) lies on top of the stage: a bubble that
  // would end up under it steps aside, away from the logo.
  const c = layout.chooser;
  let tail = 0;
  if (c) {
    const w = b.node.offsetWidth, h = b.node.offsetHeight, gap = 6;
    const under = x + w / 2 > c.x - gap && x - w / 2 < c.x + c.w + gap && bottom > c.y - gap && bottom - h < c.y + c.h + gap;
    if (under) {
      x = dir() > 0 ? Math.min(c.x + c.w + gap + w / 2, layout.size.w - w / 2 - 4) : Math.max(c.x - gap - w / 2, w / 2 + 4);
      tail = Math.max(18 - w / 2, Math.min(w / 2 - 18, a.x - x));       // its little tail still points at the speaker
    }
  }
  b.node.style.setProperty('--tail', tail + 'px');
  b.node.style.left = x + 'px';
  b.node.style.top = bottom + 'px';
}
function say(name, html, { ms = 0, cls = '' } = {}) {
  let b = bubbles.get(name);
  if (!b) { b = { node: el('div', 'bubble'), timer: null }; floatBox.appendChild(b.node); bubbles.set(name, b); }
  clearTimeout(b.timer);
  b.node.className = 'bubble ' + cls;
  b.node.style.setProperty('--accent', ACCENT[name]);
  b.node.innerHTML = html;
  placeBubble(name);
  if (ms) b.timer = setTimeout(() => hush(name), ms);
  return b.node;
}
function hush(name) {
  const b = bubbles.get(name);
  if (!b) return;
  clearTimeout(b.timer); b.node.remove(); bubbles.delete(name);
  checkIdle();
}
function tag(name) {
  untag(name);
  const t = el('div', 'tag', KNAME[name]);
  t.style.setProperty('--accent', ACCENT[name]);
  floatBox.appendChild(t); tags.set(name, t);
}
function untag(name) { const t = tags.get(name); if (t) { t.remove(); tags.delete(name); } }

// A helper at work throws sparks: from where the job happens (필이's jar, 분이's magnifier,
// 당이's brush, the painting of 다 같이) in quick little puffs, the others now and then
// around the head.
let spotClock = 0, headClock = 0;
troupe.onFrame = (dt) => {
  for (const name of bubbles.keys()) placeBubble(name);
  for (const [name, t] of tags) { const a = troupe.get(name); if (a) { t.style.left = a.x + 'px'; t.style.top = (a.y + 8) + 'px'; } }
  spotClock += dt; headClock += dt;
  const spots = spotClock > 0.18, heads = headClock > 0.3;
  if (spots) spotClock = 0;
  if (heads) headClock = 0;
  if (!spots && !heads) return;
  for (const id of SPRITE_IDS) {
    const a = troupe.get(id);
    if (!a || !a.current || a.current !== a.actions.Work) continue;
    const p = a.screenOf('spot');
    if (p) { if (spots) burst(p.x, p.y, 2, SPARK[id], 34); } else if (heads) {
      const top = a.screenOf();
      burst(top.x + (Math.random() - 0.5) * a.heightPx * 0.5, top.y + a.heightPx * (0.15 + Math.random() * 0.3), 1, SPARK[id], 30);
    }
  }
};

// The question in a bubble. Normally the chooser window (the little spirits above the logo)
// asks; this is what is left when it cannot.
// grid: the choices are the piece counts of a 협동화 (they share one action and are told apart
// by `key`): nine short buttons in two columns instead of one tall list.
function choose(name, question, choices, recommended = null, { grid = false } = {}) {
  return new Promise((resolve) => {
    const node = say(name, '', { cls: 'wrap interactive' });
    node.innerHTML = `<div class="q">${esc(question)}</div><div class="choices${grid ? ' two' : ''}"></div><button class="skip">그만두기</button>`;
    const box = node.querySelector('.choices');
    const finish = (c) => { hush(name); setIgnore(true); resolve(c); };
    for (const c of choices) {
      const star = recommended && (grid ? c.key : c.action) === recommended && !c.disabled ? '★ ' : '';
      const b = el('button', `btn primary${c.warn ? ' warn' : ''}`, `${star}${esc(c.label)}${c.note ? `<small>${esc(c.note)}</small>` : ''}`);
      if (c.key) b.dataset.key = c.key;
      if (c.action) b.dataset.action = c.action;
      b.style.setProperty('--accent', ACCENT[c.actor] || ACCENT[name]);
      if (c.disabled) b.disabled = true; else b.onclick = () => finish(c);
      box.appendChild(b);
    }
    node.querySelector('.skip').onclick = () => finish(null);
    placeBubble(name);
  });
}

// ---------------------------------------------------------------------------------------
// result cards
// ---------------------------------------------------------------------------------------
const NL = String.fromCharCode(10);
const baseName = (p) => String(p).split(/[/\\]/).pop();
const fmtSize = (n) => (n >= 1048576 ? (n / 1048576).toFixed(1) + 'MB' : n >= 1024 ? Math.round(n / 1024) + 'KB' : n + 'B');
const isImage = (p) => /\.(png|jpe?g|webp|gif|bmp)$/i.test(p);

function flyOut(chip) {
  const r = chip.getBoundingClientRect(), m = mouth();
  const dx = m.x - (r.left + r.width / 2), dy = m.y - (r.top + r.height / 2);
  chip.animate([
    { transform: `translate(${dx}px, ${dy}px) scale(0.08) rotate(${-28 * dir()}deg)`, opacity: 0.3 },
    { transform: `translate(${dx * 0.3}px, ${dy * 0.3 - 64}px) scale(0.85) rotate(${7 * dir()}deg)`, opacity: 1, offset: 0.55 },
    { transform: 'translate(0, 5px) scale(1.04, 0.95)', offset: 0.84 },
    { transform: 'none' },
  ], { duration: 640, easing: 'cubic-bezier(.25,.8,.3,1)' });
  burst(m.x, m.y, 8, SPARK[chip.dataset.actor] || SPARK.pili, 52);
}

// One finished file of a big batch: a little sheet of paper is spat out of the logo and
// lands in the batch card, so the files can be seen coming out one by one.
function flyPaper(chip) {
  const m = mouth(), t = chip.querySelector('.thumb');
  const r = t.getBoundingClientRect();
  const dx = r.left + r.width / 2 - m.x, dy = r.top + r.height / 2 - m.y;
  const p = el('div', 'paper', '<i></i><i></i><i></i>');
  p.style.setProperty('--accent', ACCENT[chip.dataset.actor] || ACCENT.mongi);
  p.style.left = m.x + 'px'; p.style.top = m.y + 'px';
  fxBox.appendChild(p);
  const turn = 16 * dir();
  p.animate([
    { transform: `translate(-50%, -50%) scale(0.2) rotate(${-2 * turn}deg)`, opacity: 0.4 },
    { transform: `translate(calc(-50% + ${dx * 0.45}px), calc(-50% + ${dy * 0.45 - 74}px)) scale(1) rotate(${turn}deg)`, opacity: 1, offset: 0.5 },
    { transform: `translate(calc(-50% + ${dx}px), calc(-50% + ${dy}px)) scale(0.62) rotate(0deg)`, opacity: 1, offset: 0.9 },
    { transform: `translate(calc(-50% + ${dx}px), calc(-50% + ${dy}px)) scale(0.3) rotate(0deg)`, opacity: 0 },
  ], { duration: 660, easing: 'cubic-bezier(.3,.7,.3,1)' }).onfinish = () => {
    p.remove();
    t.animate([{ transform: 'scale(1)' }, { transform: 'scale(1.16)' }, { transform: 'scale(1)' }], { duration: 220, easing: 'ease-out' });
  };
  burst(m.x, m.y, 4, SPARK[chip.dataset.actor] || SPARK.mongi, 38);
}

// false when the card is already on its way out (the second click of a double-click)
function removeChip(chip) {
  if (chip.classList.contains('leaving')) return false;
  chip.classList.add('leaving');
  setTimeout(() => { chip.remove(); checkIdle(); }, 230);
  return true;
}

function baseChip(actor) {
  const chip = el('div', 'chip interactive');
  chip.dataset.actor = actor || 'mongi';
  chip.style.setProperty('--accent', ACCENT[actor] || ACCENT.mongi);
  chip.innerHTML = '<div class="thumb"></div><div class="body"><div class="name"></div><div class="detail"></div><div class="acts"></div></div><button class="x" title="치우기">×</button>';
  chip.querySelector('.x').onclick = () => removeChip(chip);
  chip.outputs = [];
  chip.draggable = true;
  // a press on one of the card's buttons that slips a few pixels is a click, not a drag
  let onButton = false;
  chip.addEventListener('mousedown', (e) => { onButton = !!(e.target.closest && e.target.closest('button')); });
  chip.addEventListener('dragstart', (e) => {
    e.preventDefault();
    if (onButton || !chip.outputs.length) return;
    // While the card is carried, the overlay must not be the thing it is let go on: it turns
    // click-through, so the drop reaches the window underneath (the next mouse move over a
    // card makes it solid again).
    ignoring = true; api.setIgnoreMouse(true);
    api.dragFiles(chip.outputs);
  });
  chip.addEventListener('dblclick', (e) => { if (!e.target.closest('button') && chip.outputs.length) api.openFile(chip.outputs[0]); });
  chipsBox.appendChild(chip);
  while (chipsBox.children.length > MAX_CHIPS) chipsBox.firstElementChild.remove();
  return chip;
}

// the name is cut with "…" when it is long; `extra` ("외 2개") always stays visible
function setName(chip, text, extra = '') {
  const n = chip.querySelector('.name');
  n.innerHTML = `<span class="n">${esc(text)}</span>${extra ? `<span class="extra">${esc(extra)}</span>` : ''}`;
  n.title = text;
}

function actButton(chip, label, fn, cls = 'btn') {
  const b = el('button', cls, esc(label));
  b.onclick = fn;
  chip.querySelector('.acts').appendChild(b);
  return b;
}

async function fillThumb(chip, file) {
  const info = await api.fileInfo(file);
  const t = chip.querySelector('.thumb');
  const src = isImage(file) ? info.url : info.thumb;
  if (/\.png$/i.test(file)) t.classList.add('alpha');
  if (src) t.innerHTML = `<img src="${esc(src)}" alt="">`;
  return info;
}

// the sources a result was made from (what its "다르게" offers are run on)
const sourcesOf = (res) => (res.sources && res.sources.length ? res.sources : (res.file ? [res.file] : []));
// a result that made nothing because nothing was worth doing ("이미 작아서 그대로 뒀어요"): no error
const isUnchanged = (res) => !!res.unchanged || !(Array.isArray(res.outputs) && res.outputs.length);

function addChip(res) {
  const chip = baseChip(res.actor);
  chip.outputs = res.outputs.slice();
  const first = res.outputs[0];
  setName(chip, first.split(/[\\/]/).pop(), res.outputs.length > 1 ? `외 ${res.outputs.length - 1}개` : '');
  chip.querySelector('.name').title = res.outputs.join('\n');
  const detail = chip.querySelector('.detail');
  const setDetail = (text) => { detail.textContent = text; detail.title = text; };
  // a long detail ("3개 → 10쪽, 33.8MB → 1.8MB (10MB 넘어서 줄였어요)") gets the two lines to itself
  setDetail(res.detail && res.detail.length > 22 ? res.detail : [res.label, res.detail].filter(Boolean).join(' · '));
  // the picture on the card: the first result, or (a 협동화 gives a PDF and a picture of its
  // map) the first result that is a picture
  fillThumb(chip, isImage(first) ? first : (res.outputs.find(isImage) || first)).then((info) => {
    if (!res.detail && info.size) setDetail(`${res.label} · ${fmtSize(info.size)}`);
  });
  actButton(chip, '폴더 열기', () => api.showFile(first));
  // "다르게": the other things that could have been done with the same source, folded away
  const sources = sourcesOf(res);
  if (sources.length) addAlternatives(chip, (res.alternatives || []).map((alt) => ({ alt, files: sources })));
  flyOut(chip);
  return chip;
}

// A file that was left as it is (용량 줄이기 on a file that is small already). A calm note in
// the helper's colour, not an error: the file's own name and picture, the engine's sentence,
// and nothing to open or to carry away, because nothing was made.
function addNoteChip(res) {
  const chip = baseChip(res.actor);
  chip.classList.add('note');
  chip.draggable = false;
  const sources = sourcesOf(res);
  setName(chip, sources.length ? baseName(sources[0]) : res.label || '', sources.length > 1 ? `외 ${sources.length - 1}개` : '');
  const text = res.detail || '그대로 뒀어요';
  const detail = chip.querySelector('.detail');
  detail.textContent = text; detail.title = text;
  chip.querySelector('.thumb').textContent = '✓';
  if (sources.length) fillThumb(chip, sources[0]).catch(() => {});
  if (sources.length) addAlternatives(chip, (res.alternatives || []).map((alt) => ({ alt, files: sources })));
  flyOut(chip);
  return chip;
}

// The folded "다르게 ▾" row of a card. offers: [{alt, files}] = do `alt` with these sources.
function addAlternatives(chip, offers) {
  if (!offers.length) return;
  const more = el('div', 'more');
  more.hidden = true;
  for (const { alt, files } of offers) {
    const b = el('button', 'btn', esc(alt.label));
    b.style.setProperty('--accent', ACCENT[alt.actor] || ACCENT.mongi);
    b.title = alt.note ? alt.note : `${KNAME[alt.actor] || ''} · 원본${files.length > 1 ? ` ${files.length}개로` : '으로'} 다시 만들어요`;
    if (alt.disabled) b.disabled = true;
    else b.onclick = () => { if (removeChip(chip)) enqueue({ type: 'redo', group: { action: alt.action, actor: alt.actor, label: alt.label, files } }); };
    more.appendChild(b);
  }
  const toggle = actButton(chip, '다르게 ▾', () => { more.hidden = !more.hidden; toggle.textContent = more.hidden ? '다르게 ▾' : '다르게 ▴'; });
  chip.querySelector('.body').appendChild(more);
}

function addErrorChip(evt) {
  const chip = baseChip('mongi');
  chip.classList.add('error');
  chip.draggable = false;
  chip.querySelector('.thumb').textContent = '!';
  setName(chip, evt.file ? evt.file.split(/[\\/]/).pop() : '처리하지 못했어요');
  chip.querySelector('.detail').textContent = evt.message || '알 수 없는 오류';
  chip.querySelector('.detail').title = evt.message || '';
  flyOut(chip);
  return chip;
}

// One card for a big batch ("PDF 37개"): it fills up as results arrive.
function addBatchChip(group) {
  const chip = baseChip(group.actor);
  const total = group.files.length;
  const t = chip.querySelector('.thumb');
  t.innerHTML = '<span class="count">0</span>';
  setName(chip, `${group.label} ${total}개`);
  chip.querySelector('.detail').textContent = '시작하는 중…';
  const bar = el('div', 'bar', '<i></i>');
  chip.appendChild(bar);
  let ok = 0, bad = 0, same = 0, opened = false, closed = false;
  const failed = [];                  // "file name: reason" of every failure, for the tooltip
  const kept = [];                    // "file name: why" of every file that was left as it is
  const offers = new Map();           // action -> {alt, files}: what the finished files could also become
  const detail = chip.querySelector('.detail');
  const paint = () => {
    t.querySelector('.count').textContent = ok;
    bar.firstChild.style.width = Math.round(((ok + bad + same) / total) * 100) + '%';
    const done = ok + bad + same >= total;
    // what was left alone is said calmly, between what was made and what went wrong
    const parts = [ok || !same ? `${ok}개 완성` : '', same ? `${same}개는 그대로 뒀어요` : '', bad ? `${bad}개는 못 했어요` : ''].filter(Boolean);
    detail.textContent = !done ? `${ok + bad + same} / ${total}` : parts.length > 1 ? parts.join(' · ') : ok ? `${ok}개 완성 · 끌면 한꺼번에 옮겨져요` : parts[0];
    detail.title = failed.length || kept.length ? [...failed, ...kept].join(NL) : detail.textContent;
    if (done && !closed) {
      closed = true;
      // one "다르게" for the whole card: each offer runs on the files that came with it
      // (e.g. 용량 줄이기 only for the one 한글 file that is over 10MB)
      addAlternatives(chip, [...offers.values()].map(({ alt, files }) => ({
        alt: { ...alt, label: files.length > 1 && MANY_LABEL[alt.action] ? MANY_LABEL[alt.action] : alt.label, note: files.length < ok + same ? `${files.length}개만 할 수 있어요` : alt.note },
        files,
      })));
    }
  };
  chip.add = (res) => {
    const sources = sourcesOf(res);
    const unchanged = isUnchanged(res);
    if (unchanged) { same++; kept.push(`${sources.length ? baseName(sources[0]) + ': ' : ''}${res.detail || '그대로 뒀어요'}`); }
    else { ok++; chip.outputs.push(...res.outputs); }
    for (const alt of (sources.length ? res.alternatives || [] : [])) {
      if (alt.disabled) continue;
      if (!offers.has(alt.action)) offers.set(alt.action, { alt, files: [] });
      offers.get(alt.action).files.push(...sources);
    }
    if (!unchanged && !opened) { opened = true; actButton(chip, '폴더 열기', () => api.showFile(chip.outputs[0])); }
    if (!unchanged && chip.isConnected) flyPaper(chip);
    paint();
  };
  chip.fail = (evt) => { bad++; failed.push(`${evt.file ? baseName(evt.file) + ': ' : ''}${evt.message || '알 수 없는 오류'}`); paint(); };
  // the run is over, however it ended: files nobody reported on count as not done
  chip.end = (why) => {
    const rest = total - ok - bad - same;
    if (rest <= 0) return;
    bad += rest; failed.push(`나머지 ${rest}개: ${why || '끝까지 하지 못했어요'}`);
    paint();
  };
  flyOut(chip);
  return chip;
}

// ---------------------------------------------------------------------------------------
// jobs
// ---------------------------------------------------------------------------------------
// starts high, never at 1: after this page is loaded again (a crash) the events of a run
// that is still going must not be taken for the first job of the new page
let jobSeq = Date.now() % 1e9;
const jobs = new Map();
api.onJobEvent((evt) => { const fn = jobs.get(evt.jobId); if (fn) fn(evt); });

const hasGrid = (o) => !!(o && ((Number(o.cols) > 0 && Number(o.rows) > 0) || o.grid));

async function runGroup(group) {
  let { action, actor: who, label, files } = group;
  let options = group.options || {};
  if (action === 'ask') {
    const grid = group.kind === 'grid';
    const a = await enter(who);
    a.play('Think');
    const choice = await choose(who, group.question, group.choices || [], group.recommended, { grid });
    if (!choice) { a.play('Idle'); leaveSoon(who, 500); return; }
    action = choice.action;
    // a grid answer is not another job: the job keeps its name and gets the answer as options
    if (choice.options) options = { ...options, ...choice.options }; else label = choice.label;
    if (choice.actor && choice.actor !== who) who = choice.actor;
    // 협동화 was the answer: its grid is asked elsewhere (the chooser, or a new bubble), so the
    // helper who asked has nothing left to do here
    if (action === 'mural' && !hasGrid(options)) { a.play('Idle'); leaveSoon(group.actor, 500); }
  }
  // 협동화 without its grid (picked in a bubble, or among the answers of a photo question):
  // that is asked first, and the answer comes back as a job of its own
  if (action === 'mural' && !hasGrid(options)) { askGrid({ ...group, action, actor: who, label, options }); return; }
  const a = await enter(who);
  a.play('Work');
  api.setMood('busy');
  say(who, `<b>${esc(label)}</b> 준비 중…`);
  // a merge gives one file however many went in: it gets an ordinary card
  const batch = !MERGE.has(action) && files.length >= BATCH_FROM ? addBatchChip({ actor: who, label, files }) : null;
  let made = 0, same = 0, failed = 0, lastSame = '';
  const jobId = ++jobSeq;
  jobs.set(jobId, (evt) => {
    if (evt.event === 'progress') {
      const count = evt.total > 1 ? ` (${(evt.index || 0) + 1}/${evt.total})` : '';
      say(who, `${esc(evt.msg || label)}${count}`);
    } else if (evt.event === 'result') {
      const res = { actor: who, label, ...evt, outputs: Array.isArray(evt.outputs) ? evt.outputs : [] };
      if (isUnchanged(res)) {
        // nothing was made and nothing went wrong: a note, not a result and not an error
        same++; lastSame = res.detail || '';
        if (batch) batch.add(res); else addNoteChip(res);
        return;
      }
      made++;
      if (batch) batch.add(res); else addChip(res);
      api.setMood('happy');
    } else if (evt.event === 'error') {
      failed++;
      if (batch) batch.fail(evt); else addErrorChip(evt);
    }
  });
  const done = await api.run({ jobId, action, files, options });
  // The events come another way than this answer. When a job is over at once (a file left as
  // it is, a file refused), the answer can be here first: wait for the events it counts.
  if (done && done.ok !== false) {
    const due = (Number(done.count) || 0) + (Number(done.unchanged) || 0) + (Number(done.errors) || 0);
    for (let i = 0; i < 40 && made + same + failed < due; i++) await new Promise((r) => setTimeout(r, 25));
  }
  jobs.delete(jobId);
  if (batch) batch.end(done && done.ok === false ? done.message : null);
  api.setMood('idle');
  if (!done || done.ok === false) {
    say(who, esc((done && done.message) || '앗, 문제가 생겼어요'), { ms: 5000, cls: 'error wrap' });
    a.play('Think');
    leaveSoon(who, 5200);
    return;
  }
  if (made) {
    say(who, made > 1 ? `뚝딱! <b>${made}개</b> 완성` : '뚝딱! 완성', { ms: 2600 });
    const top = a.screenOf();
    burst(top.x, top.y + 20, 12, SPARK[who], 80);
    await a.once('Cheer');
    a.play('Idle');
    leaveSoon(who, 2600);
  } else if (same) {
    // everything was fine as it was: said calmly, no cheer and no sad face
    say(who, same > 1 ? `<b>${same}개</b> 모두 그대로 뒀어요` : esc(lastSame || '그대로 뒀어요'), { ms: 3600, cls: lastSame.length > 24 && same === 1 ? 'wrap' : '' });
    a.play('Idle');
    leaveSoon(who, 3800);
  } else {
    say(who, '이번엔 해내지 못했어요', { ms: 3200 });
    a.play('Think');
    leaveSoon(who, 3400);
  }
}

// 몽이 has something to say (a file we cannot do, an error). A queue item like every job, so
// it never pushes a working helper off the stage.
async function note(html, { ms = 4200, error = false } = {}) {
  const a = await enter('mongi');
  a.play('Think');
  say('mongi', html, { ms, cls: error ? 'error wrap' : 'wrap' });
  leaveSoon('mongi', ms + 200);
  await sleep(Math.min(ms, 2200));      // long enough to be read before the next thing takes the stage
}

// 분이 tells about an update: "새 버전 0.3.2로 바뀌었어요" and what is new (once, after the
// update), or the answer to "지금 업데이트 확인".
async function updateNote({ kind, head, body }) {
  const ms = kind === 'applied' ? 8000 : 4500;
  const a = await enter('buni');
  say('buni', `<b>${esc(head)}</b>${body ? `<br>${esc(body)}` : ''}`, { ms, cls: 'wrap' });
  if (kind === 'applied') { const top = a.screenOf(); burst(top.x, top.y + 20, 14, SPARK.buni, 90); await a.once('Cheer'); a.play('Idle'); }
  else a.play('Think');
  leaveSoon('buni', ms + 200);
  await sleep(Math.min(ms, 2600));
}

// The work of one drop that needs no answer, and what could not be used.
async function runPlanned({ groups, skipped }) {
  for (const group of groups) await runGroup(group);
  if (skipped.length) {
    // one line per reason ("2개는 전에 만든 결과라서 뺐어요"), the most frequent first
    const count = new Map(), whole = [];
    for (const k of skipped) {
      const why = k.reason || '아직 못 하는 파일이에요';
      if (k.folder) { if (!whole.includes(why)) whole.push(why); } else count.set(why, (count.get(why) || 0) + 1);
    }
    // with a count whenever something else was made too: a bare "전에 만든 결과라서 뺐어요"
    // right after "뚝딱! 완성" would sound as if the new result had been left out
    const counted = skipped.length > 1 || groups.length > 0;
    const lines = [...whole.map(esc), ...[...count].sort((a, b) => b[1] - a[1]).map(([why, n]) => (counted ? `${n}개는 ${esc(why)}` : esc(why)))].slice(0, 3);
    await note(lines.join('<br>'), { ms: 4200 + 1200 * (lines.length - 1) });
  }
}

// A question goes to the chooser window (the little spirits above the logo). It does not
// wait in the job queue: the teacher can answer while something else is being made, and the
// answer comes back through api.onPicked. Only when the chooser cannot show it does the old
// bubble ask, as a queue item.
async function askOutside(group) {
  const pdfOnly = group.files.every((f) => /\.pdf$/i.test(f));
  const question = { kind: group.kind || (pdfOnly ? 'pdf' : 'image'), files: group.files, question: group.question || '', choices: group.choices || [], recommended: group.recommended || null, too_big: group.too_big };
  if (Array.isArray(group.grids)) question.grids = group.grids;      // for its 협동화 choice: the grid is asked next
  let res = null;
  try { res = await Promise.race([api.ask(question), sleep(3000).then(() => null)]); } catch (e) { console.error('ask', e); }
  if (!res || !res.ok) enqueue({ type: 'ask', group });
}

// "몇 조각으로 나눌까요?": a 협동화 is about to be made of these photos and needs its grid.
// The same road as every question: the chooser shows the grids as chips, the answer comes
// back through api.onPicked with options {cols, rows}; if the chooser cannot, the bubble asks.
// One answer is for all the photos of the group.
function gridChoices(group) {
  const list = (Array.isArray(group.grids) ? group.grids : []).filter((g) => g && Number(g.cols) > 0 && Number(g.rows) > 0);
  const grids = list.length ? list : PLAIN_GRIDS;
  const actor = KNAME[group.actor] ? group.actor : 'grad';
  return {
    choices: grids.map((g) => ({
      action: 'mural', key: String(g.key || `${g.cols}x${g.rows}`), label: String(g.label || `${g.cols}×${g.rows} · ${g.cols * g.rows}조각`), actor,
      note: g.note ? String(g.note) : '', warn: !!g.warn, options: { cols: Number(g.cols), rows: Number(g.rows) },
    })),
    recommended: (grids.find((g) => g.recommended) || {}).key || null,
  };
}
async function askGrid(group) {
  const actor = KNAME[group.actor] ? group.actor : 'grad';
  const { choices, recommended } = gridChoices(group);
  const question = { kind: 'grid', files: group.files, label: group.label || '협동화', question: GRID_QUESTION, choices, recommended };
  let res = null;
  working++;                                   // the stage stays up until it is known who asks
  try { res = await Promise.race([api.ask(question), sleep(3000).then(() => null)]); } catch (e) { console.error('ask', e); }
  if (!res || !res.ok) enqueue({ type: 'ask', group: { action: 'ask', kind: 'grid', actor, label: question.label, files: group.files, question: GRID_QUESTION, choices, recommended, options: group.options } });
  working--;
  checkIdle();
}

// Dropped files are looked at right away, also while a job is running: a question must not
// wait behind somebody else's work. Drops are planned one after another, in the order they came.
async function planFiles(paths, intent) {
  let timer = null;
  const late = new Promise((r) => { timer = setTimeout(() => r({ ok: false, message: '처리 엔진이 대답하지 않아요. 잠시 뒤에 다시 놓아 주세요' }), PLAN_TIMEOUT); });
  let plan;
  try { plan = await Promise.race([api.plan(paths, intent ? { intent } : {}), late]); } catch (e) { plan = { ok: false, message: e.message }; }
  clearTimeout(timer);
  if (!plan || plan.ok === false) {
    enqueue({ type: 'note', html: esc((plan && plan.message) || '무슨 파일인지 알아보지 못했어요'), ms: 6000, error: true });
    return;
  }
  const groups = (plan.groups || []).filter((g) => g && Array.isArray(g.files) && g.files.length);
  const skipped = (plan.skipped || []).slice();
  if (!groups.length && !skipped.length) skipped.push({ reason: '처리할 파일을 찾지 못했어요' });
  // work that still needs an answer before it can start (a 협동화 without its grid) is a question too
  const waits = (g) => g.action === 'mural' && !hasGrid(g.options);
  const asks = groups.filter((g) => g.action === 'ask'), grids = groups.filter(waits), work = groups.filter((g) => g.action !== 'ask' && !waits(g));
  if (work.length || skipped.length) enqueue({ type: 'planned', groups: work, skipped });
  await Promise.all([...asks.map(askOutside), ...grids.map(askGrid)]);
}

// what arrives from the logo: an array of paths, or {paths, intent} when the files were let
// go on a spirit (intent = the job that spirit does)
let planning = Promise.resolve();
function handleFiles(item) {
  const paths = (Array.isArray(item) ? item : (item && item.paths) || []).filter((p) => typeof p === 'string' && p);
  const intent = (!Array.isArray(item) && item && typeof item.intent === 'string' && item.intent) || null;
  if (!paths.length) return;
  if (skipIntro) skipIntro();
  api.setMood('gulp');
  working++;                                   // the stage stays up while the files are looked at
  planning = planning
    .then(() => planFiles(paths, intent))
    .catch((e) => { console.error(e); enqueue({ type: 'note', html: esc(e.message || String(e)), ms: 5000, error: true }); })
    .finally(() => { working--; checkIdle(); });
}

async function makeQr(text) {
  const a = await enter('qr');
  a.play('Work');
  say('qr', '<b>QR</b> 펼치는 중…');
  const data = await api.makeQr(text);
  const msg = data.shortUrl ? '짠! QR이랑 짧은 주소예요' : (data.isUrl ? '짠! QR 완성 (짧은 주소는 지금 못 만들었어요)' : '짠! 글자를 QR로 만들었어요');
  say('qr', msg, { ms: 3200 });
  const top = a.screenOf();
  burst(top.x, top.y + 20, 12, SPARK.qr, 80);
  await a.once('Cheer');
  a.play('Idle');
  leaveSoon('qr', 2400);
}

// everything that puts a helper on the stage is handled one after another
const queue = [];
let pumping = false;
function enqueue(item) {
  if (skipIntro && item.type !== 'intro') skipIntro();
  queue.push(item);
  pump();
}
async function pump() {
  if (pumping) return;
  pumping = true; working++;
  try {
    while (queue.length) {
      const item = queue.shift();
      try {
        if (item.type === 'planned') await runPlanned(item);
        else if (item.type === 'text') await makeQr(item.text);
        else if (item.type === 'redo' || item.type === 'ask') await runGroup(item.group);
        else if (item.type === 'note') await note(item.html, item);
        else if (item.type === 'intro') await intro();
        else if (item.type === 'update') await updateNote(item);
      } catch (e) {
        console.error(e);
        try { await note(esc(e.message || String(e)), { ms: 5000, error: true }); } catch (e2) { console.error(e2); }
      }
    }
  } finally {
    pumping = false; working--;
    checkIdle();
  }
}

// ---------------------------------------------------------------------------------------
// URL box (click on the pet)
// ---------------------------------------------------------------------------------------
let urlBox = null;
function closeUrlBox() {
  if (!urlBox) return;
  urlBox.remove(); urlBox = null;
  holdInteractive = false;
  setIgnore(true);
  checkIdle();
}
function openUrlBox({ clipboardUrl } = {}) {
  closeUrlBox();
  const box = el('div', 'urlbox interactive');
  box.innerHTML = '<div class="t">주소를 붙여넣으면 QR · 단축주소 뚝딱!</div><input type="text" spellcheck="false" placeholder="여기에 Ctrl+V"><div class="hint">캡처한 그림도 붙여넣을 수 있어요 · Esc 닫기</div>';
  const W = 310;
  box.style.left = Math.min(Math.max(layout.side === 'right' ? petEdge() + 14 : petEdge() - 14 - W, 6), layout.size.w - W - 6) + 'px';
  box.style.top = Math.max(8, layout.pet.y + layout.pet.h * 0.18) + 'px';
  floatBox.appendChild(box);
  urlBox = box;
  const input = box.querySelector('input');
  const go = (text) => { text = String(text || '').trim(); if (!text) return; closeUrlBox(); enqueue({ type: 'text', text }); };
  input.addEventListener('paste', (e) => {
    e.preventDefault();
    const t = e.clipboardData.getData('text');
    if (t && t.trim()) go(t);
    else { closeUrlBox(); api.petPaste(); }      // a screenshot or a copied file: let the main process read it
  });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(input.value); else if (e.key === 'Escape') closeUrlBox(); });
  if (clipboardUrl) {
    const b = el('button', 'btn clip', `복사해 둔 주소로 만들기<small>${esc(clipboardUrl)}</small>`);
    b.onclick = () => go(clipboardUrl);
    box.appendChild(b);
  }
  holdInteractive = true;
  setIgnore(false);
  api.stageFocus();
  setTimeout(() => input.focus(), 30);
}
window.addEventListener('mousedown', (e) => { if (urlBox && !e.target.closest('.urlbox')) closeUrlBox(); });
window.addEventListener('blur', () => { if (urlBox) setTimeout(() => { if (urlBox && !document.hasFocus()) closeUrlBox(); }, 150); });

// ---------------------------------------------------------------------------------------
// a file let go on the stage itself
// ---------------------------------------------------------------------------------------
// The stage is click-through except over its cards and bubbles; there a held file meets this
// page. It is taken like a drop on the logo (never refused, never opened in place of the stage).
// Only over a card or a bubble, though: during a drag no mouse move arrives that could make
// the overlay click-through again, so a file held over its empty part says so itself and the
// overlay gets out of the way (the drag then meets whatever lies underneath).
const solidUnder = (e) => !!(e.target && e.target.closest && e.target.closest('.interactive'));
window.addEventListener('dragover', (e) => {
  e.preventDefault();
  const on = solidUnder(e);
  if (e.dataTransfer) e.dataTransfer.dropEffect = on ? 'copy' : 'none';
  if (!on) setIgnore(true);
});
window.addEventListener('drop', (e) => {
  e.preventDefault();
  const dt = e.dataTransfer;
  if (!dt || !solidUnder(e)) return;
  const paths = Array.from(dt.files || []).map((f) => api.pathOf(f)).filter(Boolean);
  if (paths.length) {
    // a result card dragged a little and let go again is not a new job
    const own = new Set([...chipsBox.children].flatMap((c) => c.outputs || []));
    if (!paths.every((p) => own.has(p))) api.dropFiles(paths);
    return;
  }
  const text = dt.getData('text/uri-list') || dt.getData('text/plain');
  if (text) api.dropText(text.split(/\r?\n/).find((l) => l && !l.startsWith('#')) || text);
});

// ---------------------------------------------------------------------------------------
// hello
// ---------------------------------------------------------------------------------------
// The hello runs in the job queue like everything else, so it never shares the stage with a
// job. If something is dropped meanwhile, the hello is cut short and the job starts.
let skipIntro = null;
async function intro() {
  const names = ['mongi', 'buni', 'dangi', 'pili'];       // the line-up as it always was: white, blue, pink, yellow
  let skip = false;
  skipIntro = () => { skip = true; };
  const nap = async (ms) => { const end = performance.now() + ms; while (!skip && performance.now() < end) await sleep(80); };
  const entering = [];
  for (let i = 0; i < names.length && !skip; i++) {
    const n = names[i];
    entering.push(enter(n, () => lineUp(names)[i]).then((a) => { if (skip) return; tag(n); setTimeout(() => { if (!skip) a.play('Wave'); }, 350); }));
    await nap(240);
  }
  await nap(900);
  if (!skip) say('dangi', '파일을 로고에 <b>끌어다 놓거나</b>,<br>로고를 <b>눌러서 주소를 붙여넣어</b> 보세요!', { ms: 6500, cls: 'wrap' });
  await nap(7000);
  skipIntro = null;
  // everybody is off the stage before the next job starts
  await Promise.allSettled(entering);
  await Promise.all(names.map((n) => { cancelLeave(n); hush(n); untag(n); return troupe.dismiss(n, { to: mouth() }); }));
}

// ---------------------------------------------------------------------------------------
api.onLayout((l) => applyLayout(l));
api.onFiles((item) => handleFiles(item));
api.onText((text) => enqueue({ type: 'text', text }));
api.onAskUrl((p) => openUrlBox(p || {}));
api.onClear(() => { [...chipsBox.children].forEach(removeChip); setTimeout(checkIdle, 300); });
api.onIntro(() => enqueue({ type: 'intro' }));
api.onNote((text) => { if (text) enqueue({ type: 'note', html: esc(String(text)), ms: 5000, error: true }); });
api.onUpdate((u) => { if (u && u.head) enqueue({ type: 'update', kind: String(u.kind || 'info'), head: String(u.head), body: String(u.body || '') }); });
// the teacher answered a question (a click on a spirit, or the logo's menu): do that job
api.onPicked((p) => {
  if (!p || !p.action || !Array.isArray(p.files) || !p.files.length) return;
  const group = { action: p.action, actor: KNAME[p.actor] ? p.actor : 'mongi', label: p.label || p.action, files: p.files };
  if (p.options && typeof p.options === 'object') group.options = p.options;      // the answer of a grid question
  if (Array.isArray(p.grids)) group.grids = p.grids;                                // 협동화 was picked: its grids, asked about next
  // a question that follows from this answer is asked at once, not behind the jobs that are waiting
  if (group.action === 'mural' && !hasGrid(group.options)) askGrid(group);
  else enqueue({ type: 'redo', group });
});
// the chooser lost a question it had taken (its page died): ask in a bubble after all
api.onAskFallback((q) => {
  if (!q || !Array.isArray(q.files) || !q.files.length) return;
  const grid = q.kind === 'grid';
  enqueue({ type: 'ask', group: { action: 'ask', kind: q.kind, actor: grid ? ((q.choices || [])[0] || {}).actor || 'grad' : 'mongi', label: q.label || '', files: q.files, question: q.question || '뭘 해드릴까요?', choices: q.choices || [], recommended: q.recommended || null, grids: q.grids || undefined } });
});
applyLayout();
troupe.preload(SPRITE_IDS).catch((e) => console.error('preload', e));
api.stageReady();
