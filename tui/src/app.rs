//! What is open and what the keys do. Nothing is drawn here, and nothing here waits: requests answer with a Message.

use crate::api::{Api, Message, What};
use crate::clipboard;
use crate::task::{running, text, Live};
use crossterm::event::{Event, KeyCode, KeyEvent, KeyEventKind, KeyModifiers, MouseEventKind};
use reqwest::Method;
use serde_json::{json, Value};
use std::io::Read;
use tokio::sync::mpsc::UnboundedSender;

/// The commands, with what they do. Typing "/" shows them.
pub const COMMANDS: [(&str, &str); 17] = [
    ("new", "Start a new session"),
    ("sessions", "Open an earlier session"),
    ("model", "Choose the model"),
    ("assistant", "Choose the assistant"),
    ("folder", "Choose or open the folder it may work in"),
    ("mode", "What it may do in the folder without asking"),
    ("retry", "Answer the last message again"),
    ("continue", "Go on where a stopped or unfinished answer ended"),
    ("edit", "Change the last message and send it again"),
    ("attach", "Send a picture or text file with the next message; alone, remove them"),
    ("copy", "Copy the last answer"),
    ("skills", "Show the skills"),
    ("tools", "Show the tools"),
    ("memory", "Show what is remembered"),
    ("approvals", "What waits for your decision at the harness, to approve or reject"),
    ("archive", "Put this session away"),
    ("quit", "Close this window; work that runs goes on"),
];

#[derive(Clone, PartialEq, Debug)]
pub enum Pick {
    Session(String),
    Model(String),
    Assistant(String),
    Folder(Option<String>),
    Mode(String),
    Command(&'static str),
    /// An item of the harness's approvals inbox: choosing it asks what to do with it.
    Inbox(String),
    /// The decision, chosen in that second list: key, approve or reject, and whether a high risk was confirmed.
    Decide(String, &'static str, bool),
    Nothing,
}

pub struct Picker {
    pub title: String,
    pub rows: Vec<(String, String, Pick)>,
    pub filter: String,
    pub at: usize,
}

impl Picker {
    pub fn shown(&self) -> Vec<&(String, String, Pick)> {
        let words = self.filter.to_lowercase();
        let hit = |r: &&(String, String, Pick)| {
            let row = format!("{} {}", r.0, r.1).to_lowercase();
            words.split_whitespace().all(|w| row.contains(w))
        };
        self.rows.iter().filter(hit).collect()
    }
}

pub struct App {
    pub api: Api,
    pub tell: UnboundedSender<Message>,
    pub profile: String,
    pub remote: bool,
    pub info: Value,
    pub problem: String,
    pub agents: Vec<Value>,
    /// The agents at work, from /agents/live; None when the harness does not tell (no agents_live).
    pub crew: Option<Vec<Value>>,
    pub models: Vec<Value>,
    pub tools: Vec<Value>,
    pub skills: Vec<Value>,
    pub memory: Vec<Value>,
    /// What waits for a decision at a harness with an approvals inbox (capability inbox).
    pub inbox: Vec<Value>,
    /// The width of the last drawn screen; 0 before the first. The title of an item approved here must fit the picker.
    pub screen_width: u16,
    /// The height of the last drawn screen; 0 before the first and while it is too small to draw the picker.
    pub screen_height: u16,
    /// How much the memory takes on disk, in bytes, where the harness says.
    pub memory_size: Option<f64>,
    pub sessions: Vec<Value>,
    pub workspaces: Vec<Value>,
    pub agent: String,
    pub model: String,
    pub standard: String, // the model "auto" stands for, or "auto"
    pub workspace: Option<String>,
    pub session: Option<Value>,
    pub live: Option<Live>,
    pub input: Vec<char>,
    pub cursor: usize,
    /// The task the message in the box replaces.
    pub replace: Option<String>,
    pub busy: bool,
    pub picker: Option<Picker>,
    /// A picker that waits for its list: the list is asked for again each time.
    waiting: Option<What>,
    /// Lines up from the end of the conversation.
    pub scroll: usize,
    pub toast: String,
    /// When the last answer was complete: Loomi says so for a moment.
    pub woven: Option<std::time::Instant>,
    pub help: bool,
    pub details: bool,
    pub quit: bool,
    /// Grows when the conversation is read again, so drawn text is thrown away.
    pub version: u64,
    /// Files for the next message: a name, and a picture ({"media_type","data"}) or {"text"}. Kept until a message took them.
    pub attached: Vec<(String, Value)>,
    carrying: bool,
    /// The pane with the keys, when the window is split.
    pub focused: bool,
    /// The key in front of the keys for panes and tabs, as it is written: "Ctrl+B".
    pub prefix: String,
}

/// Pictures the models read, by file ending.
const PICTURES: [(&str, &str); 5] = [("png", "image/png"), ("jpg", "image/jpeg"), ("jpeg", "image/jpeg"), ("webp", "image/webp"), ("gif", "image/gif")];
const MAX_PICTURE: u64 = 12 << 20; // the harness's own limit
const MAX_TEXT: u64 = 200 << 10;

/// A file for the next message, or why it cannot be one.
pub fn attachment(path: &str) -> Result<(String, Value), String> {
    let path = path.strip_prefix("~/").and_then(|r| Some(format!("{}/{r}", std::env::var("HOME").ok()?))).unwrap_or_else(|| path.into());
    let name = std::path::Path::new(&path).file_name().map_or(path.clone(), |n| n.to_string_lossy().into_owned());
    let meta = std::fs::metadata(&path).map_err(|e| format!("{name}: {e}"))?;
    if !meta.is_file() {
        return Err(format!("{name} is not a file"));
    }
    let ending = name.rsplit_once('.').map(|(_, e)| e.to_ascii_lowercase()).unwrap_or_default();
    let picture = PICTURES.iter().find(|(e, _)| *e == ending);
    let (limit, too_large) = match picture {
        Some(_) => (MAX_PICTURE, format!("{name} is larger than {} MB", MAX_PICTURE >> 20)),
        None => (MAX_TEXT, format!("{name} is larger than {} kB; give the assistant a folder to read it there", MAX_TEXT >> 10)),
    };
    if meta.len() > limit {
        return Err(too_large);
    }
    // Never more than the limit, also when the file grows while it is read.
    let mut bytes = Vec::new();
    std::fs::File::open(&path).and_then(|f| f.take(limit + 1).read_to_end(&mut bytes)).map_err(|e| format!("{name}: {e}"))?;
    if bytes.len() as u64 > limit {
        return Err(too_large);
    }
    if let Some((_, kind)) = picture {
        return Ok((name, json!({ "media_type": kind, "data": base64(&bytes) })));
    }
    let text = String::from_utf8(bytes).map_err(|_| format!("{name} is neither text nor a picture"))?;
    Ok((name, json!({ "text": text })))
}

fn base64(bytes: &[u8]) -> String {
    const ABC: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let n = (chunk[0] as u32) << 16 | (*chunk.get(1).unwrap_or(&0) as u32) << 8 | *chunk.get(2).unwrap_or(&0) as u32;
        for i in 0..4 {
            out.push(if i <= chunk.len() { ABC[(n >> (18 - 6 * i) & 63) as usize] as char } else { '=' });
        }
    }
    out
}

fn rows(found: &Value, key: &str) -> Vec<Value> {
    found[key].as_array().cloned().unwrap_or_default()
}

impl App {
    pub fn new(api: Api, tell: UnboundedSender<Message>, profile: String, remote: bool, folder: String) -> Self {
        let app = Self {
            api,
            tell,
            profile,
            remote,
            info: Value::Null,
            problem: String::new(),
            agents: vec![],
            crew: None,
            models: vec![],
            tools: vec![],
            skills: vec![],
            memory: vec![],
            inbox: vec![],
            screen_width: 0,
            screen_height: 0,
            memory_size: None,
            sessions: vec![],
            workspaces: vec![],
            agent: String::new(),
            model: "auto".into(),
            standard: "auto".into(),
            workspace: None,
            session: None,
            live: None,
            input: vec![],
            cursor: 0,
            replace: None,
            busy: false,
            picker: None,
            waiting: None,
            scroll: 0,
            toast: String::new(),
            woven: None,
            help: false,
            details: false,
            quit: false,
            version: 0,
            attached: vec![],
            carrying: false,
            focused: true,
            prefix: "Ctrl+B".into(),
        };
        app.get(What::Info, "/info");
        if !folder.is_empty() && !remote {
            app.send(What::Folder, Method::POST, "/workspaces", json!({ "path": folder }));
        }
        app
    }

