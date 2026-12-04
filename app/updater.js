// Automatic updates (main process).
//
// The author publishes three files at one fixed https address (app/update.json "feed"):
//   latest.json       {version, zip, size, sha256, notes, published, min_from?, page?}
//   latest.json.sig   Ed25519 signature of the exact bytes of latest.json (base64), made with the
//                     author's private key (tools/release_key.js, tools/make_feed.js)
//   <zip>             the release zip that 설치.bat comes in
// The app knows the public key (app/update.json "publicKey") and believes nothing that is not
// signed with it. What it does:
//   - looks a few seconds after the start and then about every 6 hours (a few times a day at
//     most), with plain GET requests that carry nothing about the teacher or her files;
//   - downloads a newer version into <userData>/updates (resumes an interrupted download),
//     checks size and sha256;
//   - waits until nothing is going on (no job, no question, no QR card, nothing on the stage
//     for a while), then hands over to app/update-apply.ps1 and quits once the script has said
//     "begin" (if it never does, e.g. a virus scanner stops it, the app simply stays on): that
//     script runs the new package's installer in its quiet update mode (settings stay, missing
//     models are fetched, Python libraries only as pinned with hashes), keeps the old program
//     folder, starts the new version and puts the old one back if the new one does not come up
//     (that version is then never tried again);
//   - circuit breaker: every try is counted BEFORE the handover; a try that left no result (the
//     script was blocked, or the PC went off) counts as failed and the next try waits a day; a
//     version that failed twice is never tried again. A start that finds the program folder cut
//     off half-replaced (phase "installing") puts program.prev back first;
//   - the new version says so once in a small bubble. Failures say nothing: one line in app.log
//     (versions and reasons only, never a path, a file name or an address).
// Without a feed address, or with the placeholder key, it is off and sends nothing at all.
//
// Tests: MDBF_UPDATE_FEED=<base url> replaces the feed address (http only for 127.0.0.1);
// MDBF_UPDATE_TIMING="start=1500,every=20000,quiet=1000,poll=1000,health=30000,cap=50,failDays=0.0001"
// makes everything quick; MDBF_SHORTCUT_DIR is passed to the installer as -ShortcutDir.

'use strict';

const { net, shell } = require('electron');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const { spawn } = require('child_process');

const CONFIG_FILE = path.join(__dirname, 'update.json');
const APPLY_SCRIPT = path.join(__dirname, 'update-apply.ps1');
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)';      // the same for everybody
const MANIFEST_MAX = 64 * 1024;
const SIG_MAX = 1024;
const ZIP_MAX = 400 * 1000 * 1000;
const NOTES_MAX = 300;
const MAX_REDIRECTS = 5;
const HOUR = 3600 * 1000, DAY = 24 * HOUR;

function timing() {
  const t = {
    start: 6000 + Math.random() * 14000,     // first look after the start
    every: 6 * HOUR, jitter: 40 * 60 * 1000, // then
    retry: 45 * 60 * 1000,                   // after a failed look or download
    cap: 6,                                  // looks per day (the menu's "지금 확인" not counted)
    poll: 30 * 1000,                         // how often "is it quiet now?" is asked once a download is ready
    quiet: 3 * 60 * 1000,                    // nothing happened for this long = quiet
    health: 120 * 1000,                      // the new version must say "I am up" within this
    stable: 6000,                            // ... after it has been up this long
    stall: 60 * 1000,                        // a download that brings no byte for this long is given up
    failDays: 3,                             // the look works but the download keeps failing: offer a link
    handshake: 20 * 1000,                    // the apply script must say "begin" within this, or the app stays on
    hold: 20 * HOUR,                         // after a failed try: no new try before this
  };
  for (const part of String(process.env.MDBF_UPDATE_TIMING || '').split(',')) {
    const [k, v] = part.split('=').map((s) => s && s.trim());
    if (k in t && Number.isFinite(Number(v))) t[k] = Number(v);
  }
  return t;
}

