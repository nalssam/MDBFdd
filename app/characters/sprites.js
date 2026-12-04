// The helpers: seven flat drawings that stand in a DOM layer of the stage, hop, work and wave.
//
//   const troupe = new Troupe(layerElement);
//   const pili = await troupe.spawn('pili', x, floorY);   // hops in, then idles
//   pili.play('Work');  await pili.once('Cheer');  await troupe.dismiss('pili');
//
// Positions are CSS pixels of the stage; a helper stands with its feet on (x, y). No WebGL is
// needed: a picture that cannot be loaded is simply not shown, bubbles and cards still work.
// The pictures are cut out of the character sheet by tools/prep_assets.py
// (assets/characters-source.webp -> app/img/spr-<id>.png, long side 512).
//
// ids: mongi 몽이 (white, papers and folder), dangi 당이 (pink, blur band), buni 분이 (blue,
// magnifier), pili 필이 (yellow, photo card and jar), rope 필이 on a spring (용량 줄이기),
// pencil 당이 with a paint brush (컬러링 도안), grad: all four around a painting (협동화).

const img = (file) => new URL(`../img/${file}`, import.meta.url).href;

// The stage size of a helper keeps the sizes they have to each other on the character sheet.
const PX = 0.54;                 // stage px per px of the sheet
// w, h     the picture (px of spr-<id>.png)
// sheet    its size on the sheet (px): sets the size on the stage
// cx       where the feet are, as a part of the width (the props stick out to one side)
// shadow   width of the blob on the ground, as a part of the picture's width
// spot     where the job happens (magnifier, jar, brush ...), as parts of width and height:
//          sparks come from there while it works (none: around the head)
const SHEET = {
  mongi: { w: 297, h: 512, sheet: [189, 326], cx: 0.34, shadow: 0.62 },
  dangi: { w: 210, h: 512, sheet: [132, 322], cx: 0.49, shadow: 0.8 },
  buni: { w: 512, h: 371, sheet: [283, 205], cx: 0.38, shadow: 0.52, spot: [0.85, 0.33] },
  pili: { w: 512, h: 334, sheet: [264, 172], cx: 0.56, shadow: 0.5, spot: [0.93, 0.24] },
  rope: { w: 399, h: 512, sheet: [198, 254], cx: 0.49, shadow: 0.78 },
  pencil: { w: 286, h: 512, sheet: [206, 369], cx: 0.33, shadow: 0.6, spot: [0.87, 0.33] },
  grad: { w: 512, h: 433, sheet: [312, 264], cx: 0.5, shadow: 0.86, spot: [0.58, 0.52] },
  // 분이 holding up a QR code: the QR maker's helper (assets/characters-qr.webp), not a choice of the chooser
  qr: { w: 393, h: 512, sheet: [169, 220], cx: 0.5, shadow: 0.8, spot: [0.52, 0.82] },
};
export const SPRITES = Object.fromEntries(Object.entries(SHEET).map(([id, s]) => [id, {
  ...s, src: img(`spr-${id}.png`), height: Math.round(s.sheet[1] * PX), width: Math.round(s.sheet[0] * PX),
}]));
export const SPRITE_IDS = Object.keys(SPRITES);
export const isSprite = (name) => Object.prototype.hasOwnProperty.call(SPRITES, name);

// How far a helper reaches to each side of its feet on the stage (px), so neighbours in a
// row do not stand on each other: the group picture is wide, the crayons are slim.
export function reach(name, scale = 1) {
  const s = SPRITES[name] || SPRITES.mongi;
  return { left: s.width * s.cx * scale, right: s.width * (1 - s.cx) * scale };
}

// ---------------------------------------------------------------------------------------
// clips: keyframes for the picture, which turns and stretches around its feet
// ---------------------------------------------------------------------------------------
// x, y in % of the picture's own size (y < 0 is up), r in degrees, sx / sy = stretch
const T = (x, y, r, sx = 1, sy = sx) => `translate(${x}%, ${y}%) rotate(${r}deg) scale(${sx}, ${sy})`;
const K = (offset, transform, easing = 'ease-in-out') => ({ offset, transform, easing });
const REST = T(0, 0, 0);