    fn get(&self, what: What, path: &str) {
        self.api.ask(&self.tell, what, Method::GET, path.into(), None);
    }

    fn send(&self, what: What, method: Method, path: &str, body: Value) {
        self.api.ask(&self.tell, what, method, path.into(), Some(body));
    }

    pub fn can(&self, what: &str) -> bool {
        self.info["capabilities"].as_array().is_some_and(|c| c.iter().any(|x| x == what))
    }

    /// Opens a session in this pane, as picking it in the list does.
    pub fn open(&mut self, id: &str) {
        self.picked(Pick::Session(id.into()));
    }

    /// Shows the sessions, as /sessions does.
    pub fn manage(&mut self) {
        self.run("sessions", "");
    }

    pub fn id(&self) -> Option<String> {
        self.session.as_ref().map(|s| text(s, "id").to_string())
    }

    pub fn turns(&self) -> &[Value] {
        self.session.as_ref().and_then(|s| s["turns"].as_array()).map_or(&[], Vec::as_slice)
    }

    /// The running task, if there is one.
    pub fn working(&self) -> bool {
        self.live.as_ref().is_some_and(|l| !l.done)
    }

    /// Questions that wait for an answer: of the running task, or left open by an earlier one.
    pub fn approvals(&self) -> Vec<&Value> {
        match &self.live {
            Some(live) if !live.done => live.approvals.iter().collect(),
            _ => self.turns().iter().filter_map(|t| t["approvals"].as_array()).flatten().collect(),
        }
    }

    pub fn folder(&self) -> Option<&Value> {
        let id = match &self.session {
            Some(s) => s["workspace_id"].as_str(),
            None => self.workspace.as_deref(),
        }?;
        self.workspaces.iter().find(|w| w["id"] == id)
    }

    pub fn chosen_model(&self) -> &str {
        let name = self.session.as_ref().map_or(self.model.as_str(), |s| s["model"].as_str().unwrap_or("auto"));
        if name == "auto" {
            &self.standard
        } else {
            name
        }
    }

    pub fn chosen_agent(&self) -> &str {
        match &self.session {
            Some(s) => text(s, "agent"),
            None => &self.agent,
        }
    }

    fn of_agent(&self) {
        let agent = crate::encode(self.chosen_agent());
        self.get(What::Models, &format!("/models?agent={agent}"));
        self.get(What::Tools, &format!("/tools?agent={agent}"));
    }

    // -- what comes in

    pub fn message(&mut self, message: Message) {
        match message {
            Message::Event(task, event) => {
                let Some(live) = self.live.as_mut().filter(|l| l.id == task) else { return };
                live.apply(&event);
                if live.done {
                    if live.loom.state == "completed" {
                        self.woven = Some(std::time::Instant::now());
                    }
                    // Remote harnesses may change state outside the visible tools.
                    let folders = self.remote || live.steps.iter().any(|s| s.tool == "open_folder");
                    let memory = self.remote || live.steps.iter().any(|s| s.tool == "remember");
                    self.reload();
                    self.get(What::Sessions, "/sessions");
                    if folders && self.can("workspaces") {
                        self.get(What::Workspaces, "/workspaces"); // the assistant may have opened one
                    }
                    if memory && self.can("memory") {
                        self.get(What::Memory, "/memory"); // it may have learned something
                    }
                }
            }
            Message::Got(what, Err(problem)) => {
                if what == What::Info {
                    self.problem = problem;
                    return;
                }
                if let What::Created(message) | What::Sent(message) = &what {
                    self.busy = false;
                    self.carrying = false; // the files stay for the next try
                    if self.input.is_empty() {
                        self.put(message);
                    }
                }
                self.toast = problem;
            }
            Message::Got(what, Ok(found)) => self.got(what, found),
        }
    }

