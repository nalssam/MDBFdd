// Bridge to the Python worker (backend/worker.py, see backend/PROTOCOL.md).
// One long-lived process, JSON Lines over stdin/stdout. If it cannot be started the app
// still runs: every request then fails with a message that says how to fix it.

const { spawn } = require('child_process');
const { EventEmitter } = require('events');
const fs = require('fs');
const path = require('path');
const readline = require('readline');

const ROOT = path.resolve(__dirname, '..');
const LOCAL = path.join(process.env.LOCALAPPDATA || path.join(require('os').homedir(), 'AppData', 'Local'), 'mdbf-ttukttak');

// The worker's Python. Since 0.3.2: <LOCAL>\pyrt\python.exe, the python.org build itself (signed
// by the Python Software Foundation), started directly. Up to 0.3.1 it was a venv whose
// Scripts\python.exe is a small unsigned launcher written at install time; PCs with application
// control (Smart App Control, WDAC) refuse to run that. The venv is still used when it is all
// there is (an update on its way, a development PC set up with setup.ps1).
const NEW_PYTHON = path.join(LOCAL, 'pyrt', 'python.exe');
const OLD_PYTHON = path.join(LOCAL, 'venv', 'Scripts', 'python.exe');
function findPython() {
  const candidates = [process.env.MDBF_PYTHON, NEW_PYTHON, OLD_PYTHON].filter(Boolean);
  return candidates.find((p) => fs.existsSync(p)) || null;
}

// What 0.3.1 ran on (<LOCAL>\venv and the Python uv had fetched into <LOCAL>\python) is of no use
// once the new runtime is there. The installer removes both on a hand-made install; after an
// automatic update it must not (a new version that does not come up is rolled back to the old
// program, which needs the venv), so the app does it later: only when it is the installed copy,
// runs on the new runtime, and no update is in the air (updates\pending.json gone, the update
// script not at work, its last result not a failure). Only these two folders, only inside LOCAL.
function removeOldRuntime({ root, updatesDir, log } = {}) {
  try {
    const installed = path.resolve(root || ROOT).toLowerCase() === path.join(LOCAL, 'program').toLowerCase()
      && process.execPath.toLowerCase().startsWith(LOCAL.toLowerCase() + path.sep);
    if (!installed || process.env.MDBF_PYTHON || !fs.existsSync(NEW_PYTHON)) return false;
    // real folders only (a link to somewhere else is left alone); and not a venv made from a Python
    // outside LOCAL (setup.ps1 on a development PC: pyvenv.cfg "home" points elsewhere), as install.ps1
    const mine = (dir) => {
      try {
        const st = fs.lstatSync(dir);
        if (!st.isDirectory() || st.isSymbolicLink()) return false;
        if (path.basename(dir) !== 'venv') return true;
        const cfg = fs.readFileSync(path.join(dir, 'pyvenv.cfg'), 'utf8');
        const home = (/^\s*home\s*=\s*(.+?)\s*$/m.exec(cfg) || [])[1] || '';
        return !home || home.toLowerCase().startsWith(LOCAL.toLowerCase() + path.sep);
      } catch (e) { return e.code === 'ENOENT' ? fs.existsSync(dir) && path.basename(dir) === 'venv' : false; }
    };
    const old = ['venv', 'python'].map((name) => path.join(LOCAL, name)).filter(mine);
    if (!old.length) return false;
    const read = (name) => { try { return JSON.parse(fs.readFileSync(path.join(updatesDir, name), 'utf8')); } catch { return null; } };
    if (updatesDir) {
      if (fs.existsSync(path.join(updatesDir, 'pending.json'))) return false;
      const phase = read('phase.json');
      if (phase && phase.phase !== 'done') return false;
      const result = read('result.json');
      if (result && result.outcome !== 'ok') return false;
    }
    for (const dir of old) {
      fs.rm(dir, { recursive: true, force: true, maxRetries: 2 }, (err) => {
        if (log) log('old-runtime', { folder: path.basename(dir), removed: err ? 0 : 1 });
      });
    }
    return true;
  } catch { return false; }
}

class Backend extends EventEmitter {
  constructor({ logFile } = {}) {
    super();
    this.proc = null;
    this.nextId = 1;
    this.pending = new Map();      // id -> { resolve, reject, onEvent, stream }
    this.ready = null;
    this.logFile = logFile;
    this.stopping = false;
  }

  // backend.log keeps its newer half once it passes 300 KB (as app.log does)
  log(line) {
    if (!this.logFile) return;
    const text = `[${new Date().toISOString()}] ${line}\n`;
    try {
      if (this.logSize === undefined) { try { this.logSize = fs.statSync(this.logFile).size; } catch { this.logSize = 0; } }
      if (this.logSize + text.length > 300 * 1024) {
        const old = fs.readFileSync(this.logFile, 'utf8');
        const cut = old.indexOf('\n', Math.floor(old.length / 2));
        const keep = cut >= 0 ? old.slice(cut + 1) : '';
        fs.writeFileSync(this.logFile, keep);
        this.logSize = Buffer.byteLength(keep);
      }
      fs.appendFileSync(this.logFile, text);
      this.logSize += Buffer.byteLength(text);
    } catch { /* the log must never get in the way */ }
  }

