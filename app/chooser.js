// The chooser: a small window right above the logo with one little floating spirit per thing
// that can be done with the files. The main process owns the state and sizes the window;
// this page only draws a state and reports what the user did.
//
//   hover   files are being dragged over the logo: release them on a spirit
//   ask     files were dropped and there is a question: click a spirit
//   hidden  nothing to show: no drawing at all, but the models stay loaded
//
// A state has a layout: "zones" (spirits, in rows of at most `cols`: seven photo jobs stand
// 4 + 3, the short row centred) or "chips" (a block of text buttons: how many pieces a 협동화
// gets). The picture (the "box") can be smaller than the window: `box` says where it lies.
//
// The spirits are the stage's helpers, their pictures (characters/sprites.js) floating in a
// little plate: no WebGL is needed. A picture that cannot be loaded leaves a coloured blob,
// and the zone still works as a plain button with its labels.
//
// Opened without the app (screenshot tool, browser) or with ?demo=... the page makes up its
// own state and only logs what it would tell the main process:
//   ?demo=ask7|ask4|ask3|ask1img|pdf2|hover7|hover1|grid|grid2|spr3|spr4   &bg=white|dark|check|none   &hot=<i>   &picked=<i>
//   &frame=1&inset=<px> (show the window rectangle)   &nopic=1 (as if no picture could be loaded)

import { SPRITES } from './characters/sprites.js';

const q = new URLSearchParams(location.search);
const demo = q.get('demo');
const real = window.api;
const standalone = !real || demo !== null;
const warn = (...a) => console.warn('[chooser]', ...a);

// what we tell the main process; a missing or throwing bridge never breaks the page
const api = {};
for (const name of ['chooserReady', 'chooserShown', 'chooserPick', 'chooserCancel', 'chooserDrop', 'chooserIdleMove', 'chooserHeld']) {
  api[name] = (payload) => {
    try {
      if (!standalone && typeof real[name] === 'function') return real[name](payload);
      console.log(`[chooser api] ${name}${payload === undefined ? '' : ' ' + JSON.stringify(payload)}`);
    } catch (e) { warn(name, e); }
    return undefined;
  };
}
const pathOf = (file) => { try { return (real && real.pathOf ? real.pathOf(file) : file.path) || ''; } catch { return ''; } };

const $ = (s) => document.querySelector(s);
const el = (tag, cls) => { const e = document.createElement(tag); if (cls) e.className = cls; return e; };
const root = $('#root'), cap = $('#cap'), capText = $('#capText'), capX = $('#capX');
const underBox = $('#under'), zoneBox = $('#zones'), fxBox = $('#fx');

// Every actor id a choice may name: mongi 몽이 white, dangi 당이 pink, buni 분이 blue, pili 필이
// yellow; rope is 필이 on a spring, pencil 당이 with a paint brush, grad all four ("다 같이").
const KNAME = { mongi: '몽이', dangi: '당이', buni: '분이', pili: '필이', rope: '필이', pencil: '당이', grad: '다 같이' };
const SPARK = {
  mongi: ['#ffffff', '#c9ced6', '#ffd84a'], dangi: ['#f69ab3', '#ffffff', '#ffd84a'], buni: ['#8fd0f8', '#ffffff', '#ffd84a'], pili: ['#ffd84a', '#fff3a8', '#ff8a6b'],
  rope: ['#ffd84a', '#ff9a2e', '#ffffff'], pencil: ['#f37ea0', '#ffd0dc', '#ffffff'], grad: ['#7cc4f2', '#6cc070', '#ffd84a', '#f69ab3'],
};
const FEET = 40;               // px from a zone's bottom edge up to the lowest a spirit's feet may hang (--feet in chooser.css)
const BAND = 42;               // px from the bottom of that room to its middle: the middle of a picture floats there
const TAU = Math.PI * 2;
const NOPIC = q.has('nopic');  // demo: as if no picture could be loaded