    fn got(&mut self, what: What, found: Value) {
        match what.clone() {
            What::Info => {
                let first = self.info.is_null();
                self.info = found;
                self.problem.clear();
                if self.can("agents_live") {
                    self.get(What::Crew, "/agents/live"); // again with every look at /info, every few seconds
                }
                if first {
                    self.get(What::Agents, "/agents");
                    self.get(What::Sessions, "/sessions");
                    for (capability, what, path) in [("skills", What::Skills, "/skills"), ("memory", What::Memory, "/memory"), ("workspaces", What::Workspaces, "/workspaces")] {
                        if self.can(capability) {
                            self.get(what, path);
                        }
                    }
                }
            }
            What::Agents => {
                self.agents = rows(&found, "agents");
                if self.agent.is_empty() {
                    self.agent = self.agents.first().map_or(String::new(), |a| text(a, "name").into());
                }
                self.of_agent();
            }
            What::Crew => self.crew = Some(rows(&found, "agents")),
            What::Models => {
                self.standard = found["default"].as_str().unwrap_or("auto").into();
                self.models = rows(&found, "models").into_iter().filter(|m| m["embeddings"] != true).collect();
            }
            What::Tools => self.tools = rows(&found, "tools"),
            What::Skills => self.skills = rows(&found, "skills"),
            What::Memory => {
                self.memory = rows(&found, "memory");
                self.memory_size = found["size"].as_f64();
            }
            What::Sessions => self.sessions = rows(&found, "sessions"),
            What::Inbox => self.inbox = rows(&found, "items"),
            What::Decided => {
                self.toast = decided(&found);
                self.list(What::Inbox, "/inbox");
            }
            What::Workspaces => self.workspaces = rows(&found, "workspaces"),
            What::Session | What::Open => self.opened(found, what == What::Open),
            What::Created(message) => {
                let id = text(&found, "id").to_string();
                self.session = Some(found);
                self.post(&id, &message, None, true);
            }
            What::Sent(_) => {
                if std::mem::take(&mut self.carrying) {
                    self.attached.clear();
                }
                self.busy = false;
                self.replace = None;
                self.scroll = 0;
                self.reload();
            }
            What::Folder => {
                let id = text(&found, "id").to_string();
                self.get(What::Workspaces, "/workspaces");
                self.use_folder(Some(id));
            }
            What::Changed => {
                self.reload();
                self.get(What::Workspaces, "/workspaces");
                self.get(What::Sessions, "/sessions");
            }
            What::Closed => {
                self.close();
                self.get(What::Sessions, "/sessions");
            }
        }
        if self.waiting.as_ref() == Some(&what) {
            self.waiting = None;
            self.pick(&what);
        }
    }

    fn opened(&mut self, session: Value, open: bool) {
        // A late answer about a session that is no longer open.
        if !open && self.id().as_deref() != session["id"].as_str() {
            return;
        }
        let agent = self.chosen_agent().to_string();
        self.session = Some(session);
        self.version += 1;
        if open {
            self.scroll = 0;
            if agent != self.chosen_agent() {
                self.of_agent();
            }
        }
        let last = self.turns().last().filter(|t| running(text(t, "status"))).map(|t| text(t, "id").to_string());
        match last {
            None => self.live = None,
            Some(id) if self.live.as_ref().is_some_and(|l| l.id == id && !l.done) => {}
            Some(id) => {
                self.live = Some(Live { id: id.clone(), ..Live::default() });
                let (api, tell) = (self.api.clone(), self.tell.clone());
                tokio::spawn(async move {
                    api.follow(&id, |event| tell.send(Message::Event(id.clone(), event)).is_ok()).await;
                });
            }
        }
    }

    pub fn reload(&self) {
        if let Some(id) = self.id() {
            self.get(What::Session, &format!("/sessions/{id}"));
        }
    }

    /// Called now and then: is the harness there, and has approved work finished?
    pub fn look(&self) {
        self.get(What::Info, "/info");
        let mut actions = self.turns().iter().filter_map(|t| t["actions"].as_array()).flatten();
        if actions.any(|a| matches!(text(a, "status"), "approved" | "executing")) {
            self.reload();
        }
    }

    // -- what the person does

    fn close(&mut self) {
        self.session = None;
        self.live = None;
        self.replace = None;
        self.scroll = 0;
        self.version += 1;
    }

    fn put(&mut self, message: &str) {
        self.input = message.chars().collect();
        self.cursor = self.input.len();
    }

    /// Sends a message; `files` adds what /attach gave: text files in the message, pictures beside it.
    fn post(&mut self, session: &str, message: &str, replace: Option<String>, files: bool) {
        let mut body = json!({ "text": message });
        if let Some(id) = replace {
            body["replace"] = json!(id);
        }
        if files && !self.attached.is_empty() {
            let texts: String = self.attached.iter().filter_map(|(n, v)| Some(format!("\n\nThe file {n}:\n```\n{}\n```", v["text"].as_str()?))).collect();
            body["text"] = json!(format!("{message}{texts}"));
            let pictures: Vec<Value> = self.attached.iter().filter(|(_, v)| v["data"].is_string()).map(|(_, v)| v.clone()).collect();
            if !pictures.is_empty() {
                body["images"] = json!(pictures);
            }
            self.carrying = true;
        }
        self.send(What::Sent(message.into()), Method::POST, &format!("/sessions/{session}/messages"), body);
    }

    fn enter(&mut self) {
        let message: String = self.input.iter().collect::<String>().trim().to_string();
        if message.is_empty() || self.busy {
            return;
        }
        if let Some((name, rest)) = command(&message) {
            self.put("");
            self.run(name, rest);
            return;
        }
        if self.working() {
            self.toast = "It is still working. Esc stops it.".into();
            return;
        }
        self.busy = true;
        self.put("");
        match self.id() {
            Some(id) => self.post(&id, &message, self.replace.clone(), true),
            None => {
                let mut body = json!({ "agent": self.agent });
                if self.model != "auto" {
                    body["model"] = json!(self.model);
                }
                if let Some(id) = &self.workspace {
                    body["workspace_id"] = json!(id);
                }
                self.send(What::Created(message), Method::POST, "/sessions", body);
            }
        }
    }

