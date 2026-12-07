// 몽당분필 뚝딱 — main process.
//
// Windows:
//   pet      the floating logo. Always on top, draggable, the place files are dropped on.
//   chooser  one or two rows of half-size spirits right above the logo: "what shall we do with
//            these?". The same kind of window as the pet (solid, never focused); shown only
//            while files are held over the logo or a question is waiting for an answer.
//   stage    a transparent, click-through overlay around the pet where the helpers act
//            and result files pop out. Only its cards/bubbles take mouse input.
//   qr       ordinary resizable always-on-top cards showing a QR code + short URL.

const { app, BrowserWindow, ipcMain, screen, Tray, Menu, nativeImage, shell, clipboard, dialog, net } = require('electron');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { createBackend, LOCAL, removeOldRuntime } = require('./backend');
const { createUpdater } = require('./updater');

const ROOT = path.resolve(__dirname, '..');
const IMG = path.join(__dirname, 'img');
const PET_BASE_W = 210;
const PET_ASPECT = 704 / 720;
const SIZES = { small: 0.78, normal: 1, large: 1.32 };
const STAGE = { w: 800, h: 580 };
// Development: MDBF_USERDATA=<folder> gives a test run its own settings, logs, browser profile
// and single-instance lock, so it never talks to (or changes) the app the teacher is using.
// MDBF_PET_AT="x,y" puts the logo somewhere for one run without remembering it.
const USERDATA = process.env.MDBF_USERDATA ? path.resolve(process.env.MDBF_USERDATA) : path.join(LOCAL, 'userdata');
const PET_AT = /^\s*(-?\d+)\s*,\s*(-?\d+)\s*$/.exec(process.env.MDBF_PET_AT || '');

app.setName('몽당분필 뚝딱');
app.setPath('userData', USERDATA);
if (process.platform === 'win32') app.setAppUserModelId('kr.mdbf.ttukttak');

const settingsFile = path.join(USERDATA, 'settings.json');
let settings = { x: null, y: null, size: 'normal', alwaysOnTop: true, seenIntro: false, mergeMany: true };
try { settings = { ...settings, ...JSON.parse(fs.readFileSync(settingsFile, 'utf8')) }; } catch { /* first run */ }
function saveSettings() {
  try { fs.mkdirSync(path.dirname(settingsFile), { recursive: true }); fs.writeFileSync(settingsFile, JSON.stringify(settings, null, 1)); } catch { /* ignore */ }
}

let pet = null, stage = null, tray = null, updater = null;
let stageReady = false, stageVisible = false, lastToStage = 0;
const stageQueue = [];
const qrWindows = new Set();
const backend = createBackend({ logFile: path.join(USERDATA, 'backend.log') });
const appIcon = nativeImage.createFromPath(path.join(IMG, 'icon.png'));
const dragIcon = appIcon.resize({ width: 56, height: 56 });

// "윈도우 시작 때 켜기": a shortcut in the teacher's Startup folder (the installer makes it, the
// menu takes it away and puts it back). A test run (MDBF_USERDATA) keeps its own folder and never
// touches the registry. 0.2's "login item" (a Run key) is still recognised and switched off.
const DEV_RUN = !!process.env.MDBF_USERDATA;
const STARTUP_DIR = process.env.MDBF_STARTUP_DIR ? path.resolve(process.env.MDBF_STARTUP_DIR)
  : DEV_RUN ? path.join(USERDATA, 'Startup')
    : path.join(process.env.APPDATA || path.join(require('os').homedir(), 'AppData', 'Roaming'), 'Microsoft', 'Windows', 'Start Menu', 'Programs', 'Startup');
const startupLink = path.join(STARTUP_DIR, '몽당분필 뚝딱.lnk');
const loginItem = () => ({ path: process.execPath, args: app.isPackaged ? [] : [ROOT] });
function startsWithWindows() {
  if (fs.existsSync(startupLink)) return true;
  if (DEV_RUN) return false;
  try { return app.getLoginItemSettings(loginItem()).openAtLogin; } catch { return false; }
}
function setStartWithWindows(on) {
  settings.startAtLogin = !!on; saveSettings();
  try {
    if (on) {
      fs.mkdirSync(STARTUP_DIR, { recursive: true });
      shell.writeShortcutLink(startupLink, 'create', { target: process.execPath, args: `"${ROOT}"`, cwd: ROOT, icon: path.join(IMG, 'icon.ico'), iconIndex: 0, description: '파일을 떨구면 뚝딱! 몽당분필 도우미' });
    } else {
      fs.rmSync(startupLink, { force: true });
      if (!DEV_RUN) app.setLoginItemSettings({ ...loginItem(), openAtLogin: false });
    }
  } catch (err) { logEvent('setting-failed', { startAtLogin: on ? 1 : 0, why: err && err.code }); return; }
  logEvent('setting', { startAtLogin: on ? 1 : 0 });
}

// Is anything going on? (an update is put in only when nothing is)
let inflight = 0, lastActivity = Date.now();
const touch = () => { lastActivity = Date.now(); };
function appIdle(quietMs) {
  if (inflight > 0 || questions.length || hover || chooserVisible || qrWindows.size) return false;
  // results still lying on the stage: somebody may be about to use them (not forever, though)
  if (stageVisible && Date.now() - lastToStage < 20 * 60 * 1000) return false;
  return Date.now() - lastActivity >= quietMs;
}

// ---------------------------------------------------------------------------------------
// event log: <userData>/app.log, one line per thing that happened around a drop or a question.
// Counts, kinds and file extensions only — never a file name or a path.
// ---------------------------------------------------------------------------------------
const logFile = path.join(USERDATA, 'app.log');
const LOG_MAX = 300 * 1024;
let logSize = -1;
function logEvent(event, fields = {}) {
  const kv = Object.entries(fields).filter(([, v]) => v !== undefined && v !== null && v !== '').map(([k, v]) => `${k}=${String(v).replace(/\s+/g, '_')}`).join(' ');
  const line = `[${new Date().toISOString()}] ${event}${kv ? ' ' + kv : ''}\n`;
  try {
    if (logSize < 0) {
      fs.mkdirSync(USERDATA, { recursive: true });
      try { logSize = fs.statSync(logFile).size; } catch { logSize = 0; }
    }
    if (logSize + line.length > LOG_MAX) {
      // keep the newer half
      const old = fs.readFileSync(logFile, 'utf8');
      const cut = old.indexOf('\n', Math.floor(old.length / 2));
      const keep = cut >= 0 ? old.slice(cut + 1) : '';
      fs.writeFileSync(logFile, keep);
      logSize = Buffer.byteLength(keep);
    }
    fs.appendFileSync(logFile, line);
    logSize += Buffer.byteLength(line);
  } catch { /* the log must never get in the way */ }
  if (process.env.MDBF_DEMO) console.log('[log] ' + line.trimEnd());
}
const cleanPaths = (list) => (Array.isArray(list) ? list.filter((p) => typeof p === 'string' && p) : []);
function extSummary(paths) {
  const n = {};
  for (const p of paths) {
    const e = path.extname(p).slice(1).toLowerCase();
    const k = /^[a-z0-9]{1,8}$/.test(e) ? e : (e ? 'other' : 'none');
    n[k] = (n[k] || 0) + 1;
  }
  return Object.entries(n).map(([k, v]) => `${k}:${v}`).join(',');
}

// A page of ours never goes anywhere else: not to a dropped file, not to a link.
function guard(win) {
  win.webContents.on('will-navigate', (e) => e.preventDefault());
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  // a zoom that got into the profile some day would draw the logo off its outline
  win.webContents.on('did-finish-load', () => { try { win.webContents.setZoomLevel(0); win.webContents.setVisualZoomLevelLimits(1, 1); } catch { /* ignore */ } });
}
// The logo and the stage live as long as the app does. They can hold the keyboard (after a
// click on the logo or on a card), and Alt+F4 or Ctrl+W meant for another program must not
// take them away: without the stage every drop would vanish without a word.
function keepOpen(win) {
  win.on('close', (e) => { if (!quitting) e.preventDefault(); });
  // Windows is logging off or shutting down for good ("query-session-end" is only the
  // question and can still be called off): nothing of ours stands in its way
  win.on('session-end', () => { quitting = true; });
}
// A crashed page comes back by itself (a few times), so the logo never stays dead.
function reviveOnCrash(win, name, onCrash) {
  let times = [];                       // three tries in two minutes, then it stays down ...
  win.webContents.on('render-process-gone', (e, d) => {
    logEvent('renderer-gone', { window: name, reason: d && d.reason });
    if (quitting || win.isDestroyed()) return;
    if (onCrash) onCrash();
    const now = Date.now();
    times = times.filter((t) => now - t < 120000).concat(now);
    if (times.length <= 3) setTimeout(() => { if (!win.isDestroyed()) win.webContents.reload(); }, 600);
  });
  // ... until somebody needs it again later: called when the window is about to be used
  win.reviveIfDown = () => {
    if (quitting || win.isDestroyed() || !win.webContents.isCrashed()) return;
    if (times.length && Date.now() - times[times.length - 1] < 120000) return;
    logEvent('renderer-retry', { window: name });
    times = [Date.now()];
    win.webContents.reload();
  };
}

