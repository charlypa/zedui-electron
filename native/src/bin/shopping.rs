#[path = "../gpu.rs"]
mod gpu;

use gpui::{
    App, Application, Bounds, Context, FocusHandle, KeyDownEvent, MouseButton, ScrollHandle,
    TitlebarOptions, Window, WindowBounds, WindowOptions, div, prelude::*, px, rgb, size,
};
use serde::{Deserialize, Serialize};
use std::{
    env,
    fs::File,
    io::{self, Write},
    path::{Path, PathBuf},
};

#[derive(Clone, Deserialize, Serialize)]
struct Item {
    name: String,
    done: bool,
}

fn initial_items(file: Option<&Path>) -> io::Result<Vec<Item>> {
    if let Some(path) = file {
        match File::open(path) {
            Ok(data) => return Ok(serde_json::from_reader(data)?),
            Err(e) if e.kind() != io::ErrorKind::NotFound => return Err(e),
            Err(_) => {}
        }
    }
    Ok(["Milk", "Eggs", "Apples", "Rice"]
        .map(|name| Item {
            name: name.into(),
            done: false,
        })
        .into())
}

fn save(file: &Path, items: &[Item]) -> io::Result<()> {
    let directory = file
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    let mut temp = tempfile::NamedTempFile::new_in(directory)?;
    serde_json::to_writer(&mut temp, items)?;
    temp.write_all(b"\n")?;
    temp.flush()?;
    temp.persist(file)?;
    Ok(())
}

fn signal(message: &str) {
    println!("SHOP {message}");
    io::stdout().flush().expect("flush shopping-list event");
}

struct ShoppingList {
    items: Vec<Item>,
    file: Option<PathBuf>,
    read_failed: bool,
    error: Option<String>,
    draft: String,
    selected: usize,
    focus: FocusHandle,
    scroll: ScrollHandle,
    markers: Vec<String>,
    probe_gpu: bool,
}

impl ShoppingList {
    fn new(window: &mut Window, cx: &mut Context<Self>) -> Self {
        let file = env::var_os("BENCH_SHOP_FILE").map(PathBuf::from);
        let (items, error) = match initial_items(file.as_deref()) {
            Ok(items) => (items, None),
            Err(e) => (
                Vec::new(),
                Some(format!("Could not open shopping list: {e}")),
            ),
        };
        let mut markers = if let Some(error) = &error {
            eprintln!("{error}");
            vec![format!("error {error}")]
        } else {
            vec!["ready".into()]
        };
        if error.is_none() && env::var("BENCH_SHOP_VERIFY").as_deref() == Ok("1") {
            markers.push(format!(
                "list {}",
                serde_json::to_string(&items).expect("serialize items")
            ));
        }
        let focus = cx.focus_handle();
        window.focus(&focus);
        Self {
            items,
            file,
            read_failed: error.is_some(),
            error,
            draft: String::new(),
            selected: 0,
            focus,
            scroll: ScrollHandle::new(),
            markers,
            probe_gpu: env::var("BENCH_SHOP_GPU").as_deref() == Ok("1"),
        }
    }

    fn commit(
        &mut self,
        items: Vec<Item>,
        selected: usize,
        message: String,
        cx: &mut Context<Self>,
    ) -> bool {
        if self.read_failed {
            return false;
        }
        if let Some(file) = &self.file
            && let Err(e) = save(file, &items)
        {
            let message = format!("Could not save shopping list: {e}");
            signal(&format!("error {message}"));
            self.error = Some(message);
            cx.notify();
            return false;
        }
        self.items = items;
        self.selected = selected;
        self.scroll.scroll_to_item(selected);
        self.markers.push(message);
        self.error = None;
        cx.notify();
        true
    }

    fn add(&mut self, cx: &mut Context<Self>) {
        let name = self.draft.trim().to_string();
        if name.is_empty() {
            return;
        }
        let mut items = self.items.clone();
        let index = items.len();
        items.push(Item {
            name: name.clone(),
            done: false,
        });
        if self.commit(items, index, format!("added {name}"), cx) {
            self.draft.clear();
        }
    }

    fn toggle(&mut self, index: usize, cx: &mut Context<Self>) {
        let mut items = self.items.clone();
        let Some(item) = items.get_mut(index) else {
            return;
        };
        item.done = !item.done;
        let verb = if item.done { "checked" } else { "unchecked" };
        let message = format!("{verb} {}", item.name);
        self.commit(items, index, message, cx);
    }