    fn run(&mut self, name: &str, rest: &str) {
        let last = self.turns().last().cloned();
        match name {
            "new" => self.close(),
            "quit" => self.quit = true,
            "folder" if !rest.is_empty() => {
                if self.remote {
                    self.toast = "A folder of this computer cannot be used by a remote harness.".into();
                } else {
                    let path = rest.strip_prefix('~').and_then(|r| Some(format!("{}{r}", std::env::var("HOME").ok()?)));
                    self.send(What::Folder, Method::POST, "/workspaces", json!({ "path": path.unwrap_or_else(|| rest.into()) }));
                }
            }
            "attach" if rest.is_empty() => {
                self.toast = if self.attached.is_empty() { "Give a file: /attach ~/picture.png".into() } else { "The attached files are removed.".into() };
                self.attached.clear();
            }
            "attach" => match attachment(rest) {
                Ok(file) => {
                    self.toast = format!("{} goes with your next message.", file.0);
                    self.attached.push(file);
                }
                Err(problem) => self.toast = problem,
            },
            "sessions" => self.list(What::Sessions, "/sessions"),
            "skills" => self.list(What::Skills, "/skills"),
            "memory" => self.list(What::Memory, "/memory"),
            "approvals" if self.can("inbox") => self.list(What::Inbox, "/inbox"),
            "approvals" => self.toast = format!("{} asks its questions in the conversation: Alt+Y or Alt+N answers them.", self.profile),
            "folder" if self.can("workspaces") => self.list(What::Workspaces, "/workspaces"),
            "model" => self.pick(&What::Models),
            "tools" => self.pick(&What::Tools),
            "assistant" => self.pick(&What::Agents),
            "mode" => self.modes(),
            "copy" => {
                let answer = last.as_ref().map_or("", |t| text(t, "answer"));
                self.toast = if answer.is_empty() { "There is no answer to copy.".into() } else { clipboard::copy(answer) };
            }
            "retry" | "edit" | "continue" if self.working() => self.toast = "It is still working. Esc stops it.".into(),
            "continue" => {
                if let Some(id) = self.id().filter(|_| last.is_some()) {
                    self.busy = true;
                    self.post(&id, "Continue from where you stopped, in the language we have used.", None, false);
                } else {
                    self.toast = "There is nothing to continue.".into();
                }
            }
            "retry" => {
                if let (Some(turn), Some(id)) = (last, self.id()) {
                    self.busy = true;
                    self.post(&id, text(&turn, "request"), Some(text(&turn, "id").into()), false);
                }
            }
            "edit" => {
                if let Some(turn) = last {
                    self.put(text(&turn, "request"));
                    self.replace = Some(text(&turn, "id").into());
                }
            }
            "archive" => {
                if let Some(id) = self.id() {
                    self.send(What::Closed, Method::PATCH, &format!("/sessions/{id}"), json!({ "archived": true }));
                }
            }
            _ => self.toast = format!("{} does not offer this.", self.profile),
        }
    }

    /// Show a list when its fresh rows are here.
    fn list(&mut self, what: What, path: &str) {
        self.get(what.clone(), path);
        self.waiting = Some(what);
    }

    fn pick(&mut self, what: &What) {
        let s = |v: &Value, k: &str| text(v, k).replace('\n', " ");
        let (title, rows): (&str, Vec<(String, String, Pick)>) = match what {
            What::Sessions => (
                "Sessions",
                self.sessions
                    .iter()
                    .map(|r| {
                        let messages = match r["turns"].as_u64() {
                            Some(1) => "1 message".into(),
                            n => format!("{} messages", n.unwrap_or(0)),
                        };
                        // What it does now, where the harness says: "queued" with why, or "generating".
                        let doing = match (text(r, "status"), r["queue"].as_str().or(r["queue"]["reason"].as_str())) {
                            ("" | "idle" | "completed", _) => String::new(),
                            ("queued", Some(why)) => format!("waiting: {why} · "),
                            (status, _) => format!("{} · ", status.replace('_', " ")),
                        };
                        (s(r, "title"), format!("{doing}{messages}"), Pick::Session(s(r, "id")))
                    })
                    .collect(),
            ),
            What::Models => {
                let auto = match self.standard.split_once('/') {
                    Some((_, model)) => ("Standard".into(), model.into(), Pick::Model("auto".into())),
                    None => ("Automatic".into(), "the best available model for each request".into(), Pick::Model("auto".into())),
                };
                let place = |m: &Value| if m["local"] == true { "local" } else { "remote service" };
                let rows = self.models.iter().map(|m| (s(m, "id"), format!("{}, {}", s(m, "provider"), place(m)), Pick::Model(s(m, "name"))));
                ("Model", std::iter::once(auto).chain(rows).collect())
            }
            What::Agents => {
                // One profile: nothing to choose, so the row says where more are made instead of looking like a choice.
                let only = if self.agents.len() == 1 { "the only assistant profile; add more under agents: in the settings" } else { "" };
                ("Assistant profile", self.agents.iter().map(|a| (s(a, "title"), only.to_string(), Pick::Assistant(s(a, "name")))).collect())
            }
            What::Workspaces => {
                let none = ("No folder".into(), "open another one with /folder <path>".into(), Pick::Folder(None));
                let rows = self.workspaces.iter().map(|w| (s(w, "name"), s(w, "path"), Pick::Folder(Some(s(w, "id")))));
                ("Folder", std::iter::once(none).chain(rows).collect())
            }
            What::Skills => ("Skills", self.skills.iter().map(|k| (s(k, "name"), s(k, "description"), Pick::Nothing)).collect()),
            What::Tools => ("Tools", self.tools.iter().map(|t| (s(t, "name"), s(t, "description"), Pick::Nothing)).collect()),
            What::Memory => ("Memory", self.memory.iter().map(|m| (s(m, "key"), s(m, "content"), Pick::Nothing)).collect()),
            What::Inbox if self.inbox.is_empty() => ("Nothing waits for your decision", vec![]),
            What::Inbox => ("Waiting for your decision: Enter chooses one", self.inbox.iter().map(inbox_row).collect()),
            _ => return,
        };
        self.show(title, rows);
    }

    fn modes(&mut self) {
        let Some(folder) = self.folder() else {
            self.toast = "Open a folder first: /folder <path>".into();
            return;
        };
        let title = format!("In {}, now: {}", text(folder, "name"), text(folder, "mode"));
        let modes = self.info["modes"].as_object().cloned().unwrap_or_default();
        let rows = modes.iter().map(|(k, v)| (k.clone(), v.as_str().unwrap_or("").into(), Pick::Mode(k.clone())));
        self.show(&title, rows.collect());
    }