let state = { mode: 'hidden', id: 0, qid: 0, caption: '', cancelable: false, choices: [] };
// zw x zh: a spirit's zone; cw x ch: a cell of this layout (a zone, or a chip); w x h: the box,
// at (ox, oy) in the window; cols: cells per row
let geo = { layout: 'zones', zw: 84, zh: 128, pad: 8, caph: 28, cols: 4, cw: 84, ch: 128, w: 352, h: 164, ox: 0, oy: 0 };
const inset = Number(q.get('inset')) || 0;     // demo: the box a little away from the window's corner
let zones = [];                // one per choice: { i, x, y, choice, el, under, hot }
let shape = '';                // which choices the zones were built for
let hot = -1;
let picked = null;             // { id, timer } after a click, until the main process answers with a new state
let quietUntil = 0;            // a new question has just appeared: clicks meant for the last one are not for it
let lastDragOver = -1e9;       // when files were last felt over this window
let lastPing = -1e9;

// cell i of n in the box: rows of geo.cols, a short last row stands in the middle
function cellAt(i, n) {
  const rows = Math.max(1, Math.ceil(n / geo.cols)), r = Math.floor(i / geo.cols);
  const inRow = r < rows - 1 ? geo.cols : n - geo.cols * (rows - 1);
  return { x: Math.round((geo.w - inRow * geo.cw) / 2) + (i - r * geo.cols) * geo.cw, y: geo.caph + r * geo.ch };
}
const floorY = (z) => z.y + geo.zh - FEET;
const centerX = (z) => z.x + geo.cw / 2;
const middleY = (z) => floorY(z) - BAND;
const heartY = (z) => (geo.layout === 'chips' ? z.y + geo.ch / 2 : middleY(z));     // where the sparks of joy start

// Fetch the seven pictures early, so a question never shows an empty plate. A picture that
// cannot be loaded leaves the blob (chooser.css .blob) in its zone.
function warm() {
  return Promise.all(Object.values(SPRITES).map((s) => {
    const pic = new Image();
    pic.src = s.src;
    return pic.decode ? pic.decode().catch((e) => warn('picture', s.src, e)) : null;
  }));
}

// ---------------------------------------------------------------------------------------
// drawing a state
// ---------------------------------------------------------------------------------------
const num = (v, d) => (Number.isFinite(Number(v)) && Number(v) > 0 ? Number(v) : d);

function normalise(s) {
  s = s && typeof s === 'object' ? s : {};
  const choices = (Array.isArray(s.choices) ? s.choices : []).filter((c) => c && c.action).map((c) => ({
    action: String(c.action), key: c.key === undefined || c.key === null ? '' : String(c.key),
    label: String(c.label || c.action), actor: KNAME[c.actor] ? c.actor : 'mongi',
    note: c.note ? String(c.note) : '', disabled: !!c.disabled, recommended: !!c.recommended && !c.disabled,
    warn: !!c.warn, drop: !!c.drop,
  }));
  const mode = (s.mode === 'ask' || s.mode === 'hover') && choices.length ? s.mode : 'hidden';
  const layout = s.layout === 'chips' ? 'chips' : 'zones';
  const zw = num(s.zone && s.zone.w, 84), zh = num(s.zone && s.zone.h, 128), pad = num(s.pad, 8), caph = num(s.captionH, 28);
  const cw = layout === 'chips' ? num(s.cell && s.cell.w, 112) : zw, ch = layout === 'chips' ? num(s.cell && s.cell.h, 42) : zh;
  const cols = Math.max(1, Math.floor(num(s.cols, layout === 'chips' ? 3 : 4)));
  const n = choices.length, rows = Math.max(1, Math.ceil(n / cols));
  // without a box (a made-up state): the box is the whole picture, as the main process sizes it
  const w = num(s.box && s.box.w, Math.max(pad * 2 + Math.min(n, cols) * cw, n === 1 ? 236 : 0)), h = num(s.box && s.box.h, caph + rows * ch + pad);
  return {
    mode, id: s.id ?? 0, qid: s.qid ?? 0, caption: String(s.caption || ''), cancelable: !!s.cancelable, choices,
    geo: { layout, zw, zh, pad, caph, cols, cw, ch, w, h, ox: Number(s.box && s.box.x) || 0, oy: Number(s.box && s.box.y) || 0 },
  };
}

