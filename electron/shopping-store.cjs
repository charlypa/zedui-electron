const { app, ipcMain } = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const { randomUUID } = require('node:crypto');

function register(window, gpuDiagnostics) {
  const file = path.resolve(process.env.BENCH_SHOP_FILE || path.join(app.getPath('userData'), 'shopping-list.json'));
  let items;

  function save(next) {
    const temporary = file + '.' + randomUUID() + '.tmp';
    try {
      fs.writeFileSync(temporary, JSON.stringify(next) + '\n', { flag: 'wx' });
      fs.renameSync(temporary, file);
    } finally {
      fs.rmSync(temporary, { force: true });
    }
    items = next;
    return items;
  }

  function load() {
    if (items) return items;
    try {
      const saved = JSON.parse(fs.readFileSync(file, 'utf8'));
      if (!Array.isArray(saved) || !saved.every(item =>
        item && typeof item.name === 'string' && typeof item.done === 'boolean')) {
        throw new Error('Invalid shopping-list file');
      }
      items = saved;
      return items;
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
      return save(['Milk', 'Eggs', 'Apples', 'Rice'].map(name => ({ name, done: false })));
    }
  }

  ipcMain.handle('shopping-action', (event, action, value) => {
    if (event.sender !== window.webContents) throw new Error('Unknown shopping window');
    const current = load();
    if (action === 'load') return current;
    if (action === 'add' && typeof value === 'string' && value.trim()) {
      return save([...current, { name: value.trim(), done: false }]);
    }
    if (action === 'toggle' && Number.isInteger(value) && value >= 0 && value < current.length) {
      return save(current.map((item, i) => i === value ? { ...item, done: !item.done } : item));
    }
    throw new Error('Invalid shopping-list action');
  });

  ipcMain.on('shopping-marker', async (event, marker, name) => {
    if (event.sender !== window.webContents) return;
    if (marker === 'ready') {
      process.stdout.write('SHOP ready\n');
      if (process.env.BENCH_SHOP_VERIFY === '1') {
        process.stdout.write('SHOP list ' + JSON.stringify(load()) + '\n');
      }
      if (process.env.BENCH_SHOP_GPU === '1') {
        process.stdout.write('SHOP gpu ' + JSON.stringify(await gpuDiagnostics()) + '\n');
      }
    } else if (['added', 'checked', 'unchecked'].includes(marker) && typeof name === 'string') {
      process.stdout.write('SHOP ' + marker + ' ' + name.replace(/[\r\n]/g, ' ') + '\n');
    }
  });
}

module.exports = { register };