    fn show(&mut self, title: &str, rows: Vec<(String, String, Pick)>) {
        self.picker = Some(Picker { title: title.into(), rows, filter: String::new(), at: 0 });
    }

    fn use_folder(&mut self, id: Option<String>) {
        if let Some(session) = self.id() {
            self.send(What::Changed, Method::PATCH, &format!("/sessions/{session}"), json!({ "workspace_id": id }));
        }
        self.workspace = id; // the next new session works there too
    }

    fn picked(&mut self, pick: Pick) {
        let session = self.id().map(|id| format!("/sessions/{id}"));
        match pick {
            Pick::Session(id) => {
                self.close();
                self.get(What::Open, &format!("/sessions/{id}"));
            }
            Pick::Model(name) => match session {
                Some(path) => self.send(What::Changed, Method::PATCH, &path, json!({ "model": name })),
                None => self.model = name,
            },
            Pick::Assistant(name) => match session {
                Some(path) => self.send(What::Changed, Method::PATCH, &path, json!({ "agent": name })),
                None => {
                    self.agent = name;
                    if self.remote {
                        self.model = "auto".into();
                    }
                    self.of_agent();
                }
            },
            Pick::Folder(id) => self.use_folder(id),
            Pick::Mode(mode) => {
                if let Some(id) = self.folder().map(|w| text(w, "id").to_string()) {
                    self.send(What::Changed, Method::PATCH, &format!("/workspaces/{id}"), json!({ "mode": mode }));
                }
            }
            Pick::Command(name) => self.run(name, ""),
            Pick::Inbox(key) => self.ask_decision(&key),
            Pick::Decide(key, decision, confirm) => {
                // Checked again at the moment of the choice: the window may have been resized or made too small since the
                // picker was built, and an approval is sent only for what the picker can show whole now.
                let item = self.inbox.iter().find(|i| i["key"] == key.as_str()).cloned();
                if decision == "approve" && !item.as_ref().is_some_and(|i| self.approvable_here(i)) {
                    self.toast = "Not approved: this window cannot show the item whole now. Approve it in the app.".into();
                    return;
                }
                // Bound to the item as it was listed: one that changed since answers 409 and is listed again.
                let fp = self.inbox.iter().find(|i| i["key"] == key.as_str()).map(|i| text(i, "fp").to_string()).unwrap_or_default();
                self.send(What::Decided, Method::POST, "/inbox/decide", json!({ "keys": [key], "decision": decision, "confirm": confirm, "fingerprints": { key.as_str(): fp } }));
            }
            Pick::Nothing => {}
        }
    }

    /// The second list for one inbox item: approving or rejecting it is a key press there, never the first Enter.
    fn ask_decision(&mut self, key: &str) {
        let Some(item) = self.inbox.iter().find(|i| i["key"] == key).cloned() else { return };
        let risky = item["confirm"] == true;
        let mut rows = vec![];
        let title = decision_title(&item);
        let shown_whole = self.approvable_here(&item);
        if item["can_approve"] == true && !shown_whole {
            rows.push(("Approve in the app".to_string(), "it is shown in full there".to_string(), Pick::Nothing));
        }
        if item["can_approve"] == true && shown_whole {
            let why = if risky { "high risk: choosing this confirms it" } else { "only this item" };
            rows.push(("Approve".to_string(), why.to_string(), Pick::Decide(key.into(), "approve", risky)));
        }
        if item["can_reject"] == true {
            rows.push(("Reject".to_string(), "only this item".to_string(), Pick::Decide(key.into(), "reject", false)));
        }
        rows.push(("Cancel".to_string(), "decide nothing now".to_string(), Pick::Nothing));
        // Shown escaped: a character that could disguise the title becomes a visible \u escape.
        let shown: String = title.chars().map(|c| if (' '..='~').contains(&c) { c.to_string() } else { format!("\\u{{{:x}}}", c as u32) }).collect();
        self.show(&shown, rows);
    }

    /// Whether an inbox item may be approved in this terminal now. Fail closed: the picker cannot show arguments, detail
    /// or reason uncut, so an item with any of them is approved in the app or at the harness; its title must be printable
    /// ASCII (no newline, control, format or direction characters) and fit the picker's frame (at most 84 columns, two for
    /// the corners and two for the spaces around it) on the screen as last drawn, which must be large enough for the picker.
    fn approvable_here(&self, item: &Value) -> bool {
        let bare = ["arguments", "arguments_text", "detail", "reason"]
            .iter()
            .all(|k| item.get(*k).is_none_or(|v| v.is_null() || v.as_str() == Some("") || v.as_object().is_some_and(|o| o.is_empty())));
        let drawn = self.screen_width > 0 && self.screen_height > 0;
        let room = (self.screen_width.min(84) as usize).saturating_sub(4);
        item["can_approve"] == true && bare && drawn && title_fits(&decision_title(item), room)
    }

    fn decide(&mut self, decision: &str) {
        let Some(id) = self.approvals().first().map(|a| text(a, "id").to_string()) else { return };
        self.send(What::Changed, Method::POST, &format!("/approvals/{id}"), json!({ "decision": decision }));
        // The harness confirms with an event; until then the question must not take a second answer.
        if let Some(live) = self.live.as_mut() {
            live.approvals.retain(|a| a["id"] != id.as_str());
        }
        for turn in self.session.iter_mut().filter_map(|s| s["turns"].as_array_mut()).flatten() {
            if let Some(open) = turn["approvals"].as_array_mut() {
                open.retain(|a| a["id"] != id.as_str());
            }
        }
    }

    fn stop(&mut self) {
        if let Some(live) = self.live.as_ref().filter(|l| !l.done) {
            self.send(What::Changed, Method::POST, &format!("/tasks/{}/cancel", live.id), json!({}));
            self.toast = "Stopping…".into();
        }
    }

    // -- keys

    pub fn event(&mut self, event: Event) {
        match event {
            Event::Key(key) if key.kind != KeyEventKind::Release => self.key(key),
            Event::Paste(pasted) if self.picker.is_none() => {
                for c in pasted.replace("\r\n", "\n").replace('\r', "\n").chars() {
                    self.insert(c);
                }
            }
            Event::Mouse(mouse) => match mouse.kind {
                MouseEventKind::ScrollUp => self.scroll += 3,
                MouseEventKind::ScrollDown => self.scroll = self.scroll.saturating_sub(3),
                _ => {}
            },
            _ => {}
        }
    }