// ---------------------------------------------------------------------------------------
// pet
// ---------------------------------------------------------------------------------------
function petSize() {
  const s = SIZES[settings.size] || 1;
  const w = Math.round(PET_BASE_W * s);
  return { w, h: Math.round(w * PET_ASPECT) };
}

function clampToDisplay(x, y, w, h) {
  const area = screen.getDisplayMatching({ x, y, width: w, height: h }).workArea;
  return {
    x: Math.min(Math.max(x, area.x - w * 0.3), area.x + area.width - w * 0.7),
    y: Math.min(Math.max(y, area.y), area.y + area.height - h * 0.6),
  };
}

function applyPetShape() {
  // Only the logo's silhouette belongs to the window; everywhere else clicks reach the desktop.
  try {
    const mask = JSON.parse(fs.readFileSync(path.join(IMG, 'pet-mask.json'), 'utf8'));
    const { w, h } = petSize();
    const kx = w / mask.grid_w, ky = h / mask.grid_h;
    const rects = mask.runs.map(([x, y, len]) => ({
      x: Math.floor(x * kx), y: Math.floor(y * ky), width: Math.ceil(len * kx) + 1, height: Math.ceil(ky) + 1,
    }));
    pet.setShape(rects);
  } catch (e) { console.error('shape', e.message); }
}

function createPet() {
  const { w, h } = petSize();
  let { x, y } = settings;
  if (PET_AT) { x = Number(PET_AT[1]); y = Number(PET_AT[2]); }
  if (x === null || y === null) {
    const area = screen.getPrimaryDisplay().workArea;
    x = area.x + area.width - w - 60; y = area.y + area.height - h - 50;
  }
  ({ x, y } = clampToDisplay(x, y, w, h));
  pet = new BrowserWindow({
    x: Math.round(x), y: Math.round(y), width: w, height: h,
    frame: false, transparent: true, resizable: false, hasShadow: false, skipTaskbar: true,
    maximizable: false, minimizable: false, fullscreenable: false, show: false,
    type: 'toolbar',                      // keeps it out of Alt+Tab
    alwaysOnTop: settings.alwaysOnTop, icon: appIcon, title: '몽당분필 뚝딱',
    webPreferences: { preload: path.join(__dirname, 'preload.js'), backgroundThrottling: false },
  });
  if (settings.alwaysOnTop) pet.setAlwaysOnTop(true, 'screen-saver');
  guard(pet);
  keepOpen(pet);
  reviveOnCrash(pet, 'pet', () => { petOver = false; restorePetShape('crash'); });
  pet.loadFile(path.join(__dirname, 'pet.html'));
  pet.once('ready-to-show', () => { applyPetShape(); pet.showInactive(); });
  // a (re)loaded logo page learns at once whether a question is waiting
  pet.webContents.on('did-finish-load', () => { if (questions.length) pet.webContents.send('pet:asking', true); });
  pet.on('show', () => syncChooser('pet-show'));
  pet.on('hide', () => syncChooser('pet-hide'));
  pet.on('closed', () => { pet = null; app.quit(); });
}

function resizePet(size) {
  settings.size = size; saveSettings();
  const b = pet.getBounds();
  const { w, h } = petSize();
  pet.setBounds({ x: Math.round(b.x + (b.width - w) / 2), y: Math.round(b.y + b.height - h), width: w, height: h });
  petWide = false;
  applyPetShape();
  placeChooser();
  layoutStage();
}

// The pet is the top of our pile, and the chooser sits on top of the pet. Raising never focuses.
function raisePet() {
  if (pet) pet.moveTop();
  if (chooser && chooserVisible) chooser.moveTop();
}

const MENU_CANCEL = '이 질문 그만두기';      // not plain "그만두기": in a menu that would read like quitting
let drag = null;
ipcMain.on('pet:drag-start', () => {
  const c = screen.getCursorScreenPoint(), b = pet.getBounds();
  drag = { dx: c.x - b.x, dy: c.y - b.y, w: b.width, h: b.height };
});
ipcMain.on('pet:drag-move', () => {
  if (!drag) return;
  const c = screen.getCursorScreenPoint();
  // always pass the size too: on scaled displays setPosition alone lets the window creep bigger
  pet.setBounds({ x: c.x - drag.dx, y: c.y - drag.dy, width: drag.w, height: drag.h });
  placeChooser();
  if (stageVisible) layoutStage();
});
ipcMain.on('pet:drag-end', () => {
  if (!drag) return;
  drag = null;
  const b = pet.getBounds();
  const p = clampToDisplay(b.x, b.y, b.width, b.height);
  pet.setBounds({ x: Math.round(p.x), y: Math.round(p.y), width: b.width, height: b.height });
  if (!PET_AT) { settings.x = Math.round(p.x); settings.y = Math.round(p.y); saveSettings(); }
  reshapePet('moved');             // the outline is in pixels of the display it was made on
  placeChooser();
  if (stageVisible) layoutStage();
});

function buildMenu() {
  // While a question is open it can also be answered right here: a plain menu needs no
  // transparent window, no pictures and no hit-testing, so it works when nothing else does.
  const q = questions[0];
  const answers = q ? [
    { label: captionOf(q), enabled: false },              // what these answers are about
    // (a grid question lists piece counts, all of them the same helper's job: no name in front)
    ...q.choices.filter((c) => !c.disabled).map((c) => ({
      label: q.kind === 'grid' ? `${c.label}${c.key === q.recommended ? ' ★ 추천' : ''}${c.note ? ` (${c.note})` : ''}` : `${KNAME[c.actor] || KNAME.mongi} · ${c.label}`,
      click: () => pickQuestion(q, c.action, 'menu', c.key),
    })),
    { label: MENU_CANCEL, click: () => cancelQuestion(q, 'menu') },
    { type: 'separator' },
  ] : [];
  return Menu.buildFromTemplate([
    ...answers,
    { label: '주소 → QR · 단축주소', click: () => askUrl() },
    { label: '결과 모두 치우기', click: () => toStage('stage:clear') },
    { type: 'separator' },
    { label: '크기', submenu: [['small', '작게'], ['normal', '보통'], ['large', '크게']].map(([k, label]) => ({ label, type: 'radio', checked: settings.size === k, click: () => resizePet(k) })) },
    {
      label: '항상 위에', type: 'checkbox', checked: settings.alwaysOnTop,
      click: (m) => {
        settings.alwaysOnTop = m.checked; saveSettings();
        pet.setAlwaysOnTop(m.checked, 'screen-saver');
        if (chooser) chooser.setAlwaysOnTop(m.checked, 'screen-saver');     // the chooser lives on the pet's level
      },
    },
    { label: '사진·PDF 여러 개는 바로 PDF 하나로', type: 'checkbox', checked: settings.mergeMany !== false, click: (m) => { settings.mergeMany = m.checked; saveSettings(); logEvent('setting', { mergeMany: m.checked }); } },
    { label: '윈도우 시작 때 켜기', type: 'checkbox', checked: startsWithWindows(), click: (m) => setStartWithWindows(m.checked) },
    { type: 'separator' },
    { label: '친구들 인사', click: () => toStage('stage:intro') },
    { label: '잠깐 숨기기 (트레이 아이콘을 누르면 다시 나와요)', click: () => { toStage('stage:clear'); pet.hide(); } },
    { type: 'separator' },
    ...(updater ? updater.menuItems() : []),
    { label: '끝내기', click: () => app.quit() },
  ]);
}
ipcMain.on('pet:menu', () => buildMenu().popup({ window: pet }));

// ---------------------------------------------------------------------------------------
// files held over the logo
// ---------------------------------------------------------------------------------------
// The logo window is cut to the logo's outline, so its corners are holes: a file let go there
// would land on the desktop. While something is dragged over the logo the whole rectangle
// belongs to it. The outline comes back after the drop, or once the mouse is seen outside the
// rectangle, never while a file may still be held over it.
let petOver = false, petWide = false, awayPolls = 0, poll = null;
// development (devtools.js): a stand-in for the mouse position the polls below read, and a
// switch to ignore real mouse moves over the test windows
const dev = { cursor: null, realIdle: true };

function widenPet(reason) {
  if (!pet || petWide) return;
  const b = pet.getBounds();
  try { pet.setShape([{ x: 0, y: 0, width: b.width, height: b.height }]); } catch (e) { console.error('shape', e.message); return; }
  petWide = true; awayPolls = 0;
  logEvent('pet-shape', { shape: 'wide', reason });
}
// set the logo's region again as it is now (after a move to another display, a display change)
function reshapePet(reason) {
  if (!pet) return;
  if (petWide) { petWide = false; widenPet(reason); } else applyPetShape();
}
function restorePetShape(reason) {
  if (!pet || !petWide) return;
  petWide = false; awayPolls = 0;
  applyPetShape();
  logEvent('pet-shape', { shape: 'mask', reason });
}