function parseVersion(v) {
  const m = /^(\d{1,4})\.(\d{1,4})\.(\d{1,6})$/.exec(String(v || ''));
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}
function compareVersions(a, b) {
  const x = parseVersion(a), y = parseVersion(b);
  for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] < y[i] ? -1 : 1;
  return 0;
}

// https everywhere; plain http only to this computer (tests)
function allowedUrl(u) {
  let url;
  try { url = new URL(u); } catch { return null; }
  if (url.username || url.password) return null;
  if (url.protocol === 'https:') return url;
  if (url.protocol === 'http:' && url.hostname === '127.0.0.1') return url;
  return null;
}

function failure(code) { const e = new Error(code); e.code = code; return e; }

// One GET with Chromium's network stack (the system's proxy settings apply), no cookies, no
// cache. Redirects are followed only to the same scheme. onStart(status, headers) is called
// before the first byte; onData(chunk) takes the body instead of collecting it.
function get(url, { max = 0, range = 0, onStart = null, onData = null, stall = 60000 } = {}) {
  return new Promise((resolve, reject) => {
    const first = allowedUrl(url);
    if (!first) { reject(failure('bad-url')); return; }
    let current = first, redirects = 0, done = false, timer = null, req = null;
    const finish = (err, value) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      if (err) { try { req.abort(); } catch { /* gone */ } reject(err); } else resolve(value);
    };
    const arm = () => { clearTimeout(timer); timer = setTimeout(() => finish(failure('stalled')), stall); };
    try {
      req = net.request({ url: first.href, method: 'GET', redirect: 'manual', credentials: 'omit', useSessionCookies: false, cache: 'no-store' });
    } catch { reject(failure('net')); return; }
    req.setHeader('User-Agent', UA);
    req.setHeader('Accept', '*/*');
    req.setHeader('Accept-Encoding', 'identity');
    if (range > 0) req.setHeader('Range', `bytes=${range}-`);
    arm();
    req.on('redirect', (status, method, to) => {
      const next = allowedUrl(to);
      if (++redirects > MAX_REDIRECTS || !next || next.protocol !== current.protocol) { finish(failure('redirect')); return; }
      current = next;
      arm();
      try { req.followRedirect(); } catch { finish(failure('redirect')); }
    });
    req.on('response', (res) => {
      const status = res.statusCode;
      if (status !== 200 && status !== 206) { finish(failure(`http-${status}`)); return; }
      try { if (onStart) onStart(status, res.headers || {}); } catch (e) { finish(failure(e.code || 'start')); return; }
      const chunks = [];
      let n = 0;
      res.on('data', (chunk) => {
        if (done) return;
        arm();
        n += chunk.length;
        if (max && n > max) { finish(failure('too-big')); return; }
        if (onData) { try { onData(chunk); } catch (e) { finish(failure(e.code || 'write')); } } else chunks.push(chunk);
      });
      res.on('end', () => finish(null, { status, bytes: n, body: onData ? null : Buffer.concat(chunks) }));
      res.on('aborted', () => finish(failure('cut')));
      res.on('error', () => finish(failure('cut')));
    });
    req.on('error', () => finish(failure('net')));
    req.on('abort', () => finish(failure('cut')));
    req.end();
  });
}

function sha256File(file) {
  return new Promise((resolve, reject) => {
    const h = crypto.createHash('sha256');
    fs.createReadStream(file).on('data', (d) => h.update(d)).on('end', () => resolve(h.digest('hex'))).on('error', reject);
  });
}

const readJson = (file) => { try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return null; } };
const writeJson = (file, value) => { try { fs.mkdirSync(path.dirname(file), { recursive: true }); fs.writeFileSync(file, JSON.stringify(value, null, 1)); } catch { /* next time */ } };
const writeJsonOrThrow = (file, value) => { fs.mkdirSync(path.dirname(file), { recursive: true }); fs.writeFileSync(file, JSON.stringify(value, null, 1)); };
const remove = (file) => { try { fs.rmSync(file, { force: true }); } catch { /* ignore */ } };
const pidAlive = (pid) => { try { process.kill(pid, 0); return true; } catch (e) { return e.code === 'EPERM'; } };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const sizeOf = (file) => { try { return fs.statSync(file).size; } catch { return -1; } };
const today = () => new Date().toISOString().slice(0, 10);

