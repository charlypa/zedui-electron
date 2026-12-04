use gpui::{Div, SharedString, div, prelude::*, px, rgb, uniform_list};
use std::{cell::RefCell, rc::Rc};

const HEADERS: [&str; 5] = ["ID", "Service", "Region", "Status", "Queue"];
const REGIONS: [&str; 4] = ["US East", "US West", "Europe", "Asia"];
const STATUS: [&str; 4] = ["Healthy", "Healthy", "Busy", "Idle"];
const NAVIGATION: [&str; 12] = [
    "Overview",
    "Activity",
    "Deployments",
    "Services",
    "Regions",
    "Traffic",
    "Queues",
    "Incidents",
    "Alerts",
    "Members",
    "Usage",
    "Settings",
];

pub struct Dashboard {
    rows: Rc<RefCell<Vec<[SharedString; 5]>>>,
    virtualized: bool,
    tick: usize,
}

impl Dashboard {
    pub fn new() -> Self {
        let rows = (0..100)
            .map(|index| {
                [
                    format!("S{:03}", index + 1).into(),
                    format!("Service {:02}", index + 1).into(),
                    REGIONS[index % REGIONS.len()].into(),
                    STATUS[index % STATUS.len()].into(),
                    ((index * 7) % 100).to_string().into(),
                ]
            })
            .collect();
        Self {
            rows: Rc::new(RefCell::new(rows)),
            virtualized: std::env::var("BENCH_VIRTUAL_TABLE").as_deref() == Ok("1"),
            tick: 0,
        }
    }

    pub fn advance(&mut self) {
        self.tick += 1;
        for (index, row) in self.rows.borrow_mut().iter_mut().take(12).enumerate() {
            row[4] = ((index * 7 + self.tick) % 100).to_string().into();
        }
    }

    pub fn render(&self, selected: usize) -> Div {
        let sidebar = div()
            .w(px(160.0))
            .p(px(16.0))
            .flex_shrink_0()
            .flex()
            .flex_col()
            .bg(rgb(0x202c39))
            .children(NAVIGATION.map(|name| div().h(px(24.0)).child(name)));
        let cards = div().flex().h(px(56.0)).flex_shrink_0().children(
            ["Services / 100", "Regions / 4", "Queues / 12"]
                .map(|label| div().flex_1().px(px(4.0)).bg(rgb(0x283848)).child(label)),
        );
        let header = div()
            .flex()
            .h(px(24.0))
            .flex_shrink_0()
            .bg(rgb(0x283848))
            .children(HEADERS.map(|name| div().flex_1().px(px(4.0)).child(name)));
        let row = move |index: usize, cells: &[SharedString; 5]| {
            div()
                .flex()
                .h(px(24.0))
                .flex_shrink_0()
                .when(index == selected, |row| row.bg(rgb(0x335c83)))
                .children(cells.iter().map(|text| div().flex_1().child(text.clone())))
        };
        let main = div()
            .flex_1()
            .p(px(16.0))
            .flex()
            .flex_col()
            .overflow_hidden()
            .child(div().h(px(40.0)).flex_shrink_0().child("Service dashboard"))
            .child(cards)
            .child(header);
        let main = if self.virtualized {
            let data = self.rows.clone();
            let count = data.borrow().len();
            main.pb(px(0.0)).child(
                uniform_list("dashboard-rows", count, move |range, window, _| {
                    let rows = data.borrow();
                    // Uniform-list rows lay out as roots. Match the table header's content width.
                    let width = window.viewport_size().width - px(160.0 + 2.0 * 16.0);
                    range
                        .map(|index| row(index, &rows[index]).w(width))
                        .collect()
                })
                .flex_1()
                .w_full(),
            )
        } else {
            main.children(
                self.rows
                    .borrow()
                    .iter()
                    .enumerate()
                    .map(|(i, cells)| row(i, cells)),
            )
        };
        div().size_full().flex().child(sidebar).child(main)
    }
}
