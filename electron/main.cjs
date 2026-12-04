const path = require('node:path');
const { app, BrowserWindow, ipcMain, Menu } = require('electron');

if (process.env.BENCH_ELECTRON_PROFILE) {
  app.setPath('userData', path.resolve(process.env.BENCH_ELECTRON_PROFILE));
}

let window;
ipcMain.on('benchmark-marker', (event, marker, payload) => {
  if (event.sender !== window.webContents) return;
  if (marker === 'result') {
    process.stdout.write('BENCH result ' + JSON.stringify(payload) + '\n', () => app.quit());
  } else {
    process.stdout.write('BENCH ' + marker + '\n');
  }
});

app.whenReady().then(() => {
  Menu.setApplicationMenu(null);
  window = new BrowserWindow({
    title: 'UI Benchmark',
    width: 960,
    height: 720,
    useContentSize: true,
    backgroundColor: '#19212b',
    webPreferences: { preload: path.join(__dirname, 'preload.cjs') }
  });
  window.loadFile(path.join(__dirname, 'board.html'));
});