// The settings of this copy of the program: where to look, and the key that must have signed it.
function loadConfig() {
  const cfg = readJson(CONFIG_FILE) || {};
  const feed = String(process.env.MDBF_UPDATE_FEED || cfg.feed || '').trim();
  const keyText = String(cfg.publicKey || '').trim();
  let key = null;
  if (keyText && !/^PLACEHOLDER/i.test(keyText)) {
    try {
      key = crypto.createPublicKey({ key: Buffer.from(keyText, 'base64'), format: 'der', type: 'spki' });
      if (key.asymmetricKeyType !== 'ed25519') key = null;
    } catch { key = null; }
  }
  let why = null;
  if (!feed) why = 'no-feed';
  else if (!allowedUrl(feed)) why = 'bad-feed';
  else if (!key) why = 'no-key';
  return { feed: why ? '' : feed.replace(/\/+$/, '') + '/', key, why };
}

// Checks a manifest that has a good signature. Returns the offer or throws {code}.
function readManifest(body, base, current) {
  let m;
  try { m = JSON.parse(body.toString('utf8')); } catch { throw failure('bad-json'); }
  if (!m || typeof m !== 'object' || Array.isArray(m)) throw failure('bad-json');
  if (!parseVersion(m.version)) throw failure('bad-version-text');
  if (typeof m.zip !== 'string' || !m.zip || m.zip.length > 400) throw failure('bad-zip');
  if (!Number.isInteger(m.size) || m.size <= 0 || m.size > ZIP_MAX) throw failure('bad-size');
  if (typeof m.sha256 !== 'string' || !/^[0-9a-f]{64}$/i.test(m.sha256)) throw failure('bad-sha');
  if (m.min_from !== undefined && m.min_from !== null && !parseVersion(m.min_from)) throw failure('bad-min-from');
  let zipUrl;
  try { zipUrl = new URL(m.zip, base).href; } catch { throw failure('bad-url'); }
  if (!allowedUrl(zipUrl)) throw failure('bad-url');
  const page = typeof m.page === 'string' && allowedUrl(m.page) && /^https:/.test(m.page) ? m.page : null;
  const notes = typeof m.notes === 'string' ? m.notes.replace(/\s+/g, ' ').trim().slice(0, NOTES_MAX) : '';
  return { version: m.version, zipUrl, size: m.size, sha256: m.sha256.toLowerCase(), notes, page, minFrom: m.min_from || null, newer: compareVersions(m.version, current) };
}

