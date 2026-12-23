//! The keys for panes and tabs, as in tmux: a prefix key (Ctrl+B unless XNLOOM_TUI_PREFIX says another), then one key.
//! Every other key goes to the pane with the focus; the prefix twice sends the prefix itself.

use crate::layout::Dir;
use crossterm::event::{KeyCode, KeyEvent, KeyEventKind, KeyModifiers};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Command {
    /// A new conversation beside the pane with the focus.
    SplitSide,
    /// A new conversation under it.
    SplitStack,
    /// A shell beside it, in the same folder.
    Terminal,
    NewTab,
    Next,
    Previous,
    Tab(usize),
    Focus(Dir),
    Grow(Dir),
    Zoom,
    Close,
    Detach,
    Sessions,
    Help,
}

#[derive(Debug, PartialEq)]
pub enum Step {
    /// For the pane with the focus.
    Pass(KeyEvent),
    /// The prefix came; the next key says what to do.
    Wait,
    Do(Command),
    /// A key after the prefix that does nothing.
    Nothing,
}

pub struct Keys {
    code: KeyCode,
    modifiers: KeyModifiers,
    pub armed: bool,
}

/// "C-b", "Ctrl+A", "ctrl-space", "M-a" or "Alt+X": a letter or Space, with Ctrl or Alt.
pub fn parse(spec: &str) -> Option<(KeyCode, KeyModifiers)> {
    let spec = spec.trim().to_lowercase();
    let (modifier, key) = spec.split_once(['-', '+'])?;
    let modifiers = match modifier {
        "c" | "ctrl" | "control" => KeyModifiers::CONTROL,
        "m" | "alt" | "meta" => KeyModifiers::ALT,
        _ => return None,
    };
    let code = match key {
        "space" => KeyCode::Char(' '),
        k if k.chars().count() == 1 && k.chars().all(|c| c.is_ascii_alphabetic() || c == ']' || c == '\\') => KeyCode::Char(k.chars().next()?),
        _ => return None,
    };
    Some((code, modifiers))
}

impl Keys {
    pub fn new(spec: &str) -> Self {
        let (code, modifiers) = parse(spec).unwrap_or((KeyCode::Char('b'), KeyModifiers::CONTROL));
        Self { code, modifiers, armed: false }
    }

    /// The prefix as it is written for people: "Ctrl+B".
    pub fn label(&self) -> String {
        let modifier = if self.modifiers.contains(KeyModifiers::CONTROL) { "Ctrl" } else { "Alt" };
        match self.code {
            KeyCode::Char(' ') => format!("{modifier}+Space"),
            KeyCode::Char(c) => format!("{modifier}+{}", c.to_ascii_uppercase()),
            _ => modifier.into(),
        }
    }

    /// The prefix key itself, as a pane gets it.
    pub fn key(&self) -> KeyEvent {
        KeyEvent::new(self.code, self.modifiers)
    }

    fn is_prefix(&self, key: &KeyEvent) -> bool {
        let lower = |c: KeyCode| match c {
            KeyCode::Char(c) => KeyCode::Char(c.to_ascii_lowercase()),
            other => other,
        };
        // Some terminals send Ctrl+Space as Ctrl+@ or as NUL.
        let space = self.code == KeyCode::Char(' ') && matches!(key.code, KeyCode::Char('@' | '\0'));
        (lower(key.code) == self.code || space) && key.modifiers.contains(self.modifiers) && !key.modifiers.intersects(self.other())
    }

    fn other(&self) -> KeyModifiers {
        if self.modifiers.contains(KeyModifiers::CONTROL) {
            KeyModifiers::ALT
        } else {
            KeyModifiers::CONTROL
        }
    }