// shrink a label until it fits its pill ("이미지로 바꾸기" is the long one)
function fit(node, max, min) {
  let size = max;
  node.style.fontSize = size + 'px';
  while (size > min && node.scrollWidth > node.clientWidth) { size -= 0.5; node.style.fontSize = size + 'px'; }
}

function fill(z, c) {
  z.choice = c;
  for (const n of [z.el, z.under]) {
    n.dataset.actor = c.actor;
    n.classList.toggle('disabled', c.disabled);
    n.classList.toggle('rec', c.recommended);
  }
  z.el.querySelector('.name').textContent = KNAME[c.actor];
  z.el.querySelector('.rec').hidden = !c.recommended;
  z.el.querySelector('.veil').textContent = c.disabled ? (c.note || '지금은 못 해요') : '';
  const what = z.el.querySelector('.what');
  what.textContent = c.label;
  fit(what, 11.5, 9);
}

// a chip: one answer of a question that is not about who does it ("4×3 · 12조각")
function fillChip(z, c) {
  z.choice = c;
  z.el.dataset.actor = c.actor;
  z.el.classList.toggle('rec', c.recommended);
  z.el.classList.toggle('warn', c.warn);
  z.el.querySelector('.gl').textContent = c.label;
  z.el.querySelector('.star').hidden = !c.recommended;
  z.el.querySelector('.gn').textContent = c.note;
}

function buildChips(choices) {
  zones = choices.map((c, i) => {
    const under = el('div', 'uz chipu');          // nothing lies under a chip; kept so a zone is a zone
    const node = el('div', 'zone chipz fresh');
    node.setAttribute('role', 'button');
    node.dataset.i = i;
    node.innerHTML = '<div class="face"><span class="star" hidden>★ 추천</span><div class="gl"></div><div class="gn"></div></div>';
    const at = cellAt(i, choices.length);
    node.style.left = at.x + 'px'; node.style.top = at.y + 'px';
    node.style.setProperty('--i', i);
    underBox.appendChild(under); zoneBox.appendChild(node);
    const z = { i, x: at.x, y: at.y, choice: c, el: node, under, hot: false };
    fillChip(z, c);
    return z;
  });
}

function build(choices) {
  underBox.textContent = ''; zoneBox.textContent = '';
  hot = -1;
  if (geo.layout === 'chips') { buildChips(choices); return; }
  zones = choices.map((c, i) => {
    const under = el('div', 'uz fresh');
    under.innerHTML = '<div class="plate"></div><div class="glow"></div>';
    const node = el('div', 'zone fresh');
    node.setAttribute('role', 'button');
    node.dataset.i = i;
    // the helper's picture floats in the plate; the blob is for a picture that cannot be loaded
    node.innerHTML = '<img class="pic" alt="" draggable="false"><div class="blob"><u></u><i></i></div><div class="veil"></div><div class="pill"><div class="who"><span class="name"></span><span class="rec">★ 추천</span></div><div class="what"></div></div>';
    const pic = node.firstChild;
    pic.onerror = () => node.classList.add('nopic');
    pic.src = NOPIC ? '' : SPRITES[c.actor].src;
    if (NOPIC) node.classList.add('nopic');
    const at = cellAt(i, choices.length);
    for (const n of [under, node]) { n.style.setProperty('--i', i); n.style.left = at.x + 'px'; n.style.top = at.y + 'px'; }
    underBox.appendChild(under); zoneBox.appendChild(node);
    const z = { i, x: at.x, y: at.y, choice: c, el: node, under, hot: false };
    fill(z, c);
    return z;
  });
}

function unpick() {
  if (!picked) return;
  clearTimeout(picked.timer);
  picked = null;
  root.classList.remove('picked');
  for (const z of zones) { z.el.classList.remove('picked'); z.under.classList.remove('picked'); }
}