const CLIPS = {
  Idle: { ms: 3200, frames: [K(0, T(0, 0, -1.2)), K(0.25, T(0, 0, 0, 1.012, 0.988)), K(0.5, T(0, 0, 1.2)), K(0.75, T(0, 0, 0, 1.012, 0.988)), K(1, T(0, 0, -1.2))] },
  // hop in with a squashy landing
  Appear: { ms: 850, frames: [K(0, T(0, 0, -14, 0.01), 'ease-out'), K(0.34, T(0, -24, 4, 1.05), 'ease-in'), K(0.6, T(0, 0, 0, 1)), K(0.72, T(0, 0, 0, 1.1, 0.86)), K(0.88, T(0, 0, 0, 0.97, 1.04)), K(1, REST)] },
  // jump for joy
  Cheer: { ms: 1250, frames: [K(0, REST), K(0.16, T(0, 0, 0, 1.1, 0.86), 'ease-out'), K(0.38, T(0, -26, -5, 0.95, 1.07)), K(0.5, T(0, -28, 5, 0.95, 1.07), 'ease-in'), K(0.68, T(0, 0, 0, 1.1, 0.87)), K(0.85, T(0, 0, 0, 0.98, 1.03)), K(1, REST)] },
  Wave: { ms: 1200, frames: [K(0, T(0, 0, -7)), K(0.25, T(0, -3, 0)), K(0.5, T(0, 0, 7)), K(0.75, T(0, -3, 0)), K(1, T(0, 0, -7))] },
  Think: { ms: 2400, frames: [K(0, T(0, 0, -5)), K(0.5, T(0, 0, -2.5, 1.01, 0.99)), K(1, T(0, 0, -5))] },
  // a little hop, then gone
  Bye: { ms: 600, frames: [K(0, REST), K(0.3, T(0, 0, 0, 1.09, 0.87), 'ease-out'), K(0.62, T(0, -20, 8, 0.8), 'ease-in'), K(1, T(0, -12, 20, 0.01))] },
};
// each one's own job
const WORK = {
  // 필이 누끼 따기: a busy trot, the photo card wiggling from side to side
  pili: { ms: 640, frames: [K(0, T(0, 0, -8)), K(0.25, T(0, -7, 0, 0.97, 1.04)), K(0.5, T(0, 0, 8)), K(0.75, T(0, -7, 0, 0.97, 1.04)), K(1, T(0, 0, -8))] },
  // 분이 해상도 키우기: the magnifier sweeps slowly over the picture, left and right
  buni: { ms: 1700, frames: [K(0, T(-5, 0, -4)), K(0.25, T(0, -2, 0, 1.02, 0.99)), K(0.5, T(5, 0, 4)), K(0.75, T(0, -2, 0, 1.02, 0.99)), K(1, T(-5, 0, -4))] },
  // 당이 얼굴 블러: a quick shiver, so everything goes fuzzy, then a breath
  dangi: { ms: 900, frames: [K(0, REST), K(0.07, T(-4, 0, -1.5)), K(0.14, T(4, 0, 1.5)), K(0.21, T(-4, 0, -1.5)), K(0.28, T(4, 0, 1.5)), K(0.35, T(-2, 0, -0.8)), K(0.42, REST), K(1, T(0, 0, 0, 1.01, 0.99))] },
  // 몽이 PDF: tapping the papers straight, tap, tap
  mongi: { ms: 820, frames: [K(0, REST), K(0.2, T(0, -6, -2.5), 'ease-out'), K(0.4, T(0, 0, 0, 1.05, 0.95), 'ease-in'), K(0.6, T(0, -6, 2.5), 'ease-out'), K(0.8, T(0, 0, 0, 1.05, 0.95), 'ease-in'), K(1, REST)] },
  // 필이 용량 줄이기: squeezing the spring down and bouncing up again
  rope: { ms: 560, frames: [K(0, T(0, 0, 0, 1.1, 0.84), 'ease-out'), K(0.5, T(0, -6, 0, 0.96, 1.06), 'ease-in'), K(1, T(0, 0, 0, 1.1, 0.84))] },
  // 당이 컬러링 도안: brush strokes, left and right
  pencil: { ms: 760, frames: [K(0, T(-3, 0, -5)), K(0.25, T(3, -1, 4)), K(0.5, T(-2, 0, -4)), K(0.75, T(3, -1, 5)), K(1, T(-3, 0, -5))] },
  // 다 같이 협동화: the whole group rocks the big painting
  // 분이 QR: holding the code up and showing it around, a small proud bob
  qr: { ms: 1100, frames: [K(0, T(0, 0, -3)), K(0.25, T(0, -5, 0, 0.98, 1.03)), K(0.5, T(0, 0, 3)), K(0.75, T(0, -5, 0, 0.98, 1.03)), K(1, T(0, 0, -3))] },
  grad: { ms: 1400, frames: [K(0, T(0, 0, -3)), K(0.25, T(0, -3, 0, 1.01, 0.99)), K(0.5, T(0, 0, 3)), K(0.75, T(0, -3, 0, 1.01, 0.99)), K(1, T(0, 0, -3))] },
};
const CLIP_NAMES = [...Object.keys(CLIPS), 'Work'];
const clipOf = (who, name) => (name === 'Work' ? WORK[who] || WORK.grad : CLIPS[name]) || null;

