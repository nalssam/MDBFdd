const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('devReady', () => ipcRenderer.send('dev:ready'));
contextBridge.exposeInMainWorld('devWrite', (rel, data) => ipcRenderer.invoke('dev:write', rel, data));