function hide() {
  unpick();
  zones = []; shape = ''; hot = -1;
  underBox.textContent = ''; zoneBox.textContent = ''; fxBox.textContent = '';
  root.classList.add('off');
}

function draw(s) {
  const was = state;
  state = s;
  if (s.id !== was.id || s.mode !== was.mode) unpick();
  if (s.mode === 'hidden') { hide(); return; }
  const resized = Object.keys(s.geo).some((k) => s.geo[k] !== geo[k]) || s.choices.length !== zones.length;
  geo = s.geo;
  const next = s.geo.layout + '|' + s.choices.map((c) => `${c.key || c.action}:${c.actor}`).join('|');
  // another question, even one that looks the same (a second PDF): it pops in anew, and for a
  // moment clicks are ignored, so the second click of a double-click cannot answer it
  const other = s.qid !== was.qid && was.mode === 'ask' && s.mode === 'ask';
  if (other) quietUntil = performance.now() + 650;      // longer than a slow double-click
  // the spirits come out because files are being held: a mouse move right now proves nothing
  if (s.mode === 'hover' && was.mode !== 'hover') lastDragOver = performance.now();
  const fresh = was.mode === 'hidden' || next !== shape || resized || other;
  shape = next;
  for (const k of ['zw', 'zh', 'pad', 'caph', 'cw', 'ch']) root.style.setProperty('--' + k, geo[k] + 'px');
  root.style.left = (geo.ox + inset) + 'px'; root.style.top = (geo.oy + inset) + 'px';
  root.style.width = geo.w + 'px';
  root.style.height = geo.h + 'px';
  root.classList.remove('off', 'mode-ask', 'mode-hover', 'lay-zones', 'lay-chips');
  root.classList.add('mode-' + s.mode, 'lay-' + geo.layout);
  capText.textContent = s.caption;
  capX.hidden = !s.cancelable;
  cap.classList.toggle('x', s.cancelable);
  cap.hidden = !s.caption && !s.cancelable;
  if (fresh) build(s.choices);
  else { s.choices.forEach((c, i) => (geo.layout === 'chips' ? fillChip : fill)(zones[i], c)); if (hot >= 0 && zones[hot].choice.disabled) setHot(-1); }
}

// The main process waits for this before it counts a question as shown. Two frames: the
// first callback runs before our changes are painted, the second after. A window that is
// not on screen gets no frames (and can show nothing stale), so it answers at once; the
// timer is for a window that claims to be visible but is not being drawn (Electron says
// "visible" for a window that was created hidden and never shown).
function shown(id, t0) {
  let done = false, timer = null;
  const go = () => {
    if (done) return;
    done = true; clearTimeout(timer);
    if (standalone) console.log(`[chooser] state ${id} painted after ${Math.round(performance.now() - t0)} ms`);
    api.chooserShown(id);
  };
  if (document.visibilityState === 'hidden') { timer = setTimeout(go, 0); return; }
  timer = setTimeout(go, 120);
  requestAnimationFrame(() => requestAnimationFrame(go));
}

function apply(raw) {
  const t0 = performance.now();
  let drawn = true;
  try { draw(normalise(raw)); } catch (e) { drawn = false; warn('could not draw the state', e); }
  // "painted" is only said for a picture that was really drawn: without it the main process
  // lets the stage ask in a bubble instead. (Nothing to draw is always fine.)
  if (drawn || state.mode === 'hidden') shown(raw && raw.id !== undefined ? raw.id : 0, t0);
}

// ---------------------------------------------------------------------------------------
// highlight, pick, drop
// ---------------------------------------------------------------------------------------
function light(z, on) {
  z.hot = on;
  z.el.classList.toggle('hot', on); z.under.classList.toggle('hot', on);      // (the picture waves by CSS)
}

