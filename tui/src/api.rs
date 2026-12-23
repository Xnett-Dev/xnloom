//! The Harness Protocol (docs/protocol.md), through the local server: plain HTTP to this computer and nowhere else.
//! `xnloom tui` gives the address, the token and the connection in the environment.

use futures_util::StreamExt;
use reqwest::{Client, Method};
use serde_json::Value;
use std::time::Duration;
use tokio::sync::mpsc::UnboundedSender;

#[derive(Clone)]
pub struct Api {
    http: Client,
    base: String,
    token: String,
}

impl Api {
    pub fn new(url: &str, prefix: &str, token: &str) -> Result<Self, String> {
        let http = Client::builder().no_proxy().connect_timeout(Duration::from_secs(5)).build().map_err(|e| e.to_string())?;
        Ok(Self { http, base: format!("{url}{prefix}"), token: token.into() })
    }

    pub async fn call(&self, method: Method, path: &str, body: Option<Value>) -> Result<Value, String> {
        let mut request = self.http.request(method, format!("{}{path}", self.base)).bearer_auth(&self.token).timeout(Duration::from_secs(120));
        if let Some(body) = body {
            request = request.json(&body);
        }
        let answer = request.send().await.map_err(|_| format!("{} on this computer does not answer", crate::brand::text("name")))?;
        let status = answer.status();
        let data: Value = answer.json().await.unwrap_or(Value::Null);
        if status.is_success() {
            return Ok(data);
        }
        let message = data["error"]["message"].as_str();
        Err(message.map_or_else(|| format!("the harness answered {status}"), str::to_string))
    }

    /// Every event of a task until it ends. A lost connection is taken up again after the last event.
    pub async fn follow(&self, task: &str, tell: impl Fn(Value) -> bool) {
        let mut seq = 0;
        let mut misses = 0;
        let mut pause = 300;
        loop {
            let url = format!("{}/tasks/{task}/events?after={seq}", self.base);
            if let Ok(answer) = self.http.get(url).bearer_auth(&self.token).send().await {
                if answer.status() == 404 {
                    return;
                }
                let mut stream = answer.bytes_stream();
                let mut rest = Events::default();
                while let Some(Ok(chunk)) = stream.next().await {
                    for event in rest.push(&chunk) {
                        let at = event["seq"].as_u64().unwrap_or(0);
                        if at <= seq {
                            continue;
                        }
                        seq = at;
                        misses = 0;
                        pause = 300;
                        let last = event["type"] == "finished";
                        if !tell(event) || last {
                            return;
                        }
                    }
                }
            }
            misses += 1;
            if misses > 5 {
                return;
            }
            tokio::time::sleep(Duration::from_millis(pause)).await;
            pause = (pause * 2).min(5000);
        }
    }
}

impl Api {
    /// What a shell on the server shows, from the start that is still kept: {"data": base64, "at"} and {"exit_code"} at the end.
    /// A lost connection is taken up again where it was.
    pub async fn output(&self, terminal: &str, tell: impl Fn(Value) -> bool) {
        let mut at = 0;
        let mut pause = 300;
        loop {
            let url = format!("{}/terminals/{terminal}/output?after={at}", self.base);
            match self.http.get(url).bearer_auth(&self.token).send().await {
                Ok(answer) if answer.status() == 404 => {
                    tell(serde_json::json!({ "gone": true }));
                    return;
                }
                Ok(answer) => {
                    let mut stream = answer.bytes_stream();
                    let mut rest = Events::default();
                    while let Some(Ok(chunk)) = stream.next().await {
                        for event in rest.push(&chunk) {
                            at = event["at"].as_u64().unwrap_or(at);
                            pause = 300;
                            let last = event["exit_code"].is_number();
                            if !tell(event) || last {
                                return;
                            }
                        }
                    }
                }
                Err(_) => {}
            }
            tokio::time::sleep(Duration::from_millis(pause)).await;
            pause = (pause * 2).min(5000);
        }
    }
}

