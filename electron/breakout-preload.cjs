const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('gameBench', {
  ready: () => ipcRenderer.send('game-marker', 'ready'),
  active: () => ipcRenderer.send('game-marker', 'active'),
  finish: (frames, state) => ipcRenderer.send('game-marker', 'result', { frames_ms: frames, state })
});
