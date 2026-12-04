const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('bench', {
  ready: () => ipcRenderer.send('benchmark-marker', 'ready'),
  active: () => ipcRenderer.send('benchmark-marker', 'active'),
  keyframe: () => ipcRenderer.send('benchmark-marker', 'keyframe'),
  result: frames => ipcRenderer.send('benchmark-marker', 'result', { frames_ms: frames })
});