const inside = (p, r) => p.x >= r.x && p.x < r.x + r.width && p.y >= r.y && p.y < r.y + r.height;
function distance(p, r) {
  const dx = Math.max(r.x - p.x, 0, p.x - (r.x + r.width)), dy = Math.max(r.y - p.y, 0, p.y - (r.y + r.height));
  return Math.hypot(dx, dy);
}
function startPoll() { if (!poll) poll = setInterval(pollCursor, 150); }
function pollCursor() {
  if (!pet || (!petWide && !(hover && !hover.linger))) { clearInterval(poll); poll = null; return; }
  const c = dev.cursor ? dev.cursor() : screen.getCursorScreenPoint();
  const L = pet.getBounds();
  if (petWide) {
    // (files that said "still held" a moment ago are held, wherever the cursor seems to be)
    awayPolls = inside(c, L) || Date.now() - petHeldAt < 700 ? 0 : awayPolls + 1;
    // after a dragleave one look is enough; without one (they do get lost) two looks in a row
    if (awayPolls >= (petOver ? 2 : 1)) {
      const lost = petOver;
      petOver = false;
      if (lost) pet.webContents.send('pet:mood', 'calm');        // nothing told the logo page: put its glow out
      restorePetShape(lost ? 'cursor-away' : 'drag-leave');
    }
  }
  if (hover && !hover.linger) {
    const rects = [L, chooserRect()].filter(Boolean);
    hover.far = Math.min(...rects.map((r) => distance(c, r))) > 48 && Date.now() - lastHeld >= 700 ? hover.far + 1 : 0;
    if (hover.far >= 2) endHover('cursor-away');
  }
}

// a mouse that moves with no button down: nothing is being dragged any more
// (unless a page said "still held" a moment ago, or the spirits have only just come out: the
// browser can make up a mouse move of its own when a window appears under the cursor)
let lastHeld = 0, petHeldAt = 0;
function idleMove(from) {
  if (Date.now() - lastHeld < 700) return;
  if (hover && !hover.linger && Date.now() - hover.since < 500) return;
  if (from === 'pet' && (petWide || petOver)) { petOver = false; restorePetShape('idle-move'); }
  if (hover && !hover.linger) endHover('idle-move-' + from);
}
// files are still being held over the logo (said every 300 ms while they are): whatever went
// wrong before, the logo is wide again and the held files bring the spirits back
function stillHeld(k) {
  lastHeld = Date.now();
  if (!pet || !k) return;
  petHeldAt = lastHeld;
  if (!petOver) { petOver = true; logEvent('pet-held-again', k); }
  widenPet('held');
  if (heldAny(k)) {
    if (hover && !hover.linger) feedHover(k);
    else if (!hover && !questions.length && !hold && chooserUsable()) startHover(k);
  }
  startPoll();
}

ipcMain.on('pet:file-drag', (e, info) => {
  if (!pet || e.sender !== pet.webContents || !info) return;
  const n = (v) => Math.max(0, Math.floor(Number(v)) || 0);
  const k = { count: n(info.count), images: n(info.images), pdfs: n(info.pdfs), others: n(info.others) };
  if (info.over) {
    petOver = true;
    logEvent('pet-drag-enter', k);
    widenPet('drag-enter');
    if (hover && hover.linger) {
      // the spirits were only waiting for a question, and now something is held over the logo
      // again: no timer may take them away under it. They stay out and turn into the ones
      // that fit what is held now (no hiding in between, the window does not even move)
      clearTimeout(hover.linger);
      hover.linger = null; hover.far = 0; hover.since = Date.now();
      if (heldAny(k)) feedHover(k); else endHover('nothing-held');
    } else if (hover) { if (heldAny(k)) feedHover(k); }
    else if (heldAny(k) && !questions.length && !hold && chooserUsable()) startHover(k);   // nothing else on our mind: the spirits come out to be dropped on
    startPoll();
  } else {
    petOver = false;
    logEvent(info.drop ? 'pet-drag-drop' : 'pet-drag-leave');
    if (info.drop) {
      restorePetShape('drop');
      lingerHover('pet-drop');
    }
  }
});
ipcMain.on('pet:idle-move', (e) => { if (pet && e.sender === pet.webContents && dev.realIdle) idleMove('pet'); });
ipcMain.on('pet:held', (e, info) => {
  if (!pet || e.sender !== pet.webContents || !info) return;
  const n = (v) => Math.max(0, Math.floor(Number(v)) || 0);
  stillHeld({ count: n(info.count), images: n(info.images), pdfs: n(info.pdfs), others: n(info.others) });
});

// ---------------------------------------------------------------------------------------
// chooser: the little spirits above the logo
// ---------------------------------------------------------------------------------------
// The main process owns what the chooser shows:
//   hidden  nothing
//   hover   files are held over the logo: spirits to let them go on. Photos only: the seven
//           photo jobs. Anything else (or a mix): the one job that takes any file, 용량 줄이기
//   ask     files were dropped and there is a question: click a spirit. A question of kind
//           "grid" (how many pieces for a 협동화) is a block of text chips, not spirits
// Questions wait in a list (oldest first, the first one is on screen). Nothing is started
// without an answer and no question is thrown away: it stays until a spirit, a menu item or
// the x answers it. If the chooser cannot show a question, the stage asks in a bubble.
//
// Geometry: spirits stand in rows of at most CH.cols (seven = 4 + 3, a short last row is
// centred), chips in rows of CH.chipCols. The picture (caption + cells) is the "box"; in ask
// mode the window is the box, during a hover the window always has the size of the biggest
// hover picture and the box lies in it on the logo's side (so the window neither moves nor
// changes size when the held files turn out to be of another kind; its shape is cut to the box).
const CH = { zone: { w: 84, h: 128 }, pad: 8, captionH: 28, cols: 4, chip: { w: 112, h: 42 }, chipCols: 3, minW: 236 };
// every actor id a choice may name (the pictures are app/characters/sprites.js): dangi 당이 is
// the pink one, buni 분이 the blue one; rope is 필이 on a spring, pencil 당이 with a paint brush,
// grad all four around a painting
const KNAME = { mongi: '몽이', dangi: '당이', buni: '분이', pili: '필이', rope: '필이', pencil: '당이', grad: '다 같이' };
// what can be done with photos, in the order the spirits stand in; the labels mirror
// backend/ttukttak/config.py ACTIONS. These actions are also every "intent" a drop may carry.
const PHOTO_CHOICES = [
  { action: 'cutout', label: '누끼 따기', actor: 'pili' },
  { action: 'upscale', label: '해상도 키우기', actor: 'buni' },
  { action: 'face_blur', label: '얼굴 블러', actor: 'dangi' },
  { action: 'images_to_pdf', label: 'PDF로 모으기', actor: 'mongi' },
  { action: 'diet', label: '용량 줄이기', actor: 'rope' },
  { action: 'coloring', label: '컬러링 도안', actor: 'pencil' },
  { action: 'mural', label: '협동화', actor: 'grad' },
];
const PHOTO_LABEL = Object.fromEntries(PHOTO_CHOICES.map((c) => [c.action, c.label]));
const INTENTS = new Set(PHOTO_CHOICES.map((c) => c.action));
// held files that are not (only) photos: the one job that takes documents as well
const ANY_CHOICES = PHOTO_CHOICES.filter((c) => c.action === 'diet');
const ONE_IMAGE_PDF_LABEL = 'PDF로 만들기';          // nothing to gather with a single picture
const HOVER_CAPTION = '친구에게 놓으면 바로 그 일을 해요';
const HOVER_ANY_CAPTION = '여기 놓으면 용량을 줄여 볼게요';     // short (one spirit, a narrow box) and no promise: not every file can be made smaller
const GRID_CAPTION = '몇 조각으로 나눌까요?';
const MAX_GRIDS = 9;
const ACK_MS = 1200, LINGER_MS = 2500, CHEER_MS = 450;

let chooser = null, chooserReady = false, chooserVisible = false;
let chooserCrashes = [];           // when its page died lately
let stateSeq = 0;                  // id of the last state sent to the page
let shownSig = '';                 // what the page was last told to show
let hideId = 0, hideTimer = null;  // a hide that waits for the page to clear its picture
let noAcks = 0;
let hover = null;                  // { kind: 'photos' | 'any', images, far, linger, since } while files are held over the logo
let shown = null;                  // geometry of what the page was last told to show: { n, layout, cols, rows, cell, box: {w, h}, win: {w, h}, off: {x, y}, where }
const questions = [];
let qSeq = 0;
let hold = null;                   // timer: the picked spirit cheers before the picture changes
let askingSent = false;

const fromChooser = (e) => !!chooser && !chooser.isDestroyed() && e.sender === chooser.webContents;
const chooserUsable = () => !!chooser && !chooser.isDestroyed() && chooserReady && !!pet && pet.isVisible();

function createChooser() {
  if (chooser) return;
  const win = new BrowserWindow({
    width: CH.pad * 2 + CH.cols * CH.zone.w, height: CH.captionH + CH.zone.h + CH.pad,
    frame: false, transparent: true, resizable: false, hasShadow: false, skipTaskbar: true,
    maximizable: false, minimizable: false, fullscreenable: false, show: false,
    focusable: false,                     // a click on a spirit never takes the keyboard away
    type: 'toolbar', alwaysOnTop: settings.alwaysOnTop, title: '몽당분필 고르기',
    webPreferences: { preload: path.join(__dirname, 'preload.js'), backgroundThrottling: false },
  });
  chooser = win; chooserReady = false; chooserVisible = false; shownSig = '';
  if (settings.alwaysOnTop) win.setAlwaysOnTop(true, 'screen-saver');
  guard(win);
  win.webContents.on('render-process-gone', (e, d) => chooserGone(win, (d && d.reason) || 'gone'));
  win.on('closed', () => chooserGone(win, 'closed'));
  win.loadFile(path.join(__dirname, 'chooser.html'));
}

