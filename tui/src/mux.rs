//! Tabs and panes in one window, as in tmux: each pane a conversation or a shell, the keys after a prefix (keys.rs).
//! Sessions run in the harness, not here: closing the window or detaching leaves them working.

use crate::api::{unbase64, Api, Message};
use crate::app::App;
use crate::brand;
use crate::keys::{bytes, Command, Keys, Step};
use crate::layout::{neighbour, Dir, Node, Tab};
use crate::loomi;
use crate::task::text;
use crate::theme::ACTIVE as T;
use crate::ui::{self, Drawn};
use crate::vt::Vt;
use crossterm::event::{Event, KeyEventKind, MouseButton, MouseEventKind};
use ratatui::layout::{Constraint, Layout, Rect};
use ratatui::style::{Modifier, Style};
use ratatui::text::{Line, Span};
use ratatui::widgets::{Block, BorderType, Clear, Paragraph};
use ratatui::Frame;
use reqwest::Method;
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap};
use tokio::sync::mpsc::UnboundedSender;
use unicode_width::UnicodeWidthStr;

/// What reaches the window from outside, for one of its panes or for itself.
pub enum Note {
    App(usize, Message),
    /// A shell was started for a pane, or could not be.
    Opened(usize, Result<Value, String>),
    /// A piece of a shell's output, its end, or that it is gone.
    Output(usize, Value),
    /// The saved layout to show.
    Layout(Result<Value, String>),
}

/// A shell on the server, shown in a pane.
struct Term {
    id: Option<String>,
    workspace: String,
    vt: Vt,
    write: Option<UnboundedSender<Value>>,
    ended: Option<String>,
    /// Output that came before the pane was drawn: it is read at the pane's size. What the shell asked in it is not answered again.
    waiting: Option<Vec<u8>>,
}

#[allow(clippy::large_enum_variant)] // a window has a few panes
enum Body {
    Chat(Box<App>, Drawn),
    Term(Term),
}

pub struct Mux {
    api: Api,
    tell: UnboundedSender<Note>,
    profile: String,
    remote: bool,
    panes: HashMap<usize, Body>,
    next: usize,
    tabs: Vec<Tab>,
    active: usize,
    pub keys: Keys,
    pub quit: bool,
    /// Left with the detach key: the layout was saved, the shells go on.
    pub detached: bool,
    help: bool,
    note: String,
    client: String,
    attached: BTreeSet<String>,
    /// The saved layout this window shows: its id and name.
    layout: Option<(String, String)>,
    areas: Vec<(usize, Rect)>,
}

const SAVED_AS: &str = "tui";

