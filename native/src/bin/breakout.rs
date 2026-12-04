#[path = "../gpu.rs"]
mod gpu;

use gpui::{
    App, Application, Bounds, Context, FocusHandle, KeyDownEvent, KeyUpEvent, Pixels, Point,
    TitlebarOptions, Window, WindowBounds, WindowOptions, canvas, div, fill, point, prelude::*, px,
    rgb, size,
};
use serde_json::json;
use std::{
    collections::VecDeque,
    env,
    io::{self, Write},
    time::{Duration, Instant},
};

const WARMUP: usize = 60;
const MEASURED: usize = 360;
const COLORS: [u32; 5] = [0xf87171, 0xfb923c, 0xfacc15, 0x2dd4bf, 0x60a5fa];

fn signal(message: &str) {
    println!("GAME {message}");
    io::stdout().flush().expect("flush game event");
}

#[derive(Clone, Copy)]
struct Board {
    steps: usize,
    paddle_x: i32,
    ball_x: i32,
    ball_y: i32,
    vx: i32,
    vy: i32,
    bricks: [bool; 50],
    bricks_hit: usize,
    misses: usize,
}

fn brick_origin(index: usize) -> (i32, i32) {
    (20 + 60 * (index % 10) as i32, 60 + 23 * (index / 10) as i32)
}

impl Board {
    fn new() -> Self {
        Self {
            steps: 0,
            paddle_x: 272,
            ball_x: 320,
            ball_y: 365,
            vx: 3,
            vy: -4,
            bricks: [true; 50],
            bricks_hit: 0,
            misses: 0,
        }
    }

    fn advance(&mut self, replay: bool, direction: i32) {
        let movement = if replay {
            let offset = if (self.steps / 90) % 2 == 0 { -12 } else { 12 };
            let target = (self.ball_x - 48 + offset).clamp(0, 544);
            (target - self.paddle_x).clamp(-7, 7)
        } else {
            direction * 7
        };
        self.paddle_x = (self.paddle_x + movement).clamp(0, 544);

        let previous_y = self.ball_y;
        self.ball_x += self.vx;
        self.ball_y += self.vy;
        if !(6..=634).contains(&self.ball_x) {
            self.ball_x = self.ball_x.clamp(6, 634);
            self.vx = -self.vx;
        }
        if self.ball_y < 50 {
            self.ball_y = 50;
            self.vy = -self.vy;
        }
        if self.vy > 0
            && previous_y + 6 <= 440
            && self.ball_y + 6 >= 440
            && self.ball_x + 6 >= self.paddle_x
            && self.ball_x - 6 <= self.paddle_x + 96
        {
            self.ball_y = 434;
            self.vy = -self.vy.abs();
        }

        for (index, alive) in self.bricks.iter_mut().enumerate() {
            let (x, y) = brick_origin(index);
            if *alive
                && self.ball_x + 6 >= x
                && self.ball_x - 6 <= x + 56
                && self.ball_y + 6 >= y
                && self.ball_y - 6 <= y + 18
            {
                *alive = false;
                self.bricks_hit += 1;
                self.vy = -self.vy;
                self.ball_y = previous_y;
                break;
            }
        }
        if self.ball_y > 486 {
            self.misses += 1;
            self.ball_x = 320;
            self.ball_y = 365;
            self.vx = 3;
            self.vy = -4;
        }
        if self.bricks.iter().all(|&alive| !alive) {
            self.bricks.fill(true);
        }
        self.steps += 1;
    }

    fn state(&self) -> serde_json::Value {
        let bricks: String = self
            .bricks
            .iter()
            .map(|&alive| if alive { '1' } else { '0' })
            .collect();
        json!({
            "steps": self.steps, "paddle_x": self.paddle_x,
            "ball_x": self.ball_x, "ball_y": self.ball_y,
            "vx": self.vx, "vy": self.vy, "bricks_hit": self.bricks_hit,
            "misses": self.misses, "bricks": bricks,
        })
    }

    fn paint(&self, origin: Point<Pixels>, scale: f32, window: &mut Window) {
        let rect = |x: i32, y: i32, w: i32, h: i32| {
            Bounds::new(
                origin + point(px(x as f32 * scale), px(y as f32 * scale)),
                size(px(w as f32 * scale), px(h as f32 * scale)),
            )
        };
        for (i, &alive) in self.bricks.iter().enumerate() {
            if alive {
                let (x, y) = brick_origin(i);
                window.paint_quad(fill(rect(x, y, 56, 18), rgb(COLORS[i / 10])));
            }
        }
        window.paint_quad(fill(rect(self.paddle_x, 440, 96, 12), rgb(0xf8fafc)));
        window.paint_quad(
            fill(
                rect(self.ball_x - 6, self.ball_y - 6, 12, 12),
                rgb(0xfacc15),
            )
            .corner_radii(px(6.0 * scale)),
        );
    }
}