// ---------------------------------------------------------------------------------------
// one helper on the stage
// ---------------------------------------------------------------------------------------
export class SpriteActor {
  constructor(name, layer, { scale = 1, shadow = true, id = name } = {}) {
    this.name = name;
    this.id = id;
    this.scale = scale;
    this.meta = SPRITES[name];
    // stable keys, so a test like `a.current === a.actions.Work` works
    this.actions = Object.fromEntries(CLIP_NAMES.map((n) => [n, { name: n }]));
    this.current = null;
    this.anim = null;
    this.tween = null;
    this.x = 0; this.y = 0;
    this.leaving = false;
    this.waiting = new Set();            // resolvers of pending once() calls

    // node: a point at the feet; the picture hangs above it
    this.node = document.createElement('div');
    this.node.className = 'spr';
    this.node.dataset.actor = name;
    this.node.style.setProperty('--cx', this.meta.cx);
    this.node.style.setProperty('--sh', this.meta.shadow);
    this.shadow = null;
    if (shadow) { this.shadow = document.createElement('div'); this.shadow.className = 'spr-shadow'; this.node.appendChild(this.shadow); }
    this.pose = document.createElement('div');
    this.pose.className = 'spr-pose';
    const pic = document.createElement('img');
    pic.alt = ''; pic.draggable = false;
    pic.onerror = () => { pic.style.visibility = 'hidden'; };      // no picture: bubbles and cards still work
    pic.src = this.meta.src;
    this.pose.appendChild(pic);
    // a marker on the spot where the job happens: it turns and hops with the picture
    this.spot = null;
    if (this.meta.spot) {
      this.spot = document.createElement('i');
      this.spot.className = 'spr-spot';
      this.spot.style.left = (this.meta.spot[0] * 100).toFixed(1) + '%';
      this.spot.style.top = (this.meta.spot[1] * 100).toFixed(1) + '%';
      this.pose.appendChild(this.spot);
    }
    this.node.appendChild(this.pose);
    this._size();
    layer.appendChild(this.node);
  }

  _size() {
    this.node.style.setProperty('--h', this.heightPx.toFixed(1) + 'px');
    this.node.style.setProperty('--w', this.widthPx.toFixed(1) + 'px');
  }

  get heightPx() { return this.meta.height * this.scale; }
  get widthPx() { return this.meta.height * this.scale * this.meta.w / this.meta.h; }
  setScale(scale) { this.scale = scale; this._size(); }