    pub fn take(&mut self, key: KeyEvent) -> Step {
        if key.kind == KeyEventKind::Release {
            return Step::Nothing;
        }
        if !self.armed {
            if self.is_prefix(&key) {
                self.armed = true;
                return Step::Wait;
            }
            return Step::Pass(key);
        }
        self.armed = false;
        if self.is_prefix(&key) {
            return Step::Pass(self.key());
        }
        let shift = key.modifiers.contains(KeyModifiers::SHIFT);
        let alt = key.modifiers.contains(KeyModifiers::ALT) || key.modifiers.contains(KeyModifiers::CONTROL);
        let dir = |code| match code {
            KeyCode::Left => Some(Dir::Left),
            KeyCode::Right => Some(Dir::Right),
            KeyCode::Up => Some(Dir::Up),
            KeyCode::Down => Some(Dir::Down),
            _ => None,
        };
        if let Some(d) = dir(key.code) {
            return Step::Do(if alt || shift { Command::Grow(d) } else { Command::Focus(d) });
        }
        let KeyCode::Char(c) = key.code else { return Step::Nothing };
        Step::Do(match c.to_ascii_lowercase() {
            'h' | '%' => Command::SplitSide,
            'v' | '"' => Command::SplitStack,
            't' => Command::Terminal,
            'c' => Command::NewTab,
            'n' => Command::Next,
            'p' => Command::Previous,
            'z' => Command::Zoom,
            'x' => Command::Close,
            'd' => Command::Detach,
            's' => Command::Sessions,
            '?' => Command::Help,
            n @ '0'..='9' => Command::Tab(n as usize - '0' as usize),
            _ => return Step::Nothing,
        })
    }
}