#[derive(Default)]
struct FrameLog {
    times: VecDeque<Instant>,
    last_readout: Option<Instant>,
    fps: Option<f64>,
}

impl FrameLog {
    fn record(&mut self, now: Instant) {
        self.times.push_back(now);
        while self
            .times
            .front()
            .is_some_and(|t| now - *t > Duration::from_secs(10))
        {
            self.times.pop_front();
        }
        if self
            .last_readout
            .is_some_and(|t| now - t < Duration::from_millis(250))
        {
            return;
        }
        self.last_readout = Some(now);
        let start = self
            .times
            .partition_point(|t| now - *t > Duration::from_millis(500));
        let elapsed = (now - self.times[start]).as_secs_f64();
        let count = self.times.len() - start - 1;
        self.fps = (elapsed > 0.).then(|| count as f64 / elapsed);
    }

    fn dump(&self) -> Option<String> {
        let elapsed_ms = (*self.times.back()? - *self.times.front()?).as_secs_f64() * 1000.;
        if elapsed_ms <= 0. {
            return None;
        }
        let frames: Vec<_> = self
            .times
            .iter()
            .zip(self.times.iter().skip(1))
            .map(|(a, b)| (*b - *a).as_secs_f64() * 1000.)
            .collect();
        Some(
            json!({"source": "gpui", "metric": "game_updates",
            "average_updates_per_s": 1000. * frames.len() as f64 / elapsed_ms,
            "duration_ms": elapsed_ms, "frames_ms": frames})
            .to_string(),
        )
    }
}

struct Game {
    board: Board,
    focus: FocusHandle,
    replay: bool,
    left: bool,
    right: bool,
    first: bool,
    running: bool,
    callback_pending: bool,
    previous: Option<Instant>,
    intervals: Vec<f64>,
    live_frames: FrameLog,
    recording: bool,
}

impl Game {
    fn new(window: &mut Window, cx: &mut Context<Self>) -> Self {
        let focus = cx.focus_handle();
        window.focus(&focus);
        Self {
            board: Board::new(),
            focus,
            replay: env::var("BENCH_GAME").as_deref() == Ok("1"),
            left: false,
            right: false,
            first: true,
            running: false,
            callback_pending: false,
            previous: None,
            intervals: Vec::with_capacity(MEASURED),
            live_frames: FrameLog::default(),
            recording: env::var("BENCH_GAME_RECORDING").as_deref() == Ok("1"),
        }
    }

    fn key(&mut self, key: &str, down: bool) {
        match key {
            "left" => self.left = down,
            "right" => self.right = down,
            _ => {}
        }
    }

    fn save_frames(&self, cx: &mut Context<Self>) {
        let Some(report) = self.live_frames.dump() else {
            return;
        };
        signal(&format!("frames {report}"));
        let directory = env::current_dir().unwrap_or_else(|_| env::temp_dir());
        let dialog = cx.prompt_for_new_path(&directory, Some("brick-breaker-gpui-frames.json"));
        cx.background_executor()
            .spawn(async move {
                match dialog.await {
                    Ok(Ok(Some(path))) => {
                        if let Err(err) = std::fs::write(&path, report) {
                            eprintln!("Could not write {}: {err}", path.display());
                        }
                    }
                    Ok(Ok(None)) => {}
                    result => eprintln!("Could not open save dialog: {result:?}"),
                }
            })
            .detach();
    }

    fn advance(&mut self, cx: &mut Context<Self>) {
        self.board
            .advance(self.replay, i32::from(self.right) - i32::from(self.left));
        cx.notify();
    }

