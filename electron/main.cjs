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
  window = new BrowserWindow({
    title: shopping ? 'Shopping list' : 'UI Benchmark',
    width: shopping ? 560 : 960,
    height: shopping ? 620 : 720,
    useContentSize: true,
    backgroundColor: shopping ? '#f7f6ef' : '#19212b',
    webPreferences: { preload: path.join(__dirname, shopping ? 'shopping-preload.cjs' : 'preload.cjs') }
  });
  if (shopping) {
    require('./shopping-store.cjs').register(window, gpuDiagnostics);
    window.loadFile(path.join(__dirname, 'shopping.html'));
    return;
  }
  const file = process.env.BENCH_SCENE === 'dashboard' ? 'dashboard.html' : 'board.html';
  window.loadFile(path.join(__dirname, file));
});