  place(x, y) {
    this.x = x; this.y = y;
    this.node.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`;
  }

  moveTo(x, y, ms = 400) {
    if (this.tween) this.tween.resolve();
    return new Promise((resolve) => { this.tween = { x0: this.x, y0: this.y, x1: x, y1: y, t: 0, ms, resolve }; });
  }

  _start(name, loop) {
    const clip = clipOf(this.name, name);
    if (!clip) return null;
    if (this.anim) this.anim.cancel();
    this.current = this.actions[name];
    try {
      this.anim = this.pose.animate(clip.frames, { duration: clip.ms, iterations: loop ? Infinity : 1, fill: 'both' });
    } catch (e) { console.error('sprite clip', name, e); this.anim = null; }
    return clip;
  }

  play(name) { this._start(name, true); return this; }

  // Plays a clip once. The promise always settles: when the clip ends, when another clip cuts
  // in, when the actor is taken off the stage, or (if frames stopped coming) shortly after the
  // clip should have ended. A caller must never be left waiting for a helper that is gone.
  once(name) {
    const clip = this._start(name, false);
    const anim = this.anim;
    if (!clip || !anim) return Promise.resolve();
    return new Promise((resolve) => {
      let timer = null;
      const finish = () => {
        clearTimeout(timer);
        anim.removeEventListener('finish', finish);
        anim.removeEventListener('cancel', finish);
        this.waiting.delete(finish);
        resolve();
      };
      anim.addEventListener('finish', finish);
      anim.addEventListener('cancel', finish);
      this.waiting.add(finish);
      timer = setTimeout(finish, clip.ms + 1500);
    });
  }

  // settle every pending once(): called when the actor leaves the stage
  release() { for (const finish of [...this.waiting]) finish(); }

  // Where something is on the stage. 'spot': where the job happens (null if this helper has
  // none); anything else: the top of the head, above the feet.
  screenOf(what) {
    if (what === 'spot') {
      if (!this.spot || !this.spot.isConnected) return null;
      const r = this.spot.getBoundingClientRect();
      return { x: r.left, y: r.top };
    }
    return { x: this.x, y: this.y - this.heightPx };
  }

  update(dt) {
    if (!this.tween) return;
    const tw = this.tween;
    tw.t += dt * 1000;
    const k = Math.min(1, tw.t / tw.ms), e = 1 - Math.pow(1 - k, 3);
    this.place(tw.x0 + (tw.x1 - tw.x0) * e, tw.y0 + (tw.y1 - tw.y0) * e);
    if (k >= 1) { this.tween = null; tw.resolve(); }
  }

  remove() {
    if (this.tween) { const tw = this.tween; this.tween = null; tw.resolve(); }
    if (this.anim) this.anim.cancel();
    this.release();
    this.node.remove();
  }
}

// ---------------------------------------------------------------------------------------
// everybody on the stage
// ---------------------------------------------------------------------------------------
export class Troupe {
  constructor(layer) {
    this.layer = layer;
    this.actors = new Map();             // id -> SpriteActor
    this.onFrame = null;                 // (dt) => ..., every frame while somebody is on the stage
    this.running = false;
    this.warm = [];
  }

  resize() {}

  // fetch the pictures early, so the first hop does not show an empty frame
  preload(names) {
    for (const n of names.filter(isSprite)) { const pic = new Image(); pic.src = SPRITES[n].src; this.warm.push(pic); }
    return Promise.all(this.warm.map((pic) => (pic.decode ? pic.decode().catch(() => null) : null)));
  }

  has(id) { return this.actors.has(id); }
  get(id) { return this.actors.get(id); }

  async spawn(name, x, y, { from = null, scale = 1, shadow = true, id = name } = {}) {
    if (!isSprite(name)) throw new Error(`no such helper: ${name}`);
    let actor = this.actors.get(id);
    if (actor) {
      // called back while it was leaving: stay, and stand up again
      const back = actor.leaving;
      actor.leaving = false;
      if (back) { actor.node.classList.remove('leaving'); actor.play('Idle'); }
      // (back: always, the walk to the logo it was on must be replaced wherever it has got to)
      if (back || Math.abs(actor.x - x) > 2 || Math.abs(actor.y - y) > 2) actor.moveTo(x, y, 350);
      return actor;
    }
    actor = new SpriteActor(name, this.layer, { scale, shadow, id });
    this.actors.set(id, actor);
    if (from) { actor.place(from.x, from.y); actor.moveTo(x, y, 520); } else actor.place(x, y);
    actor.once('Appear').then(() => { if (actor.current === actor.actions.Appear && this.actors.get(id) === actor) actor.play('Idle'); });
    this._run();
    return actor;
  }

  async dismiss(id, { to = null } = {}) {
    const actor = this.actors.get(id);
    if (!actor || actor.leaving) return;
    actor.leaving = true;
    actor.node.classList.add('leaving');
    if (to) actor.moveTo(to.x, to.y, 520);
    await actor.once('Bye');
    if (!actor.leaving) return;              // called back on stage meanwhile
    if (this.actors.get(id) === actor) this.actors.delete(id);
    actor.remove();
  }

  // the helpers move and the stage's onFrame runs (bubbles and name tags follow them)
  _run() {
    if (this.running) return;
    this.running = true;
    let last = performance.now();
    const tick = (ts) => {
      if (!this.actors.size) { this.running = false; return; }
      const dt = Math.min(0.05, Math.max(0, (ts - last) / 1000));
      last = ts;
      for (const a of this.actors.values()) a.update(dt);
      if (this.onFrame) this.onFrame(dt);
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }
}