/// What a key sends to a shell, as a terminal sends it.
pub fn bytes(key: &KeyEvent) -> Option<String> {
    let control = key.modifiers.contains(KeyModifiers::CONTROL);
    let alt = key.modifiers.contains(KeyModifiers::ALT);
    let text = match key.code {
        KeyCode::Char(c) if control => {
            let c = c.to_ascii_lowercase();
            match c {
                'a'..='z' => ((c as u8 - b'a' + 1) as char).to_string(),
                ' ' | '@' | '2' => "\0".into(),
                '[' | '3' => "\x1b".into(),
                '\\' | '4' => "\x1c".into(),
                ']' | '5' => "\x1d".into(),
                '/' | '7' => "\x1f".into(),
                _ => return None,
            }
        }
        KeyCode::Char(c) => c.to_string(),
        KeyCode::Enter => "\r".into(),
        KeyCode::Tab => "\t".into(),
        KeyCode::BackTab => "\x1b[Z".into(),
        KeyCode::Backspace => "\x7f".into(),
        KeyCode::Esc => "\x1b".into(),
        KeyCode::Up => "\x1b[A".into(),
        KeyCode::Down => "\x1b[B".into(),
        KeyCode::Right => "\x1b[C".into(),
        KeyCode::Left => "\x1b[D".into(),
        KeyCode::Home => "\x1b[H".into(),
        KeyCode::End => "\x1b[F".into(),
        KeyCode::Insert => "\x1b[2~".into(),
        KeyCode::Delete => "\x1b[3~".into(),
        KeyCode::PageUp => "\x1b[5~".into(),
        KeyCode::PageDown => "\x1b[6~".into(),
        KeyCode::F(n @ 1..=4) => format!("\x1bO{}", (b'P' + n - 1) as char),
        KeyCode::F(n @ 5..=12) => format!("\x1b[{}~", [15, 17, 18, 19, 20, 21, 23, 24][(n - 5) as usize]),
        _ => return None,
    };
    Some(if alt { format!("\x1b{text}") } else { text })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn k(code: KeyCode, modifiers: KeyModifiers) -> KeyEvent {
        KeyEvent::new(code, modifiers)
    }

    fn c(ch: char) -> KeyEvent {
        k(KeyCode::Char(ch), KeyModifiers::NONE)
    }

    fn ctrl(ch: char) -> KeyEvent {
        k(KeyCode::Char(ch), KeyModifiers::CONTROL)
    }

    #[test]
    fn keys_go_to_the_pane_until_the_prefix_comes() {
        let mut keys = Keys::new("C-b");
        assert_eq!(keys.take(c('h')), Step::Pass(c('h')));
        assert_eq!(keys.take(ctrl('b')), Step::Wait);
        assert!(keys.armed);
        assert_eq!(keys.take(c('h')), Step::Do(Command::SplitSide));
        assert!(!keys.armed, "one key after the prefix, then keys go to the pane again");
        assert_eq!(keys.take(c('h')), Step::Pass(c('h')));
    }

    #[test]
    fn the_keys_after_the_prefix() {
        let mut keys = Keys::new("C-b");
        let mut after = |key| {
            keys.take(ctrl('b'));
            keys.take(key)
        };
        for (ch, command) in [
            ('H', Command::SplitSide),
            ('%', Command::SplitSide),
            ('V', Command::SplitStack),
            ('"', Command::SplitStack),
            ('c', Command::NewTab),
            ('n', Command::Next),
            ('P', Command::Previous),
            ('z', Command::Zoom),
            ('d', Command::Detach),
            ('S', Command::Sessions),
            ('t', Command::Terminal),
            ('x', Command::Close),
            ('?', Command::Help),
            ('3', Command::Tab(3)),
        ] {
            assert_eq!(after(c(ch)), Step::Do(command), "{ch}");
        }
        assert_eq!(after(k(KeyCode::Left, KeyModifiers::NONE)), Step::Do(Command::Focus(Dir::Left)));
        assert_eq!(after(k(KeyCode::Down, KeyModifiers::ALT)), Step::Do(Command::Grow(Dir::Down)));
        assert_eq!(after(c('q')), Step::Nothing);
        assert_eq!(after(k(KeyCode::Enter, KeyModifiers::NONE)), Step::Nothing);
    }

    #[test]
    fn the_prefix_twice_sends_the_prefix() {
        let mut keys = Keys::new("C-b");
        keys.take(ctrl('b'));
        assert_eq!(keys.take(ctrl('b')), Step::Pass(ctrl('b')));
        assert!(!keys.armed);
        assert_eq!(bytes(&ctrl('b')).as_deref(), Some("\x02"));
    }

    #[test]
    fn another_prefix_can_be_chosen() {
        let mut keys = Keys::new("Ctrl+A");
        assert_eq!(keys.label(), "Ctrl+A");
        assert_eq!(keys.take(ctrl('b')), Step::Pass(ctrl('b')));
        assert_eq!(keys.take(ctrl('a')), Step::Wait);
        assert_eq!(Keys::new("M-space").label(), "Alt+Space");
        assert_eq!(Keys::new("nonsense").label(), "Ctrl+B", "a prefix that cannot be read leaves Ctrl+B");
        assert_eq!(parse("ctrl-x"), Some((KeyCode::Char('x'), KeyModifiers::CONTROL)));
        assert_eq!(parse("shift-x"), None);
        assert_eq!(parse("C-xy"), None);
    }

    #[test]
    fn a_prefix_with_another_modifier_is_another_key() {
        let mut keys = Keys::new("C-b");
        let both = k(KeyCode::Char('b'), KeyModifiers::CONTROL | KeyModifiers::ALT);
        assert_eq!(keys.take(both), Step::Pass(both));
    }

    #[test]
    fn keys_become_what_a_shell_reads() {
        assert_eq!(bytes(&c('a')).as_deref(), Some("a"));
        assert_eq!(bytes(&ctrl('c')).as_deref(), Some("\x03"));
        assert_eq!(bytes(&k(KeyCode::Enter, KeyModifiers::NONE)).as_deref(), Some("\r"));
        assert_eq!(bytes(&k(KeyCode::Backspace, KeyModifiers::NONE)).as_deref(), Some("\x7f"));
        assert_eq!(bytes(&k(KeyCode::Up, KeyModifiers::NONE)).as_deref(), Some("\x1b[A"));
        assert_eq!(bytes(&k(KeyCode::Char('f'), KeyModifiers::ALT)).as_deref(), Some("\x1bf"));
        assert_eq!(bytes(&k(KeyCode::F(5), KeyModifiers::NONE)).as_deref(), Some("\x1b[15~"));
        assert_eq!(bytes(&k(KeyCode::F(1), KeyModifiers::NONE)).as_deref(), Some("\x1bOP"));
    }
}