// The chooser died (or stopped answering): every open question goes to the stage, which asks
// in a bubble as it always did. A new chooser is made for the next question.
function chooserGone(win, reason) {
  if (chooser !== win) return;
  chooser = null; chooserReady = false; chooserVisible = false; shownSig = ''; shown = null;
  noAcks = 0;                          // the next chooser starts with a clean record
  clearTimeout(hideTimer); hideId = 0;
  clearTimeout(hold); hold = null;
  if (hover) { clearTimeout(hover.linger); hover = null; }
  if (quitting) return;
  logEvent('renderer-gone', { window: 'chooser', reason });
  try { if (!win.isDestroyed()) win.destroy(); } catch { /* already gone */ }
  for (const q of questions.slice()) failQuestion(q, reason === 'no-ack' ? 'no-ack' : 'crash');
  const now = Date.now();
  chooserCrashes = chooserCrashes.filter((t) => now - t < 120000).concat(now);
  if (chooserCrashes.length <= 3 && !quitting) setTimeout(createChooser, 800);     // else the bubble does the asking until the app is started again
}

// The picture of n choices: rows of spirits, or rows of chips.
function boxOf(layout, n) {
  const chips = layout === 'chips';
  const cell = chips ? CH.chip : CH.zone, cols = chips ? CH.chipCols : CH.cols;
  const rows = Math.max(1, Math.ceil(n / cols));
  // (a single spirit alone would be narrower than its caption)
  const w = Math.max(CH.pad * 2 + Math.min(n, cols) * cell.w, n === 1 ? CH.minW : 0);
  return { layout: chips ? 'chips' : 'zones', n, cols, rows, cell, box: { w, h: CH.captionH + rows * cell.h + CH.pad } };
}
// Where a window of cw x ch goes: above the logo, else below it, else (two rows on a low
// screen with the logo in the middle) beside it. Always inside the work area.
function chooserBounds(cw, ch) {
  const L = pet.getBounds();
  const W = screen.getDisplayMatching(L).workArea;
  const fitX = (x) => Math.min(Math.max(Math.round(x), W.x + 4), W.x + W.width - cw - 4);
  const fitY = (y) => Math.min(Math.max(Math.round(y), W.y + 4), W.y + W.height - ch - 4);
  const mid = L.x + L.width / 2 - cw / 2;
  // 10 px over the logo window: no gap for a file to fall through
  if (L.y - ch + 10 >= W.y + 4) return { x: fitX(mid), y: L.y - ch + 10, width: cw, height: ch, where: 'above' };
  if (L.y + L.height - 10 + ch <= W.y + W.height - 4) return { x: fitX(mid), y: L.y + L.height - 10, width: cw, height: ch, where: 'below' };
  const roomy = L.x + L.width / 2 < W.x + W.width / 2;         // the logo is in the left half: the stage plays on its right (layoutStage)
  const fitsR = L.x + L.width - 10 + cw <= W.x + W.width - 4, fitsL = L.x - cw + 10 >= W.x + 4;
  const right = roomy ? !fitsL : fitsR;                        // away from the show (cards, helpers) when the box fits there, else on its side
  return { x: fitX(right ? L.x + L.width - 10 : L.x - cw + 10), y: fitY(L.y + L.height / 2 - ch / 2), width: cw, height: ch, where: right ? 'right' : 'left' };
}
// The whole geometry of a state: the window, and where the box lies in it.
function chooserGeo(mode, layout, n) {
  const g = boxOf(layout, n);
  const big = mode === 'hover' ? boxOf('zones', PHOTO_CHOICES.length).box : g.box;
  const win = { w: Math.max(g.box.w, big.w), h: Math.max(g.box.h, big.h) };
  const b = chooserBounds(win.w, win.h);
  // a box smaller than its window keeps to the logo's side
  const off = { x: b.where === 'right' ? 0 : b.where === 'left' ? win.w - g.box.w : Math.round((win.w - g.box.w) / 2), y: b.where === 'above' ? win.h - g.box.h : b.where === 'below' ? 0 : Math.round((win.h - g.box.h) / 2) };
  return { ...g, mode, win, off, where: b.where, bounds: { x: b.x, y: b.y, width: b.width, height: b.height } };
}
// cell i of a geometry in the chooser window's own pixels
function cellRect(g, i) {
  const r = Math.floor(i / g.cols), inRow = r < g.rows - 1 ? g.cols : g.n - g.cols * (g.rows - 1);
  return { x: g.off.x + Math.round((g.box.w - inRow * g.cell.w) / 2) + (i - r * g.cols) * g.cell.w, y: g.off.y + CH.captionH + r * g.cell.h, width: g.cell.w, height: g.cell.h };
}
// only the box takes the mouse and held files; the rest of a bigger window is a hole
function shapeChooser(g) {
  const whole = g.box.w >= g.win.w && g.box.h >= g.win.h;
  try { chooser.setShape(whole ? [] : [{ x: g.off.x, y: g.off.y, width: g.box.w, height: g.box.h }]); } catch (e) { console.error('shape', e.message); }
}
// the box on the screen (null while nothing is shown)
function chooserRect() {
  if (!chooser || !chooserVisible || !shown) return null;
  const b = chooser.getBounds();
  return { x: b.x + shown.off.x, y: b.y + shown.off.y, width: shown.box.w, height: shown.box.h };
}
// follow the logo (it was moved or resized)
function placeChooser() {
  if (!chooser || !chooserVisible || !pet || !shown) return;
  const g = chooserGeo(shown.mode, shown.layout, shown.n);
  chooser.setBounds(g.bounds);
  if (g.off.x !== shown.off.x || g.off.y !== shown.off.y) { shownSig = ''; syncChooser('moved'); }      // the box changes sides inside its window: the page must hear it
  else { shown.where = g.where; shapeChooser(g); }
}

// (two spirits make a narrow window: the short form fits its caption pill)
function captionOf(q) {
  const n = q.files.length;
  if (q.kind === 'grid') return n > 1 ? `사진 ${n}장 · ${GRID_CAPTION}` : GRID_CAPTION;
  return `${q.kind === 'image' ? `사진 ${n}장` : `PDF ${n}개`} · ${q.choices.length < 3 ? '누가 할까요?' : '누구한테 맡길까요?'}`;
}
const heldAny = (k) => k.images + k.pdfs + k.others > 0;
const heldKind = (k) => (k.images > 0 && !k.pdfs && !k.others ? 'photos' : 'any');
function hoverChoices(h) {
  const list = h.kind === 'photos' ? PHOTO_CHOICES : ANY_CHOICES;
  return list.map((c) => ({ ...c, label: c.action === 'images_to_pdf' && h.images === 1 ? ONE_IMAGE_PDF_LABEL : c.label, note: '', disabled: false, recommended: false, drop: true }));
}
function desiredState() {
  if (!chooserUsable()) return null;
  if (hover) return { mode: 'hover', layout: 'zones', caption: hover.kind === 'photos' ? HOVER_CAPTION : HOVER_ANY_CAPTION, cancelable: false, choices: hoverChoices(hover), q: null };
  const q = questions[0];
  if (!q) return null;
  if (q.kind === 'grid') {
    return {
      mode: 'ask', layout: 'chips', caption: captionOf(q), cancelable: true, q,
      choices: q.choices.map((c) => ({ action: c.action, key: c.key, label: c.label, actor: c.actor, note: c.note || '', disabled: false, warn: !!c.warn, recommended: c.key === q.recommended, drop: false })),
    };
  }
  return {
    mode: 'ask', layout: 'zones', caption: captionOf(q), cancelable: true, q,
    // files may be let go on a spirit of a photo question too: that spirit's job is their "intent"
    choices: q.choices.map((c) => ({ action: c.action, label: c.label, actor: c.actor, note: c.note || '', disabled: !!c.disabled, recommended: !c.disabled && c.action === q.recommended, drop: q.kind === 'image' && INTENTS.has(c.action) })),
  };
}

function finishHide(why) {
  clearTimeout(hideTimer); hideTimer = null; hideId = 0;
  if (chooser && !chooser.isDestroyed() && chooserVisible) { chooserVisible = false; chooser.hide(); logEvent('chooser-hidden', { why }); }
  if (stageVisible) layoutStage();
}

