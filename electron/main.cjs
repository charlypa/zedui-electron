const path = require('node:path');
const { app, BrowserWindow, ipcMain, Menu } = require('electron');

if (process.env.BENCH_ELECTRON_PROFILE) {
  app.setPath('userData', path.resolve(process.env.BENCH_ELECTRON_PROFILE));
}

let gpuInfoUpdated = false;
app.on('gpu-info-update', () => { gpuInfoUpdated = true; });

async function gpuDiagnostics() {
  const telemetry = {};
  try {
    const info = await app.getGPUInfo('complete');
    telemetry.devices = info.gpuDevice;
    telemetry.aux_attributes = info.auxAttributes;
  } catch (error) {
    telemetry.query_error = String(error);
  }
  telemetry.info_update_seen = gpuInfoUpdated;
  telemetry.feature_status = app.getGPUFeatureStatus();
  telemetry.hardware_acceleration_enabled = app.isHardwareAccelerationEnabled();
  return telemetry;
}

let window;
ipcMain.on('benchmark-marker', async (event, marker, payload) => {
  if (event.sender !== window.webContents) return;
  if (marker === 'result') {
    process.stdout.write('BENCH frames_done\n');
    payload.gpu = await gpuDiagnostics();
    process.stdout.write('BENCH result ' + JSON.stringify(payload) + '\n', () => app.quit());
  } else {
    process.stdout.write('BENCH ' + marker + '\n');
  }
});

app.whenReady().then(() => {
  Menu.setApplicationMenu(null);
  const shopping = process.env.BENCH_SCENE === 'shopping';
  const breakout = process.env.BENCH_SCENE === 'breakout';
  const recording = breakout && process.env.BENCH_GAME_RECORDING === '1';
  const scene = shopping
    ? { title: 'Shopping list', width: 560, height: 620, color: '#f7f6ef', preload: 'shopping-preload.cjs' }
    : breakout
      ? { title: 'Brick Breaker', width: 640, height: 480, color: '#121d32', preload: 'breakout-preload.cjs' }
      : { title: 'UI Benchmark', width: 960, height: 720, color: '#19212b', preload: 'preload.cjs' };
  window = new BrowserWindow({
    title: scene.title,
    width: scene.width,
    height: scene.height,
    useContentSize: true,
    resizable: !breakout || recording,
    backgroundColor: scene.color,
    webPreferences: { preload: path.join(__dirname, scene.preload) }
  });
  if (breakout) {
    ipcMain.on('game-marker', async (event, marker, payload) => {
      if (event.sender !== window.webContents) return;
      if (marker === 'ready' || marker === 'active') {
        process.stdout.write('GAME ' + marker + '\n');
      } else if (marker === 'result') {
        process.stdout.write('GAME done\n');
        payload.gpu = await gpuDiagnostics();
        process.stdout.write('GAME result ' + JSON.stringify(payload) + '\n', () => app.quit());
      }
    });
    if (recording) window.maximize();
    const replay = process.env.BENCH_GAME === '1' ? '1' : '0';
    window.loadFile(path.join(__dirname, 'breakout.html'), { query: { replay, recording: recording ? '1' : '0' } });
    return;
  }
  if (shopping) {
    require('./shopping-store.cjs').register(window, gpuDiagnostics);
    window.loadFile(path.join(__dirname, 'shopping.html'));
    return;
  }
  const file = process.env.BENCH_SCENE === 'dashboard' ? 'dashboard.html' : 'board.html';
  window.loadFile(path.join(__dirname, file));
});