    fn key(&mut self, event: &KeyDownEvent, _: &mut Window, cx: &mut Context<Self>) {
        let stroke = &event.keystroke;
        if self.read_failed || stroke.modifiers.control || stroke.modifiers.platform {
            return;
        }
        match stroke.key.as_str() {
            "enter" | "return" => self.add(cx),
            "backspace" => {
                self.draft.pop();
            }
            "escape" => self.draft.clear(),
            "up" | "down" if self.draft.is_empty() && !self.items.is_empty() => {
                self.selected = if stroke.key == "up" {
                    self.selected.saturating_sub(1)
                } else {
                    (self.selected + 1).min(self.items.len() - 1)
                };
                self.scroll.scroll_to_item(self.selected);
            }
            "space" | " " if self.draft.is_empty() => {
                if !event.is_held {
                    self.toggle(self.selected, cx);
                }
            }
            "space" | " " => self.draft.push(' '),
            _ => {
                if let Some(text) = stroke
                    .key_char
                    .as_deref()
                    .filter(|s| !s.is_empty() && !s.chars().any(char::is_control))
                {
                    self.draft.push_str(text);
                } else if stroke.key.len() == 1 && !stroke.modifiers.alt {
                    if stroke.modifiers.shift {
                        self.draft.push_str(&stroke.key.to_ascii_uppercase());
                    } else {
                        self.draft.push_str(&stroke.key);
                    }
                } else {
                    return;
                }
            }
        }
        cx.stop_propagation();
        cx.notify();
    }
}

impl Render for ShoppingList {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        if !self.markers.is_empty() {
            let markers = std::mem::take(&mut self.markers);
            let probe_gpu = std::mem::take(&mut self.probe_gpu);
            window.on_next_frame(move |window, _| {
                for message in markers {
                    signal(&message);
                }
                if probe_gpu {
                    signal(&format!("gpu {}", gpu::report(window)));
                }
            });
        }
        let complete = self.items.iter().filter(|item| item.done).count();
        let rows = self.items.iter().enumerate().map(|(i, item)| {
            div()
                .id(("item", i))
                .h(px(48.0))
                .flex_shrink_0()
                .flex()
                .items_center()
                .gap(px(12.0))
                .px(px(12.0))
                .mb(px(3.0))
                .rounded_md()
                .bg(rgb(if i == self.selected {
                    0xe0efe7
                } else {
                    0xffffff
                }))
                .on_mouse_down(
                    MouseButton::Left,
                    cx.listener(move |list, _, _, cx| list.toggle(i, cx)),
                )
                .child(
                    div()
                        .size(px(22.0))
                        .border_1()
                        .border_color(rgb(0x006d57))
                        .rounded_sm()
                        .flex()
                        .justify_center()
                        .items_center()
                        .text_color(rgb(0xffffff))
                        .when(item.done, |check| check.bg(rgb(0x006d57)).child("✓")),
                )
                .child(
                    div()
                        .when(item.done, |label| label.line_through())
                        .child(item.name.clone()),
                )
        });
        div()
            .id("shopping-list")
            .track_focus(&self.focus)
            .on_key_down(cx.listener(Self::key))
            .size_full()
            .flex()
            .flex_col()
            .p(px(28.0))
            .bg(rgb(0xf7f6ef))
            .text_color(rgb(0x182926))
            .text_size(px(16.0))
            .child(div().text_size(px(32.0)).child("Shopping list"))
            .child(div().child(format!("{complete} of {} checked", self.items.len())))
            .child(
                div()
                    .h(px(44.0))
                    .flex_shrink_0()
                    .mt(px(18.0))
                    .mb(px(12.0))
                    .px(px(12.0))
                    .bg(rgb(0xffffff))
                    .border_1()
                    .border_color(rgb(0x006d57))
                    .rounded_md()
                    .flex()
                    .items_center()
                    .child(if self.draft.is_empty() {
                        "Add an item".into()
                    } else {
                        self.draft.clone()
                    }),
            )
            .when_some(self.error.clone(), |view, message| {
                view.child(div().text_color(rgb(0x942728)).child(message))
            })
            .child(
                div()
                    .id("items")
                    .flex_1()
                    .min_h_0()
                    .flex()
                    .flex_col()
                    .overflow_y_scroll()
                    .track_scroll(&self.scroll)
                    .children(rows),
            )
            .child(
                div()
                    .mt(px(12.0))
                    .text_size(px(14.0))
                    .child("Type an item and press Enter. Use ↑ ↓ to select and Space to check."),
            )
    }
}

fn main() {
    Application::new().run(|app: &mut App| {
        let bounds = Bounds::centered(None, size(px(560.0), px(620.0)), app);
        app.on_window_closed(|app| {
            if app.windows().is_empty() {
                app.quit();
            }
        })
        .detach();
        app.open_window(
            WindowOptions {
                window_bounds: Some(WindowBounds::Windowed(bounds)),
                titlebar: Some(TitlebarOptions {
                    title: Some("Shopping list".into()),
                    ..Default::default()
                }),
                ..Default::default()
            },
            |window, app| app.new(|cx| ShoppingList::new(window, cx)),
        )
        .expect("open shopping list");
        app.activate(true);
    });
}