// Bring the chooser in line with what should be on screen now. Called after every change.
function syncChooser(reason) {
  if (hold) return;
  const want = desiredState();
  const g = want && pet ? chooserGeo(want.mode, want.layout, want.choices.length) : null;
  const sig = g ? JSON.stringify([want.mode, want.layout, want.caption, want.choices, want.q ? want.q.qid : 0, g.off]) : '';
  if (sig === shownSig) return;
  shownSig = sig;
  if (!chooser || chooser.isDestroyed()) return;
  const id = ++stateSeq;
  if (!g) {
    shown = null;
    if (!chooserVisible) return;
    logEvent('chooser-state', { mode: 'hidden', id, reason });
    // the page wipes its picture first, so the next question never starts with the old one
    if (chooserReady) {
      chooser.webContents.send('chooser:state', { mode: 'hidden', id, qid: 0, caption: '', cancelable: false, choices: [], zone: CH.zone, pad: CH.pad, captionH: CH.captionH });
      hideId = id;
      clearTimeout(hideTimer);
      hideTimer = setTimeout(() => finishHide('timer'), 200);
    } else finishHide('not-ready');
    return;
  }
  clearTimeout(hideTimer); hideTimer = null; hideId = 0;
  const b = g.bounds;
  const was = chooserVisible ? chooser.getBounds() : null;
  shown = { mode: g.mode, n: g.n, layout: g.layout, cols: g.cols, rows: g.rows, cell: g.cell, box: g.box, win: g.win, off: g.off, where: g.where };
  // (a window that stays where it is, as between two kinds of held files, is not touched at all)
  if (!was || was.x !== b.x || was.y !== b.y || was.width !== b.width || was.height !== b.height) chooser.setBounds(b);
  shapeChooser(g);
  // qid tells the page which question this is: two questions in a row can look exactly alike
  chooser.webContents.send('chooser:state', {
    mode: want.mode, id, qid: want.q ? want.q.qid : 0, caption: want.caption, cancelable: want.cancelable, choices: want.choices,
    layout: g.layout, cols: g.cols, cell: g.cell, box: { x: g.off.x, y: g.off.y, w: g.box.w, h: g.box.h },
    zone: CH.zone, pad: CH.pad, captionH: CH.captionH,
  });
  if (!chooserVisible) {
    chooserVisible = true;
    chooser.showInactive();
    chooser.moveTop();                  // above the pet, which is above the stage
  }
  logEvent('chooser-state', { mode: want.mode, id, n: g.n, layout: g.layout, rows: g.rows, kind: want.q ? want.q.kind : hover && hover.kind, files: want.q ? want.q.files.length : undefined, reason, x: b.x, y: b.y, w: b.width, h: b.height, where: g.where, moved: !was ? undefined : was.x !== b.x || was.y !== b.y || was.width !== b.width || was.height !== b.height });
  if (stageVisible) layoutStage();
  if (want.q) {
    want.q.stateIds.add(id);
    if (!want.q.shown) {
      // the page must say "painted" soon, or the stage asks instead
      const q = want.q;
      q.sentAt = Date.now();
      clearTimeout(q.ackTimer);
      q.ackTimer = setTimeout(() => { if (!q.shown && questions.includes(q)) { const dead = ++noAcks >= 2; failQuestion(q, 'no-ack'); if (dead && chooser) chooserGone(chooser, 'no-ack'); } }, ACK_MS);
    }
  }
}

function syncAsking() {
  const on = questions.length > 0;
  if (on === askingSent) return;
  askingSent = on;
  if (pet) pet.webContents.send('pet:asking', on);          // the logo pulses gold while a question waits
}

function startHover(k) {
  hover = { kind: heldKind(k), images: k.images, far: 0, linger: null, since: Date.now() };
  logEvent('hover-start', { kind: hover.kind, images: k.images, count: k.images + k.pdfs + k.others });
  syncChooser('hover');
}
// what is held changed (another drag came in while the spirits were still out): the spirits
// follow, without going away in between
function feedHover(k) {
  const kind = heldKind(k);
  if (hover.kind === kind && hover.images === k.images) { syncChooser('hover'); return; }
  if (hover.kind !== kind) logEvent('hover-kind', { kind, images: k.images, count: k.images + k.pdfs + k.others });
  hover.kind = kind; hover.images = k.images;
  syncChooser('hover');
}
function endHover(reason) {
  if (!hover) return;
  clearTimeout(hover.linger);
  hover = null;
  logEvent('hover-end', { reason });
  syncChooser(reason);
}
// The files were let go on the logo: a question is probably on its way, so the spirits stay a
// moment instead of blinking away and back. (Nothing is held any more, so a timer may end it.)
function lingerHover(reason) {
  if (!hover || hover.linger) return;
  hover.linger = setTimeout(() => endHover('no-question-came'), LINGER_MS);
  logEvent('hover-linger', { reason });
}

// --- questions ---------------------------------------------------------------------------
const fileKey = (f) => { const p = path.resolve(f); return process.platform === 'win32' ? p.toLowerCase() : p; };
const publicQuestion = (q) => ({
  kind: q.kind, files: q.files.slice(), label: q.label, grids: q.grids,
  question: q.kind === 'image' ? `사진 ${q.files.length}장으로 뭘 해드릴까요?` : q.kind === 'grid' ? captionOf(q) : q.question,
  choices: q.choices.map((c) => ({ ...c })), recommended: q.recommended,
});

// the grids a planner sends along with a photo question (for its 협동화 choice): passed on to
// the stage untouched apart from their types
const pieces = (v) => (Number.isInteger(Number(v)) && Number(v) >= 1 && Number(v) <= 20 ? Number(v) : 0);
function cleanGrids(list) {
  const out = (Array.isArray(list) ? list : []).filter((g) => g && pieces(g.cols) && pieces(g.rows)).slice(0, MAX_GRIDS)
    .map((g) => ({ key: String(g.key || `${pieces(g.cols)}x${pieces(g.rows)}`), cols: pieces(g.cols), rows: pieces(g.rows), label: String(g.label || `${pieces(g.cols)}×${pieces(g.rows)}`), note: g.note ? String(g.note) : '', warn: !!g.warn, recommended: !!g.recommended }));
  return out.length ? out : null;
}

function cleanQuestion(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const files = cleanPaths(raw.files);
  const kind = raw.kind === 'pdf' ? 'pdf' : raw.kind === 'grid' ? 'grid' : 'image';
  const grid = kind === 'grid';
  // (the most a planner sends: seven photo jobs, nine grids)
  const choices = (Array.isArray(raw.choices) ? raw.choices : []).filter((c) => c && typeof c.action === 'string' && c.action).slice(0, grid ? MAX_GRIDS : 8).map((c) => {
    const o = { action: c.action, label: String(c.label || c.action), actor: KNAME[c.actor] ? c.actor : 'mongi' };
    if (c.note) o.note = String(c.note);
    if (c.disabled && !grid) o.disabled = true;
    if (grid) {
      // every choice of a grid question is the same job; what tells them apart is the key,
      // and what the job needs to know comes back as options
      const cols = pieces(c.options && c.options.cols), rows = pieces(c.options && c.options.rows);
      if (!cols || !rows) return null;
      o.key = String(c.key || `${cols}x${rows}`);
      o.options = { cols, rows };
      if (c.warn) o.warn = true;
    }
    return o;
  }).filter(Boolean);
  if (!files.length || !choices.length) return null;
  if (grid) {
    const recommended = choices.some((c) => c.key === raw.recommended) ? String(raw.recommended) : null;
    return { kind, files, question: String(raw.question || ''), label: String(raw.label || ''), choices, recommended, grids: null, bigKeys: new Set(), upNote: '' };
  }
  const recommended = choices.some((c) => c.action === raw.recommended && !c.disabled) ? raw.recommended : null;
  // the photos 분이 cannot enlarge (the planner lists them); without a list: all of them when
  // the choice comes disabled
  const up = choices.find((c) => c.action === 'upscale');
  const big = Array.isArray(raw.too_big) ? cleanPaths(raw.too_big) : (up && up.disabled ? files : []);
  // what the planner says about 분이 apart from sizes ("photos come out like drawings")
  const upNote = up && !up.disabled && !big.length && up.note ? up.note : '';
  return { kind, files, question: String(raw.question || ''), label: '', choices, recommended, grids: kind === 'image' ? cleanGrids(raw.grids) : null, bigKeys: new Set(big.map(fileKey)), upNote };
}

// 분이's choice follows the photos that are in the question right now
function fitUpscale(q) {
  if (q.kind !== 'image') return;
  const n = q.files.length, big = q.files.filter((f) => q.bigKeys.has(fileKey(f))).length;
  q.choices = q.choices.map((c) => {
    if (c.action !== 'upscale') return c;
    const o = { action: c.action, label: c.label, actor: c.actor };
    if (big >= n) { o.disabled = true; o.note = '이미 큰 사진이라 못 키워요'; }
    else if (big > 0) o.note = `큰 사진 ${big}장은 못 키워요`;
    else if (q.upNote) o.note = q.upNote;
    return o;
  });
  if (q.recommended && !q.choices.some((c) => c.action === q.recommended && !c.disabled)) q.recommended = null;
}

// A second drop of photos joins the pile that is already being asked about.
function mergeInto(open, q) {
  const seen = new Set(open.files.map(fileKey));
  let added = 0;
  for (const f of q.files) if (!seen.has(fileKey(f))) { seen.add(fileKey(f)); open.files.push(f); added++; }
  if (!added) return 0;
  for (const k of q.bigKeys) open.bigKeys.add(k);
  if (!open.upNote) open.upNote = q.upNote;
  const n = open.files.length;
  open.choices = open.choices.map((c) => {
    const o = { ...c };
    const twin = q.choices.find((x) => x.action === c.action);
    if (c.action === 'images_to_pdf' && n > 1) o.label = PHOTO_LABEL.images_to_pdf;
    if (c.action !== 'upscale') {
      if (c.disabled && twin && !twin.disabled) delete o.disabled;
      if (!o.note && twin && twin.note) o.note = twin.note;
    }
    return o;
  });
  if (!open.recommended) open.recommended = q.recommended;
  // (open.grids stays as it is: the grids go by the first photo of the pile, never by a later one)
  fitUpscale(open);
  return added;
}

