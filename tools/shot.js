// Dev helper (Electron main script): load a page, wait until it says it is ready, save a PNG.
//
//   electron tools/shot.js --page app/chooser.html --query "demo=ask7&bg=check" --out C:\tmp\a.png --size 480x420
//
// The page calls window.devReady() when it is done drawing, and may call
// window.devWrite(relPath, arrayBuffer) to save files under the project.

const { app, BrowserWindow, ipcMain } = require('electron');
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const argv = process.argv.slice(2);
const arg = (name, def) => { const i = argv.indexOf('--' + name); return i >= 0 ? argv[i + 1] : def; };
const page = path.resolve(ROOT, arg('page', 'app/chooser.html'));
const out = arg('out', '');
const [W, H] = arg('size', '1400x900').split('x').map(Number);
const wait = Number(arg('wait', '300'));
const timeout = Number(arg('timeout', '20000'));

app.commandLine.appendSwitch('force-device-scale-factor', '1');
app.whenReady().then(async () => {
  const win = new BrowserWindow({
    width: W, height: H, show: false, useContentSize: true, frame: false,
    transparent: argv.includes('--transparent'),
    webPreferences: { preload: path.join(__dirname, 'shot-preload.js'), backgroundThrottling: false, offscreen: argv.includes('--offscreen') },
  });
  let failed = false;
  win.webContents.on('console-message', (e) => {
    const lvl = e.level;
    if (lvl === 'error' || lvl === 'warning' || argv.includes('--verbose')) console.log(`[page ${lvl}] ${e.message}`);
    if (lvl === 'error') failed = true;
  });
  ipcMain.handle('dev:write', (e, rel, data) => {
    const target = path.resolve(ROOT, rel);
    if (!target.startsWith(ROOT)) throw new Error('outside project');
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.writeFileSync(target, Buffer.from(data));
    console.log(`[write] ${rel} ${fs.statSync(target).size} bytes`);
    return true;
  });
  const ready = new Promise((resolve) => {
    ipcMain.once('dev:ready', () => resolve('ready'));
    setTimeout(() => resolve('timeout'), timeout);
  });
  await win.loadFile(page, { search: arg('query', '') });
  const how = await ready;
  await new Promise((r) => setTimeout(r, wait));
  if (out) {
    const img = await win.webContents.capturePage();
    fs.mkdirSync(path.dirname(out), { recursive: true });
    fs.writeFileSync(out, img.toPNG());
    const s = img.getSize();
    console.log(`[shot] ${how} ${s.width}x${s.height} -> ${out}`);
  } else console.log(`[done] ${how}`);
  app.exit(failed && argv.includes('--strict') ? 1 : 0);
});
