//! One running task as the screen shows it, built from its events. The same rules as ui/src/task.ts.

use serde_json::Value;

#[derive(Default)]
pub struct Step {
    pub id: String,
    pub tool: String,
    pub about: String,
    pub status: Option<String>,
    pub output: String,
}

/// The model call that runs now, on the harness's clock in seconds: when it began, when the first and the latest text came, and how
/// many pieces the model server has streamed, of which base came with the first text. The same as Calling in ui/src/task.ts.
#[derive(Default, Clone)]
pub struct Calling {
    pub model: String,
    pub provider: String,
    pub at: f64,
    pub first: Option<f64>,
    pub last: f64,
    pub base: u64,
    pub pieces: u64,
}

impl Calling {
    /// The pieces streamed per second so far, usually one token each; None until there is enough to count.
    pub fn pace(&self) -> Option<f64> {
        let first = self.first?;
        (self.last - first > 0.25).then(|| (self.pieces - self.base) as f64 / (self.last - first))
    }
}

#[derive(Default)]
pub struct Live {
    pub id: String,
    pub text: String,
    pub thinking: bool,
    pub steps: Vec<Step>,
    pub approvals: Vec<Value>,
    pub notes: Vec<String>,
    pub plan: Vec<(String, String)>,
    pub changed: Vec<String>,
    /// The pictures saved in this run (image_saved): op, prompt, model, seconds and images (path, bytes, width, height).
    pub images: Vec<Value>,
    pub model: String,
    pub now: String,
    pub done: bool,
    /// The measured model calls, the call that runs now, the latest count of tokens and what the harness told about the turn
    /// (skills, memory, context, where, routing).
    pub calls: Vec<Value>,
    pub call: Option<Calling>,
    pub usage: Value,
    pub details: Value,
    /// The first event, on the harness's clock, and how far this computer's clock is ahead of it, at most.
    pub began: f64,
    pub skew: Option<f64>,
    /// What the harness does now and since when, on its clock, as the status line shows it; tools that still run come first.
    pub phase: String,
    pub since: f64,
    pub running_tools: Vec<(String, String, f64)>,
    pub agent: String,
    /// Loomi's state for this task, from the same events (loomi.rs).
    pub loom: crate::loomi::Loom,
}

pub fn text<'a>(v: &'a Value, key: &str) -> &'a str {
    v[key].as_str().unwrap_or("")
}

/// The argument that says most about a step.
pub fn about(arguments: &Value) -> String {
    ["command", "path", "query", "url", "name", "key", "pattern"].iter().find_map(|k| arguments[*k].as_str()).unwrap_or("").replace('\n', " ")
}

fn plain(v: &Value) -> String {
    match v {
        Value::Null => String::new(),
        Value::String(s) => s.clone(),
        other => serde_json::to_string_pretty(other).unwrap_or_default(),
    }
}

fn seconds() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0.0, |d| d.as_secs_f64())
}

/// Copy the keys of one object into another.
fn merge(into: &mut Value, from: &Value) {
    if !into.is_object() {
        *into = Value::Object(serde_json::Map::new());
    }
    if let (Some(into), Some(from)) = (into.as_object_mut(), from.as_object()) {
        into.extend(from.iter().map(|(k, v)| (k.clone(), v.clone())));
    }
}

impl Live {
    /// Now, on the harness's clock.
    pub fn clock(&self) -> f64 {
        seconds() - self.skew.unwrap_or(0.0)
    }