function closeQuestion(q) {
  const i = questions.indexOf(q);
  if (i >= 0) questions.splice(i, 1);
  clearTimeout(q.ackTimer);
  for (const r of q.waiters.splice(0)) r({ ok: true });
}

// the chooser could not show it: hand the question back to the stage
function failQuestion(q, reason) {
  const i = questions.indexOf(q);
  if (i < 0) return;
  questions.splice(i, 1);
  clearTimeout(q.ackTimer);
  logEvent('ask-fallback', { reason, kind: q.kind, files: q.files.length });
  // The whole question goes back in one piece (it may hold files of several drops, and only
  // the last of them may still be waiting for our answer): asks that wait are told it is
  // taken care of, and the stage asks about everything in one bubble.
  for (const r of q.waiters.splice(0)) r({ ok: true });
  toStage('chooser:fallback', publicQuestion(q));
  syncAsking();
  syncChooser(reason);
}

// key: which choice of a grid question (they all share one action)
function pickQuestion(q, action, via, key) {
  if (!questions.includes(q)) return false;
  const grid = q.kind === 'grid';
  const c = q.choices.find((x) => !x.disabled && (grid ? x.key === key : x.action === action));
  if (!c) return false;
  const onScreen = q === questions[0] && chooserVisible && q.shown;
  closeQuestion(q);
  logEvent('pick', { via, action: c.action, key: c.key, kind: q.kind, files: q.files.length });
  // a grid answer: the job keeps its own name ("협동화"), the answer travels as options
  const picked = { files: q.files.slice(), action: c.action, label: grid ? (q.label || c.label) : c.label, actor: c.actor };
  if (c.options) picked.options = { ...c.options };
  if (!grid && q.grids && c.action === 'mural') picked.grids = q.grids;      // what the stage asks next
  toStage('chooser:picked', picked);
  syncAsking();
  if (via === 'click' && onScreen) {
    clearTimeout(hold);
    hold = setTimeout(() => { hold = null; syncChooser('picked'); }, CHEER_MS);       // the spirit jumps for joy first
  } else syncChooser('picked');
  return true;
}

function cancelQuestion(q, via) {
  if (!questions.includes(q)) return false;
  closeQuestion(q);
  logEvent('cancel', { via, kind: q.kind, files: q.files.length });
  syncAsking();
  syncChooser('cancel');
  return true;
}

// Photos let go on a spirit get that job at once. If the open photo question was (also) about
// them, that is its answer for them: they leave the pile, and an empty pile is no question.
// Returns true when the question changed (the caller brings the chooser up to date).
function answeredByDrop(paths) {
  const q = questions.find((x) => x.kind === 'image');
  if (!q) return false;
  const gone = new Set(paths.map(fileKey));
  const left = q.files.filter((f) => !gone.has(fileKey(f)));
  if (left.length === q.files.length) return false;
  logEvent('answered-by-drop', { files: q.files.length - left.length, left: left.length });
  if (!left.length) { closeQuestion(q); syncAsking(); return true; }
  if (fileKey(left[0]) !== fileKey(q.files[0])) q.grids = null;      // the grids were judged by the first photo, and it is gone: the plain nine are offered
  q.files = left;
  if (left.length === 1) q.choices = q.choices.map((c) => (c.action === 'images_to_pdf' ? { ...c, label: ONE_IMAGE_PDF_LABEL } : c));
  fitUpscale(q);
  return true;
}

ipcMain.handle('chooser:ask', (e, raw) => {
  const q = stage && e.sender === stage.webContents ? cleanQuestion(raw) : null;
  if (!q) return { ok: false };
  if (!chooserUsable()) {
    logEvent('ask-fallback', { reason: !chooser ? 'no-chooser' : !chooserReady ? 'not-ready' : 'logo-hidden', kind: q.kind, files: q.files.length });
    if (!chooser && chooserCrashes.length <= 3) createChooser();
    return { ok: false };
  }
  // the files of this question were let go on the logo: the spirits that waited for it turn into the question
  if (hover && hover.linger) { clearTimeout(hover.linger); hover = null; logEvent('hover-end', { reason: 'question' }); }
  // photos join the open photo question; a PDF or grid question about exactly the same files
  // is the one that is already open (the same PDF dropped again must not be asked about twice)
  const sameFiles = (x) => x.files.length === q.files.length && q.files.every((f) => x.files.some((g) => fileKey(g) === fileKey(f)));
  let item = q.kind === 'image' ? questions.find((x) => x.kind === 'image') : questions.find((x) => x.kind === q.kind && sameFiles(x));
  if (item) {
    const added = q.kind === 'image' ? mergeInto(item, q) : 0;
    logEvent('ask', { kind: q.kind, files: q.files.length, merged: added, total: item.files.length });
  } else {
    item = { ...q, qid: ++qSeq, stateIds: new Set(), shown: false, waiters: [], ackTimer: null, sentAt: 0 };
    fitUpscale(item);
    // a grid question is the follow-up of what the teacher just did: it is asked next, and the
    // question it steps in front of comes back after it
    if (q.kind === 'grid') {
      const top = questions[0];
      if (top && !top.shown) clearTimeout(top.ackTimer);       // not painted yet: its ack timer starts again when it is sent again
      questions.unshift(item);
    } else questions.push(item);
    logEvent('ask', { kind: q.kind, files: q.files.length, recommended: q.recommended, waiting: questions.length - 1 });
  }
  syncAsking();
  syncChooser('ask');
  // on screen right now: the answer is "ok" once the page says it is painted. Waiting behind
  // another question or a held drag: it is ours now, and the stage is told if that ever fails.
  if (item.shown || !item.stateIds.size) return { ok: true };
  return new Promise((resolve) => item.waiters.push(resolve));
});

ipcMain.on('chooser:ready', (e) => {
  if (!fromChooser(e)) return;
  chooserReady = true;
  logEvent('chooser-ready');
  syncChooser('ready');
});
ipcMain.on('chooser:shown', (e, id) => {
  if (!fromChooser(e)) return;
  if (id === hideId) { finishHide('painted'); return; }
  const q = questions.find((x) => x.stateIds.has(id));
  if (!q || q.shown) return;
  q.shown = true; noAcks = 0;
  clearTimeout(q.ackTimer);
  logEvent('ask-shown', { id, ms: Date.now() - q.sentAt });
  for (const r of q.waiters.splice(0)) r({ ok: true });
});
ipcMain.on('chooser:pick', (e, p) => {
  if (!fromChooser(e) || !p) return;
  // a click that arrives for a question already closed (a second click, a slow message) is nothing
  const q = questions.find((x) => x.stateIds.has(p.id));
  if (!q || q !== questions[0] || hover || !pickQuestion(q, String(p.action), 'click', p.key === undefined || p.key === null ? undefined : String(p.key))) logEvent('pick-ignored', { id: p.id });
});
ipcMain.on('chooser:cancel', (e, p) => {
  if (!fromChooser(e) || !p) return;
  const q = questions.find((x) => x.stateIds.has(p.id));
  if (q && q === questions[0]) cancelQuestion(q, 'click');
});
ipcMain.on('chooser:drop', (e, p) => {
  if (!fromChooser(e) || !p) return;
  const paths = cleanPaths(p.paths);
  // only a job that can be an "intent" is taken from the page (the seven photo jobs; 용량
  // 줄이기 among them also takes documents). A grid question is never answered by a drop.
  const action = INTENTS.has(p.action) ? p.action : null;
  logEvent('chooser-drop', { action: action || 'none', count: paths.length, ext: extSummary(paths), mode: hover ? 'hover' : questions.length ? 'ask' : 'hidden' });
  if (!paths.length) { lastHeld = 0; if (hover && !hover.linger) endHover('drop-without-files'); return; }
  // on a spirit: that job, no question (협동화 still asks for its grid). Beside the spirits: like a drop on the logo.
  toStage('stage:files', action ? { paths, intent: action } : paths);
  if (action && answeredByDrop(paths) && !hover) {
    clearTimeout(hold);
    hold = setTimeout(() => { hold = null; syncChooser('answered-by-drop'); }, CHEER_MS);     // the spirit cheers first
  }
  if (!hover) return;
  if (!action) { lingerHover('chooser-drop'); return; }
  clearTimeout(hover.linger);
  hover = null;
  logEvent('hover-end', { reason: 'drop-on-spirit' });
  clearTimeout(hold);
  hold = setTimeout(() => { hold = null; syncChooser('dropped'); }, CHEER_MS);
});
ipcMain.on('chooser:idle-move', (e) => { if (fromChooser(e) && dev.realIdle) idleMove('chooser'); });
ipcMain.on('chooser:held', (e) => { if (fromChooser(e)) lastHeld = Date.now(); });