// i = the zone under the mouse or under the dragged files (-1: none). A disabled zone does
// not light up, but its note (like any note) is shown in the caption while it is pointed at.
function setHot(i) {
  const z = zones[i] || null;
  const text = z && z.choice.note && geo.layout !== 'chips' ? z.choice.note : state.caption;      // (a chip shows its own note)
  if (capText.textContent !== text) capText.textContent = text;
  const lit = z && !z.choice.disabled && !picked ? i : -1;
  if (lit === hot) return;
  if (zones[hot]) light(zones[hot], false);
  hot = lit;
  if (zones[hot]) light(zones[hot], true);
}

function burst(x, y, n, colors, spread) {
  for (let i = 0; i < n; i++) {
    const s = el('div', 'spark');
    const a = Math.random() * TAU, d = spread * (0.35 + Math.random() * 0.65);
    s.style.setProperty('--c', colors[i % colors.length]);
    s.style.setProperty('--s', (6 + Math.random() * 7).toFixed(0) + 'px');
    s.style.left = x + 'px'; s.style.top = y + 'px';
    fxBox.appendChild(s);
    s.animate([
      { transform: 'translate(0,0) scale(0.2) rotate(0deg)', opacity: 1 },
      { transform: `translate(${Math.cos(a) * d}px, ${Math.sin(a) * d - 8}px) scale(1) rotate(${90 * (Math.random() > 0.5 ? 1 : -1)}deg)`, opacity: 1, offset: 0.55 },
      { transform: `translate(${Math.cos(a) * d * 1.15}px, ${Math.sin(a) * d * 1.15 + 4}px) scale(0) rotate(180deg)`, opacity: 0 },
    ], { duration: 520 + Math.random() * 300, easing: 'cubic-bezier(.2,.7,.3,1)' }).onfinish = () => s.remove();
  }
}

// "뚝딱!": the chosen spirit jumps for joy
function cheer(z) {
  burst(centerX(z), heartY(z), 10, SPARK[z.choice.actor] || SPARK.pili, 42);
  z.el.classList.add('cheer');
  setTimeout(() => z.el.classList.remove('cheer'), 800);
}

function pick(z, keep = false) {
  if (picked) return;
  // if the main process never answers (a lost message), the user may click again after a moment
  picked = { id: state.id, timer: keep ? null : setTimeout(unpick, 1600) };
  api.chooserPick(z.choice.key ? { id: state.id, action: z.choice.action, key: z.choice.key } : { id: state.id, action: z.choice.action });
  root.classList.add('picked');
  z.el.classList.add('picked'); z.under.classList.add('picked');
  if (hot >= 0 && hot !== z.i) setHot(-1);
  try { cheer(z); } catch (e) { warn('cheer', e); }
}

const zoneAt = (e) => { const n = e.target && e.target.closest ? e.target.closest('.zone') : null; return n ? Number(n.dataset.i) : -1; };

let lastIdle = -1e9;
function idleMove() {
  const now = performance.now();
  if (now - lastIdle < 250) return;
  lastIdle = now;
  api.chooserIdleMove();
}

let dragDepth = 0;             // dragenter minus dragleave: 0 = the dragged files are not over this window
window.addEventListener('pointermove', (e) => {
  if (e.buttons !== 0) return;
  // files were over this window a moment ago: this move does not prove the mouse is free
  // (the browser makes up a mouse move of its own when a window appears under the cursor)
  if (performance.now() - lastDragOver < 500) return;
  dragDepth = 0;               // a free mouse: whatever was dragged is gone
  idleMove();
  setHot(state.mode === 'ask' ? zoneAt(e) : -1);
});
document.documentElement.addEventListener('mouseleave', () => { if (!dragDepth) setHot(-1); });

const quiet = () => performance.now() < quietUntil;
zoneBox.addEventListener('click', (e) => {
  const z = zones[zoneAt(e)];
  if (z && state.mode === 'ask' && !z.choice.disabled && !quiet()) pick(z);
});
capX.addEventListener('click', () => { if (state.cancelable && !quiet()) api.chooserCancel({ id: state.id }); });

