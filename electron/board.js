function createTaskList() {
  const list = document.querySelector('ul');
  const rows = Array.from({ length: 48 }, (_, index) => {
    const row = document.createElement('li');
    row.textContent = 'Task ' + String(index + 1).padStart(2, '0');
    return row;
  });
  list.append(...rows);
  return rows;
}

function createDashboard() {
  const nav = document.querySelector('nav');
  const labels = ['Overview', 'Activity', 'Deployments', 'Services', 'Regions', 'Traffic',
    'Queues', 'Incidents', 'Alerts', 'Members', 'Usage', 'Settings'];
  for (const label of labels) {
    const item = document.createElement('div');
    item.textContent = label;
    nav.append(item);
  }

  const body = document.querySelector('tbody');
  const regions = ['US East', 'US West', 'Europe', 'Asia'];
  const statuses = ['Healthy', 'Healthy', 'Busy', 'Idle'];
  return Array.from({ length: 100 }, (_, index) => {
    const row = body.insertRow();
    const ordinal = String(index + 1);
    const values = ['S' + ordinal.padStart(3, '0'), 'Service ' + ordinal.padStart(2, '0'),
      regions[index % regions.length], statuses[index % statuses.length], index * 7 % 100];
    for (const value of values) row.insertCell().textContent = String(value);
    return row;
  });
}

const dashboard = document.documentElement.dataset.scene === 'dashboard';
const rows = dashboard ? createDashboard() : createTaskList();

let selected = 0;
let tick = 0;
rows[selected].classList.add('selected');

function advanceSelection() {
  rows[selected].classList.remove('selected');
  tick++;
  selected = tick % 20;
  rows[selected].classList.add('selected');
  if (dashboard) {
    for (let i = 0; i < 12; i++) {
      rows[i].cells[4].textContent = String((i * 7 + tick) % 100);
    }
  }
}

window.addEventListener('keydown', event => {
  if ((event.code !== 'Space' && event.key !== ' ') || event.repeat) return;
  event.preventDefault();
  advanceSelection();
  requestAnimationFrame(() => requestAnimationFrame(() => window.bench.keyframe()));
});

function animate() {
  window.bench.active();
  const intervals = [];
  let previous;
  function step() {
    const timestamp = performance.now();
    if (previous !== undefined) intervals.push(timestamp - previous);
    if (intervals.length === 120) {
      window.bench.result(intervals);
      return;
    }
    previous = timestamp;
    advanceSelection();
    requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}

// Give the populated board a rendering opportunity before reporting readiness.
requestAnimationFrame(() => requestAnimationFrame(() => {
  window.bench.ready();
  setTimeout(animate, 4000);
}));