function createUpdater({ app, settings, saveSettings, log, isIdle, notify, userData, root, local }) {
  const current = app.getVersion();
  const T = timing();
  const dir = path.join(userData, 'updates');
  const stateFile = path.join(dir, 'state.json');
  const pendingFile = path.join(dir, 'pending.json');
  const resultFile = path.join(dir, 'result.json');
  const phaseFile = path.join(dir, 'phase.json');
  const argsFile = path.join(dir, 'args.json');
  const prevMain = path.join(local, 'program.prev', 'app', 'main.js');
  const state = { day: '', checks: 0, bad: [], tries: {}, failSince: 0, manual: null, hold: 0, ...(readJson(stateFile) || {}) };
  if (!state.tries || typeof state.tries !== 'object') state.tries = {};
  if (!Array.isArray(state.bad)) state.bad = [];
  const saveState = () => writeJson(stateFile, state);
  let cfg = loadConfig();
  let timer = null, pollTimer = null, checking = null, ready = null, applying = false, healthPending = null, asked = false;
  let toRestore = null, scriptBusy = false;

  const enabled = () => !!cfg.feed && settings.autoUpdate !== false;
  const zipOf = (v) => path.join(dir, `update-${v}.zip`);
  const held = () => Number(state.hold) > Date.now();

  // A try that did not work. Tries are counted before each handover, so here only: never again
  // (a version that did not start, or the second failed try), and in any case not before tomorrow.
  function failed(version, step, forever) {
    const tries = state.tries[version] || 0;
    if ((forever || tries >= 2) && !state.bad.includes(version)) state.bad.push(version);
    state.hold = Date.now() + T.hold;
    log('update-failed', { version, step, tries, never: state.bad.includes(version) ? 1 : undefined });
    saveState();
    if (ready && state.bad.includes(ready.version)) ready = null;
  }

  // ---- what an earlier run left: a finished, failed, cut-off or never-started update -----------
  function looksBack() {
    const result = readJson(resultFile);
    const pending = readJson(pendingFile);
    const phase = readJson(phaseFile);
    if (result && result.version) {
      if (result.outcome === 'restored') log('update-restored', { version: result.version });
      else if (result.outcome !== 'ok') failed(result.version, result.outcome, result.outcome === 'rolled-back');
      remove(resultFile); remove(pendingFile); remove(phaseFile);
      return;
    }
    if (!pending) { remove(phaseFile); return; }
    const step = pending.token && phase && phase.token === pending.token ? String(phase.phase || '') : '';
    // the new version is up and its installer had finished: say "I am up" (the script, if it is
    // still waiting, then reports ok; if the PC went off meanwhile, this is the end of it)
    if (pending.mode !== 'restore' && pending.version === current && pending.from !== current && (step === 'installed' || step === 'starting')) { healthPending = pending; return; }
    // the script is still at work (somebody started the app meanwhile): leave everything alone
    if (step && phase.pid && pidAlive(phase.pid) && Date.now() - Date.parse(phase.at || 0) < 3 * HOUR) {
      scriptBusy = true;
      log('update-wait', { version: pending.version, why: 'script' });
      return;
    }
    // the script ended without a result: blocked before it began, killed, or the PC went off
    remove(pendingFile); remove(phaseFile);
    if (pending.mode === 'restore') { log('update-restored', { version: pending.version, ok: 0, step: step || 'no-start' }); return; }
    const cut = step === 'installing' || step === 'restoring' || ((step === 'installed' || step === 'starting') && pending.version !== current);
    failed(pending.version, cut ? `cut-off-${step}` : step ? `stopped-${step}` : 'no-start', false);
    if (cut) toRestore = pending;                    // the program folder may be half old, half new
  }

  // ---- looking ----------------------------------------------------------------------------
  async function check({ manual = false } = {}) {
    if (!cfg.feed) return { outcome: 'off' };
    if (!manual) {
      if (state.day !== today()) { state.day = today(); state.checks = 0; }
      if (state.checks >= T.cap) { log('update-check', { skipped: 'cap' }); return { outcome: 'cap' }; }
      state.checks++;
      saveState();
    }
    let offer;
    try {
      const m = await get(cfg.feed + 'latest.json', { max: MANIFEST_MAX, stall: T.stall });
      const s = await get(cfg.feed + 'latest.json.sig', { max: SIG_MAX, stall: T.stall });
      const sig = Buffer.from(s.body.toString('utf8').trim(), 'base64');
      let good = false;
      try { good = sig.length === 64 && crypto.verify(null, m.body, cfg.key, sig); } catch { good = false; }
      if (!good) throw failure('bad-signature');
      offer = readManifest(m.body, cfg.feed, current);
    } catch (e) {
      log('update-check', { ok: 0, why: e.code || 'error' });
      return { outcome: 'failed' };
    }
    if (offer.newer < 0) { log('update-check', { ok: 1, latest: offer.version, refused: 'older' }); return { outcome: 'current' }; }
    if (offer.newer === 0) { log('update-check', { ok: 1, latest: offer.version, result: 'same' }); return { outcome: 'current' }; }
    if (state.bad.includes(offer.version)) { log('update-check', { ok: 1, latest: offer.version, refused: 'failed-before' }); return { outcome: 'current' }; }
    if (offer.minFrom && compareVersions(current, offer.minFrom) < 0) {
      // this one cannot be reached from here by itself: the teacher installs it by hand
      log('update-check', { ok: 1, latest: offer.version, refused: 'needs-manual' });
      state.manual = { version: offer.version, url: offer.page || offer.zipUrl };
      saveState();
      return { outcome: 'manual' };
    }
    log('update-check', { ok: 1, latest: offer.version, result: 'newer' });
    return download(offer);
  }

  async function download(offer) {
    fs.mkdirSync(dir, { recursive: true });
    const zip = zipOf(offer.version), part = zip + '.part', meta = part + '.json';
    // done before?
    if (sizeOf(zip) === offer.size && (await sha256File(zip).catch(() => '')) === offer.sha256) return downloaded(offer, zip);
    remove(zip);
    // leftovers of another version
    for (const f of fs.readdirSync(dir)) if (/^update-.*\.zip(\.part(\.json)?)?$/.test(f) && !f.startsWith(`update-${offer.version}.zip`)) remove(path.join(dir, f));
    const was = readJson(meta);
    if (!was || was.sha256 !== offer.sha256 || was.size !== offer.size) { remove(part); writeJson(meta, { version: offer.version, sha256: offer.sha256, size: offer.size }); }
    let have = Math.max(0, sizeOf(part));
    if (have > offer.size) { remove(part); have = 0; }
    let fd = null;
    try {
      if (have < offer.size) {
        fd = fs.openSync(part, 'a');
        await get(offer.zipUrl, {
          range: have,
          stall: T.stall,
          onStart: (status, headers) => {
            if (status === 200 && have > 0) { fs.ftruncateSync(fd, 0); have = 0; }           // the server starts over: so do we
            else if (status === 206) {
              const cr = String(headers['content-range'] || headers['Content-Range'] || '');
              if (!cr.startsWith(`bytes ${have}-`)) throw failure('bad-range');
            }
          },
          onData: (chunk) => {
            if (have + chunk.length > offer.size) throw failure('too-big');
            fs.writeSync(fd, chunk);
            have += chunk.length;
          },
        });
        fs.closeSync(fd); fd = null;
      }
      if (sizeOf(part) !== offer.size) throw failure('short');
      if ((await sha256File(part)) !== offer.sha256) { remove(part); throw failure('bad-hash'); }
      fs.renameSync(part, zip);
      remove(meta);
    } catch (e) {
      if (fd !== null) { try { fs.closeSync(fd); } catch { /* ignore */ } }
      if (['too-big', 'bad-range', 'bad-hash'].includes(e.code)) remove(part);       // never resumed from
      log('update-download', { ok: 0, version: offer.version, why: e.code || 'error', have: Math.round(Math.max(0, sizeOf(part)) / 1000) + 'KB' });
      if (!state.failSince) state.failSince = Date.now();
      if (Date.now() - state.failSince >= T.failDays * DAY) state.manual = { version: offer.version, url: offer.page || offer.zipUrl };
      saveState();
      return { outcome: 'failed', version: offer.version };
    }
    return downloaded(offer, zip);
  }

  function downloaded(offer, zip) {
    state.failSince = 0;
    state.manual = null;
    saveState();
    if (!ready || ready.version !== offer.version) log('update-download', { ok: 1, version: offer.version, size: Math.round(offer.size / 1000) + 'KB' });
    ready = { ...offer, zip };
    waitForQuiet();
    return { outcome: 'ready', version: offer.version };
  }

  // ---- handing over -------------------------------------------------------------------------
  const installedHere = () => {
    const prog = path.join(local, 'program').toLowerCase();
    return path.resolve(root).toLowerCase() === prog && process.execPath.toLowerCase().startsWith(local.toLowerCase() + path.sep);
  };

  function waitForQuiet() {
    clearInterval(pollTimer);
    let said = false, saidHold = false;
    pollTimer = setInterval(() => {
      if (!ready || applying || scriptBusy || !(enabled() || (asked && cfg.feed))) return;
      if (held()) { if (!saidHold) { saidHold = true; log('update-wait', { version: ready.version, why: 'hold' }); } return; }
      if (!isIdle(T.quiet)) { if (!said) { said = true; log('update-wait', { version: ready.version, why: 'busy' }); } return; }
      clearInterval(pollTimer); pollTimer = null;
      apply().catch(() => { applying = false; });
    }, T.poll);
  }

  async function apply() {
    if (!ready || applying || scriptBusy || held()) return;
    if (!installedHere()) { log('update-skip', { version: ready.version, why: 'not-installed' }); ready = null; return; }
    applying = true;
    const offer = ready;
    // the file may have changed since it was checked
    if (sizeOf(offer.zip) !== offer.size || (await sha256File(offer.zip).catch(() => '')) !== offer.sha256) {
      remove(offer.zip);
      log('update-skip', { version: offer.version, why: 'changed' });
      ready = null; applying = false;
      return;
    }
    if (!isIdle(T.quiet)) { applying = false; waitForQuiet(); return; }      // something started meanwhile
    // counted before the handover: a try that never reports back still counts
    state.tries[offer.version] = (state.tries[offer.version] || 0) + 1;
    saveState();
    let started = false;
    try {
      started = await handOver({ mode: 'apply', version: offer.version, notes: offer.notes, zip: offer.zip });
    } catch (e) { started = false; }
    if (!started) {
      failed(offer.version, 'no-start', false);       // the app stays on; not again before tomorrow
      applying = false;
      if (ready) waitForQuiet();
      return;
    }
    log('update-apply', { version: offer.version, from: current });
    stop();
    setTimeout(() => app.quit(), 200);
  }

  // A start found the program folder cut off in the middle of an update: put the old one back.
  async function restore(pending) {
    if (!fs.existsSync(prevMain)) { log('update-restored', { version: pending.version, ok: 0, why: 'no-backup' }); return; }
    if (!installedHere()) { log('update-restored', { version: pending.version, ok: 0, why: 'not-installed' }); return; }
    let started = false;
    try { started = await handOver({ mode: 'restore', version: pending.version, notes: '', zip: '' }); } catch { started = false; }
    if (!started) { log('update-restored', { version: pending.version, ok: 0, why: 'no-start' }); return; }
    stop();
    setTimeout(() => app.quit(), 200);
  }

  // Starts update-apply.ps1 and waits until it says "begin" (phase.json with our token). Returns
  // false (and withdraws pending.json, so a late script does nothing) when it does not.
  async function handOver({ mode, version, notes, zip }) {
    const token = crypto.randomBytes(12).toString('hex');
    const script = path.join(dir, 'apply.ps1');
    fs.mkdirSync(dir, { recursive: true });
    fs.copyFileSync(APPLY_SCRIPT, script);           // the program folder is about to be replaced
    remove(resultFile); remove(phaseFile);
    remove(path.join(dir, `health-${version}.ok`));
    writeJsonOrThrow(argsFile, {
      mode, token, zip, version, from: current, local, electron: process.execPath, program: path.resolve(root), updates: dir,
      parentPid: process.pid, healthSeconds: Math.round(T.health / 1000), shortcutDir: process.env.MDBF_SHORTCUT_DIR || '',
    });
    writeJsonOrThrow(pendingFile, { mode, version, from: current, notes, token, at: new Date().toISOString() });
    try {
      await launchOutside(script, argsFile);
    } catch {
      remove(pendingFile);
      log('update-skip', { version, why: 'spawn' });
      return false;
    }
    const until = Date.now() + T.handshake;
    while (Date.now() < until) {
      const p = readJson(phaseFile);
      if (p && p.token === token && p.pid) return true;
      await sleep(250);
    }
    remove(pendingFile);
    log('update-skip', { version, why: 'no-begin' });
    return false;
  }

  // The script must outlive this app. A child of ours dies with us (Node keeps its children in a
  // job), and a "detached" powershell.exe gets no console and does nothing; so a short-lived
  // powershell (the same script with -Spawn, run with -File like any script: no -EncodedCommand)
  // starts the real run with Start-Process, outside that job, and ends.
  function launchOutside(script, args) {
    const ps = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
    return new Promise((resolve, reject) => {
      const child = spawn(ps, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', script, '-Spawn', '-ArgsFile', args],
        { stdio: 'ignore', windowsHide: true });
      child.on('error', reject);
      child.on('exit', (code) => (code === 0 ? resolve() : reject(new Error(`launcher ${code}`))));
    });
  }

  // ---- the new version is up ----------------------------------------------------------------
  // Called once the windows are there. After a few quiet seconds: "I am up" for the script,
  // one bubble for the teacher.
  function appReady() {
    if (!healthPending) return;
    const p = healthPending;
    healthPending = null;
    setTimeout(() => {
      try { fs.writeFileSync(path.join(dir, `health-${current}.ok`), new Date().toISOString()); } catch { /* the script will roll back */ }
      remove(pendingFile);
      delete state.tries[current];
      state.hold = 0;
      saveState();
      log('update-applied', { version: current, from: p.from });
      notify({ kind: 'applied', head: `새 버전으로 바뀌었어요 (${current})`, body: p.notes || '' });
    }, T.stable);
  }

  // ---- schedule -----------------------------------------------------------------------------
  function schedule(ms) {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      timer = null;
      if (!enabled()) return;
      const r = await run({});
      if (!enabled()) return;
      schedule(r && r.outcome === 'failed' ? T.retry : Math.max(T.every / 2, T.every + (Math.random() * 2 - 1) * T.jitter));
    }, Math.max(0, ms));
  }
  function run(opts) {
    if (!checking) checking = check(opts).catch(() => ({ outcome: 'failed' })).finally(() => { checking = null; });
    return checking;
  }
  function start() {
    looksBack();
    // a half-replaced program folder is put right even when updates are off now
    if (toRestore) { const p = toRestore; toRestore = null; setTimeout(() => { restore(p).catch(() => {}); }, 3000); return; }
    if (!cfg.feed) { log('update-off', { why: cfg.why }); return; }
    if (settings.autoUpdate === false) { log('update-off', { why: 'setting' }); return; }
    // a download finished in an earlier run: hand it over when quiet, without asking the feed again
    schedule(T.start);
  }
  function stop() { clearTimeout(timer); timer = null; clearInterval(pollTimer); pollTimer = null; }

  function setAuto(on) {
    settings.autoUpdate = !!on;
    saveSettings();
    log('setting', { autoUpdate: on ? 1 : 0 });
    if (on) { if (!timer && !checking) schedule(5000); if (ready) waitForQuiet(); } else stop();
  }

  async function checkNow() {
    if (!cfg.feed) return;
    asked = true;                                  // asked by hand: also when 자동 업데이트 is off
    if (ready) { notify({ kind: 'info', head: `새 버전(${ready.version}) 받아 두었어요`, body: '쉬는 동안 바꿔 둘게요' }); waitForQuiet(); return; }
    notify({ kind: 'info', head: '새 버전이 있는지 볼게요', body: '' });
    const r = await run({ manual: true });
    const say = {
      current: { head: `지금 쓰는 버전(${current})이 최신이에요`, body: '' },
      ready: { head: `새 버전(${r.version || ''}) 받아 두었어요`, body: '쉬는 동안 바꿔 둘게요' },
      manual: { head: '새 버전은 직접 설치해야 해요', body: '메뉴의 "직접 받기"를 눌러 주세요' },
    }[r.outcome] || { head: '지금은 확인하지 못했어요', body: '나중에 다시 해 볼게요' };
    notify({ kind: 'info', ...say });
  }

  function menuItems() {
    const items = [{ label: `몽당분필 뚝딱 ${current}`, enabled: false }];
    if (cfg.feed) {
      items.push({ label: '자동 업데이트', type: 'checkbox', checked: settings.autoUpdate !== false, click: (m) => setAuto(m.checked) });
      items.push({ label: '지금 업데이트 확인', click: () => { checkNow().catch(() => {}); } });
      if (state.manual && state.manual.url && compareVersions(state.manual.version, current) > 0) {
        const { url, version } = state.manual;
        items.push({ label: `새 버전 ${version} 직접 받기`, click: () => { if (allowedUrl(url)) shell.openExternal(url); } });
      }
    }
    return items;
  }

  return { start, stop, appReady, checkNow, menuItems, setAuto, get configured() { return !!cfg.feed; } };
}

module.exports = { createUpdater, compareVersions, parseVersion };