// Files may be released anywhere in this window, in every mode, so the drop is always taken;
// only where it lands decides what happens.
// Only some jobs can be handed files directly; the state says which (`drop` on a choice: the
// spirits of a hover and of a photo question). The spirits of a PDF question and the chips of
// a grid question do not light up under held files: a drop there is a drop beside the spirits.
const dropZone = (e) => {
  let z = state.mode === 'hidden' ? null : zones[zoneAt(e)];
  // a hover with one spirit says "여기 놓으면 ...": the whole box is that spirit's
  if (!z && state.mode === 'hover' && zones.length === 1) z = zones[0];
  return z && !z.choice.disabled && z.choice.drop ? z : null;
};
const dragOver = (e) => {
  e.preventDefault();
  if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
  lastDragOver = performance.now();
  if (lastDragOver - lastPing > 200 && !standalone) { lastPing = lastDragOver; api.chooserHeld(); }
  const z = dropZone(e);
  setHot(z ? z.i : -1);
};
window.addEventListener('dragenter', (e) => { dragDepth++; dragOver(e); });
window.addEventListener('dragover', (e) => { if (!dragDepth) dragDepth = 1; dragOver(e); });
window.addEventListener('dragleave', (e) => {
  dragDepth = Math.max(0, dragDepth - 1);
  const outside = e.clientX <= 0 || e.clientY <= 0 || e.clientX >= window.innerWidth || e.clientY >= window.innerHeight;
  if (!dragDepth || (!e.relatedTarget && outside)) { dragDepth = 0; setHot(-1); }
});
window.addEventListener('drop', (e) => {
  e.preventDefault();
  dragDepth = 0;
  const z = dropZone(e);
  const action = z ? z.choice.action : null;
  const paths = Array.from((e.dataTransfer && e.dataTransfer.files) || []).map(pathOf).filter(Boolean);
  setHot(-1);
  if (!paths.length) { api.chooserDrop({ action: null, paths: [] }); return; }      // text or a link: nothing for us, but the drag is over
  api.chooserDrop({ action, paths });
  if (action) { try { cheer(z); } catch (err) { warn('cheer', err); } }
});

