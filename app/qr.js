// QR card: a resizable, always-on-top window. The code is drawn as SVG so it stays sharp at
// any size (drag the window edge, or double-click for full screen in front of the class).
import qrcode from './vendor/qrcode.mjs';

const api = window.api;
const $ = (id) => document.getElementById(id);
// the library's default keeps only the low byte of each character; QR readers expect UTF-8
qrcode.stringToBytes = (s) => Array.from(new TextEncoder().encode(s));

let data = null, matrix = null;

function build(text) {
  const qr = qrcode(0, 'M');
  qr.addData(text, 'Byte');
  qr.make();
  const n = qr.getModuleCount();
  const cells = [];
  for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (qr.isDark(r, c)) cells.push([c, r]);
  return { n, cells };
}

function toSvg({ n, cells }, margin = 3) {
  const size = n + margin * 2;
  const d = cells.map(([x, y]) => `M${x + margin} ${y + margin}h1v1h-1z`).join('');
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${size} ${size}" shape-rendering="crispEdges"><rect width="${size}" height="${size}" fill="#fff"/><path d="${d}" fill="#111"/></svg>`;
}

function toPng({ n, cells }, px = 1200, margin = 4) {
  const size = n + margin * 2, k = Math.floor(px / size);
  const c = document.createElement('canvas');
  c.width = c.height = size * k;
  const g = c.getContext('2d');
  g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height);
  g.fillStyle = '#111';
  for (const [x, y] of cells) g.fillRect((x + margin) * k, (y + margin) * k, k, k);
  return c.toDataURL('image/png');
}

let toastTimer = null;
function toast(msg) {
  const t = $('toast');
  t.textContent = msg; t.classList.add('on');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('on'), 1500);
}

api.onQrData((d) => {
  data = d;
  // Encode the original address (it keeps working even if the shortener is blocked at school);
  // only very long addresses use the short one so the code stays easy to scan.
  const payload = d.isUrl && d.shortUrl && d.text.length > 220 ? d.shortUrl : d.text;
  matrix = build(payload);
  $('qr').innerHTML = toSvg(matrix);
  $('short').textContent = d.shortUrl ? d.shortUrl.replace(/^https?:\/\//, '') : '';
  $('orig').textContent = d.text;
  $('orig').title = d.text;
  if (!d.isUrl) { $('open-url').style.display = 'none'; $('copy-url').textContent = '글자 복사'; }
  document.title = 'QR · ' + (d.shortUrl || d.text).replace(/^https?:\/\//, '').slice(0, 40);
  document.querySelector('#bar .title').textContent = d.shortUrl ? 'QR 코드 · 단축주소' : 'QR 코드';
});

const best = () => (data.shortUrl || data.text);
$('short').onclick = () => { api.copyText(data.shortUrl); toast('짧은 주소를 복사했어요'); };
$('copy-url').onclick = () => { api.copyText(best()); toast('복사했어요'); };
$('copy-qr').onclick = () => { api.copyImage(toPng(matrix)); toast('QR 그림을 복사했어요 · 한글이나 PPT에 붙여넣기'); };
$('save-qr').onclick = async () => { const p = await api.qrSave(toPng(matrix)); if (p) toast('저장했어요'); };
$('open-url').onclick = () => api.openExternal(data.text);
$('close').onclick = () => api.qrClose();
$('pin').onclick = () => { const on = $('pin').classList.toggle('on'); api.qrPin(on); toast(on ? '항상 위에 둘게요' : '다른 창 뒤로 갈 수 있어요'); };
const toggleFull = () => { api.qrToggleFull(); document.body.classList.toggle('full'); };
$('full').onclick = toggleFull;
$('qr').ondblclick = toggleFull;
window.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { if (document.body.classList.contains('full')) toggleFull(); else api.qrClose(); }
});
