const list = document.querySelector('ul');
const rows = Array.from({ length: 48 }, (_, index) => {
  const row = document.createElement('li');
  row.textContent = 'Task ' + String(index + 1).padStart(2, '0');
  return row;
});
list.append(...rows);

let selected = 0;
rows[selected].classList.add('selected');

function advanceSelection() {
  rows[selected].classList.remove('selected');
  selected = (selected + 1) % 20;
  rows[selected].classList.add('selected');
}

window.addEventListener('keydown', event => {
  if (event.code !== 'Space' || event.repeat) return;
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