    pub fn apply(&mut self, event: &Value) {
        self.loom.step(event);
        let data = &event["data"];
        let id = || format!("{}{}", text(data, "helper"), plain(&data["id"]));
        let at = event["at"].as_f64().unwrap_or_else(seconds);
        self.skew = Some(self.skew.unwrap_or(f64::INFINITY).min(seconds() - at));
        if self.began == 0.0 {
            self.began = at;
        }
        match text(event, "type") {
            "delta" => {
                let pieces = data["pieces"].as_u64().unwrap_or(1);
                if let Some(call) = self.call.as_mut() {
                    if call.first.is_none() {
                        (call.first, call.base, call.pieces) = (Some(at), pieces, pieces);
                    } else {
                        call.pieces += pieces;
                    }
                    call.last = at;
                }
                if data["kind"] == "text" {
                    self.text.push_str(text(data, "text"));
                } else {
                    self.thinking = true;
                }
            }
            "model_call" if data["helper"].is_null() => {
                self.call = Some(Calling { model: text(data, "model").into(), provider: text(data, "provider").into(), at, last: at, ..Calling::default() });
            }
            "measured" => {
                // a harness may send one again after a lost connection
                if data["id"].is_null() || !self.calls.iter().any(|c| c["id"] == data["id"]) {
                    self.calls.push(data.clone());
                    if data["helper"].is_null() {
                        self.call = None;
                    }
                }
            }
            "usage" => self.usage = data.clone(),
            "context" => merge(&mut self.details, data),
            "discard" => self.text.clear(),
            "routed" => {
                self.model = text(data, "model").into();
                merge(&mut self.details, &serde_json::json!({ "routing": data }));
            }
            "status" => self.now = text(data, "text").into(),
            "tool_started" => {
                if !self.text.is_empty() && !self.text.ends_with("\n\n") {
                    self.text.push_str("\n\n");
                }
                self.steps.push(Step { id: id(), tool: text(data, "tool").into(), about: about(&data["arguments"]), ..Step::default() });
            }
            "tool_finished" => {
                let id = id();
                if let Some(step) = self.steps.iter_mut().find(|s| s.id == id && s.status.is_none()) {
                    step.status = Some(text(data, "status").into());
                    step.output = plain(&data["output"]);
                }
            }
            "output" => {
                if let Some(step) = self.steps.iter_mut().rfind(|s| s.status.is_none() && s.tool == "run_command") {
                    step.output.push_str(text(data, "text"));
                }
            }
            "approval" => {
                let new = &data["approval"];
                self.approvals.retain(|a| a["id"] != new["id"]);
                self.approvals.push(new.clone());
            }
            "approval_done" => self.approvals.retain(|a| a["id"] != data["id"]),
            "retry" | "fallback" => self.notes.push(text(data, "reason").into()),
            "compacted" => self.notes.push("Older results were shortened to fit the model's context.".into()),
            "answer_check" => self.notes.push(format!("Checked again: {}", text(data, "what"))),
            "loop_detected" => self.notes.push(format!("It was repeating itself: {}", text(data, "what"))),
            "plan" => self.plan = plan(&data["steps"]),
            "file_changed" => {
                let path = text(data, "path").to_string();
                if !path.is_empty() && !self.changed.contains(&path) {
                    self.changed.push(path);
                }
            }
            "image_saved" => self.images.push(data.clone()),
            "started" => self.agent = text(data, "agent").into(),
            "finished" => {
                self.done = true;
                self.call = None;
                self.approvals.clear();
                if data["usage"].is_object() {
                    self.usage = data["usage"].clone();
                }
                merge(&mut self.details, &data["details"]);
                if let Some(answer) = data["answer"].as_str() {
                    self.text = answer.into();
                }
            }
            _ => {}
        }
        self.phase(event, at);
    }

    /// Follows what the harness reports, like the desktop's status card.
    fn phase(&mut self, event: &Value, at: f64) {
        let data = &event["data"];
        let helper = !data["helper"].is_null();
        let next = match text(event, "type") {
            "started" => "Choosing the model".to_string(),
            "routed" => "Reading memory and skills".to_string(),
            "context" | "approval_done" => String::new(),
            "model_call" if !helper => format!("Asking {}", text(data, "model")),
            "delta" if !helper => if data["kind"] == "text" { "Writing the answer" } else { "Thinking" }.to_string(),
            "measured" if !helper => String::new(),
            "approval" => "Waiting for your answer".to_string(),
            "status" if !text(data, "text").is_empty() => text(data, "text").to_string(),
            "fallback" => "Switching to another model".to_string(),
            "retry" => "Trying again".to_string(),
            "compacted" => "Shortening older results".to_string(),
            "tool_started" if !helper => {
                self.running_tools.push((plain(&data["id"]), doing(text(data, "tool"), &data["arguments"]), at));
                return;
            }
            "tool_finished" if !helper => {
                let id = plain(&data["id"]);
                self.running_tools.retain(|t| t.0 != id);
                return;
            }
            "finished" => {
                self.running_tools.clear();
                String::new()
            }
            _ => return,
        };
        if next != self.phase {
            (self.phase, self.since) = (next, at);
        }
    }

    /// What the status line says, and since when on the harness's clock.
    pub fn now_doing(&self) -> Option<(&str, f64)> {
        if let Some((_, what, at)) = self.running_tools.last() {
            return Some((what, *at));
        }
        (!self.phase.is_empty()).then_some((self.phase.as_str(), self.since))
    }
}