  start() {
    if (this.ready) return this.ready;
    this.ready = new Promise((resolve, reject) => {
      const python = findPython();
      const worker = path.join(ROOT, 'backend', 'worker.py');
      if (!python) return reject(new Error('처리 엔진이 아직 설치되지 않았어요. 설치.bat을 다시 실행해 주세요. (개발 폴더에서는 setup.ps1)'));
      if (!fs.existsSync(worker)) return reject(new Error('backend/worker.py를 찾을 수 없어요.'));
      this.log('spawn the worker');
      // The file is there but Windows would not start it: an application control policy (os error
      // 4551 or 1260 reaches Node as UNKNOWN) or a security program (EPERM, EACCES). Node throws
      // most of these from spawn() itself; only a few (EACCES, ENOENT, ...) come as an 'error' event.
      const spawnFailure = (e) => {
        this.log(`worker spawn error ${e.code || ''} ${e.errno || ''}`);
        if (['UNKNOWN', 'EACCES', 'EPERM'].includes(e.code)) {
          return new Error('이 PC의 보안 정책이 처리 엔진(python.exe)을 막은 것 같아요. 전산 담당 선생님께 문의해 주세요. (읽어보세요.txt의 "보안 프로그램이 막는 PC")');
        }
        return new Error(`처리 엔진을 시작하지 못했어요: ${e.message}`);
      };
      // -s: never the per-user site-packages (%APPDATA%\Python\...), so that what a teacher installed
      // with "pip install --user" cannot reach the worker (python313._pth shuts out PYTHONPATH and
      // other Pythons, but not this)
      let proc;
      try {
        proc = spawn(python, ['-s', '-X', 'utf8', '-u', worker], {
          cwd: path.join(ROOT, 'backend'),
          env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
          windowsHide: true,
        });
      } catch (e) {
        return reject(spawnFailure(e));
      }
      this.proc = proc;
      let settled = false;
      const fail = (err) => {
        if (!settled) { settled = true; reject(err); }
        if (this.proc !== proc) return;            // an older worker (given up on): what is pending belongs to its successor
        for (const [, p] of this.pending) p.reject(err);
        this.pending.clear();
        this.proc = null;
        this.ready = null;
      };
      proc.on('error', (e) => fail(spawnFailure(e)));
      proc.on('exit', (code) => {
        this.log(`worker exit ${code}`);
        if (!this.stopping) fail(new Error('처리 엔진이 멈췄어요. 다시 시도해 주세요.'));
      });
      proc.stderr.setEncoding('utf8');
      proc.stderr.on('data', (d) => {
        // onnxruntime's native lines arrive as UTF-16 with colour codes: keep the text only
        const text = String(d).replace(/\u0000/g, '').replace(/\u001b\[[0-9;]*m/g, '').trimEnd();
        if (text) this.log(`stderr ${text}`);
      });
      const rl = readline.createInterface({ input: proc.stdout, crlfDelay: Infinity });
      rl.on('line', (line) => {
        line = line.trim();
        if (!line) return;
        let msg;
        try { msg = JSON.parse(line); } catch { this.log(`non-json stdout: ${line.slice(0, 300)}`); return; }
        if (msg.event === 'ready') { if (!settled) { settled = true; clearTimeout(timer); resolve(msg); } return; }
        if (this.proc !== proc) return;            // a line of an older worker is nobody's answer
        const p = this.pending.get(msg.id);
        if (!p) return;
        if (p.stream && msg.event) { p.onEvent && p.onEvent(msg); return; }
        this.pending.delete(msg.id);
        if (msg.ok === false) p.reject(new Error(msg.message || msg.error || '처리하지 못했어요'));
        else p.resolve(msg);
      });
      // too slow to start: given up on and ended, so it does not live on beside the next worker
      const timer = setTimeout(() => {
        if (settled) return;
        fail(new Error('처리 엔진이 응답하지 않아요.'));
        try { proc.kill(); } catch { /* ignore */ }
      }, 30000);
      proc.once('exit', () => clearTimeout(timer));
    });
    const attempt = this.ready;
    attempt.catch(() => { if (this.ready === attempt) this.ready = null; });   // let the next request try again
    return attempt;
  }

  async send(payload, { stream = false, onEvent } = {}) {
    await this.start();
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject, onEvent, stream });
      this.proc.stdin.write(JSON.stringify({ id, ...payload }) + '\n', 'utf8');
    });
  }

  // opts: intent = the job the teacher already picked (files let go on a spirit: one of the
  // photo jobs; "diet", 용량 줄이기, takes documents as well),
  // hint: false = do not look into the photos for a recommendation,
  // merge_many: false = ask instead of gathering 2+ photos / PDFs into one PDF at once
  plan(paths, opts = {}) {
    const req = { cmd: 'plan', paths, hint: opts.hint !== false, merge_many: opts.merge_many !== false };
    if (opts.intent) req.intent = opts.intent;
    return this.send(req);
  }

  // Resolves with the final {done, count, errors} line; progress/result/error arrive via onEvent.
  run(action, files, options, onEvent) {
    return this.send({ cmd: 'run', action, files, options: options || {} }, { stream: true, onEvent });
  }

  stop() {
    this.stopping = true;
    if (!this.proc) return;
    try { this.proc.stdin.write(JSON.stringify({ id: 0, cmd: 'shutdown' }) + '\n'); } catch { /* ignore */ }
    const proc = this.proc;
    setTimeout(() => { try { proc.kill(); } catch { /* ignore */ } }, 2500);
  }
}