    fn insert(&mut self, c: char) {
        if c == '\n' || c == '\t' || !c.is_control() {
            self.input.insert(self.cursor, if c == '\t' { ' ' } else { c });
            self.cursor += 1;
        }
    }

    fn key(&mut self, key: KeyEvent) {
        let control = key.modifiers.contains(KeyModifiers::CONTROL);
        self.toast.clear();
        if control && matches!(key.code, KeyCode::Char('c' | 'd')) {
            self.quit = true;
            return;
        }
        if self.help {
            self.help = false;
            return;
        }
        if self.picker.is_some() {
            self.picker_key(key);
            return;
        }
        // Alt and a letter answers a question, so a letter that is typed never does.
        if key.modifiers.contains(KeyModifiers::ALT) && !self.approvals().is_empty() {
            let always = self.approvals().first().is_some_and(|a| a["rule"].is_string());
            match key.code {
                KeyCode::Char('y') => return self.decide("allow"),
                KeyCode::Char('a') if always => return self.decide("always"),
                KeyCode::Char('n') => return self.decide("deny"),
                _ => {}
            }
        }
        match key.code {
            KeyCode::F(1) => self.help = true,
            KeyCode::Char('n') if control => self.run("new", ""),
            KeyCode::Char('o') if control => self.run("sessions", ""),
            KeyCode::Char('p') if control => self.run("model", ""),
            KeyCode::Char('t') if control => {
                self.details = !self.details;
                self.version += 1;
            }
            KeyCode::Char('j') if control => self.insert('\n'),
            KeyCode::Char('u') if control => {
                self.input.drain(..self.cursor);
                self.cursor = 0;
            }
            KeyCode::Char('w') if control => {
                let mut at = self.cursor;
                while at > 0 && self.input[at - 1].is_whitespace() {
                    at -= 1;
                }
                while at > 0 && !self.input[at - 1].is_whitespace() {
                    at -= 1;
                }
                self.input.drain(at..self.cursor);
                self.cursor = at;
            }
            KeyCode::Char('/') if self.input.is_empty() => {
                let rows = COMMANDS.iter().map(|(n, t)| (format!("/{n}"), t.to_string(), Pick::Command(n)));
                self.show("Commands", rows.collect());
            }
            KeyCode::Char(c) if !control => self.insert(c),
            KeyCode::Enter if key.modifiers.intersects(KeyModifiers::ALT | KeyModifiers::SHIFT) => self.insert('\n'),
            KeyCode::Enter => self.enter(),
            KeyCode::Backspace if self.cursor > 0 => {
                self.cursor -= 1;
                self.input.remove(self.cursor);
            }
            KeyCode::Delete if self.cursor < self.input.len() => {
                self.input.remove(self.cursor);
            }
            KeyCode::Left => self.cursor = self.cursor.saturating_sub(1),
            KeyCode::Right => self.cursor = (self.cursor + 1).min(self.input.len()),
            KeyCode::Home => self.cursor = 0,
            KeyCode::End => self.cursor = self.input.len(),
            KeyCode::PageUp => self.scroll += 10,
            KeyCode::PageDown => self.scroll = self.scroll.saturating_sub(10),
            KeyCode::Up => self.scroll += 1,
            KeyCode::Down => self.scroll = self.scroll.saturating_sub(1),
            KeyCode::Esc if self.replace.take().is_some() => self.put(""),
            KeyCode::Esc => self.stop(),
            _ => {}
        }
    }