impl Mux {
    pub fn new(api: Api, tell: UnboundedSender<Note>, profile: String, remote: bool, keys: Keys) -> Self {
        let client = format!("tui-{}-{}", std::process::id(), std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_millis()));
        Self {
            api,
            tell,
            profile,
            remote,
            panes: HashMap::new(),
            next: 1,
            tabs: vec![],
            active: 0,
            keys,
            quit: false,
            detached: false,
            help: false,
            note: String::new(),
            client,
            attached: BTreeSet::new(),
            layout: None,
            areas: vec![],
        }
    }

    /// The first tab: a folder to open, a session to show, or a saved layout to bring back.
    pub fn start(&mut self, folder: String, session: &str, layout: &str) {
        let pane = self.chat(None, folder);
        if !session.is_empty() {
            self.app(pane).open(session);
        }
        self.tabs.push(Tab::new(pane));
        if !layout.is_empty() {
            let (api, tell, path) = (self.api.clone(), self.tell.clone(), format!("/layouts/{}", crate::encode(layout)));
            tokio::spawn(async move {
                let _ = tell.send(Note::Layout(api.call(Method::GET, &path, None).await));
            });
        }
    }

    fn chat(&mut self, workspace: Option<String>, folder: String) -> usize {
        let id = self.next;
        self.next += 1;
        let (tell, mut inbox) = tokio::sync::mpsc::unbounded_channel();
        let out = self.tell.clone();
        tokio::spawn(async move {
            while let Some(message) = inbox.recv().await {
                if out.send(Note::App(id, message)).is_err() {
                    break;
                }
            }
        });
        let mut app = App::new(self.api.clone(), tell, self.profile.clone(), self.remote, folder);
        app.prefix = self.keys.label();
        app.workspace = workspace;
        self.panes.insert(id, Body::Chat(Box::new(app), Drawn::default()));
        id
    }

    fn app(&mut self, pane: usize) -> &mut App {
        match self.panes.get_mut(&pane) {
            Some(Body::Chat(app, _)) => app,
            _ => unreachable!("pane {pane} is a conversation"),
        }
    }

    /// A shell in a folder; `running` is the id of one the server has already.
    fn term(&mut self, workspace: String, running: Option<String>) -> usize {
        let id = self.next;
        self.next += 1;
        self.panes.insert(id, Body::Term(Term { id: None, workspace: workspace.clone(), vt: Vt::new(80, 24), write: None, ended: None, waiting: None }));
        match running {
            Some(terminal) => self.connect(id, terminal),
            None => {
                let (api, tell) = (self.api.clone(), self.tell.clone());
                tokio::spawn(async move {
                    let path = format!("/workspaces/{workspace}/terminals");
                    let _ = tell.send(Note::Opened(id, api.call(Method::POST, &path, Some(json!({ "columns": 80, "rows": 24 }))).await));
                });
            }
        }
        id
    }

    /// Shows what the shell shows, and sends it what is typed, in order.
    fn connect(&mut self, pane: usize, terminal: String) {
        let Some(Body::Term(term)) = self.panes.get_mut(&pane) else { return };
        let (write, mut queue) = tokio::sync::mpsc::unbounded_channel::<Value>();
        let (api, path) = (self.api.clone(), format!("/terminals/{terminal}"));
        tokio::spawn(async move {
            while let Some(mut body) = queue.recv().await {
                // Keys that came meanwhile go in one request.
                while let Ok(more) = queue.try_recv() {
                    match (body["text"].as_str(), more["text"].as_str()) {
                        (Some(a), Some(b)) if more.get("columns").is_none() => body["text"] = json!(format!("{a}{b}")),
                        _ => {
                            let _ = api.call(Method::POST, &path, Some(body)).await;
                            body = more;
                        }
                    }
                }
                let _ = api.call(Method::POST, &path, Some(body)).await;
            }
        });
        // The size it is drawn at is sent when it is first drawn.
        term.vt = Vt::new(1, 1);
        term.waiting = Some(vec![]);
        term.write = Some(write);
        term.id = Some(terminal.clone());
        let (api, tell) = (self.api.clone(), self.tell.clone());
        tokio::spawn(async move {
            api.output(&terminal, |event| tell.send(Note::Output(pane, event)).is_ok()).await;
        });
    }

    fn tab(&mut self) -> &mut Tab {
        &mut self.tabs[self.active]
    }

    fn focused(&self) -> usize {
        self.tabs[self.active].focus
    }

    /// A conversation that has heard from the harness, if one has: it says what the harness can do and whether it is there.
    fn first_app(&self) -> Option<&App> {
        let apps = || {
            self.panes.values().filter_map(|b| match b {
                Body::Chat(app, _) => Some(app.as_ref()),
                Body::Term(_) => None,
            })
        };
        apps().find(|a| !a.info.is_null()).or_else(|| apps().next())
    }

    fn can(&self, what: &str) -> bool {
        self.first_app().is_some_and(|a| a.can(what))
    }

    /// The folder of the pane with the focus, for a pane opened beside it.
    fn folder(&self) -> Option<String> {
        match self.panes.get(&self.focused())? {
            Body::Chat(app, _) => app.session.as_ref().and_then(|s| s["workspace_id"].as_str().map(str::to_string)).or(app.workspace.clone()),
            Body::Term(term) => Some(term.workspace.clone()),
        }
    }

    pub fn working(&self) -> bool {
        self.panes.values().any(|b| matches!(b, Body::Chat(app, _) if app.working() || app.busy))
    }

    /// What Loomi shows while nothing works: the welcome figure's frame and the moment after an answer. The window draws
    /// again when this changes, and not on every beat.
    pub fn loomi_frame(&self) -> u64 {
        let set = &*loomi::SETTINGS;
        let moment = std::time::Duration::from_millis(loomi::completed_ms());
        let (now, mut key) = (loomi::clock(), 0u64);
        for body in self.panes.values() {
            if let Body::Chat(app, _) = body {
                let home = app.session.is_none() && set.welcome && set.motion;
                let after = app.woven.is_some_and(|at| at.elapsed() < moment);
                key = key.wrapping_mul(31).wrapping_add(if home { 1 + loomi::frame_of(loomi::Size::Welcome, "idle", now, true) as u64 } else { 0 } + if after { 7 } else { 0 });
            }
        }
        key
    }

    fn needs_update(app: &App) -> bool {
        app.busy
            || app.working()
            || !app.problem.is_empty()
            || !app.inbox.is_empty()
            || app.crew.iter().flatten().any(|a| matches!(text(a, "state"), "working" | "waiting" | "queued"))
            || app.turns().iter().filter_map(|t| t["actions"].as_array()).flatten().any(|a| matches!(text(a, "status"), "approved" | "executing"))
    }

    /// Keep checking active work every time. Idle panes can share a slower cadence.
    pub fn look(&self, all: bool) {
        for body in self.panes.values() {
            if let Body::Chat(app, _) = body {
                if all || Self::needs_update(app) {
                    app.look();
                }
            }
        }
    }

    fn fire(&self, method: Method, path: String, body: Option<Value>) {
        let api = self.api.clone();
        tokio::spawn(async move {
            let _ = api.call(method, &path, body).await;
        });
    }

    /// Tells the harness which sessions this window shows; `again` repeats it, which keeps them attached.
    pub fn attach(&mut self, again: bool) {
        if !self.can("attach") {
            return;
        }
        let shown: BTreeSet<String> = self.panes.values().filter_map(|b| if let Body::Chat(app, _) = b { app.id() } else { None }).collect();
        let body = json!({ "client_id": self.client, "kind": "tui", "name": "terminal interface" });
        for id in shown.iter().filter(|id| again || !self.attached.contains(*id)) {
            self.fire(Method::POST, format!("/sessions/{id}/attach"), Some(body.clone()));
        }
        for id in self.attached.difference(&shown) {
            self.fire(Method::POST, format!("/sessions/{id}/detach"), Some(json!({ "client_id": self.client })));
        }
        self.attached = shown;
    }

    // -- what comes in

    pub fn message(&mut self, note: Note) {
        match note {
            Note::App(pane, message) => {
                // Streaming task events cannot switch the attached session.
                let refresh = !matches!(message, Message::Event(..));
                if let Some(Body::Chat(app, _)) = self.panes.get_mut(&pane) {
                    app.message(message);
                }
                if refresh {
                    self.attach(false);
                }
            }
            Note::Opened(pane, Ok(row)) => self.connect(pane, text(&row, "id").to_string()),
            Note::Opened(pane, Err(problem)) => {
                if let Some(Body::Term(term)) = self.panes.get_mut(&pane) {
                    term.ended = Some(format!("No shell: {problem}"));
                }
            }
            Note::Output(pane, event) => {
                let Some(Body::Term(term)) = self.panes.get_mut(&pane) else { return };
                if let Some(data) = event["data"].as_str() {
                    if let Some(waiting) = &mut term.waiting {
                        waiting.extend(unbase64(data));
                        return;
                    }
                    term.vt.feed(&unbase64(data));
                    if !term.vt.replies.is_empty() {
                        let answer = std::mem::take(&mut term.vt.replies);
                        if let Some(write) = &term.write {
                            let _ = write.send(json!({ "text": answer }));
                        }
                    }
                } else if let Some(code) = event["exit_code"].as_i64() {
                    term.ended = Some(format!("The shell ended with {code}. {} x closes this pane.", self.keys.label()));
                } else if event["gone"] == true {
                    term.ended = Some(format!("The shell is closed: the harness was started again, or it was closed elsewhere. {} x closes this pane.", self.keys.label()));
                }
            }
            Note::Layout(Ok(layout)) => self.restore(&layout),
            Note::Layout(Err(problem)) => self.note = format!("The layout cannot be read: {problem}"),
        }
    }

    /// Shows a saved layout instead of what is open: its tabs and panes when this window saved it, else a tab for each session.
    fn restore(&mut self, layout: &Value) {
        let old: Vec<usize> = self.panes.keys().copied().collect();
        let mut tabs = vec![];
        if layout["client"] == SAVED_AS {
            for saved in layout["data"]["tabs"].as_array().into_iter().flatten() {
                let mut make = |pane: &Value| match (text(pane, "kind"), pane["terminal"].as_str()) {
                    ("terminal", Some(id)) => self.term(text(pane, "workspace").to_string(), Some(id.to_string())),
                    _ => {
                        let id = self.chat(pane["workspace"].as_str().map(str::to_string), String::new());
                        if let Some(session) = pane["session"].as_str() {
                            self.app(id).open(session);
                        }
                        id
                    }
                };
                if let Some(root) = Node::load(&saved["root"], &mut make) {
                    let mut tab = Tab::new(0);
                    let panes = root.panes();
                    tab.focus = panes[saved["focus"].as_u64().map_or(0, |n| n as usize).min(panes.len() - 1)];
                    tab.root = root;
                    tabs.push(tab);
                }
            }
        } else {
            for session in layout["sessions"].as_array().into_iter().flatten().filter_map(Value::as_str) {
                let id = self.chat(None, String::new());
                self.app(id).open(session);
                tabs.push(Tab::new(id));
            }
        }
        if tabs.is_empty() {
            self.note = format!("The layout {} has nothing that is still there.", text(layout, "name"));
            return;
        }
        for id in old {
            self.panes.remove(&id);
        }
        self.active = layout["data"]["active"].as_u64().map_or(0, |n| n as usize).min(tabs.len() - 1);
        self.tabs = tabs;
        self.layout = Some((text(layout, "id").to_string(), text(layout, "name").to_string()));
        self.attach(false);
    }

    /// What this window shows, as a layout keeps it.
    pub fn saved(&self) -> (Value, Vec<String>) {
        let pane = |id: usize| match self.panes.get(&id) {
            Some(Body::Chat(app, _)) => json!({ "kind": "chat", "session": app.id(), "workspace": app.workspace }),
            Some(Body::Term(term)) => json!({ "kind": "terminal", "terminal": term.id, "workspace": term.workspace }),
            None => json!({ "kind": "chat" }),
        };
        let tabs: Vec<Value> = self.tabs.iter().map(|t| json!({ "root": t.root.save(&pane), "focus": t.root.panes().iter().position(|p| *p == t.focus).unwrap_or(0) })).collect();
        let mut sessions = vec![];
        for tab in &self.tabs {
            for id in tab.root.panes() {
                if let Some(Body::Chat(app, _)) = self.panes.get(&id) {
                    sessions.extend(app.id().filter(|s| !sessions.contains(s)));
                }
            }
        }
        (json!({ "tabs": tabs, "active": self.active }), sessions)
    }

    /// The name the layout was saved under when the window was detached.
    pub fn layout_name(&self) -> String {
        self.layout.as_ref().map_or(SAVED_AS.to_string(), |(_, name)| name.clone())
    }

    /// Before the program ends. Detached: the layout is saved and the shells go on. Closed: the shells it started end.
    /// The sessions stay in the harness either way.
    pub async fn leave(&mut self) -> Result<(), String> {
        let mut problem = Ok(());
        if self.detached {
            let (data, sessions) = self.saved();
            let body = json!({ "name": self.layout_name(), "client": SAVED_AS, "data": data, "sessions": sessions });
            problem = self.api.call(Method::POST, "/layouts", Some(body)).await.map(|_| ());
        } else {
            for body in self.panes.values() {
                if let Body::Term(Term { id: Some(id), ended: None, .. }) = body {
                    let _ = self.api.call(Method::DELETE, &format!("/terminals/{id}"), None).await;
                }
            }
        }
        if self.can("attach") {
            for id in &self.attached {
                let _ = self.api.call(Method::POST, &format!("/sessions/{id}/detach"), Some(json!({ "client_id": self.client }))).await;
            }
        }
        problem
    }

    // -- what the person does

    pub fn event(&mut self, event: Event) {
        if self.help {
            if matches!(event, Event::Key(k) if k.kind != KeyEventKind::Release) {
                self.help = false;
            }
            return;
        }
        match event {
            Event::Key(key) => match self.keys.take(key) {
                Step::Pass(key) => {
                    self.note.clear();
                    self.send_to(self.focused(), Event::Key(key));
                }
                Step::Do(command) => {
                    self.note.clear();
                    self.run(command);
                }
                Step::Wait | Step::Nothing => {}
            },
            Event::Mouse(mouse) => {
                let at = |r: &Rect| r.x <= mouse.column && mouse.column < r.right() && r.y <= mouse.row && mouse.row < r.bottom();
                let Some(&(pane, _)) = self.areas.iter().find(|(_, r)| at(r)) else { return };
                match mouse.kind {
                    MouseEventKind::Down(MouseButton::Left) => self.focus(pane),
                    MouseEventKind::ScrollUp | MouseEventKind::ScrollDown => self.send_to(pane, Event::Mouse(mouse)),
                    _ => {}
                }
            }
            Event::Paste(_) => self.send_to(self.focused(), event),
            _ => {}
        }
        self.attach(false);
    }

    fn send_to(&mut self, pane: usize, event: Event) {
        match self.panes.get_mut(&pane) {
            Some(Body::Chat(app, _)) => {
                app.event(event);
                if app.quit {
                    self.quit = true;
                }
            }
            Some(Body::Term(term)) => {
                let typed = match &event {
                    Event::Key(key) if key.kind != KeyEventKind::Release => bytes(key),
                    Event::Paste(text) => Some(text.replace("\r\n", "\r").replace('\n', "\r")),
                    _ => None,
                };
                if let (Some(text), Some(write), None) = (typed, &term.write, &term.ended) {
                    let _ = write.send(json!({ "text": text }));
                }
            }
            None => {}
        }
    }

    fn focus(&mut self, pane: usize) {
        if self.tabs[self.active].root.has(pane) {
            self.tab().focus = pane;
        }
    }

    fn split(&mut self, new: usize, side: bool) {
        let focus = self.focused();
        let tab = self.tab();
        tab.root.split(focus, new, side);
        tab.focus = new;
        tab.zoom = false;
    }

    fn run(&mut self, command: Command) {
        match command {
            Command::SplitSide | Command::SplitStack => {
                let pane = self.chat(self.folder(), String::new());
                self.split(pane, command == Command::SplitSide);
            }
            Command::Terminal => {
                if !self.can("terminal") {
                    self.note = "This harness offers no shell: only a server that this computer alone reaches does.".into();
                    return;
                }
                let Some(folder) = self.folder() else {
                    self.note = "A shell works in a folder: open one first with /folder.".into();
                    return;
                };
                let pane = self.term(folder, None);
                self.split(pane, true);
            }
            Command::NewTab => {
                let pane = self.chat(self.folder(), String::new());
                self.tabs.push(Tab::new(pane));
                self.active = self.tabs.len() - 1;
            }
            Command::Next => self.active = (self.active + 1) % self.tabs.len(),
            Command::Previous => self.active = (self.active + self.tabs.len() - 1) % self.tabs.len(),
            Command::Tab(n) if n < self.tabs.len() => self.active = n,
            Command::Tab(_) => {}
            Command::Focus(dir) => {
                if let Some(pane) = neighbour(&self.areas, self.focused(), dir) {
                    self.focus(pane);
                }
            }
            Command::Grow(dir) => {
                let focus = self.focused();
                let by = if matches!(dir, Dir::Right | Dir::Down) { 5 } else { -5 };
                self.tab().root.grow(focus, matches!(dir, Dir::Left | Dir::Right), by);
            }
            Command::Zoom => {
                let tab = self.tab();
                tab.zoom = !tab.zoom && tab.root.panes().len() > 1;
            }
            Command::Close => self.close(),
            Command::Detach => {
                if !self.can("layouts") {
                    self.note = "This harness keeps no layouts; Ctrl+C closes the window and the sessions go on.".into();
                    return;
                }
                self.detached = true;
                self.quit = true;
            }
            Command::Sessions => match self.panes.get_mut(&self.tabs[self.active].focus) {
                Some(Body::Chat(app, _)) => app.manage(),
                _ => self.note = "The sessions open in a conversation pane.".into(),
            },
            Command::Help => self.help = true,
        }
    }

    fn close(&mut self) {
        let pane = self.focused();
        if let Some(Body::Term(Term { id: Some(id), ended: None, .. })) = self.panes.get(&pane) {
            self.fire(Method::DELETE, format!("/terminals/{id}"), None);
        }
        if !self.tab().close(pane) {
            self.tabs.remove(self.active);
            if self.tabs.is_empty() {
                self.quit = true;
                return;
            }
            self.active = self.active.min(self.tabs.len() - 1);
        }
        self.panes.remove(&pane);
    }

    // -- the window

    fn tab_name(&self, tab: &Tab) -> String {
        match self.panes.get(&tab.focus) {
            Some(Body::Chat(app, _)) => app.session.as_ref().map_or("new".into(), |s| {
                let title = text(s, "title");
                let short: String = title.chars().take(16).collect();
                if short.len() < title.len() {
                    format!("{short}…")
                } else {
                    short
                }
            }),
            Some(Body::Term(_)) => "shell".into(),
            None => String::new(),
        }
    }

    pub fn draw(&mut self, f: &mut Frame, tick: usize) {
        let [body, bar] = Layout::vertical([Constraint::Min(1), Constraint::Length(1)]).areas(f.area());
        let tab = &self.tabs[self.active];
        let (focus, many) = (tab.focus, tab.root.panes().len() > 1 && !tab.zoom);
        let (areas, lines) = tab.areas(body);
        for line in lines {
            let bar: Vec<Line> = (0..line.height).map(|_| Line::from("│")).collect();
            f.render_widget(Paragraph::new(bar).style(Style::new().fg(T.border).bg(T.bg)), line);
        }
        for &(id, r) in &areas {
            if r.width == 0 || r.height == 0 {
                continue;
            }
            match self.panes.get_mut(&id) {
                Some(Body::Chat(app, drawn)) => {
                    app.focused = id == focus || !many;
                    ui::draw_in(f, r, app, drawn, tick);
                }
                Some(Body::Term(term)) => draw_term(f, r, term, id == focus || !many),
                None => {}
            }
        }
        self.areas = areas;
        self.status(f, bar);
        if self.help {
            help(f, f.area(), &self.keys.label());
        }
    }

    fn status(&self, f: &mut Frame, r: Rect) {
        let mut line = vec![Span::styled(format!("[{}] ", brand::text("name")), Style::new().fg(T.accent).add_modifier(Modifier::BOLD))];
        for (n, tab) in self.tabs.iter().enumerate() {
            let busy = tab.root.panes().iter().any(|p| matches!(self.panes.get(p), Some(Body::Chat(app, _)) if app.working()));
            let style = match (n == self.active, busy) {
                (true, _) => Style::new().fg(T.text).add_modifier(Modifier::BOLD),
                (false, true) => Style::new().fg(T.info),
                (false, false) => Style::new().fg(T.muted),
            };
            let zoom = if tab.zoom { "Z" } else { "" };
            // A session that works behind another tab: Loomi in one cell, coloured by what it does.
            if busy && n != self.active && loomi::SETTINGS.tabs {
                let set = &*loomi::SETTINGS;
                let doing = tab.root.panes().iter().find_map(|p| match self.panes.get(p) {
                    Some(Body::Chat(app, _)) if app.working() => app.live.as_ref().map(|l| l.loom.view(l.clock()).visual),
                    _ => None,
                });
                line.push(loomi::glyph(&doing.unwrap_or_else(|| "working".into()), loomi::clock(), set.motion, set.ascii));
            }
            line.push(Span::styled(format!("{n}:{}{}{zoom} ", self.tab_name(tab), if n == self.active { "*" } else { "" }), style));
        }
        let right = if self.keys.armed {
            Span::styled(format!(" {} … ", self.keys.label()), Style::new().fg(T.bg).bg(T.accent))
        } else if !self.note.is_empty() {
            Span::styled(format!(" {} ", self.note), Style::new().fg(T.warning))
        } else {
            match self.first_app() {
                Some(app) if !app.problem.is_empty() => Span::styled(" Offline ", Style::new().fg(T.error)),
                Some(app) if app.info.is_null() => Span::styled(" Connecting ", Style::new().fg(T.muted)),
                _ => Span::styled(format!(" Online · {} ? keys ", self.keys.label()), Style::new().fg(T.success)),
            }
        };
        let used: usize = line.iter().map(|s| s.content.width()).sum();
        let gap = (r.width as usize).saturating_sub(used + right.content.width());
        line.push(Span::raw(" ".repeat(gap)));
        line.push(right);
        f.render_widget(Paragraph::new(Line::from(line)).style(Style::new().bg(T.panel)), r);
    }
}