// ---------------------------------------------------------------------------------------
// Stand-in used with MDBF_MOCK=1 (UI development without Python). It plans by the rules of
// backend/PROTOCOL.md (R1-R8) but looks at file names only (and at the size in the header of
// a PNG / JPG, for the grids of a 협동화), and "produces" copies of the input in the temp folder.
//   what the real planner sees in a photo is read off its name here:
//     얼굴 / face / class / 단체 -> a face (당이 is recommended), logo / 로고 -> a small graphic (분이)
//     큰 / big -> longer than 1600 px (분이 cannot enlarge it)
//   what the real engine finds out while it works:
//     작은 / small / tiny -> 용량 줄이기 leaves the file as it is (a result with `unchanged`)
//   MDBF_MOCK_PLAN_MS=<ms>  delay every plan answer (to test what happens while a plan is out)
//   MDBF_MOCK_STEP_MS=<ms>  length of one progress step of a run (350)
// ---------------------------------------------------------------------------------------
const LIMIT = 10_000_000;
// labels and actors as in backend/ttukttak/config.py ACTIONS
// (actor ids: dangi 당이 = the pink one, buni 분이 = the blue one; rope = 필이 on a spring,
//  pencil = 당이 with a paint brush, grad = all four around a painting)
const ALT = {
  cutout: { action: 'cutout', label: '누끼 따기', actor: 'pili' },
  face_blur: { action: 'face_blur', label: '얼굴 블러', actor: 'dangi' },
  upscale: { action: 'upscale', label: '해상도 키우기', actor: 'buni' },
  to_jpg: { action: 'to_jpg', label: 'JPG로 바꾸기', actor: 'mongi' },
  images_to_pdf: { action: 'images_to_pdf', label: 'PDF로 모으기', actor: 'mongi' },
  hwp_to_pdf: { action: 'hwp_to_pdf', label: 'PDF로 바꾸기', actor: 'mongi' },
  office_to_pdf: { action: 'office_to_pdf', label: 'PDF로 바꾸기', actor: 'mongi' },
  pdf_compress: { action: 'pdf_compress', label: '용량 줄이기', actor: 'rope' },
  hwp_slim: { action: 'hwp_slim', label: '용량 줄이기', actor: 'rope' },
  diet: { action: 'diet', label: '용량 줄이기', actor: 'rope' },
  coloring: { action: 'coloring', label: '컬러링 도안', actor: 'pencil' },
  mural: { action: 'mural', label: '협동화', actor: 'grad' },
  pdf_merge: { action: 'pdf_merge', label: 'PDF로 모으기', actor: 'mongi' },
  pdf_to_images: { action: 'pdf_to_images', label: '이미지로 바꾸기', actor: 'mongi' },
};
// what the teacher can pick for a photo, in the order the spirits stand in; also every "intent"
const PHOTO_ACTIONS = ['cutout', 'upscale', 'face_blur', 'images_to_pdf', 'diet', 'coloring', 'mural'];
const INTENTS = PHOTO_ACTIONS;
const PHOTO_ALTS = ['cutout', 'upscale', 'face_blur', 'images_to_pdf'];           // the "다른 걸로" offers after a photo job stay the four of 0.2
const PDF_CHOICES = ['pdf_to_images', 'pdf_compress'];
const MERGE_ACTIONS = ['pdf_merge', 'images_to_pdf'];
const DIET_ACTIONS = ['diet', 'pdf_compress', 'hwp_slim'];                        // 용량 줄이기, by kind of file
const ONE_IMAGE_PDF_LABEL = 'PDF로 만들기';
const UPSCALE_PHOTO_NOTE = '로고·그림에 좋아요. 사진은 그림처럼 바뀌어요';
const MADE_REASON = '전에 만든 결과라서 뺐어요';
const NO_DIET_REASON = '이 파일은 용량을 줄일 수 없어요';
const PHOTO_ONLY_REASON = '사진만 할 수 있어요';
const JPG_EXTS = ['.jpg', '.jpeg', '.jfif', '.jpe'];
const EXTS = {
  image: [...JPG_EXTS, '.png', '.webp', '.bmp', '.gif', '.tif', '.tiff', '.heic', '.heif', '.avif'],
  hwp: ['.hwp', '.hwpx'],
  pdf: ['.pdf'],
  office: ['.ppt', '.pptx', '.pps', '.ppsx', '.doc', '.docx', '.xls', '.xlsx', '.xlsm'],
};
// Office files that are a zip of parts: the ones 용량 줄이기 can shrink. The old binary formats
// are refused with a hint (backend/ttukttak/diet_ooxml.py).
const OOXML_EXTS = ['.pptx', '.ppsx', '.docx', '.xlsx', '.xlsm'];
const OLD_OFFICE = { '.ppt': ['파워포인트', '.pptx'], '.pps': ['파워포인트', '.ppsx'], '.doc': ['워드', '.docx'], '.xls': ['엑셀', '.xlsx'] };
const oldOfficeReason = (ext) => `옛 형식(${ext}) 문서는 줄일 수 없어요. ${OLD_OFFICE[ext][0]}에서 ${OLD_OFFICE[ext][1]}로 저장한 뒤 다시 넣어 주세요`;
const kindOf = (f) => { const e = path.extname(f).toLowerCase(); return Object.keys(EXTS).find((k) => EXTS[k].includes(e)) || null; };
const sizeOf = (f) => { try { return fs.statSync(f).size; } catch { return 0; } };
// as paths.human_size in backend/ttukttak/paths.py (1000-based)
const humanSize = (n) => (n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}MB` : n >= 1_000 ? `${Math.round(n / 1_000)}KB` : `${n}B`);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
// file names of a folder in the engine's order (paths.natural_key: lower case, digit runs as
// numbers, the rest by code point), so what is reported comes in the same order
const naturalKey = (name) => name.toLowerCase().split(/(\d+)/).map((t, i) => (i % 2 ? Number(t) : t));
function naturalOrder(a, b) {
  const x = naturalKey(a), y = naturalKey(b);
  for (let i = 0; i < Math.min(x.length, y.length); i++) if (x[i] !== y[i]) return x[i] < y[i] ? -1 : 1;
  return x.length - y.length;
}
const labelFor = (action, count) => (action === 'images_to_pdf' && count === 1 ? ONE_IMAGE_PDF_LABEL : ALT[action].label);
const isBig = (f) => /큰|big/i.test(path.basename(f));
const lookOf = (f) => (/얼굴|face|class|단체/i.test(path.basename(f)) ? 'face' : /logo|로고/i.test(path.basename(f)) ? 'graphic' : 'other');

// the "header probe": a picture that is no picture is skipped whatever is planned
function pictureProblem(f) {
  let head;
  try {
    const fd = fs.openSync(f, 'r');
    head = Buffer.alloc(12);
    const n = fs.readSync(fd, head, 0, 12, 0);
    fs.closeSync(fd);
    head = head.subarray(0, n);
  } catch { return '파일을 열 수 없어요. 다른 프로그램에서 쓰는 중일 수 있어요'; }
  const e = path.extname(f).toLowerCase();
  const starts = (...bytes) => bytes.every((b, i) => head[i] === b);
  const ok = e === '.png' ? starts(0x89, 0x50, 0x4e, 0x47)
    : JPG_EXTS.includes(e) ? starts(0xff, 0xd8)
      : e === '.gif' ? starts(0x47, 0x49, 0x46)
        : e === '.bmp' ? starts(0x42, 0x4d)
          : e === '.webp' ? starts(0x52, 0x49, 0x46, 0x46)
            : head.length > 0;
  return ok ? null : '이미지를 열 수 없어요';
}

// choice / alternative objects for photo jobs, fitted to these pictures (as planner._photo_refs)
function photoRefs(names, imgs) {
  const n = imgs.length, big = imgs.filter(isBig).length;
  return names.map((name) => {
    const ref = { ...ALT[name], label: labelFor(name, n) };
    if (name === 'upscale' && big) {
      if (big === n) { ref.note = '이미 큰 사진이라 못 키워요'; ref.disabled = true; } else ref.note = `큰 사진 ${big}장은 못 키워요`;
    }
    return ref;
  });
}
const refs = (names) => names.map((n) => ({ ...ALT[n] }));

// `alternatives` of a result: what else could be done with the same source(s) (as planner.alternatives_after)
function alternativesAfter(action, files, thisFile) {
  const merged = thisFile === null;
  const sources = merged ? files : [thisFile];
  const kinds = [...new Set(sources.map(kindOf))];
  if (kinds.length !== 1) return [];
  let names = [];
  if (kinds[0] === 'image') {
    names = merged ? PHOTO_ALTS.filter((a) => a !== 'images_to_pdf') : [...PHOTO_ALTS];
    if (!sources.some((f) => JPG_EXTS.includes(path.extname(f).toLowerCase()))) names.push('to_jpg');
  } else if (kinds[0] === 'pdf') names = [...PDF_CHOICES];
  else if (kinds[0] === 'hwp' && !merged) names = sizeOf(thisFile) > LIMIT ? ['hwp_to_pdf', 'hwp_slim'] : ['hwp_to_pdf'];
  return names.filter((n) => n !== action).map((n) => ({ ...ALT[n], label: labelFor(n, sources.length) }));
}

// what an opened-up folder leaves out (as planner._earlier_results, by names only: the mock
// cannot read the marks the real engine writes into 사진.pdf / 문서.jpg, so those same-name
// pairs are not recognised here). Map file -> reason.
const BLURRED_REASON = '블러한 사진이 있어서 원본은 뺐어요';
const GRID_NAME = '협동화_\\d+x\\d+';                  // 사진_협동화_4x3.pdf, 사진_협동화_4x3_지도.png
const MADE = [
  ['모음', ['.pdf'], ['image', 'pdf']], ['묶음', ['.pdf'], ['image']], ['합침', ['.pdf'], ['image', 'pdf']],
  ['압축', ['.pdf'], ['pdf']], ['압축', ['.hwp', '.hwpx'], ['hwp']],
  ['압축', [...JPG_EXTS, '.png'], ['image']], ['압축', OOXML_EXTS, ['office']],      // (a JPG keeps its own ending: 사진_압축.jpeg)
  ['누끼', ['.png'], ['image']], ['블러', ['.jpg', '.png'], ['image']], ['4배', ['.png'], ['image']],
  ['도안', ['.png'], ['image']], [GRID_NAME, ['.pdf'], ['image']], [`${GRID_NAME}_지도`, ['.png'], ['image']],
];
const MADE_SUFFIX = new RegExp(`_(모음|묶음|합침|압축|누끼|블러|4배|도안|${GRID_NAME}(?:_지도)?)$`);
function earlierResults(inside, preferBlurred = true, diet = false) {
  const stemOf = (f) => path.basename(f, path.extname(f)).toLowerCase();
  const strip = (t) => t.replace(/ \(\d+\)$/, '');
  const mtime = (f) => { try { return fs.statSync(f).mtimeMs; } catch { return 0; } };
  const siblings = (dir, stems, me, kinds) => inside.filter((o) => o !== me && path.dirname(o).toLowerCase() === dir.toLowerCase() && stems.includes(stemOf(o)) && (!kinds || kinds.includes(kindOf(o))));
  const out = new Map(), blurred = new Map();
  for (const f of inside) {
    const dir = path.dirname(f), stem = stemOf(f), base = strip(stem), ext = path.extname(f).toLowerCase();
    const m = MADE_SUFFIX.exec(base);
    const row = m && MADE.find(([suffix, exts]) => new RegExp(`^${suffix}$`).test(m[1]) && exts.includes(ext));
    let sources = row ? siblings(dir, [base.slice(0, m.index)], f, row[2]) : [];
    // as the planner: an Office result keeps its ending, and an .hwp result only comes from an .hwp
    if (row && (row[2][0] === 'office' || (row[2][0] === 'hwp' && ext === '.hwp'))) sources = sources.filter((o) => path.extname(o).toLowerCase() === ext);
    if (sources.length) {
      if (m[1] === '블러' && preferBlurred) for (const o of sources) blurred.set(o, [...(blurred.get(o) || []), f]);
      else out.set(f, MADE_REASON);
    } else if (ext === '.pdf' && !diet && siblings(dir, [stem, base], f, ['hwp', 'office']).length) out.set(f, MADE_REASON);
  }
  // first decide which blurred copies stand in, then mark the rest
  const kept = new Set();
  for (const [picture, copies] of blurred) {
    if (out.has(picture) && out.get(picture) !== BLURRED_REASON) continue;
    kept.add(copies.reduce((best, c) => (mtime(c) > mtime(best) ? c : best), copies[0]));
    out.set(picture, BLURRED_REASON);
  }
  for (const copies of blurred.values()) for (const c of copies) if (!kept.has(c) && !out.has(c)) out.set(c, MADE_REASON);
  return out;
}

// EXIF Orientation (1-8) out of a JPG's APP1 segment that starts at `at`, 1 if there is none
function exifOrientation(buf, at, n) {
  const len = buf.readUInt16BE(at + 2), t = at + 10;                        // t: the TIFF header after "Exif\0\0"
  if (len < 16 || at + 2 + len > n || buf.toString('latin1', at + 4, at + 8) !== 'Exif') return 1;
  const le = buf[t] === 0x49;
  const u16 = (o) => (le ? buf.readUInt16LE(o) : buf.readUInt16BE(o)), u32 = (o) => (le ? buf.readUInt32LE(o) : buf.readUInt32BE(o));
  const ifd = t + u32(t + 4);
  if (ifd + 2 > n) return 1;
  for (let k = 0, count = u16(ifd); k < count && ifd + 14 + k * 12 <= n; k++) if (u16(ifd + 2 + k * 12) === 0x0112) return u16(ifd + 10 + k * 12);
  return 1;
}

// (width, height) of a picture as it is seen (a JPG turned by its EXIF Orientation, as
// planner._probe), from its header: PNG and JPG only, anything else counts as a 4:3 photo.
// Enough for the grids of a 협동화, which depend on the shape alone.
function pictureSize(f) {
  try {
    const fd = fs.openSync(f, 'r');
    const buf = Buffer.alloc(256 * 1024);
    const n = fs.readSync(fd, buf, 0, buf.length, 0);
    fs.closeSync(fd);
    if (n >= 24 && buf[0] === 0x89 && buf[1] === 0x50) return [buf.readUInt32BE(16), buf.readUInt32BE(20)];
    if (n >= 4 && buf[0] === 0xff && buf[1] === 0xd8) {
      let i = 2, turned = false;
      while (i + 9 < n) {
        if (buf[i] !== 0xff) { i++; continue; }
        const m = buf[i + 1];
        if (m >= 0xc0 && m <= 0xcf && m !== 0xc4 && m !== 0xc8 && m !== 0xcc) {
          const w = buf.readUInt16BE(i + 7), h = buf.readUInt16BE(i + 5);
          return turned ? [h, w] : [w, h];
        }
        if (m === 0xff || m === 0xd8 || (m >= 0xd0 && m <= 0xd7) || m === 0x01) { i += 2; continue; }
        if (m === 0xe1) { try { turned = turned || exifOrientation(buf, i, n) >= 5; } catch { /* a broken EXIF block: not turned */ } }
        i += 2 + buf.readUInt16BE(i + 2);
      }
    }
  } catch { /* fall through */ }
  return [1600, 1200];
}

// the nine grids of a 협동화 for a picture of w x h, one of them recommended
// (as mural.plan_grids: one piece on an A4 sheet, numbers in mm)
const GRIDS = [[2, 2], [3, 3], [4, 3], [4, 4], [4, 5], [5, 4], [5, 5], [6, 5], [5, 6]];
function planGrids(w, h) {
  if (!(w > 0 && h > 0)) { w = 1600; h = 1200; }
  const all = GRIDS.map(([cols, rows]) => {
    const q = (w / cols) / (h / rows);
    let best = null;
    for (const [pw, ph] of [[210, 297], [297, 210]]) {
      const roomW = pw - 20, roomH = ph - 10 - 6 - 7;
      const pieceW = Math.min(roomW, roomH * q);
      if (!best || pieceW > best.pieceW + 1e-6) best = { pieceW, roomW, roomH };
    }
    const pieceH = best.pieceW / q;
    const fill = (best.pieceW * pieceH) / (best.roomW * best.roomH);
    const stretch = Math.max(q, 1 / q);
    const shape = stretch > 2 ? 'long' : fill >= 0.80 ? 'good' : 'ok';
    const note = shape === 'long' ? '조각이 길쭉해요' : shape === 'good' ? '종이에 꽉 차요' : fill < 0.62 ? '조각이 작게 나와요' : '';
    return { key: `${cols}x${rows}`, cols, rows, pieces: cols * rows, label: `${cols}×${rows} · ${cols * rows}조각`, note, warn: shape === 'long', shape, fit: fill };
  });
  const usable = all.some((c) => c.shape !== 'long') ? all.filter((c) => c.shape !== 'long') : all;
  const good = usable.some((c) => c.shape === 'good') ? usable.filter((c) => c.shape === 'good') : usable;
  const pick = good.reduce((a, b) => (Math.abs(b.pieces - 20) < Math.abs(a.pieces - 20) || (Math.abs(b.pieces - 20) === Math.abs(a.pieces - 20) && b.fit > a.fit) ? b : a));
  return all.map(({ key, cols, rows, label, note, warn }) => ({ key, cols, rows, label, note, warn, recommended: key === pick.key }));
}

const TINY_PDF = '%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]>>endobj\ntrailer<</Root 1 0 R/Size 4>>\n%%EOF\n';

class MockBackend extends EventEmitter {
  start() { return Promise.resolve({ event: 'ready', version: 'mock' }); }
  stop() {}

  async plan(paths, opts = {}) {
    const delay = Number(process.env.MDBF_MOCK_PLAN_MS || 0);
    if (delay > 0) await wait(delay);
    const intent = INTENTS.includes(opts.intent) ? opts.intent : null;
    const hint = opts.hint !== false, mergeMany = opts.merge_many !== false;

    // dropped paths -> files (folders opened up), each file once
    const files = [], skipped = [], seen = new Set(), leftOut = [];
    const preferBlurred = intent === null || intent === 'images_to_pdf';
    for (const p of paths || []) {
      let st = null;
      try { st = fs.statSync(p); } catch { /* gone */ }
      if (!st) { skipped.push({ file: p, reason: '파일을 찾을 수 없어요' }); continue; }
      let inside = [p];
      if (st.isDirectory()) {
        inside = fs.readdirSync(p).filter((n) => !/^[.~]/.test(n)).sort(naturalOrder).map((n) => path.join(p, n)).filter((f) => { try { return fs.statSync(f).isFile(); } catch { return false; } });
        if (!inside.length) skipped.push({ file: p, reason: '폴더가 비어 있어요', folder: true });
        const made = earlierResults(inside, preferBlurred, intent === 'diet');
        for (const f of inside) if (made.has(f)) leftOut.push({ file: f, reason: made.get(f) });
        inside = inside.filter((f) => !made.has(f));
      }
      for (const f of inside) {
        const key = path.resolve(f).toLowerCase();
        if (!seen.has(key)) { seen.add(key); files.push(f); }
      }
    }
    // a file that was (also) picked by hand is used, so it is not reported as left out
    for (const k of leftOut) if (!seen.has(path.resolve(k.file).toLowerCase())) skipped.push(k);
    const problem = new Map();
    for (const f of files) {
      const k = kindOf(f);
      const ext = path.extname(f).toLowerCase();
      const why = !k ? (intent === 'diet' ? NO_DIET_REASON : '아직 못 하는 파일이에요')
        : k === 'image' ? pictureProblem(f)
          : intent === 'coloring' || intent === 'mural' ? PHOTO_ONLY_REASON
            : intent === 'diet' && OLD_OFFICE[ext] ? oldOfficeReason(ext) : null;
      if (why) problem.set(f, why);
    }
    const usable = (...kinds) => files.filter((f) => kinds.includes(kindOf(f)) && !problem.has(f));

    const groups = [];
    const group = (action, fs_, alternatives, more = {}) => groups.push({ ...ALT[action], label: labelFor(action, fs_.length), files: fs_, alternatives, ...more });
    const grids = (fs_) => planGrids(...pictureSize(fs_[0]));                  // judged by the shape of the first photo
    const done = () => {
      // work that starts by itself first (in drop order), questions last
      const at = new Map(files.map((f, i) => [f, i]));
      groups.sort((a, b) => ((a.action === 'ask') - (b.action === 'ask')) || (at.get(a.files[0]) - at.get(b.files[0])));
      for (const f of files) if (problem.has(f)) skipped.push({ file: f, reason: problem.get(f) });
      return { ok: true, groups, skipped };
    };
    let imgs = usable('image'), pdfs = usable('pdf');
    const others = PHOTO_ALTS.filter((a) => a !== intent);

    if (intent === 'diet') {
      // R7, 용량 줄이기: every file goes to the action that makes its kind smaller
      const small = usable('image', 'office');
      if (small.length) group('diet', small, small.length === imgs.length ? photoRefs(PHOTO_ALTS, small) : []);
      if (pdfs.length) group('pdf_compress', pdfs, refs(['pdf_to_images']));
      if (usable('hwp').length) group('hwp_slim', usable('hwp'), refs(['hwp_to_pdf']));
      return done();
    }
    if (intent === 'coloring' || intent === 'mural') {
      // R8: photos only; a mural still needs its grid (the app asks, then runs)
      if (imgs.length) group(intent, imgs, photoRefs(others, imgs), intent === 'mural' ? { needs: 'grid', grids: grids(imgs) } : {});
      return done();
    }

    if (intent === 'images_to_pdf' && imgs.length && pdfs.length) {
      group('pdf_merge', usable('image', 'pdf'), []);                          // R1, 몽이 picked for photos and PDFs together
      imgs = []; pdfs = [];
    } else if (intent && imgs.length) {
      group(intent, imgs, photoRefs(others, imgs));                            // R1: already chosen
      imgs = [];
    } else if (!intent && mergeMany && imgs.length + pdfs.length >= 2) {
      // R2: several photos / PDFs -> one PDF right away, no question
      if (!pdfs.length) group('images_to_pdf', imgs, photoRefs(['cutout', 'upscale', 'face_blur'], imgs));
      else if (!imgs.length) group('pdf_merge', pdfs, refs(PDF_CHOICES));
      else group('pdf_merge', usable('image', 'pdf'), []);
      imgs = []; pdfs = [];
    }
    if (imgs.length) {
      // R3: the teacher picks; we only say which one we would take (most files, tie: face > other > graphic)
      let recommended = null;
      if (hint) {
        const looks = imgs.map(lookOf);
        const most = ['face', 'other', 'graphic'].reduce((best, k) => (looks.filter((x) => x === k).length > looks.filter((x) => x === best).length ? k : best), 'face');
        recommended = { face: 'face_blur', graphic: 'upscale', other: 'cutout' }[most];
      }
      const choices = photoRefs(PHOTO_ACTIONS, imgs);
      if (recommended !== 'upscale') for (const c of choices) if (c.action === 'upscale' && !c.note) c.note = UPSCALE_PHOTO_NOTE;
      groups.push({ action: 'ask', kind: 'image', actor: 'mongi', files: imgs, question: `사진 ${imgs.length}장으로 뭘 해드릴까요?`, choices, recommended, too_big: imgs.filter(isBig), grids: grids(imgs) });
    }
    if (pdfs.length >= 2 && mergeMany) group('pdf_merge', pdfs, refs(PDF_CHOICES));          // R4
    else if (pdfs.length >= 2) groups.push({ action: 'ask', kind: 'pdf', actor: 'mongi', files: pdfs, question: `PDF ${pdfs.length}개로 뭘 해드릴까요?`, choices: refs(['pdf_merge', ...PDF_CHOICES]) });   // R4, gathering switched off
    else if (pdfs.length) {
      if (sizeOf(pdfs[0]) > LIMIT) group('pdf_compress', pdfs, refs(['pdf_to_images']));
      else groups.push({ action: 'ask', kind: 'pdf', actor: 'mongi', files: pdfs, question: 'PDF로 뭘 해드릴까요?', choices: refs(PDF_CHOICES) });
    }
    const hwps = usable('hwp');
    if (hwps.length) group('hwp_to_pdf', hwps, refs(hwps.some((f) => sizeOf(f) > LIMIT) ? ['hwp_slim'] : []));   // R5: every 한글 file its own PDF, in one run
    const office = usable('office');
    if (office.length) group('office_to_pdf', office, []);                      // R6

    return done();
  }

  async run(action, files, options, onEvent) {
    const out = path.join(require('os').tmpdir(), 'mdbf-mock');
    fs.mkdirSync(out, { recursive: true });
    const step = Number(process.env.MDBF_MOCK_STEP_MS || 350);
    const info = ALT[action] || { label: action, actor: 'mongi' };
    const stem = (f) => path.basename(f, path.extname(f));

    if (MERGE_ACTIONS.includes(action)) {
      // many files in, ONE result out: file null, sources = everything that went in
      for (const pct of [10, 45, 80]) { onEvent({ event: 'progress', file: null, index: 0, total: 1, pct, msg: files.length === 1 ? 'PDF로 만드는 중' : `PDF로 모으는 중 (${Math.max(1, Math.round(files.length * pct / 100))}/${files.length})` }); await wait(step); }
      const target = path.join(out, `${stem(files[0])}${files.length === 1 ? '' : '_모음'}.pdf`);
      try {
        const pdf = files.find((f) => kindOf(f) === 'pdf');
        if (pdf) fs.copyFileSync(pdf, target); else fs.writeFileSync(target, TINY_PDF);
        onEvent({ event: 'result', file: null, sources: files.slice(), outputs: [target], action, actor: info.actor, label: labelFor(action, files.length), detail: `${files.length}${files.every((f) => kindOf(f) === 'image') ? '장' : '개'} · 모의 결과`, alternatives: alternativesAfter(action, files, null) });
        return { ok: true, done: true, count: 1, errors: 0, unchanged: 0 };
      } catch (e) {
        onEvent({ event: 'error', file: null, message: e.message });
        return { ok: true, done: true, count: 0, errors: 1, unchanged: 0 };
      }
    }

    // a 협동화 cannot start without its grid (as mural.parse_grid)
    let grid = null, gridError = null;
    if (action === 'mural') {
      const o = options || {};
      let c = Number(o.cols), r = Number(o.rows);
      if (typeof o.grid === 'string') [c, r] = o.grid.toLowerCase().replace('×', 'x').split('x').map(Number);
      if (!Number.isInteger(c) || !Number.isInteger(r)) gridError = '조각 수를 알 수 없어요';
      else if (!GRIDS.some(([a, b]) => a === c && b === r)) gridError = '고를 수 없는 조각 수예요';
      else grid = [c, r];
    }

    let n = 0, same = 0;
    for (let i = 0; i < files.length; i++) {
      const f = files[i], ext = path.extname(f).toLowerCase(), k = kindOf(f);
      for (const pct of [10, 45, 80]) { onEvent({ event: 'progress', file: f, index: i, total: files.length, pct, msg: `${info.label} 하는 중` }); await wait(step); }
      const result = (outputs, detail, more = {}) => onEvent({ event: 'result', file: f, sources: [f], outputs, action, actor: info.actor, label: info.label, detail, alternatives: alternativesAfter(action, files, f), ...more });
      try {
        if (!fs.existsSync(f)) throw new Error('파일을 찾을 수 없어요');
        if (DIET_ACTIONS.includes(action)) {
          if (action === 'diet' && OLD_OFFICE[ext]) throw new Error(oldOfficeReason(ext));
          if (action === 'diet' && k !== 'image' && !OOXML_EXTS.includes(ext)) throw new Error(NO_DIET_REASON);
          if (/작은|small|tiny/i.test(path.basename(f))) {
            // nothing worth doing is no failure: a result without outputs, marked `unchanged`
            result([], `이미 작아서 그대로 뒀어요 (${humanSize(sizeOf(f))})`, { ok: true, unchanged: true });
            same++;
            continue;
          }
          const outExt = k !== 'image' || ['.png', ...JPG_EXTS].includes(ext) ? ext : '.jpg';
          const target = path.join(out, `${stem(f)}_압축${outExt}`);
          fs.copyFileSync(f, target);
          result([target], '모의 결과');
        } else if (action === 'coloring') {
          const target = path.join(out, `${stem(f)}_도안.png`);
          fs.copyFileSync(f, target);
          result([target], '모의 결과');
        } else if (action === 'mural') {
          if (gridError) throw new Error(gridError);
          const base = `${stem(f)}_협동화_${grid[0]}x${grid[1]}`, pieces = grid[0] * grid[1];
          const pdf = path.join(out, `${base}.pdf`), map = path.join(out, `${base}_지도.png`);
          fs.writeFileSync(pdf, TINY_PDF);
          fs.copyFileSync(f, map);                                             // the real map is a PNG; a copy of the photo shows as its picture
          result([pdf, map], `${grid[0]}×${grid[1]} · ${pieces}조각, ${pieces + 1}쪽, 모의 결과`);
        } else if (action === 'hwp_to_pdf' || action === 'office_to_pdf') {
          const target = path.join(out, `${stem(f)}.pdf`);
          fs.writeFileSync(target, TINY_PDF);
          result([target], '모의 결과');
        } else {
          const target = path.join(out, `${stem(f)}_${action}${ext}`);
          fs.copyFileSync(f, target);
          result([target], '모의 결과');
        }
        n++;
      } catch (e) { onEvent({ event: 'error', file: f, message: e.message }); }
    }
    return { ok: true, done: true, count: n, errors: files.length - n - same, unchanged: same };
  }
}

function createBackend(opts) {
  return process.env.MDBF_MOCK === '1' ? new MockBackend() : new Backend(opts);
}

module.exports = { createBackend, LOCAL, findPython, removeOldRuntime };
