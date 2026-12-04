// Development only (MDBF_DEMO): drive the app without a human mouse and save screenshots of
// its windows. Always run it with its own profile and the stand-in engine, e.g. (Git Bash):
//
//   MDBF_USERDATA='C:\tmp\ud' MDBF_MOCK=1 MDBF_PET_AT='900,700' \
//   MDBF_DEMO='dir=C:\tmp\shots;every=600;for=9000;cursor=pet;steps=drop:C:\tmp\a.png@1200||zone:0@4000' electron <project>
//
// Keys (separated by ";"):
//   dir=<folder>     screenshots go here: stage-NN.png, chooser-NN.png (while it is visible),
//                    qrK-NN.png, pet.png (once); frames.jsonl has the window bounds of every NN
//   every=<ms>       time between screenshots (700)       for=<ms>  quit after this long (8000)
//   keep=1           do not quit                          verbose=1 print every console line of the pages
//   petshots=1       also save pet-NN.png with every screenshot
//   act=<step>       one step 1.2 s after the start
//   steps=<step>@<ms>||<step>@<ms>...   steps at the given times (ms after the start)
//   click=<css>@<ms>||<css>@<ms>        press buttons on the stage (choice bubbles, card buttons)
//   hover=x,y@<ms>   move a synthetic mouse over a point of the stage (click-through toggling)
//   cursor=pet|chooser|far|<x>,<y>      stand-in for the mouse position that the main process
//                    polls while files are held (screen px). With it, real mouse moves over the
//                    test windows are ignored too. Without it the real mouse decides.
//
// Steps:
//   intro | click | text:<t>            the hello / a click on the logo / dropped text
//   drop:<p1>|<p2>                      let files go on the logo (a browser-level drag, as from Explorer)
//   drag:<p1>|<p2>                      hold files over the logo without letting go (dragEnter, then dragOver every 300 ms)
//   dragleave                           the held files leave the logo (the page gets a dragleave)
//   dragcancel                          the drag is given up over the logo (CDP dragCancel: the page hears nothing)
//   dragdrop                            let the held files go on the logo
//   dropzone:<i>[:<p1>|<p2>]            let files go on chooser zone i (x = beside the spirits, on the caption strip; in a hover
//                                       with one spirit that is the spirit's too); held files leave the logo first
//   zone:<i>                            a mouse click (move, down, up) on chooser zone i (a spirit, or a chip of a
//                                       grid question; counted row by row); zone:x = its close button
//   pick:<action>,<actor>,<label>[,<CxR>]:<p1>|<p2>   tell the stage that this job was picked for these files, as an
//                                       answered question does (no chooser involved): runs any action with any helper;
//                                       <CxR> = the grid of a 협동화 (4x3). Without it the stage asks for one.
//   menu:<i>                            choose the i-th item of the logo's right-click menu (0 = first answer while a question is open);
//                                       menu:x = 그만두기, menu:? = print the menu, menu:<label> = the item with that label
//   cursor:pet|chooser|far|real|<x>,<y> change the mouse stand-in
//   idle:pet | idle:chooser             a mouse move with no button down over that window
//   movepet:<x>,<y>                     put the logo there (chooser and stage follow, as after a move by hand)
//   petdrag                             press, move and release the mouse on the logo page (the logo's own drag code; it follows the real cursor)
//   hidepet | showpet                   as "잠깐 숨기기" and a click on the tray icon do to the logo window
//   kill:chooser | kill:stage           crash that window's page
//   nogl:stage | nogl:chooser           reload that page without WebGL (nothing needs it: the helpers are pictures)
//   stageclick:<css>                    like the click key
//   set:<key>=<value>                   change a setting for this run (set:mergeMany=0)
//   probe:<label>[:<what>+<what>...]    run tools/probe-windows.ps1 now, output in <dir>/probe-<label>.txt;
//                                       what = zones | pet | petcorner | chooser | <x>,<y> (screen points to hit-test)
//   eval:pet|stage|chooser:<js>         run a line of JavaScript in that page and print what it returns
//   shot:<label>                        screenshots now, named ...-<label>.png
//   info:<label>                        print window bounds and what the chooser shows
//
// The stage is loaded with ?demo so it paints a background and a copy of the pet, which makes
// a single stage screenshot show the whole scene.

