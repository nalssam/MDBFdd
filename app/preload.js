// The only bridge between the pages and the main process.
const { contextBridge, ipcRenderer, webUtils } = require('electron');

const on = (channel) => (fn) => ipcRenderer.on(channel, (e, payload) => fn(payload));
const send = (channel) => (payload) => ipcRenderer.send(channel, payload);

contextBridge.exposeInMainWorld('api', {
  // pet
  // one File at a time: a FileList does not survive the bridge, a File does
  pathOf: (file) => { try { return webUtils.getPathForFile(file) || ''; } catch { return ''; } },
  dropFiles: send('pet:drop-files'),
  dropText: send('pet:drop-text'),
  petClick: send('pet:click'),
  petPaste: send('pet:paste'),
  petMenu: send('pet:menu'),
  dragStart: send('pet:drag-start'),
  dragMove: send('pet:drag-move'),
  dragEnd: send('pet:drag-end'),
  onMood: on('pet:mood'),
  setMood: send('pet:mood'),
  // files held over the logo: {over, count, images, pdfs, others} (never names), and "the mouse is free again"
  petDrag: send('pet:file-drag'),
  petIdleMove: send('pet:idle-move'),
  petHeld: send('pet:held'),              // "files are still being held over me", every 300 ms while they are
  onAsking: on('pet:asking'),

  // stage
  stageReady: send('stage:ready'),
  stageIdle: send('stage:idle'),
  stageFocus: send('stage:focus'),
  setIgnoreMouse: send('stage:ignore'),
  onLayout: on('stage:layout'),
  onFiles: on('stage:files'),
  onText: on('stage:text'),
  onAskUrl: on('stage:ask-url'),
  onClear: on('stage:clear'),
  onIntro: on('stage:intro'),
  onNote: on('stage:note'),               // something 몽이 should say (plain text)
  onUpdate: on('stage:update'),           // about an update: {kind, head, body} (plain text)
  onJobEvent: on('job:event'),
  plan: (paths, opts) => ipcRenderer.invoke('backend:plan', paths, opts || {}),
  run: (job) => ipcRenderer.invoke('backend:run', job),
  fileInfo: (p) => ipcRenderer.invoke('file:info', p),
  showFile: send('file:show'),
  openFile: send('file:open'),
  dragFiles: send('file:drag'),
  makeQr: (text) => ipcRenderer.invoke('qr:make', text),
  // a question for the teacher: the chooser window shows it, {ok:false} = ask in a bubble instead
  ask: (question) => ipcRenderer.invoke('chooser:ask', question),
  onPicked: on('chooser:picked'),
  onAskFallback: on('chooser:fallback'),

  // chooser (the little spirits above the logo)
  chooserReady: send('chooser:ready'),
  onChooserState: on('chooser:state'),
  chooserShown: send('chooser:shown'),
  chooserPick: send('chooser:pick'),
  chooserCancel: send('chooser:cancel'),
  chooserDrop: send('chooser:drop'),
  chooserIdleMove: send('chooser:idle-move'),
  chooserHeld: send('chooser:held'),

  // qr card
  onQrData: on('qr:data'),
  qrClose: send('qr:close'),
  qrPin: send('qr:pin'),
  qrToggleFull: send('qr:toggle-full'),
  qrSave: (dataUrl) => ipcRenderer.invoke('qr:save', dataUrl),
  copyText: send('clipboard:text'),
  copyImage: send('clipboard:image'),
  openExternal: send('open-external'),
});
