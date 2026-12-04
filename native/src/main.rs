use gpui::{
    App, Application, Bounds, Context, FocusHandle, KeyDownEvent, SharedString, TitlebarOptions,
    Window, WindowBounds, WindowOptions, div, prelude::*, px, rgb, size,
};
use std::{
    io::{self, Write},
    time::{Duration, Instant},
};

const FRAME_INTERVALS: usize = 120;
const VISIBLE_SELECTIONS: usize = 20;

fn signal(message: &str) {
    println!("BENCH {message}");
    io::stdout().flush().expect("flush benchmark event");
}

struct TaskList {
    focus: FocusHandle,
    labels: Vec<SharedString>,
    selected: usize,
    first_render: bool,
    key_update: bool,
    animating: bool,
    frame_pending: bool,
    previous_frame: Option<Instant>,
    intervals: Vec<f64>,
}

impl TaskList {
    fn new(window: &mut Window, cx: &mut Context<Self>) -> Self {
        let focus = cx.focus_handle();
        window.focus(&focus);
        Self {
            focus,
            labels: (1..=48).map(|i| format!("Task {i:02}").into()).collect(),
            selected: 0,
            first_render: true,
            key_update: false,
            animating: false,
            frame_pending: false,
            previous_frame: None,
            intervals: Vec::with_capacity(FRAME_INTERVALS),
        }
    }

    fn advance(&mut self, cx: &mut Context<Self>) {
        self.selected = (self.selected + 1) % VISIBLE_SELECTIONS;
        cx.notify();
    }

    fn key_down(&mut self, event: &KeyDownEvent, _: &mut Window, cx: &mut Context<Self>) {
        if (event.keystroke.key == "space" || event.keystroke.key == " ") && !self.animating {
            self.key_update = true;
            self.advance(cx);
        }
    }

    fn measure_render(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if std::mem::take(&mut self.first_render) {
            let entity = cx.entity();
            window.on_next_frame(move |_, app| {
                signal("ready");
                app.spawn(async move |app| {
                    app.background_executor()
                        .timer(Duration::from_secs(4))
                        .await;
                    entity
                        .update(app, |list, cx| {
                            list.animating = true;
                            signal("active");
                            list.advance(cx);
                        })
                        .expect("window closed before animation");
                })
                .detach();
            });
        }
        if std::mem::take(&mut self.key_update) {
            window.on_next_frame(|_, _| signal("keyframe"));
        }
        if self.animating && !self.frame_pending {
            self.frame_pending = true;
            let entity = cx.entity();
            window.on_next_frame(move |_, app| {
                let now = Instant::now();
                entity.update(app, |list, cx| {
                    list.frame_pending = false;
                    if let Some(previous) = list.previous_frame.replace(now) {
                        list.intervals.push((now - previous).as_secs_f64() * 1000.0);
                    }
                    if list.intervals.len() == FRAME_INTERVALS {
                        signal(&format!(
                            "result {{\"frames_ms\":{:?},\"response_ms\":[]}}",
                            list.intervals
                        ));
                        cx.quit();
                    } else {
                        list.advance(cx);
                    }
                });
            });
        }
    }
}

impl Render for TaskList {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        self.measure_render(window, cx);
        let rows = self.labels.iter().enumerate().map(|(i, label)| {
            div()
                .h(px(24.0))
                .flex_shrink_0()
                .when(i == self.selected, |row| row.bg(rgb(0x335c83)))
                .child(label.clone())
        });
        div()
            .id("task-list")
            .track_focus(&self.focus)
            .on_key_down(cx.listener(Self::key_down))
            .size_full()
            .p(px(16.0))
            .flex()
            .flex_col()
            .overflow_hidden()
            .bg(rgb(0x19212b))
            .text_color(rgb(0xe6edf3))
            .text_size(px(14.0))
            .child(div().h(px(40.0)).flex_shrink_0().child("Task board"))
            .children(rows)
    }
}

fn main() {
    Application::new().run(|app: &mut App| {
        let bounds = Bounds::centered(None, size(px(960.0), px(720.0)), app);
        let options = WindowOptions {
            window_bounds: Some(WindowBounds::Windowed(bounds)),
            titlebar: Some(TitlebarOptions {
                title: Some("UI Benchmark".into()),
                ..Default::default()
            }),
            ..Default::default()
        };
        app.open_window(options, |window, app| {
            app.new(|cx| TaskList::new(window, cx))
        })
        .expect("open benchmark window");
        app.activate(true);
    });
}