    fn picker_key(&mut self, key: KeyEvent) {
        let Some(picker) = self.picker.as_mut() else { return };
        let count = picker.shown().len();
        match key.code {
            KeyCode::Esc => self.picker = None,
            KeyCode::Up => picker.at = picker.at.saturating_sub(1),
            KeyCode::Down => picker.at = (picker.at + 1).min(count.saturating_sub(1)),
            KeyCode::PageUp => picker.at = picker.at.saturating_sub(10),
            KeyCode::PageDown => picker.at = (picker.at + 10).min(count.saturating_sub(1)),
            KeyCode::Backspace => {
                if picker.filter.pop().is_none() {
                    self.picker = None;
                } else {
                    picker.at = 0;
                }
            }
            KeyCode::Char(c) => {
                picker.filter.push(c);
                picker.at = 0;
                // "/folder ~/work" is typed in one go: it goes on in the message box.
                if c == ' ' && picker.title == "Commands" {
                    let typed = format!("/{}", picker.filter);
                    self.picker = None;
                    self.put(&typed);
                }
            }
            KeyCode::Enter => {
                let chosen = picker.shown().get(picker.at).map(|r| r.2.clone());
                self.picker = None;
                if let Some(pick) = chosen {
                    self.picked(pick);
                }
            }
            _ => {}
        }
    }
}

/// One row of the inbox list: what it is, and where it comes from; an item decided on its own page says so.
fn inbox_row(item: &Value) -> (String, String, Pick) {
    let mut about: Vec<String> =
        [text(item, "source_label"), text(item, "risk"), text(item, "code"), text(item, "requested_by")].iter().filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
    if item["here"] == true {
        about.push("asked in this conversation".into());
    }
    let open = item["can_approve"] == true || item["can_reject"] == true;
    if !open {
        about.push(format!("decide it there: {}", text(item, "open")));
    }
    let pick = if open { Pick::Inbox(text(item, "key").into()) } else { Pick::Nothing };
    (text(item, "title").replace('\n', " "), about.join(" · "), pick)
}

/// What the harness answered to a decision, in one line.
fn decided(found: &Value) -> String {
    rows(found, "results")
        .iter()
        .map(|r| match r["ok"] == true {
            true => format!("Done: {}", text(r, "title")),
            false => format!("Not decided: {} ({})", text(r, "title"), text(r, "message")),
        })
        .collect::<Vec<_>>()
        .join("; ")
}

/// "/model" or "/folder ~/work". A message may start with a path such as "/etc/hosts", so only known names count.
fn command(message: &str) -> Option<(&str, &str)> {
    let (name, rest) = message.strip_prefix('/')?.split_once(char::is_whitespace).unwrap_or((&message[1..], ""));
    COMMANDS.iter().any(|(n, _)| *n == name).then_some((name, rest.trim()))
}

/// The title of the decision picker for an inbox item.
fn decision_title(item: &Value) -> String {
    format!("{}{}", if item["confirm"] == true { "High risk: " } else { "" }, text(item, "title"))
}

/// An approval's title as the terminal can show it whole: printable ASCII, on one line, within `room` columns.
fn title_fits(title: &str, room: usize) -> bool {
    title.chars().all(|c| (' '..='~').contains(&c)) && title.len() <= room
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::sync::mpsc::unbounded_channel;

    fn press(app: &mut App, code: KeyCode, modifiers: KeyModifiers) {
        app.event(Event::Key(KeyEvent::new(code, modifiers)));
    }

    fn app() -> App {
        let (tell, _) = unbounded_channel();
        App::new(Api::new("http://127.0.0.1:9", "/harness/v1", "t").unwrap(), tell, "Local Harness".into(), false, String::new())
    }

    fn drawn(app: &mut App, width: u16, height: u16) {
        let mut terminal = ratatui::Terminal::new(ratatui::backend::TestBackend::new(width, height)).unwrap();
        terminal.draw(|f| crate::ui::draw(f, app, &mut crate::ui::Drawn::default(), 0)).unwrap();
    }

    #[tokio::test]
    async fn an_approval_is_checked_again_against_the_window_at_the_choice() {
        let mut app = app();
        app.info = json!({"capabilities": ["inbox"]});
        let title = "Restart nginx on web-01 after the 502 errors of the night";
        app.inbox = vec![json!({"key": "actions:action:1", "title": title, "can_approve": true, "can_reject": true, "fp": "f1"})];
        drawn(&mut app, 120, 40);
        app.ask_decision("actions:action:1");
        let approve = app.picker.as_ref().unwrap().rows[0].2.clone();
        assert_eq!(approve, Pick::Decide("actions:action:1".into(), "approve", false));
        // Made narrower after the picker was built: the title no longer fits, so the choice is refused.
        drawn(&mut app, 50, 40);
        app.picked(approve.clone());
        assert!(app.toast.starts_with("Not approved"));
        // A wide pane under 8 rows high draws only "Make this window larger.", not the picker: refused as well.
        app.toast.clear();
        drawn(&mut app, 200, 6);
        assert_eq!((app.screen_width, app.screen_height), (0, 0));
        app.picked(approve.clone());
        assert!(app.toast.starts_with("Not approved"));
        // Wide and high enough again: the same choice goes through; a rejection never needs the check.
        app.toast.clear();
        drawn(&mut app, 120, 40);
        app.picked(approve);
        assert!(!app.toast.starts_with("Not approved"));
        drawn(&mut app, 200, 6);
        app.picked(Pick::Decide("actions:action:1".into(), "reject", false));
        assert!(!app.toast.starts_with("Not approved"));
    }

    #[test]
    fn a_path_is_not_a_command() {
        assert_eq!(command("/folder  ~/work "), Some(("folder", "~/work")));
        assert_eq!(command("/etc/hosts is odd"), None);
        assert_eq!(command("/new"), Some(("new", "")));
    }

    #[tokio::test]
    async fn a_question_is_answered_once_and_never_by_typing() {
        let mut app = app();
        app.session = Some(json!({"id": "s", "agent": "a", "turns": [{"id": "t", "status": "running"}]}));
        app.live = Some(Live { id: "t".into(), approvals: vec![json!({"id": "q", "tool": "write_file"})], ..Live::default() });
        press(&mut app, KeyCode::Char('y'), KeyModifiers::NONE);
        assert_eq!((app.approvals().len(), app.input.len()), (1, 1));
        press(&mut app, KeyCode::Char('a'), KeyModifiers::ALT); // "always" is not offered for this one
        assert_eq!(app.approvals().len(), 1);
        press(&mut app, KeyCode::Char('y'), KeyModifiers::ALT);
        assert!(app.approvals().is_empty());
    }

    #[tokio::test]
    async fn a_message_that_could_not_be_sent_comes_back() {
        let mut app = app();
        app.event(Event::Paste("two\r\nlines".into()));
        press(&mut app, KeyCode::Enter, KeyModifiers::NONE);
        assert!(app.busy && app.input.is_empty());
        app.message(Message::Got(What::Created("two\nlines".into()), Err("no model".into())));
        assert_eq!((app.input.iter().collect::<String>().as_str(), app.toast.as_str(), app.busy), ("two\nlines", "no model", false));
    }

    #[tokio::test]
    async fn the_standard_model_is_shown_by_name() {
        let mut app = app();
        assert_eq!(app.chosen_model(), "auto");
        app.message(Message::Got(What::Models, Ok(json!({"models": [], "default": "mine/big"}))));
        assert_eq!(app.chosen_model(), "mine/big");
        app.session = Some(json!({"id": "s", "agent": "a", "model": "mine/small"}));
        assert_eq!(app.chosen_model(), "mine/small");
    }

    #[tokio::test]
    async fn an_inbox_item_is_decided_only_by_a_second_choice() {
        let (tell, mut heard) = unbounded_channel();
        let mut app = App::new(Api::new("http://127.0.0.1:9", "/harness/v1", "t").unwrap(), tell, "Ops".into(), true, String::new());
        app.run("approvals", "");
        assert!(app.toast.contains("Alt+Y")); // a harness without an inbox asks in the conversation
        app.info = json!({"capabilities": ["inbox"]});
        (app.screen_width, app.screen_height) = (120, 40); // as drawn; before the first frame nothing is approved here
        app.run("approvals", "");
        let items = json!({"items": [
            {"key": "actions:action:1", "title": "Reboot db-01", "source_label": "Agent actions", "risk": "high", "code": "ACT-1",
             "can_approve": true, "can_reject": true, "confirm": true, "here": true, "fp": "f1"},
            {"key": "mcp_requests:mcp_request:2", "title": "A client wants a tool", "source_label": "MCP change requests",
             "can_approve": false, "can_reject": false, "open": "/ai-agents/mcp-access"}]});
        app.message(Message::Got(What::Inbox, Ok(items)));
        let picker = app.picker.as_ref().unwrap();
        assert_eq!(picker.rows[0].2, Pick::Inbox("actions:action:1".into()));
        assert!(picker.rows[0].1.contains("asked in this conversation"));
        assert_eq!(picker.rows[1].2, Pick::Nothing); // decided on its own page
        press(&mut app, KeyCode::Enter, KeyModifiers::NONE);
        // The first Enter only opens the choice; nothing is sent yet.
        let picker = app.picker.as_ref().unwrap();
        assert!(picker.title.starts_with("High risk: Reboot db-01"));
        assert_eq!(picker.rows.iter().map(|r| r.0.as_str()).collect::<Vec<_>>(), ["Approve", "Reject", "Cancel"]);
        assert_eq!(picker.rows[0].2, Pick::Decide("actions:action:1".into(), "approve", true));
        // An item with arguments is approved where they are shown whole; here it can only be rejected.
        app.inbox.push(json!({"key": "actions:action:3", "title": "Restart nginx", "can_approve": true, "can_reject": true,
                              "arguments": {"hostname": "web-01"}}));
        app.picker = None;
        app.ask_decision("actions:action:3");
        let rows = &app.picker.as_ref().unwrap().rows;
        assert_eq!(rows.iter().map(|r| r.0.as_str()).collect::<Vec<_>>(), ["Approve in the app", "Reject", "Cancel"]);
        assert!(rows.iter().all(|r| !matches!(&r.2, Pick::Decide(_, "approve", _))));
        // So is an item with only a detail or a reason the list would cut.
        for (key, extra) in [("actions:action:4", json!({"detail": "restart_service · web-01"})), ("actions:action:5", json!({"reason": "502 errors"}))] {
            let mut item = json!({"key": key, "title": "Restart nginx", "can_approve": true, "can_reject": true});
            item.as_object_mut().unwrap().extend(extra.as_object().unwrap().clone());
            app.inbox.push(item);
            app.ask_decision(key);
            assert_eq!(app.picker.as_ref().unwrap().rows[0].0, "Approve in the app");
        }
        // A title with a direction or invisible character, on two lines, or too long for the picker is not approved here,
        // and the picker shows it escaped.
        for (key, title) in [("actions:action:6", "Restart \u{202e}xnign"), ("actions:action:7", "Restart\nnginx"), ("actions:action:8", &"x".repeat(90))] {
            app.inbox.push(json!({"key": key, "title": title, "can_approve": true, "can_reject": true}));
            app.ask_decision(key);
            assert_eq!(app.picker.as_ref().unwrap().rows[0].0, "Approve in the app", "{key}");
        }
        app.ask_decision("actions:action:6");
        assert_eq!(app.picker.as_ref().unwrap().title, "Restart \\u{202e}xnign");
        // Before the first frame the width is not known: nothing is approved here.
        app.screen_width = 0;
        app.ask_decision("actions:action:1");
        assert_eq!(app.picker.as_ref().unwrap().rows[0].0, "Approve in the app");
        app.screen_width = 120;
        app.ask_decision("actions:action:1");
        tokio::time::sleep(std::time::Duration::from_millis(300)).await;
        while let Ok(m) = heard.try_recv() {
            assert!(!matches!(m, Message::Got(What::Decided, _)));
        }
        press(&mut app, KeyCode::Enter, KeyModifiers::NONE);
        let sent = tokio::time::timeout(std::time::Duration::from_secs(5), async {
            loop {
                if let Some(Message::Got(What::Decided, answer)) = heard.recv().await {
                    return answer;
                }
            }
        });
        assert!(sent.await.is_ok()); // the decision went to the harness (none listens here)
    }

    #[test]
    fn base64_is_the_standard_one() {
        assert_eq!((base64(b""), base64(b"f"), base64(b"fo"), base64(b"foo"), base64(b"foobar")), ("".into(), "Zg==".into(), "Zm8=".into(), "Zm9v".into(), "Zm9vYmFy".into()));
    }

    #[test]
    fn devices_and_folders_are_not_attached() {
        // /dev/zero says it is empty and never ends; a folder cannot be read.
        assert_eq!(attachment("/dev/zero").unwrap_err(), "zero is not a file");
        assert!(attachment(&std::env::temp_dir().to_string_lossy()).unwrap_err().ends_with("is not a file"));
    }

    #[tokio::test]
    async fn attached_files_go_with_the_next_message_and_stay_when_it_fails() {
        let folder = std::env::temp_dir().join(format!("xnloom-attach-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        std::fs::write(folder.join("notes.txt"), "hello").unwrap();
        std::fs::write(folder.join("dot.png"), [137u8, 80, 78, 71]).unwrap();
        std::fs::write(folder.join("blob.bin"), [0u8, 159, 146, 150]).unwrap();
        let mut app = app();
        for name in ["notes.txt", "dot.png", "blob.bin"] {
            app.run("attach", folder.join(name).to_str().unwrap());
        }
        assert_eq!(app.attached.iter().map(|(n, _)| n.as_str()).collect::<Vec<_>>(), ["notes.txt", "dot.png"]);
        assert_eq!(app.toast, "blob.bin is neither text nor a picture");
        assert_eq!(app.attached[1].1, json!({"media_type": "image/png", "data": "iVBORw=="}));
        app.session = Some(json!({"id": "s", "agent": "a", "turns": []}));
        app.put("look");
        app.enter();
        assert!(app.carrying);
        app.message(Message::Got(What::Sent("look".into()), Err("no model".into())));
        assert_eq!((app.attached.len(), app.carrying), (2, false));
        app.message(Message::Got(What::Sent("look".into()), Ok(json!({}))));
        assert_eq!(app.attached.len(), 2); // a message without the files does not take them
        app.put("again");
        app.enter();
        app.message(Message::Got(What::Sent("again".into()), Ok(json!({}))));
        assert!(app.attached.is_empty());
        app.run("attach", "");
        assert_eq!(app.toast, "Give a file: /attach ~/picture.png");
        std::fs::remove_dir_all(folder).unwrap();
    }

    #[tokio::test]
    async fn the_commands_are_found_by_typing() {
        let mut app = app();
        for c in "/arch".chars() {
            press(&mut app, KeyCode::Char(c), KeyModifiers::NONE);
        }
        assert_eq!(app.picker.as_ref().unwrap().shown()[0].2, Pick::Command("archive"));
        press(&mut app, KeyCode::Esc, KeyModifiers::NONE);
        for c in "/folder ~/x".chars() {
            press(&mut app, KeyCode::Char(c), KeyModifiers::NONE);
        }
        assert_eq!(app.input.iter().collect::<String>(), "/folder ~/x");
    }
}