// ---------------------------------------------------------------------------------------
// stage
// ---------------------------------------------------------------------------------------
function createStage() {
  stage = new BrowserWindow({
    width: STAGE.w, height: STAGE.h, frame: false, transparent: true, resizable: false, hasShadow: false,
    skipTaskbar: true, show: false, focusable: true, alwaysOnTop: true, maximizable: false, minimizable: false, type: 'toolbar',
    fullscreenable: false, title: '몽당분필 무대',
    webPreferences: { preload: path.join(__dirname, 'preload.js'), backgroundThrottling: false },
  });
  stage.setAlwaysOnTop(true, 'screen-saver');
  stage.setIgnoreMouseEvents(true, { forward: true });
  guard(stage);
  keepOpen(stage);
  // a crashed stage has forgotten everything: back to "not ready" (messages wait in the queue
  // until the reloaded page reports in), hidden and click-through
  reviveOnCrash(stage, 'stage', () => {
    stageReady = false; stageVisible = false;
    stage.setIgnoreMouseEvents(true, { forward: true });
    stage.hide();
  });
  stage.loadFile(path.join(__dirname, 'stage.html'), process.env.MDBF_DEMO ? { search: 'demo=1' } : undefined);
  stage.on('closed', () => { stage = null; stageReady = false; stageVisible = false; });
  // typing in the URL box raises the stage; afterwards the pet must be the top drop target again
  stage.on('blur', () => { if (pet && pet.isVisible()) raisePet(); });
}

function layoutStage() {
  if (!stage || !pet) return;
  const pb = pet.getBounds();
  const area = screen.getDisplayMatching(pb).workArea;
  const side = (pb.x + pb.width / 2 - area.x) < area.width / 2 ? 'right' : 'left';   // where the show happens
  let sx = side === 'right' ? pb.x - 24 : pb.x + pb.width + 24 - STAGE.w;
  let sy = pb.y + pb.height - STAGE.h + 40;                                          // pet sits near the stage floor
  sx = Math.min(Math.max(sx, area.x), area.x + area.width - STAGE.w);
  sy = Math.min(Math.max(sy, area.y), area.y + area.height - STAGE.h);
  stage.setBounds({ x: Math.round(sx), y: Math.round(sy), width: STAGE.w, height: STAGE.h });
  // where the chooser covers the stage (it lies on top), so speech bubbles can step aside
  const cb = chooserRect();
  stage.webContents.send('stage:layout', {
    side, pet: { x: pb.x - Math.round(sx), y: pb.y - Math.round(sy), w: pb.width, h: pb.height }, size: STAGE,
    chooser: cb ? { x: cb.x - Math.round(sx), y: cb.y - Math.round(sy), w: cb.width, h: cb.height } : null,
  });
}

function showStage() {
  if (!stage) return;
  layoutStage();
  if (!stageVisible) {
    stageVisible = true;
    stage.showInactive();
    raisePet();
  }
}

function toStage(channel, payload) {
  if (!stage) { if (quitting) return; createStage(); }       // lost somehow: a new one, the message waits for it
  if (stage.reviveIfDown) stage.reviveIfDown();
  if (channel !== 'stage:update') touch();
  if (!stageReady) { stageQueue.push([channel, payload]); return; }
  showStage();
  lastToStage = Date.now();
  stage.webContents.send(channel, payload);
}

ipcMain.on('stage:ready', (e) => {
  if (!stage || e.sender !== stage.webContents) return;
  stageReady = true;
  if (updater) updater.appReady();        // a new version that got this far is up
  // a page that has just loaded shows nothing and takes no mouse, whatever was there before
  stage.setIgnoreMouseEvents(true, { forward: true });
  if (stageVisible && !stageQueue.length) { stageVisible = false; stage.hide(); }
  for (const [c, p] of stageQueue.splice(0)) toStage(c, p);
});
ipcMain.on('stage:ignore', (e, ignore) => {
  if (process.env.MDBF_DEMO) console.log('[stage:ignore]', ignore);
  if (stage) stage.setIgnoreMouseEvents(ignore, { forward: true });
});
ipcMain.on('stage:focus', () => {
  if (!stage) return;
  stage.setIgnoreMouseEvents(false);
  stage.focus();
  if (chooser && chooserVisible) chooser.moveTop();          // an open question stays reachable above the stage
});
ipcMain.on('stage:idle', () => {
  if (!stage || !stageVisible) return;
  // "nothing left to show" may cross a message that is just bringing new work: then the
  // stage stays (it says idle again when that work is done)
  if (Date.now() - lastToStage < 250) return;
  stageVisible = false;
  stage.setIgnoreMouseEvents(true, { forward: true });
  stage.hide();
});
ipcMain.on('pet:mood', (e, mood) => { if (pet) pet.webContents.send('pet:mood', mood); });

