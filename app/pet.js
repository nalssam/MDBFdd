// The floating logo: drag it to move, click it for the URL box, drop files or links on it.
const pet = document.getElementById('pet');
const api = window.api;

// --- move / click ----------------------------------------------------------------------
let down = null, dragging = false;
pet.addEventListener('pointerdown', (e) => {
  if (e.button !== 0) return;
  down = { x: e.screenX, y: e.screenY };
  pet.setPointerCapture(e.pointerId);
});
pet.addEventListener('pointermove', (e) => {
  if (!down) return;
  if (!dragging && Math.hypot(e.screenX - down.x, e.screenY - down.y) > 4) {
    dragging = true;
    pet.classList.add('dragging');
    api.dragStart();
  }
  if (dragging) api.dragMove();
});
const release = (e) => {
  if (!down) return;
  if (dragging) api.dragEnd(); else if (e.type === 'pointerup') api.petClick();
  down = null; dragging = false;
  pet.classList.remove('dragging');
};
pet.addEventListener('pointerup', release);
pet.addEventListener('pointercancel', release);
window.addEventListener('contextmenu', (e) => { e.preventDefault(); api.petMenu(); });
window.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'v') { e.preventDefault(); api.petPaste(); }
});

// --- drop ------------------------------------------------------------------------------
// Before the drop a page only learns how many things are held and of what type, never their
// names. The main process uses that: photos bring out the little spirits, and while anything
// is held over the logo its whole rectangle catches the drop.
let overCount = 0, over = false;
let lastDragOver = -1e9;      // when something was last felt held over the logo
let lastPing = -1e9;
function held(dt) {
  const k = { count: 0, images: 0, pdfs: 0, others: 0 };
  if (!dt || !Array.from(dt.types || []).includes('Files')) return k;
  for (const item of Array.from(dt.items || [])) {
    if (item.kind !== 'file') continue;
    k.count++;
    // only the kinds of picture the engine takes (an .svg or .ico is an image/* too)
    if (/^image\/(jpeg|png|gif|webp|bmp|tiff|avif|heic|heif)$/.test(item.type)) k.images++; else if (item.type === 'application/pdf') k.pdfs++; else k.others++;
  }
  return k;
}
function setOver(on, e, drop = false) {
  pet.classList.toggle('over', on);
  if (on === over && !drop) return;
  over = on;
  api.petDrag({ over: on, ...held(on && e ? e.dataTransfer : null), ...(drop ? { drop: true } : {}) });
}
window.addEventListener('dragenter', (e) => { e.preventDefault(); overCount++; lastDragOver = performance.now(); setOver(true, e); });
window.addEventListener('dragover', (e) => {
  e.preventDefault();
  e.dataTransfer.dropEffect = 'copy';
  const now = performance.now();
  lastDragOver = now;
  // Held files keep saying so. If the glow was put out by mistake it comes back, and the
  // main process hears "still held" (it then ignores made-up mouse moves and, should the
  // spirits have left, calls them out again).
  if (!over) { overCount = Math.max(overCount, 1); setOver(true, e); }
  if (now - lastPing > 200) { lastPing = now; api.petHeld(held(e.dataTransfer)); }
});
window.addEventListener('dragleave', () => { overCount = Math.max(0, overCount - 1); if (!overCount) setOver(false); });
window.addEventListener('drop', (e) => {
  e.preventDefault();
  overCount = 0; setOver(false, e, true);
  const dt = e.dataTransfer;
  const paths = Array.from(dt.files || []).map((f) => api.pathOf(f)).filter(Boolean);
  if (paths.length) api.dropFiles(paths);
  else {
    const text = dt.getData('text/uri-list') || dt.getData('text/plain');
    if (text) api.dropText(text.split(/\r?\n/).find((l) => l && !l.startsWith('#')) || text);
    else return;
  }
  mood('gulp');
});
// A dragleave can get lost (a drag given up over the logo sends none). A mouse that moves
// with no button down is proof that nothing is held any more: put the glow out and say so.
let lastIdle = -1e9;
window.addEventListener('pointermove', (e) => {
  if (e.buttons !== 0) return;
  // Something was held over the logo a moment ago (a held drag keeps saying so): this move
  // proves nothing. The browser makes up a mouse move of its own when a window changes
  // under the cursor, and that must not put the glow out in the middle of a drag.
  if (performance.now() - lastDragOver < 500) return;
  if (over || overCount) { overCount = 0; setOver(false); }
  const now = performance.now();
  if (now - lastIdle < 250) return;
  lastIdle = now;
  api.petIdleMove();
});

// --- moods sent from the stage ----------------------------------------------------------
let moodTimer = null;
function mood(name) {
  // 'calm' comes from the main process when it sees the mouse far away although we never
  // heard the drag leave
  if (name === 'calm') { overCount = 0; over = false; pet.classList.remove('over'); return; }
  clearTimeout(moodTimer);
  pet.classList.remove('gulp', 'busy', 'happy');
  if (name === 'idle') return;
  void pet.offsetWidth;                       // restart the animation
  pet.classList.add(name);
  if (name !== 'busy') moodTimer = setTimeout(() => pet.classList.remove(name), 650);
}
api.onMood(mood);
// a question is waiting above the logo
api.onAsking((on) => pet.classList.toggle('asking', !!on));
