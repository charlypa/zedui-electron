const draft = document.querySelector('#draft');
const list = document.querySelector('#items');
const count = document.querySelector('#count');
const errorMessage = document.querySelector('#error');
let items = [];
let selected = 0;
let pending = Promise.resolve();

function reportError(error) {
  errorMessage.textContent = error.message;
  errorMessage.hidden = false;
}

function queue(action) {
  pending = pending.then(action).catch(reportError);
}

function painted(event, name) {
  return new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => {
    window.shopping.marker(event, name);
    resolve();
  })));
}

function draw() {
  count.textContent = items.filter(item => item.done).length + ' of ' + items.length + ' checked';
  list.replaceChildren(...items.map((item, index) => {
    const row = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.setAttribute('role', 'checkbox');
    button.setAttribute('aria-checked', String(item.done));
    button.classList.toggle('selected', selected === index);
    const box = document.createElement('span');
    box.className = 'box';
    box.setAttribute('aria-hidden', 'true');
    box.textContent = item.done ? '✓' : '';
    const name = document.createElement('span');
    name.className = 'name';
    name.textContent = item.name;
    button.append(box, name);
    button.addEventListener('click', () => queue(() => toggle(index)));
    row.append(button);
    return row;
  }));
  list.children[selected]?.scrollIntoView({ block: 'nearest' });
}

async function toggle(index) {
  if (index >= items.length) return;
  items = await window.shopping.toggle(index);
  selected = index;
  draw();
  draft.focus();
  await painted(items[index].done ? 'checked' : 'unchecked', items[index].name);
}

draft.addEventListener('keydown', event => {
  if (event.isComposing) return;
  if (event.key === 'Enter') {
    event.preventDefault();
    const name = draft.value.trim();
    if (!name) return;
    draft.value = '';
    queue(async () => {
      try {
        items = await window.shopping.add(name);
      } catch (error) {
        if (!draft.value) draft.value = name;
        throw error;
      }
      selected = items.length - 1;
      draw();
      await painted('added', items[selected].name);
    });
  } else if (!draft.value && event.key === ' ') {
    event.preventDefault();
    if (!event.repeat) queue(() => toggle(selected));
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    queue(() => {
      const delta = event.key === 'ArrowDown' ? 1 : -1;
      selected = Math.max(0, Math.min(items.length - 1, selected + delta));
      draw();
    });
  }
});

queue(async () => {
  items = await window.shopping.load();
  draw();
  draft.disabled = false;
  draft.focus();
  await painted('ready');
});