// ---------------------------------------------------------------------------------------
// what the pet receives
// ---------------------------------------------------------------------------------------
function looksLikeUrl(text) {
  const t = String(text || '').trim();
  if (!t || /\s/.test(t) || t.length > 2000) return null;
  const withScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(t) ? t : (/^[\w-]+(\.[\w-]+)+([/:?#].*)?$/.test(t) ? 'https://' + t : null);
  if (!withScheme) return null;
  try { const u = new URL(withScheme); return /^https?:$/.test(u.protocol) ? u.href : null; } catch { return null; }
}

function askUrl() {
  const clip = clipboard.readText();
  toStage('stage:ask-url', { clipboardUrl: looksLikeUrl(clip) });
}

// files let go on the logo (or on a solid part of the stage, which passes them on)
ipcMain.on('pet:drop-files', (e, paths) => {
  const list = cleanPaths(paths);
  if (!list.length) return;
  logEvent('pet-drop', { on: pet && e.sender === pet.webContents ? 'logo' : 'stage', count: list.length, ext: extSummary(list) });
  toStage('stage:files', list);
});
ipcMain.on('pet:drop-text', (e, text) => {
  if (!String(text || '').trim()) return;
  logEvent('pet-drop-text');
  toStage('stage:text', String(text).trim());
});
ipcMain.on('pet:click', () => askUrl());
// Ctrl+V on the pet (or in the URL box): a copied file, a screenshot, or an address / text.
function pasteFromClipboard() {
  const formats = clipboard.availableFormats();
  try {
    // a file copied in Explorer (Windows puts its name on the clipboard as UTF-16)
    const raw = clipboard.readBuffer('FileNameW');
    if (raw && raw.length > 2) {
      const file = raw.toString('utf16le').split('\0')[0];
      if (file && fs.existsSync(file)) return toStage('stage:files', [file]);
    }
  } catch { /* not a file */ }
  const text = clipboard.readText();
  if (text && text.trim()) return toStage('stage:text', text.trim());
  if (formats.some((f) => f.startsWith('image/'))) {
    const img = clipboard.readImage();
    if (!img.isEmpty()) {
      try {
        const dir = path.join(app.getPath('downloads'), '몽당분필 뚝딱');
        fs.mkdirSync(dir, { recursive: true });
        const d = new Date(), z = (n) => String(n).padStart(2, '0');
        const file = path.join(dir, `붙여넣기_${d.getFullYear()}${z(d.getMonth() + 1)}${z(d.getDate())}_${z(d.getHours())}${z(d.getMinutes())}${z(d.getSeconds())}.png`);
        fs.writeFileSync(file, img.toPNG());
        return toStage('stage:files', [file]);
      } catch (err) {
        logEvent('paste-failed', { why: err && err.code });
        return toStage('stage:note', '붙여넣은 그림을 저장하지 못했어요. 다운로드 폴더를 확인해 주세요');
      }
    }
  }
}
ipcMain.on('pet:paste', () => pasteFromClipboard());

// ---------------------------------------------------------------------------------------
// backend relay
// ---------------------------------------------------------------------------------------
// opts from the stage: {intent?, hint?}; "several photos / PDFs become one PDF at once" is the
// teacher's setting and is added here.
ipcMain.handle('backend:plan', async (e, paths, opts) => {
  const o = opts && typeof opts === 'object' ? opts : {};
  const ask = { merge_many: settings.mergeMany !== false };
  if (typeof o.intent === 'string' && o.intent) ask.intent = o.intent;
  if (o.hint === false) ask.hint = false;
  const t0 = Date.now();
  let res;
  inflight++; touch();
  try { res = await backend.plan(cleanPaths(paths), ask); } catch (err) { res = { ok: false, message: err.message }; } finally { inflight--; touch(); }
  const groups = (res && Array.isArray(res.groups) && res.groups) || [];
  logEvent('plan', { ok: !!res && res.ok !== false, ms: Date.now() - t0, intent: ask.intent, merge_many: ask.merge_many, groups: groups.map((g) => `${g.action}:${(g.files || []).length}`).join(','), skipped: ((res && res.skipped) || []).length });
  // files were let go on the logo and no question is coming: the spirits need not wait any longer
  // (a 협동화 that still needs its grid is a question too)
  if (hover && hover.linger && !groups.some((g) => g.action === 'ask' || g.needs)) endHover('no-question');
  return res;
});
ipcMain.handle('backend:run', async (e, { jobId, action, files, options }) => {
  inflight++; touch();
  const t0 = Date.now();
  try {
    return await backend.run(action, files, options, (evt) => { if (!e.sender.isDestroyed()) e.sender.send('job:event', { ...evt, jobId }); });
  } catch (err) { return { ok: false, message: err.message }; } finally {
    inflight--; touch();
    logEvent('run', { action: /^[a-z_]{1,20}$/.test(String(action)) ? action : 'other', count: Array.isArray(files) ? files.length : 0, ms: Date.now() - t0 });
  }
});

// ---------------------------------------------------------------------------------------
// files
// ---------------------------------------------------------------------------------------
ipcMain.handle('file:info', async (e, p) => {
  let size = 0, isDir = false;
  try { const st = fs.statSync(p); size = st.size; isDir = st.isDirectory(); } catch { /* gone */ }
  let thumb = null;
  try { thumb = (await nativeImage.createThumbnailFromPath(p, { width: 192, height: 192 })).toDataURL(); } catch {
    try { thumb = (await app.getFileIcon(p, { size: 'large' })).toDataURL(); } catch { /* none */ }
  }
  return { name: path.basename(p), dir: path.dirname(p), size, isDir, thumb, url: pathToFileURL(p).href };
});
ipcMain.on('file:show', (e, p) => shell.showItemInFolder(p));
ipcMain.on('file:open', (e, p) => shell.openPath(p));
ipcMain.on('file:drag', (e, paths) => {
  const list = (paths || []).filter((p) => fs.existsSync(p));
  if (!list.length) return;
  e.sender.startDrag({ file: list[0], files: list, icon: dragIcon });
});

// ---------------------------------------------------------------------------------------
// QR + short URL
// ---------------------------------------------------------------------------------------
async function shorten(url) {
  const services = [
    (u) => `https://is.gd/create.php?format=simple&url=${encodeURIComponent(u)}`,
    (u) => `https://v.gd/create.php?format=simple&url=${encodeURIComponent(u)}`,
    (u) => `https://tinyurl.com/api-create.php?url=${encodeURIComponent(u)}`,
  ];
  for (const make of services) {
    try {
      const res = await net.fetch(make(url), { signal: AbortSignal.timeout(4500) });
      const text = (await res.text()).trim();
      if (res.ok && /^https?:\/\/\S+$/.test(text) && text.length < url.length + 40) return text;
    } catch { /* try the next one */ }
  }
  return null;
}

function openQr(data) {
  const pb = pet ? pet.getBounds() : { x: 200, y: 200, width: 200, height: 200 };
  const area = screen.getDisplayMatching(pb).workArea;
  const w = 380, h = data.shortUrl ? 500 : 450;
  const right = (pb.x + pb.width / 2 - area.x) < area.width / 2;
  let x = right ? pb.x + pb.width + 150 : pb.x - 150 - w;
  let y = pb.y + pb.height - h;
  x = Math.min(Math.max(x, area.x + 8), area.x + area.width - w - 8) + qrWindows.size * 28;
  y = Math.min(Math.max(y, area.y + 8), area.y + area.height - h - 8) - qrWindows.size * 28;
  const win = new BrowserWindow({
    x: Math.round(x), y: Math.round(y), width: w, height: h, minWidth: 220, minHeight: 280,
    frame: false, resizable: true, alwaysOnTop: true, show: false, backgroundColor: '#ffffff',
    title: 'QR 코드', icon: appIcon, fullscreenable: true,
    webPreferences: { preload: path.join(__dirname, 'preload.js') },
  });
  qrWindows.add(win);
  guard(win);
  win.on('closed', () => qrWindows.delete(win));
  win.loadFile(path.join(__dirname, 'qr.html'));
  win.once('ready-to-show', () => { win.show(); win.webContents.send('qr:data', data); });
  return win;
}

ipcMain.handle('qr:make', async (e, text) => {
  const url = looksLikeUrl(text);
  const shortUrl = url ? await shorten(url) : null;
  const data = { text: url || String(text), isUrl: !!url, shortUrl };
  openQr(data);
  return data;
});
const senderWindow = (e) => BrowserWindow.fromWebContents(e.sender);
ipcMain.on('qr:close', (e) => senderWindow(e)?.close());
ipcMain.on('qr:pin', (e, on) => senderWindow(e)?.setAlwaysOnTop(!!on));
ipcMain.on('qr:toggle-full', (e) => { const w = senderWindow(e); if (w) w.setFullScreen(!w.isFullScreen()); });
ipcMain.on('clipboard:text', (e, text) => clipboard.writeText(String(text)));
ipcMain.on('clipboard:image', (e, dataUrl) => clipboard.writeImage(nativeImage.createFromDataURL(dataUrl)));
ipcMain.handle('qr:save', async (e, dataUrl) => {
  const res = await dialog.showSaveDialog(senderWindow(e), {
    title: 'QR 코드 저장', defaultPath: path.join(app.getPath('downloads'), 'QR코드.png'), filters: [{ name: 'PNG 이미지', extensions: ['png'] }],
  });
  if (res.canceled || !res.filePath) return null;
  fs.writeFileSync(res.filePath, nativeImage.createFromDataURL(dataUrl).toPNG());
  return res.filePath;
});
ipcMain.on('open-external', (e, url) => { if (looksLikeUrl(url)) shell.openExternal(url); });

// ---------------------------------------------------------------------------------------
// app
// ---------------------------------------------------------------------------------------
let quitting = false;
function existingPaths(argv) {
  return argv.filter((a) => !a.startsWith('-') && path.isAbsolute(a) && a !== ROOT && fs.existsSync(a) && !/electron(\.exe)?$/i.test(a) && path.resolve(a) !== ROOT);
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', (e, argv) => {
    if (pet) { pet.showInactive(); raisePet(); }
    const files = existingPaths(argv.slice(1));
    if (files.length) toStage('stage:files', files);
  });

  app.whenReady().then(() => {
    logEvent('app-start', { version: app.getVersion(), mock: process.env.MDBF_MOCK === '1' ? 1 : undefined, dev: process.env.MDBF_USERDATA ? 1 : undefined });
    // No application menu: its shortcuts (Ctrl+W close, Ctrl+R reload, zoom keys) would act on
    // our frameless windows whenever one of them happens to hold the keyboard.
    Menu.setApplicationMenu(null);
    createPet();
    createStage();
    createChooser();
    tray = new Tray(appIcon.resize({ width: 20, height: 20 }));
    tray.setToolTip('몽당분필 뚝딱');
    tray.on('click', () => { if (pet) { if (pet.reviveIfDown) pet.reviveIfDown(); pet.showInactive(); raisePet(); } });
    tray.on('right-click', () => tray.popUpContextMenu(buildMenu()));
    backend.start().catch((e) => console.error('[backend]', e.message));
    updater = createUpdater({
      app, settings, saveSettings, log: logEvent, isIdle: appIdle, userData: USERDATA, root: ROOT, local: LOCAL,
      notify: (u) => toStage('stage:update', u),
    });
    updater.start();
    if (stageReady) updater.appReady();
    // What 0.3.1 ran on (venv, python): removed once the worker is up on the new runtime and no
    // update is in the air (see backend.js). Not at once: an update just applied is first confirmed.
    setTimeout(() => {
      backend.start()
        .then(() => removeOldRuntime({ root: ROOT, updatesDir: path.join(USERDATA, 'updates'), log: logEvent }))
        .catch(() => {});
    }, Number(process.env.MDBF_TIDY_MS) || 3 * 60 * 1000);
    const displaysChanged = () => {
      if (!pet) return;
      const b = pet.getBounds();
      const p = clampToDisplay(b.x, b.y, b.width, b.height);
      pet.setBounds({ x: Math.round(p.x), y: Math.round(p.y), width: b.width, height: b.height });
      reshapePet('display-change');        // a window shape is not rescaled with the display: set it again
      placeChooser();
      if (stageVisible) layoutStage();
    };
    for (const what of ['display-metrics-changed', 'display-added', 'display-removed']) screen.on(what, displaysChanged);

    const files = existingPaths(process.argv.slice(1));
    if (files.length) toStage('stage:files', files);
    else if (!settings.seenIntro) { settings.seenIntro = true; saveSettings(); toStage('stage:intro'); }
    if (process.env.MDBF_DEMO) {
      require('./devtools').run({
        pet: () => pet, stage: () => stage, chooser: () => chooser, toStage, askUrl, qrWindows,
        dev, settings, menu: () => buildMenu(), logFile,
        // put the logo somewhere, with everything that follows a move by hand
        movePet: (x, y) => { const b = pet.getBounds(); pet.setBounds({ x, y, width: b.width, height: b.height }); placeChooser(); if (stageVisible) layoutStage(); },
        chooserInfo: () => {
          const want = chooserVisible && shown ? desiredState() : null;
          return {
            visible: chooserVisible, ready: chooserReady, mode: hover ? 'hover' : questions.length ? 'ask' : 'hidden', n: shown ? shown.n : 0, id: stateSeq,
            hover: hover ? hover.kind : null, layout: shown ? shown.layout : null, rows: shown ? shown.rows : 0, cols: shown ? shown.cols : 0, where: shown ? shown.where : null,
            box: chooserRect(), caption: want ? want.caption : '', choices: want ? want.choices.map((c) => `${c.key || c.action}:${c.actor}${c.disabled ? ':off' : ''}${c.recommended ? ':rec' : ''}`) : [],
            // the cells of what is shown, in the chooser window's own pixels (for clicks and drops)
            cells: shown ? Array.from({ length: shown.n }, (_, i) => cellRect(shown, i)) : [],
            questions: questions.map((q) => ({ kind: q.kind, files: q.files.length, shown: q.shown, choices: q.choices.length })), petWide, petOver, zone: CH.zone, pad: CH.pad, captionH: CH.captionH,
          };
        },
      });
    }
  });

  app.on('window-all-closed', () => app.quit());
  app.on('before-quit', () => { quitting = true; backend.stop(); });
}