const { app, screen } = require('electron');
const fs = require('fs');
const path = require('path');
const { execFile } = require('child_process');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function parse(spec) {
  const out = {};
  for (const part of String(spec).split(';')) { const i = part.indexOf('='); if (i > 0) out[part.slice(0, i).trim()] = part.slice(i + 1).trim(); }
  return out;
}

// Browser-level drag events with real files (the same path as a drag from Explorer, from the
// page's point of view), driven through the DevTools protocol.
function dragEvent(win, type, at, files) {
  const dbg = win.webContents.debugger;
  if (!dbg.isAttached()) dbg.attach('1.3');
  return dbg.sendCommand('Input.dispatchDragEvent', { type, x: at.x, y: at.y, data: { items: [], files, dragOperationsMask: 1 } });
}

exports.run = function run(hooks) {
  const { pet, stage, chooser, toStage, askUrl, qrWindows, dev } = hooks;
  const cfg = parse(process.env.MDBF_DEMO);
  // "{version}" in dir: a run of the app after an update keeps its own screenshots
  const dir = cfg.dir ? cfg.dir.replace('{version}', app.getVersion()) : cfg.dir;
  const every = Number(cfg.every || 700), total = Number(cfg.for || 8000);
  const verbose = cfg.verbose === '1';
  const t0 = Date.now();
  const say = (...a) => console.log(`[demo +${String(Date.now() - t0).padStart(5)}]`, ...a);
  if (dir) fs.mkdirSync(dir, { recursive: true });

  const live = (w) => (w && !w.isDestroyed() ? w : null);
  const petPoint = () => { const [w, h] = pet().getContentSize(); return { x: Math.round(w / 2), y: Math.round(h * 0.8) }; };
  const center = (b) => ({ x: Math.round(b.x + b.width / 2), y: Math.round(b.y + b.height / 2) });
  // a point of chooser cell i in the chooser window's own pixels: on the spirit of a zone, in
  // the middle of a chip (x = beside them, on the caption strip). null if there is no such cell.
  const zonePoint = (i) => {
    const g = hooks.chooserInfo();
    if (i === 'x') { const b = g.box, c = live(chooser()), cb = c ? c.getBounds() : null; return b && cb ? { x: b.x - cb.x + 4, y: b.y - cb.y + 6 } : { x: 4, y: 6 }; }
    const r = g.cells[Number(i)];
    if (!r) return null;
    return { x: Math.round(r.x + r.width / 2), y: Math.round(r.y + (g.layout === 'chips' ? r.height / 2 : Math.min(60, r.height / 2))) };
  };

  // --- screenshots ------------------------------------------------------------------------
  let n = 0;
  const snap = async (label) => {
    if (!dir) return;
    const tag = label || String(++n).padStart(2, '0');
    const save = async (win, name) => fs.writeFileSync(path.join(dir, name), (await win.webContents.capturePage()).toPNG());
    const frame = { tag, t: Date.now() - t0, pet: live(pet()) ? pet().getBounds() : null, stage: null, chooser: null, state: hooks.chooserInfo() };
    try {
      const s = live(stage());
      if (s && s.isVisible()) { frame.stage = s.getBounds(); await save(s, `stage-${tag}.png`); }
      const c = live(chooser());
      if (c && c.isVisible()) { frame.chooser = c.getBounds(); await save(c, `chooser-${tag}.png`); }
      let q = 0;
      for (const w of qrWindows) { q++; await save(w, `qr${q}-${tag}.png`); }
      const p = live(pet()) && pet().isVisible() ? pet() : null;
      if (p && (cfg.petshots === '1' || label)) await save(p, `pet-${tag}.png`);
      else if (p && !fs.existsSync(path.join(dir, 'pet.png'))) await save(p, 'pet.png');
      fs.appendFileSync(path.join(dir, 'frames.jsonl'), JSON.stringify(frame) + '\n');
    } catch (e) { console.error('[demo] snap', e.message); }
  };

  // --- page consoles (the chooser can be made anew after a crash) ----------------------------
  const heard = new Set();
  const listen = (win, name) => {
    if (!live(win) || heard.has(win.webContents.id)) return;
    heard.add(win.webContents.id);
    win.webContents.on('console-message', (e) => { if (verbose || e.level === 'error' || e.level === 'warning') console.log(`[${name} ${e.level}] ${e.message}`); });
  };
  const listenAll = () => { listen(stage(), 'stage'); listen(pet(), 'pet'); listen(chooser(), 'chooser'); };
  listenAll();
  setInterval(listenAll, 400);

  if (verbose) {
    say('pet', JSON.stringify(pet().getBounds()), 'stage', JSON.stringify(stage().getBounds()));
    say('displays', JSON.stringify(screen.getAllDisplays().map((d) => ({ bounds: d.bounds, work: d.workArea, scale: d.scaleFactor, primary: d.id === screen.getPrimaryDisplay().id }))));
  }

  // --- the mouse stand-in --------------------------------------------------------------------
  function setCursor(spec) {
    if (!spec || spec === 'real') { dev.cursor = null; dev.realIdle = true; say('cursor: the real mouse'); return; }
    dev.realIdle = false;
    const xy = /^(-?\d+),(-?\d+)$/.exec(spec);
    if (xy) dev.cursor = () => ({ x: Number(xy[1]), y: Number(xy[2]) });
    else if (spec === 'pet') dev.cursor = () => center(pet().getBounds());
    else if (spec === 'chooser') dev.cursor = () => center((live(chooser()) || pet()).getBounds());
    else if (spec === 'far') dev.cursor = () => { const b = pet().getBounds(); return { x: b.x - 900, y: b.y - 700 }; };
    else { say('cursor: unknown', spec); return; }
    say('cursor stand-in:', spec, JSON.stringify(dev.cursor()));
  }
  if (cfg.cursor) setCursor(cfg.cursor);

  // --- files held over the logo --------------------------------------------------------------
  let held = null, lastFiles = [];
  const letGo = () => { if (held) clearInterval(held.timer); const h = held; held = null; return h; };
  async function holdOverPet(files) {
    letGo();
    lastFiles = files;
    const at = petPoint();
    await dragEvent(pet(), 'dragEnter', at, files);
    await dragEvent(pet(), 'dragOver', at, files);
    // CDP has no heartbeat of its own: a real drag keeps sending dragover while it rests
    held = { files, timer: setInterval(() => dragEvent(pet(), 'dragOver', at, files).catch(() => {}), 300) };
  }
  async function leavePet() {
    letGo();
    await pet().webContents.executeJavaScript("window.dispatchEvent(new DragEvent('dragleave', { bubbles: true })); 1");
    await dragEvent(pet(), 'dragCancel', petPoint(), lastFiles).catch(() => {});       // tidy the browser's own drag state
  }
  async function dropOnPet(files) {
    const at = petPoint();
    lastFiles = files;
    if (!letGo()) { await dragEvent(pet(), 'dragEnter', at, files); await sleep(120); await dragEvent(pet(), 'dragOver', at, files); await sleep(120); }
    await dragEvent(pet(), 'dragOver', at, files);
    await sleep(120);
    await dragEvent(pet(), 'drop', at, files);
  }
  async function dropOnZone(i, files) {
    const c = live(chooser());
    if (!c || !c.isVisible()) { say('dropzone: the chooser is not visible'); return; }
    if (held) await leavePet();
    const at = zonePoint(i);
    if (!at) { say('dropzone: no such zone', i); return; }
    for (const type of ['dragEnter', 'dragOver', 'dragOver', 'drop']) { await dragEvent(c, type, at, files); await sleep(90); }
  }
  async function clickZone(i) {
    const c = live(chooser());
    if (!c || !c.isVisible()) { say('zone: the chooser is not visible'); return; }
    let at = zonePoint(i);
    if (!at) { say('zone: no such zone', i); return; }
    if (i === 'x') {
      const r = await c.webContents.executeJavaScript("(() => { const r = document.getElementById('capX').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2, r.width]; })()");
      if (!r[2]) { say('zone:x: no close button'); return; }
      at = { x: Math.round(r[0]), y: Math.round(r[1]) };
    }
    c.webContents.sendInputEvent({ type: 'mouseMove', x: at.x, y: at.y });
    await sleep(60);
    c.webContents.sendInputEvent({ type: 'mouseDown', x: at.x, y: at.y, button: 'left', clickCount: 1 });
    c.webContents.sendInputEvent({ type: 'mouseUp', x: at.x, y: at.y, button: 'left', clickCount: 1 });
    say('zone', i, 'clicked at', JSON.stringify(at));
  }
  function menuAnswer(i) {
    const all = hooks.menu().items;
    if (i === '?') { say('menu:', all.map((m) => (m.type === 'separator' ? '---' : m.enabled === false ? `(${m.label})` : m.label)).join(' | ')); return; }
    const items = all.filter((m) => m.enabled !== false);       // the greyed heading of a question is not a choice
    const item = i === 'x' ? items.find((m) => /그만두기$/.test(m.label)) : /^\d+$/.test(i) ? items[Number(i)] : items.find((m) => m.label === i);
    if (!item || item.type === 'separator') { say('menu: no such item', i); return; }
    say('menu ->', item.label);
    item.click();
  }
  async function idleOver(which) {
    const w = live(which === 'chooser' ? chooser() : pet());
    if (!w) return;
    const [cw, ch] = w.getContentSize();
    const was = dev.realIdle;
    dev.realIdle = true;                         // this one counts
    w.webContents.sendInputEvent({ type: 'mouseMove', x: Math.round(cw / 2), y: Math.round(ch / 2) });
    await sleep(350);
    dev.realIdle = was;
  }
  // The logo's own move-by-dragging, as far as it goes without the real mouse: press, move,
  // let go on the logo page. The main process follows the REAL cursor, so the logo stays put
  // (unless the mouse happens to move): this checks the wiring, not the travelling.
  async function dragPetByHand() {
    const wc = pet().webContents, b = pet().getBounds(), at = petPoint();
    const ev = (type, dx, more) => wc.sendInputEvent({ type, x: at.x + dx, y: at.y, globalX: b.x + at.x + dx, globalY: b.y + at.y, button: 'left', clickCount: 1, ...more });
    ev('mouseDown', 0);
    for (const dx of [3, 8, 14, 20]) { await sleep(40); ev('mouseMove', dx, { modifiers: ['leftButtonDown'] }); }
    await sleep(40);
    ev('mouseUp', 20);
    await sleep(150);
    say('petdrag done, pet', JSON.stringify(pet().getBounds()));
  }
  async function stageClick(sel) {
    const hit = await stage().webContents.executeJavaScript(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); if (e) e.click(); return e ? (e.textContent || '').trim().slice(0, 40) : null; })()`).catch((e) => `error: ${e.message}`);
    say('click', sel, '->', hit);
  }
  // Windows' own view of our windows, without touching the mouse (tools/probe-windows.ps1)
  function probe(label, what) {
    const pb = pet().getBounds(), c = live(chooser()), g = hooks.chooserInfo();
    const cb = c && c.isVisible() ? c.getBounds() : null;
    const points = [];
    // our numbers are DIPs; the probe speaks real screen pixels (they differ on a scaled display)
    const px = (x, y) => { const p = screen.dipToScreenPoint({ x: Math.round(x), y: Math.round(y) }); points.push(`${Math.round(p.x)},${Math.round(p.y)}`); };
    for (const w of String(what || '').split('+').filter(Boolean)) {
      if (/^-?\d+,-?\d+$/.test(w)) points.push(w);
      else if (w === 'pet') px(pb.x + pb.width / 2, pb.y + pb.height * 0.6);
      else if (w === 'petcorner') { px(pb.x + 3, pb.y + pb.height - 4); px(pb.x + pb.width - 4, pb.y + pb.height - 4); }     // inside the rectangle, outside the logo's outline
      else if (w === 'chooser' && cb) px(cb.x + 5, cb.y + 5);
      else if (w === 'zones' && cb) for (let i = 0; i < g.n; i++) { const p = zonePoint(i); if (p) px(cb.x + p.x, cb.y + p.y); }
    }
    const script = path.join(__dirname, '..', 'tools', 'probe-windows.ps1');
    const args = ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', script, '-ProcessId', String(process.pid)];     // for this one process, as setup.ps1 is run
    if (points.length) args.push('-Points', points.join(';'));
    say('probe', label, 'points', points.join(';') || '(none)');
    execFile('powershell.exe', args, { windowsHide: true, encoding: 'utf8', timeout: 20000 }, (err, stdout, stderr) => {
      const text = `# probe ${label} at +${Date.now() - t0} ms\n# pet ${JSON.stringify(pb)} chooser ${JSON.stringify(cb)} state ${JSON.stringify(g)}\n${stdout || ''}${stderr ? '\n[stderr]\n' + stderr : ''}${err ? '\n[error] ' + err.message : ''}`;
      if (dir) fs.writeFileSync(path.join(dir, `probe-${label}.txt`), text);
      say('probe', label, err ? 'FAILED ' + err.message : 'done');
      if (!dir) console.log(text);
    });
  }

  async function step(text) {
    const cut = text.indexOf(':');
    const name = cut < 0 ? text : text.slice(0, cut), arg = cut < 0 ? '' : text.slice(cut + 1);
    const files = () => arg.split('|').filter(Boolean);
    say('step', name, name === 'text' || /^(drop|drag|dropzone|pick)$/.test(name) ? `(${arg.length} chars)` : arg);
    if (name === 'intro') toStage('stage:intro');
    else if (name === 'click') askUrl();
    else if (name === 'text') toStage('stage:text', arg);
    else if (name === 'drop') await dropOnPet(files());
    else if (name === 'drag') await holdOverPet(files());
    else if (name === 'dragleave') await leavePet();
    else if (name === 'dragcancel') { letGo(); await dragEvent(pet(), 'dragCancel', petPoint(), lastFiles); }
    else if (name === 'dragdrop') await dropOnPet(lastFiles);
    else if (name === 'dropzone') { const i = arg.indexOf(':'); await dropOnZone(i < 0 ? arg : arg.slice(0, i), i < 0 ? lastFiles : arg.slice(i + 1).split('|').filter(Boolean)); }
    else if (name === 'zone') await clickZone(arg);
    else if (name === 'pick') {
      const i = arg.indexOf(':'), [action, actor, label, grid] = arg.slice(0, i).split(',');
      const m = /^(\d+)x(\d+)$/.exec(grid || '');
      toStage('chooser:picked', { files: arg.slice(i + 1).split('|').filter(Boolean), action, actor, label: label || action, ...(m ? { options: { cols: Number(m[1]), rows: Number(m[2]) } } : {}) });
    } else if (name === 'menu') menuAnswer(arg);
    else if (name === 'cursor') setCursor(arg);
    else if (name === 'idle') await idleOver(arg);
    else if (name === 'movepet') { const [x, y] = arg.split(',').map(Number); hooks.movePet(x, y); say('pet moved to', JSON.stringify(pet().getBounds())); }
    else if (name === 'petdrag') await dragPetByHand();
    else if (name === 'nogl') {
      // reload that page with WebGL taken away before its scripts run
      const w = live({ stage, chooser }[arg]());
      if (!w) return;
      const dbg = w.webContents.debugger;
      if (!dbg.isAttached()) dbg.attach('1.3');
      await dbg.sendCommand('Page.enable');
      await dbg.sendCommand('Page.addScriptToEvaluateOnNewDocument', { source: 'HTMLCanvasElement.prototype.getContext = function () { return null; };' });
      w.webContents.reload();
    } else if (name === 'hidepet') pet().hide();
    else if (name === 'showpet') pet().showInactive();
    else if (name === 'kill') { const w = live(arg === 'stage' ? stage() : chooser()); if (w) w.webContents.forcefullyCrashRenderer(); }
    else if (name === 'stageclick') await stageClick(arg);
    else if (name === 'set') { const [k, v] = arg.split('='); hooks.settings[k] = /^(1|true)$/.test(v) ? true : /^(0|false)$/.test(v) ? false : v; say('setting', k, '=', hooks.settings[k]); }
    else if (name === 'probe') { const i = arg.indexOf(':'); probe(i < 0 ? arg : arg.slice(0, i), i < 0 ? 'zones+pet+petcorner' : arg.slice(i + 1)); }
    else if (name === 'eval') {
      const i = arg.indexOf(':'), w = live({ pet, stage, chooser }[arg.slice(0, i)]());
      say('eval', arg.slice(0, i), '->', w ? JSON.stringify(await w.webContents.executeJavaScript(arg.slice(i + 1)).catch((e) => `error: ${e.message}`)) : 'no such window');
    } else if (name === 'shot') await snap(arg || 'shot');
    else if (name === 'info') say('info', arg, 'pet', JSON.stringify(pet().getBounds()), 'stage', stage().isVisible() ? JSON.stringify(stage().getBounds()) : 'hidden', 'chooser', live(chooser()) && chooser().isVisible() ? JSON.stringify(chooser().getBounds()) : 'hidden', JSON.stringify(hooks.chooserInfo()));
    else if (name !== 'none') say('unknown step', name);
  }
  const at = (ms, text) => setTimeout(() => step(text).catch((e) => console.error('[demo] step', text.split(':')[0], e.message)), ms);

  if (cfg.act) at(1200, cfg.act);
  for (const one of String(cfg.steps || '').split('||').filter(Boolean)) {
    const cut = one.lastIndexOf('@');
    if (cut > 0) at(Number(one.slice(cut + 1)), one.slice(0, cut));
  }
  // hover=x,y@ms : move a (synthetic) mouse over a point of the stage, to check click-through toggling
  if (cfg.hover) {
    const s = stage();
    const [pos, when] = cfg.hover.split('@');
    const [x, y] = pos.split(',').map(Number);
    setTimeout(() => { s.webContents.sendInputEvent({ type: 'mouseMove', x, y }); say('hover', x, y); }, Number(when || 5000));
    setTimeout(() => { s.webContents.sendInputEvent({ type: 'mouseMove', x: 5, y: 5 }); say('hover away'); }, Number(when || 5000) + 700);
  }
  // click=<css selector>@ms||<css selector>@ms : press buttons on the stage (choice bubbles, card buttons)
  for (const one of String(cfg.click || '').split('||').filter(Boolean)) {
    const cut = one.lastIndexOf('@');
    setTimeout(() => stageClick(one.slice(0, cut)), Number(one.slice(cut + 1)));
  }
  const timer = dir ? setInterval(() => snap(), every) : null;
  if (cfg.keep !== '1') setTimeout(() => { clearInterval(timer); letGo(); say('done'); app.quit(); }, total);
};