// ---------------------------------------------------------------------------------------
// standalone: made-up states for the screenshot tool and for trying things in a browser
// ---------------------------------------------------------------------------------------
function demoState(name) {
  const c = (action, label, actor, more) => ({ action, label, actor, note: '', disabled: false, recommended: false, ...more });
  const photo = (pdfLabel, more = {}) => [
    c('cutout', '누끼 따기', 'pili', more.cutout), c('upscale', '해상도 키우기', 'buni', more.upscale),
    c('face_blur', '얼굴 블러', 'dangi', more.face_blur), c('images_to_pdf', pdfLabel, 'mongi', more.images_to_pdf),
  ];
  // the second row: the three jobs that came with 0.3
  const flat = (more = {}) => [c('diet', '용량 줄이기', 'rope', more.diet), c('coloring', '컬러링 도안', 'pencil', more.coloring), c('mural', '협동화', 'grad', more.mural)];
  const base = { mode: 'ask', id: 1, cancelable: true, zone: { w: 84, h: 128 }, pad: 8, captionH: 28 };
  const droppable = (list) => list.map((x) => ({ ...x, drop: true }));
  // the nine grids of a 협동화, as for a photo that lies on its side
  const grid = (cols, rows, more) => ({ action: 'mural', key: `${cols}x${rows}`, label: `${cols}×${rows} · ${cols * rows}조각`, actor: 'grad', note: '', ...more });
  const grids = [grid(2, 2, { note: '종이에 꽉 차요' }), grid(3, 3, { note: '종이에 꽉 차요' }), grid(4, 3), grid(4, 4, { note: '종이에 꽉 차요' }), grid(4, 5, { note: '조각이 작게 나와요' }),
    grid(5, 4, { note: '종이에 꽉 차요', recommended: true }), grid(5, 5, { note: '종이에 꽉 차요' }), grid(6, 5), grid(5, 6, { note: '조각이 길쭉해요', warn: true })];
  if (name === 'ask7') return { ...base, caption: '사진 1장 · 누구한테 맡길까요?', choices: droppable([...photo('PDF로 만들기', { face_blur: { recommended: true }, upscale: { disabled: true, note: '이미 큰 사진이라 못 키워요' } }), ...flat()]) };
  if (name === 'hover7') return { ...base, mode: 'hover', cancelable: false, caption: '친구에게 놓으면 바로 그 일을 해요', choices: droppable([...photo('PDF로 모으기'), ...flat()]) };
  // one spirit in the window of seven: the box lies at the bottom, in the middle
  if (name === 'hover1') return { ...base, mode: 'hover', cancelable: false, caption: '여기 놓으면 용량을 줄여 볼게요', choices: droppable(flat().slice(0, 1)), box: { x: 58, y: 128, w: 236, h: 164 } };
  if (name === 'grid') return { ...base, layout: 'chips', cols: 3, cell: { w: 112, h: 42 }, caption: '몇 조각으로 나눌까요?', choices: grids };
  if (name === 'grid2') return { ...base, layout: 'chips', cols: 3, cell: { w: 112, h: 42 }, caption: '사진 3장 · 몇 조각으로 나눌까요?', choices: grids.map((g) => ({ ...g, recommended: g.key === '4x5', warn: g.cols > g.rows, note: g.cols > g.rows ? '조각이 길쭉해요' : g.note === '조각이 길쭉해요' ? '' : g.note })) };
  if (name === 'ask1img') return { ...base, caption: '사진 1장 · 누구한테 맡길까요?', choices: photo('PDF로 만들기', { cutout: { recommended: true }, upscale: { disabled: true, note: '큰 사진은 못 키워요' } }) };
  if (name === 'ask3') return { ...base, caption: '사진 2장 · 누구한테 맡길까요?', choices: photo('PDF로 모으기', { upscale: { note: '작은 사진만 키워요' } }).slice(0, 3) };
  if (name === 'pdf2') return { ...base, caption: 'PDF로 뭘 해드릴까요?', choices: [c('pdf_to_images', '이미지로 바꾸기', 'mongi'), c('pdf_compress', '용량 줄이기', 'rope')] };
  if (name === 'spr3') return { ...base, caption: '사진 1장 · 누구한테 맡길까요?', choices: flat({ coloring: { recommended: true } }) };
  if (name === 'spr4') return { ...base, caption: '사진 1장 · 누구한테 맡길까요?', choices: [c('cutout', '누끼 따기', 'pili'), ...flat({ diet: { disabled: true, note: '이미 작아요' }, mural: { recommended: true } })] };
  if (name === 'hover4') return { ...base, mode: 'hover', cancelable: false, caption: '친구에게 놓으면 그 일을 해요', choices: droppable(photo('PDF로 모으기')) };
  return { ...base, caption: '사진 3장 · 누구한테 맡길까요?', choices: photo('PDF로 모으기', { face_blur: { recommended: true } }) };
}

async function runDemo(loading) {
  const bg = q.get('bg');
  if (bg && bg !== 'none') document.body.classList.add('bg-' + bg);
  if (q.has('frame')) root.classList.add('frame');
  apply(demoState(demo));
  await loading;
  if (q.has('hot')) setHot(Number(q.get('hot')));
  if (q.has('picked') && zones[Number(q.get('picked'))]) pick(zones[Number(q.get('picked'))], true);
  requestAnimationFrame(() => requestAnimationFrame(() => { if (window.devReady) window.devReady(); }));
}

// ---------------------------------------------------------------------------------------
const loading = warm();
if (standalone) {
  window.chooserDemo = { apply, demoState, get state() { return state; } };
  runDemo(loading).catch((e) => warn('demo', e));
} else if (typeof real.onChooserState === 'function') {
  real.onChooserState((s) => apply(s));
  api.chooserReady();
} else warn('this preload has no onChooserState: the chooser stays empty');