fn cut(text: &str, most: usize) -> String {
    if text.chars().count() > most {
        format!("{}…", text.chars().take(most - 1).collect::<String>())
    } else {
        text.to_string()
    }
}

/// What a tool call does, in a few words.
pub fn doing(tool: &str, a: &Value) -> String {
    let arg = |k: &str| a[k].as_str().map(|v| v.replace('\n', " "));
    let host = |url: &str| url.split("://").nth(1).and_then(|r| r.split('/').next()).unwrap_or(url).to_string();
    match tool {
        "web_search" => arg("query").map_or("Searching the web".into(), |q| format!("Searching the web for “{}”", cut(&q, 50))),
        "web_fetch" => arg("url").map_or("Reading a web page".into(), |u| format!("Reading {}", host(&u))),
        "read_file" => arg("path").map_or("Reading a file".into(), |p| format!("Reading {}", cut(&p, 60))),
        "list_files" => format!("Looking through {}", cut(&arg("path").unwrap_or(".".into()), 60)),
        "search_files" => arg("query").map_or("Searching the files".into(), |q| format!("Searching the files for “{}”", cut(&q, 40))),
        "repo_map" => arg("path").filter(|p| p != ".").map_or("Outlining the project".into(), |p| format!("Outlining {}", cut(&p, 60))),
        "search_code" => arg("query").map_or("Searching the code".into(), |q| format!("Searching the code for “{}”", cut(&q, 40))),
        "diagnostics" => "Checking the code for problems".into(),
        "write_file" | "edit_file" => arg("path").map_or("Changing a file".into(), |p| format!("Changing {}", cut(&p, 60))),
        "run_command" => arg("command").map_or("Running a command".into(), |c| format!("Running {}", cut(&c, 50))),
        "git_status" => "Checking what changed".into(),
        "git_diff" => "Reading the changes".into(),
        "git_log" => "Reading the history".into(),
        "git_commit" => "Committing the changes".into(),
        "search_memory" => "Searching memory".into(),
        "remember" => "Remembering".into(),
        "read_skill" => arg("name").map_or("Reading a skill".into(), |n| format!("Reading the skill {}", cut(&n, 40))),
        "delegate" => "Handing work to a helper".into(),
        "generate_image" => "Making a picture (this can take minutes)".into(),
        "edit_image" => "Changing a picture (this can take minutes)".into(),
        "update_plan" => "Planning".into(),
        other => format!("Using {}", other.replace('_', " ")),
    }
}

/// What the terminal says of the pictures a run saved: each file with its size, and how to open it. No picture is drawn here.
pub fn pictures(made: &[Value]) -> Vec<String> {
    let mut out = vec![];
    for m in made {
        for p in m["images"].as_array().into_iter().flatten() {
            let bytes = p["bytes"].as_u64().unwrap_or(0);
            let size = if bytes >= 1_000_000 { format!("{:.1} MB", bytes as f64 / 1e6) } else { format!("{} kB", (bytes / 1000).max(1)) };
            let pixels = match (p["width"].as_u64(), p["height"].as_u64()) {
                (Some(w), Some(h)) => format!(", {w}×{h}"),
                _ => String::new(),
            };
            let verb = if text(m, "op") == "edit" { "Changed picture" } else { "Picture" };
            out.push(format!("{verb} saved: {} ({size}{pixels}, {:.0} s)", text(p, "path"), m["seconds"].as_f64().unwrap_or(0.0)));
        }
    }
    if !out.is_empty() {
        out.push("Open it with xdg-open <path> in the folder, or in xnloom desktop".into());
    }
    out
}

/// A plan as the update_plan tool gives it: the text and status of each step.
pub fn plan(steps: &Value) -> Vec<(String, String)> {
    steps.as_array().into_iter().flatten().map(|s| (text(s, "text").to_string(), text(s, "status").to_string())).collect()
}