/// Bytes from base64, as the harness sends a terminal's output.
pub fn unbase64(text: &str) -> Vec<u8> {
    let value = |c: u8| match c {
        b'A'..=b'Z' => Some(c - b'A'),
        b'a'..=b'z' => Some(c - b'a' + 26),
        b'0'..=b'9' => Some(c - b'0' + 52),
        b'+' | b'-' => Some(62),
        b'/' | b'_' => Some(63),
        _ => None,
    };
    let (mut out, mut bits, mut held) = (Vec::with_capacity(text.len() * 3 / 4), 0u32, 0u32);
    for v in text.bytes().filter_map(value) {
        bits = bits << 6 | v as u32;
        held += 6;
        if held >= 8 {
            held -= 8;
            out.push((bits >> held) as u8);
            bits &= (1 << held) - 1;
        }
    }
    out
}

// Scan only new bytes and the last possible split delimiter. Compact once per chunk.
#[derive(Default)]
struct Events {
    bytes: Vec<u8>,
    consumed: usize,
}

impl Events {
    fn push(&mut self, chunk: &[u8]) -> impl Iterator<Item = Value> + '_ {
        self.bytes.drain(..self.consumed);
        self.consumed = 0;
        let mut start = self.bytes.len().saturating_sub(1);
        self.bytes.extend_from_slice(chunk);
        std::iter::from_fn(move || loop {
            let end = start + self.bytes[start..].windows(2).position(|w| w == b"\n\n")? + 2;
            let event = event_of(&self.bytes[self.consumed..end]);
            self.consumed = end;
            start = end;
            if event.is_some() {
                return event;
            }
        })
    }
}

fn event_of(block: &[u8]) -> Option<Value> {
    let text = String::from_utf8_lossy(block);
    let line = text.lines().find_map(|l| l.strip_prefix("data: "))?;
    serde_json::from_str(line).ok()
}

/// What reaches the window from outside: the answer to a request, or an event of a task.
pub enum Message {
    Got(What, Result<Value, String>),
    Event(String, Value),
}

#[derive(Clone, Debug, PartialEq)]
pub enum What {
    Info,
    Agents,
    /// What the harness's agents do now (capability agents_live).
    Crew,
    Models,
    Tools,
    Skills,
    Memory,
    Sessions,
    Workspaces,
    /// The open session, read again.
    Session,
    /// A session to open.
    Open,
    /// A new session, with the message that is waiting for it.
    Created(String),
    /// This message was sent.
    Sent(String),
    /// A folder was opened.
    Folder,
    /// Something was changed: say nothing unless it failed, and read the open session again.
    Changed,
    /// The archived session is closed.
    Closed,
    /// The approvals inbox of the harness (capability inbox).
    Inbox,
    /// A decision on inbox items was sent.
    Decided,
}

impl Api {
    pub fn ask(&self, tell: &UnboundedSender<Message>, what: What, method: Method, path: String, body: Option<Value>) {
        let (api, tell) = (self.clone(), tell.clone());
        tokio::spawn(async move {
            let found = api.call(method, &path, body).await;
            let _ = tell.send(Message::Got(what, found));
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn split_events_and_multiple_events_in_one_chunk() {
        let data = ": comment\n\ndata: \"blå\"\n\ndata: 2\n\n".as_bytes();
        for split in 0..=data.len() {
            let mut stream = Events::default();
            let mut events: Vec<_> = stream.push(&data[..split]).collect();
            events.extend(stream.push(&data[split..]));
            assert_eq!(events, [serde_json::json!("blå"), serde_json::json!(2)]);
        }
    }

    #[test]
    fn base64_is_read() {
        assert_eq!(unbase64("aGk="), b"hi");
        assert_eq!(unbase64("G1sxbWJsw6U="), "\x1b[1mblå".as_bytes());
        assert_eq!(unbase64(""), b"");
    }

    #[test]
    fn events_are_read_and_comments_are_not() {
        assert!(event_of(b": still here\n\n").is_none());
        let event = event_of("id: 7\ndata: {\"seq\": 7, \"type\": \"delta\", \"data\": {\"text\": \"blå\"}}\n\n".as_bytes());
        assert_eq!(event.unwrap()["data"]["text"], "blå");
    }
}
