const replay = !!window.gameBench && new URLSearchParams(window.location.search).get('replay') === '1';
const game = new BrickBreaker();
const canvas = document.querySelector('canvas');
const scale = window.devicePixelRatio || 1;
canvas.width = Math.round(640 * scale);
canvas.height = Math.round(480 * scale);
const ctx = canvas.getContext('2d', { alpha: false });
ctx.scale(canvas.width / 640, canvas.height / 480);
const colors = ['#f87171', '#fb923c', '#facc15', '#2dd4bf', '#60a5fa'];
const held = new Set();
let pointerTarget = null;
if (!window.gameBench) document.querySelector('p').hidden = false;

function draw() {
  ctx.fillStyle = '#121d32';
  ctx.fillRect(0, 0, 640, 480);
  ctx.fillStyle = '#f8fafc';
  ctx.font = '18px system-ui, sans-serif';
  ctx.textBaseline = 'top';
  ctx.fillText('Brick Breaker', 20, 10);
  ctx.fillText('Bricks: ' + game.bricksHit, 356, 10);
  ctx.fillText('Misses: ' + game.misses, 490, 10);
  ctx.fillRect(game.paddleX, PADDLE_Y, PADDLE_WIDTH, 12);
  for (let i = 0; i < game.bricks.length; i++) {
    if (!game.bricks[i]) continue;
    ctx.fillStyle = colors[Math.floor(i / BRICK_COLUMNS)];
    ctx.fillRect(brickLeft(i), brickTop(i), BRICK_WIDTH, BRICK_HEIGHT);
  }
  ctx.fillStyle = '#facc15';
  ctx.beginPath();
  ctx.arc(game.x, game.y, BALL_RADIUS, 0, Math.PI * 2);
  ctx.fill();
}

function arrow(event) {
  if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
  event.preventDefault();
  pointerTarget = null;
  if (event.type === 'keydown') held.add(event.key);
  else held.delete(event.key);
}
if (!replay) {
  window.addEventListener('keydown', arrow);
  window.addEventListener('keyup', arrow);
  window.addEventListener('blur', () => held.clear());
  function movePaddle(event) {
    const bounds = canvas.getBoundingClientRect();
    const x = Math.round((event.clientX - bounds.left) * 640 / bounds.width);
    pointerTarget = clamp(x - PADDLE_WIDTH / 2, 0, 640 - PADDLE_WIDTH);
  }
  canvas.addEventListener('pointerdown', event => {
    canvas.setPointerCapture(event.pointerId);
    movePaddle(event);
  });
  canvas.addEventListener('pointermove', event => {
    if (canvas.hasPointerCapture(event.pointerId)) movePaddle(event);
  });
}

const intervals = [];
let previous;
function tick() {
  const now = performance.now();
  const direction = pointerTarget === null
    ? Number(held.has('ArrowRight')) - Number(held.has('ArrowLeft'))
    : clamp((pointerTarget - game.paddleX) / 7, -1, 1);
  game.step(replay, direction);
  draw();
  if (replay && game.steps >= 60) {
    if (game.steps === 60) window.gameBench.active();
    else intervals.push(now - previous);
    previous = now;
    if (intervals.length === 360) {
      window.gameBench.finish(intervals, game.state());
      return;
    }
  }
  requestAnimationFrame(tick);
}

draw();
requestAnimationFrame(() => requestAnimationFrame(() => {
  window.gameBench?.ready();
  if (replay) setTimeout(() => requestAnimationFrame(tick), 1500);
  else requestAnimationFrame(tick);
}));
