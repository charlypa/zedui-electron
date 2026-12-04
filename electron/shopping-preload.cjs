const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('shopping', {
  load: () => ipcRenderer.invoke('shopping-action', 'load'),
  add: name => ipcRenderer.invoke('shopping-action', 'add', name),
  toggle: index => ipcRenderer.invoke('shopping-action', 'toggle', index),
  marker: (event, name) => ipcRenderer.send('shopping-marker', event, name)
});