fn draw_term(f: &mut Frame, r: Rect, term: &mut Term, focused: bool) {
    let [head, body] = Layout::vertical([Constraint::Length(1), Constraint::Min(0)]).areas(r);
    let name = format!(
        " shell · {}",
        if term.ended.is_some() {
            "ended"
        } else if term.id.is_some() {
            "running"
        } else {
            "starting"
        }
    );
    let style = if focused { Style::new().bg(T.panel).fg(T.text).add_modifier(Modifier::BOLD) } else { Style::new().bg(T.bg).fg(T.muted) };
    f.render_widget(Paragraph::new(name).style(style), head);
    f.render_widget(Block::new().style(Style::new().bg(T.bg).fg(T.text)), body);
    if body.height == 0 || body.width == 0 {
        return;
    }
    if (term.vt.columns, term.vt.rows) != (body.width, body.height) && term.id.is_some() {
        term.vt.resize(body.width, body.height);
        if let Some(earlier) = term.waiting.take() {
            term.vt.feed(&earlier);
            term.vt.replies.clear();
        }
        if let Some(write) = &term.write {
            let _ = write.send(json!({ "columns": body.width, "rows": body.height }));
        }
    }
    let buffer = f.buffer_mut();
    for y in 0..body.height.min(term.vt.rows) {
        for x in 0..body.width.min(term.vt.columns) {
            let cell = term.vt.cell(x, y);
            if cell.c == '\0' {
                continue;
            }
            let at = &mut buffer[(body.x + x, body.y + y)];
            at.set_char(cell.c);
            at.set_style(Style::new().fg(T.text).bg(T.bg).patch(cell.style));
        }
    }
    if let Some(ended) = &term.ended {
        let at = Rect { y: body.bottom() - 1, height: 1, ..body };
        f.render_widget(Paragraph::new(ended.as_str()).style(Style::new().bg(T.selection).fg(T.warning)), at);
    } else if focused && term.vt.cursor && term.id.is_some() {
        f.set_cursor_position((body.x + term.vt.x.min(body.width - 1), body.y + term.vt.y.min(body.height - 1)));
    }
}