pub fn running(status: &str) -> bool {
    matches!(status, "queued" | "running" | "waiting")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_status_line_follows_the_phases_and_running_tools() {
        let mut live = Live::default();
        let say = |live: &mut Live, at: f64, kind: &str, data: Value| live.apply(&json!({"type": kind, "at": at, "data": data}));
        say(&mut live, 1.0, "started", json!({"agent": "assistant"}));
        assert_eq!((live.now_doing(), live.agent.as_str()), (Some(("Choosing the model", 1.0)), "assistant"));
        say(&mut live, 2.0, "routed", json!({"model": "a/b"}));
        say(&mut live, 3.0, "model_call", json!({"model": "b", "provider": "a"}));
        say(&mut live, 4.0, "delta", json!({"kind": "text", "text": "x"}));
        say(&mut live, 5.0, "delta", json!({"kind": "text", "text": "y"}));
        assert_eq!(live.now_doing(), Some(("Writing the answer", 4.0)));
        say(&mut live, 6.0, "tool_started", json!({"id": 7, "tool": "web_search", "arguments": {"query": "harness"}}));
        assert_eq!(live.now_doing(), Some(("Searching the web for “harness”", 6.0)));
        say(&mut live, 7.0, "tool_finished", json!({"id": 7, "tool": "web_search", "status": "executed"}));
        assert_eq!(live.now_doing(), Some(("Writing the answer", 4.0)));
        say(&mut live, 8.0, "finished", json!({"status": "done"}));
        assert_eq!(live.now_doing(), None);
        assert_eq!(doing("web_fetch", &json!({"url": "https://example.org/a/b"})), "Reading example.org");
    }

    #[test]
    fn a_task_from_its_events() {
        let mut live = Live::default();
        for event in [
            json!({"type": "routed", "data": {"model": "a/b"}}),
            json!({"type": "delta", "data": {"kind": "text", "text": "Looking."}}),
            json!({"type": "tool_started", "data": {"id": 1, "tool": "run_command", "arguments": {"command": "ls"}}}),
            json!({"type": "output", "data": {"text": "a.txt\n"}}),
            json!({"type": "approval", "data": {"approval": {"id": "x"}}}),
            json!({"type": "approval", "data": {"approval": {"id": "x"}}}),
        ] {
            live.apply(&event);
        }
        assert_eq!((live.steps[0].about.as_str(), live.steps[0].output.as_str()), ("ls", "a.txt\n"));
        assert_eq!(live.approvals.len(), 1);
        live.apply(&json!({"type": "approval_done", "data": {"id": "x", "decision": "allow"}}));
        live.apply(&json!({"type": "tool_finished", "data": {"id": 1, "status": "executed", "output": "a.txt"}}));
        live.apply(&json!({"type": "unknown_kind", "data": {}}));
        live.apply(&json!({"type": "plan", "data": {"steps": [{"text": "Read", "status": "done"}, {"text": "Fix", "status": "active"}]}}));
        live.apply(&json!({"type": "file_changed", "data": {"path": "a.py", "diff": "", "created": false}}));
        live.apply(&json!({"type": "file_changed", "data": {"path": "a.py", "diff": "", "created": false}}));
        live.apply(&json!({"type": "image_saved", "data": {"op": "generate", "seconds": 71.4, "images": [
            {"path": "images/fox-1.png", "bytes": 1_450_000, "width": 1024, "height": 1024}]}}));
        assert_eq!(pictures(&live.images)[0], "Picture saved: images/fox-1.png (1.4 MB, 1024×1024, 71 s)");
        assert!(pictures(&live.images)[1].contains("xdg-open"));
        assert!(pictures(&[]).is_empty());
        assert_eq!((live.plan.len(), live.plan[1].1.as_str(), live.changed.len()), (2, "active", 1));
        live.apply(&json!({"type": "model_call", "at": 100.0, "data": {"model": "m", "provider": "p"}}));
        live.apply(&json!({"type": "delta", "at": 100.5, "data": {"kind": "text", "text": " A", "pieces": 1}}));
        live.apply(&json!({"type": "delta", "at": 101.5, "data": {"kind": "text", "text": " B", "pieces": 40}}));
        assert_eq!(live.call.as_ref().and_then(Calling::pace), Some(40.0));
        live.apply(&json!({"type": "measured", "data": {"id": 7, "model": "m", "gen_tps": 41.0}}));
        live.apply(&json!({"type": "measured", "data": {"id": 7, "model": "m", "gen_tps": 41.0}}));
        live.apply(&json!({"type": "usage", "data": {"context_tokens": 900}}));
        live.apply(&json!({"type": "context", "data": {"skills": ["s"], "prepare_ms": 30}}));
        assert!(live.call.is_none() && live.calls.len() == 1 && live.usage["context_tokens"] == 900 && live.details["skills"][0] == "s");
        live.apply(&json!({"type": "finished", "data": {"status": "completed", "answer": "One file."}}));
        assert!(live.done && live.approvals.is_empty() && live.steps[0].status.as_deref() == Some("executed"));
        assert_eq!(live.text, "One file.");
    }
}