    fn schedule(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if std::mem::take(&mut self.first) {
            let game = cx.entity();
            let replay = self.replay;
            window.on_next_frame(move |_, app| {
                if replay {
                    signal("ready");
                }
                app.spawn(async move |app| {
                    if replay {
                        app.background_executor()
                            .timer(Duration::from_millis(1500))
                            .await;
                    }
                    game.update(app, |game, cx| {
                        game.running = true;
                        game.advance(cx);
                    })
                    .expect("game closed before start");
                })
                .detach();
            });
        }
        if !self.running || self.callback_pending {
            return;
        }
        self.callback_pending = true;
        let game = cx.entity();
        window.on_next_frame(move |window, app| {
            let now = Instant::now();
            game.update(app, |game, cx| {
                game.callback_pending = false;
                if !game.replay || game.recording {
                    game.live_frames.record(now);
                }
                if game.replay && game.board.steps >= WARMUP {
                    if let Some(previous) = game.previous.replace(now) {
                        game.intervals.push((now - previous).as_secs_f64() * 1000.);
                    } else {
                        signal("active");
                    }
                    if game.intervals.len() == MEASURED {
                        game.running = false;
                        signal("done");
                        let result = json!({
                            "frames_ms": &game.intervals, "state": game.board.state(),
                            "gpu": gpu::report(window),
                        });
                        signal(&format!("result {result}"));
                        cx.quit();
                        return;
                    }
                }
                game.advance(cx);
            });
        });
    }
}

impl Render for Game {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        self.schedule(window, cx);
        let board = self.board;
        let viewport = window.viewport_size();
        let scale = if self.recording {
            (viewport.width / px(640.)).min(viewport.height / px(480.))
        } else {
            1.
        };
        let left = if self.recording {
            (viewport.width - px(640. * scale)) * 0.5
        } else {
            px(0.)
        };
        let top = if self.recording {
            (viewport.height - px(480. * scale)) * 0.5
        } else {
            px(0.)
        };
        let hud = |x: f32, value: String| {
            div()
                .absolute()
                .left(left + px(x * scale))
                .top(top + px(10. * scale))
                .child(value)
        };
        div()
            .id("game")
            .track_focus(&self.focus)
            .on_key_down(cx.listener(|game, e: &KeyDownEvent, _, cx| {
                game.key(&e.keystroke.key, true);
                if !game.replay
                    && e.keystroke.key == "f"
                    && !e.is_held
                    && e.keystroke.modifiers == Default::default()
                {
                    game.save_frames(cx);
                }
            }))
            .on_key_up(cx.listener(|game, e: &KeyUpEvent, _, _| game.key(&e.keystroke.key, false)))
            .relative()
            .size_full()
            .bg(rgb(0x121d32))
            .text_color(rgb(0xf8fafc))
            .text_size(px(18. * scale))
            .child(
                canvas(
                    |_, _, _| (),
                    move |bounds, (), window, _| {
                        board.paint(bounds.origin + point(left, top), scale, window)
                    },
                )
                .size_full(),
            )
            .child(hud(
                20.,
                if self.recording {
                    "GPUI"
                } else {
                    "Brick Breaker"
                }
                .into(),
            ))
            .when(self.recording, |view| {
                let label = self
                    .live_frames
                    .fps
                    .map_or_else(|| "— FPS".into(), |fps| format!("{fps:.1} FPS"));
                view.child(hud(179., label))
            })
            .when(!self.replay, |view| {
                let label = self
                    .live_frames
                    .fps
                    .map_or_else(|| "— FPS ↓".into(), |fps| format!("{fps:.1} FPS ↓"));
                view.child(
                    div()
                        .id("save-frames")
                        .absolute()
                        .left(px(179.))
                        .top(px(8.))
                        .cursor_pointer()
                        .child(label)
                        .on_click(cx.listener(|game, _, _, cx| game.save_frames(cx))),
                )
            })
            .child(hud(356., format!("Bricks: {}", board.bricks_hit)))
            .child(hud(490., format!("Misses: {}", board.misses)))
    }
}

fn main() {
    Application::new().run(|app: &mut App| {
        let bounds = Bounds::centered(None, size(px(640.), px(480.)), app);
        app.on_window_closed(|app| {
            if app.windows().is_empty() {
                app.quit();
            }
        })
        .detach();
        let recording = env::var("BENCH_GAME_RECORDING").as_deref() == Ok("1");
        app.open_window(
            WindowOptions {
                window_bounds: Some(if recording {
                    WindowBounds::Maximized(bounds)
                } else {
                    WindowBounds::Windowed(bounds)
                }),
                is_resizable: recording,
                titlebar: Some(TitlebarOptions {
                    title: Some("Brick Breaker".into()),
                    ..Default::default()
                }),
                ..Default::default()
            },
            |window, app| app.new(|cx| Game::new(window, cx)),
        )
        .expect("open Brick Breaker");
        app.activate(true);
    });
}