fn help(f: &mut Frame, area: Rect, prefix: &str) {
    let keys = [
        ("h  or  %", "A new conversation beside this pane"),
        ("v  or  \"", "A new conversation under this pane"),
        ("t", "A shell beside this pane, in its folder"),
        ("c", "A new tab"),
        ("n  p  0-9", "The next, the previous or that tab"),
        ("arrows", "The pane in that direction"),
        ("Alt+arrows", "This pane larger (→ ↓) or smaller (← ↑)"),
        ("z", "This pane fills the tab, or no longer"),
        ("x", "Close this pane (a shell in it ends)"),
        ("s", "Sessions: what each does, and open one here"),
        ("d", "Detach: the layout is saved, sessions and shells go on"),
    ];
    let mut lines: Vec<Line> = keys
        .iter()
        .map(|(k, t)| Line::from(vec![Span::styled(format!(" {k:<14}"), Style::new().fg(T.info).add_modifier(Modifier::BOLD)), Span::styled(*t, Style::new().fg(T.text))]))
        .collect();
    lines.push(Line::default());
    lines.push(Line::from(Span::styled(format!(" {prefix} first, then the key. {prefix} twice sends {prefix} to the pane."), Style::new().fg(T.muted))));
    let (w, h) = (72.min(area.width), (lines.len() as u16 + 2).min(area.height));
    let r = Rect { x: area.x + (area.width - w) / 2, y: area.y + (area.height - h) / 2, width: w, height: h };
    f.render_widget(Clear, r);
    let block = Block::bordered()
        .border_type(BorderType::Rounded)
        .border_style(Style::new().fg(T.accent))
        .title(Span::styled(" Panes and tabs, any key closes ", Style::new().fg(T.info).add_modifier(Modifier::BOLD)))
        .style(Style::new().bg(T.panel));
    f.render_widget(Paragraph::new(lines).block(block), r);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crossterm::event::{KeyCode, KeyEvent, KeyModifiers};
    use ratatui::{backend::TestBackend, Terminal};

    fn mux() -> (Mux, tokio::sync::mpsc::UnboundedReceiver<Note>) {
        let (tell, inbox) = tokio::sync::mpsc::unbounded_channel();
        let api = Api::new("http://127.0.0.1:9", "", "t").unwrap();
        let mut mux = Mux::new(api, tell, "Local Harness".into(), false, Keys::new("C-b"));
        mux.start(String::new(), "", "");
        for body in mux.panes.values_mut() {
            if let Body::Chat(app, _) = body {
                app.info = json!({ "capabilities": ["layouts", "attach"] });
            }
        }
        (mux, inbox)
    }

    fn keys(mux: &mut Mux, typed: &[KeyEvent]) {
        for key in typed {
            mux.event(Event::Key(*key));
        }
    }

    fn prefix(c: char) -> [KeyEvent; 2] {
        [KeyEvent::new(KeyCode::Char('b'), KeyModifiers::CONTROL), KeyEvent::new(KeyCode::Char(c), KeyModifiers::NONE)]
    }

    fn screen(mux: &mut Mux, width: u16, height: u16) -> Vec<String> {
        let mut terminal = Terminal::new(TestBackend::new(width, height)).unwrap();
        terminal.draw(|f| mux.draw(f, 0)).unwrap();
        let buffer = terminal.backend().buffer().clone();
        (0..height).map(|y| (0..width).map(|x| buffer[(x, y)].symbol()).collect::<String>().trim_end().to_string()).collect()
    }

    #[tokio::test]
    async fn panes_and_tabs_come_from_the_keys() {
        let (mut mux, _inbox) = mux();
        keys(&mut mux, &prefix('h'));
        assert_eq!(mux.tabs[0].root.panes(), [1, 2]);
        assert_eq!(mux.focused(), 2);
        keys(&mut mux, &prefix('v'));
        assert_eq!(mux.tabs[0].root.panes(), [1, 2, 3]);
        screen(&mut mux, 120, 30);
        keys(&mut mux, &[KeyEvent::new(KeyCode::Char('b'), KeyModifiers::CONTROL), KeyEvent::new(KeyCode::Left, KeyModifiers::NONE)]);
        assert_eq!(mux.focused(), 1, "the arrow went to the pane on the left");
        keys(&mut mux, &prefix('z'));
        assert!(mux.tabs[0].zoom);
        keys(&mut mux, &prefix('c'));
        assert_eq!((mux.tabs.len(), mux.active), (2, 1));
        keys(&mut mux, &prefix('n'));
        assert_eq!(mux.active, 0);
        keys(&mut mux, &prefix('1'));
        assert_eq!(mux.active, 1);
        keys(&mut mux, &prefix('x'));
        assert_eq!((mux.tabs.len(), mux.active), (1, 0), "closing the last pane of a tab closes the tab");
        assert!(!mux.quit);
    }

    #[tokio::test]
    async fn typed_keys_reach_the_pane_with_the_focus() {
        let (mut mux, _inbox) = mux();
        keys(&mut mux, &prefix('h'));
        keys(&mut mux, &[KeyEvent::new(KeyCode::Char('h'), KeyModifiers::NONE), KeyEvent::new(KeyCode::Char('i'), KeyModifiers::NONE)]);
        assert_eq!(mux.app(2).input.iter().collect::<String>(), "hi");
        assert!(mux.app(1).input.is_empty());
    }

    #[tokio::test]
    async fn only_idle_panes_can_skip_a_status_check() {
        let (mut mux, _inbox) = mux();
        let app = mux.app(1);
        assert!(!Mux::needs_update(app));
        app.crew = Some(vec![json!({"state": "queued"})]);
        assert!(Mux::needs_update(app));
        app.crew = None;
        app.problem = "offline".into();
        assert!(Mux::needs_update(app));
        app.problem.clear();
        app.session = Some(json!({"turns": [{"actions": [{"status": "approved"}]}]}));
        assert!(Mux::needs_update(app));
    }

    #[tokio::test]
    async fn the_status_bar_names_the_tabs() {
        let (mut mux, _inbox) = mux();
        mux.app(1).session = Some(json!({ "id": "s1", "title": "dev", "turns": [] }));
        keys(&mut mux, &prefix('c'));
        let shown = screen(&mut mux, 100, 20);
        let bar = shown.last().unwrap();
        assert!(bar.starts_with("[xnloom] 0:dev 1:new*"), "{bar}");
        assert!(bar.ends_with("Online · Ctrl+B ? keys"), "{bar}");
        mux.event(Event::Key(KeyEvent::new(KeyCode::Char('b'), KeyModifiers::CONTROL)));
        assert!(screen(&mut mux, 100, 20).last().unwrap().ends_with("Ctrl+B …"));
    }

    #[tokio::test]
    async fn detaching_keeps_the_layout() {
        let (mut mux, _inbox) = mux();
        mux.app(1).session = Some(json!({ "id": "s1", "title": "dev", "turns": [] }));
        keys(&mut mux, &prefix('v'));
        mux.panes.insert(9, Body::Term(Term { id: Some("t1".into()), workspace: "w1".into(), vt: Vt::new(2, 2), write: None, ended: None, waiting: None }));
        mux.tabs[0].root.split(2, 9, true);
        keys(&mut mux, &prefix('d'));
        assert!(mux.quit && mux.detached);
        let (data, sessions) = mux.saved();
        assert_eq!(sessions, ["s1"]);
        assert_eq!(data["tabs"][0]["root"]["split"], "stack");
        assert_eq!(data["tabs"][0]["root"]["second"]["second"]["pane"], json!({ "kind": "terminal", "terminal": "t1", "workspace": "w1" }));
        assert_eq!(mux.layout_name(), "tui");

        // And it comes back the same.
        let (mut again, _inbox) = self::mux();
        again.restore(&json!({ "id": "l1", "name": "tui", "client": "tui", "data": data, "sessions": sessions }));
        assert_eq!(again.tabs.len(), 1);
        assert_eq!(again.tabs[0].root.panes().len(), 3);
        assert!(again.panes.values().any(|b| matches!(b, Body::Term(t) if t.id.as_deref() == Some("t1"))));
        assert_eq!(again.layout_name(), "tui");
    }

    #[tokio::test]
    async fn a_layout_of_another_client_opens_a_tab_for_each_session() {
        let (mut mux, _inbox) = mux();
        mux.restore(&json!({ "id": "l2", "name": "work", "client": "desktop", "data": {}, "sessions": ["a", "b"] }));
        assert_eq!(mux.tabs.len(), 2);
        assert_eq!(mux.layout_name(), "work");
    }

    #[tokio::test]
    async fn a_shell_shows_its_output_and_gets_the_keys() {
        let (mut mux, _inbox) = mux();
        let (write, mut sent) = tokio::sync::mpsc::unbounded_channel();
        mux.panes.insert(9, Body::Term(Term { id: Some("t1".into()), workspace: "w1".into(), vt: Vt::new(20, 3), write: Some(write), ended: None, waiting: Some(vec![]) }));
        mux.tabs[0].root.split(1, 9, true);
        mux.tabs[0].focus = 9;
        mux.message(Note::Output(9, json!({ "data": "JCBscw==", "at": 4 }))); // "$ ls"
        keys(&mut mux, &[KeyEvent::new(KeyCode::Enter, KeyModifiers::NONE)]);
        assert_eq!(sent.try_recv().unwrap(), json!({ "text": "\r" }));
        keys(&mut mux, &prefix('b')[..1]);
        keys(&mut mux, &prefix('b')[..1]);
        assert_eq!(sent.try_recv().unwrap(), json!({ "text": "\u{2}" }), "the prefix twice reaches the shell");
        let shown = screen(&mut mux, 81, 10);
        assert!(shown[1].ends_with("$ ls"), "{shown:?}");
        assert_eq!(sent.try_recv().unwrap(), json!({ "columns": 40, "rows": 8 }), "the shell is told its size");
        mux.message(Note::Output(9, json!({ "exit_code": 0 })));
        assert!(screen(&mut mux, 81, 10)[8].contains("The shell ended with 0"));
    }
}
