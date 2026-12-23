//! What a shell shows: its output read as a terminal reads it (the common VT100 and xterm sequences) into rows of cells.
//! Enough for a shell, its line editing, colours and full-screen programs such as an editor or top.
//! Output that scrolls off the top is not kept: the server keeps the recent output, and a pane that comes back reads it again.

use ratatui::style::{Color, Modifier, Style};
use unicode_width::UnicodeWidthChar;

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Cell {
    /// '\0' for the second half of a wide character.
    pub c: char,
    pub style: Style,
}

const BLANK: Cell = Cell { c: ' ', style: Style::new() };

#[derive(Default, PartialEq)]
enum State {
    #[default]
    Text,
    Escape,
    Csi,
    /// A string to the end (OSC, DCS): a title or the like, which is not shown.
    String,
    StringEscape,
    /// ESC ( B and the like: the next byte names a character set.
    Charset,
}

#[derive(Default)]
pub struct Vt {
    pub columns: u16,
    pub rows: u16,
    grid: Vec<Vec<Cell>>,
    pub x: u16,
    pub y: u16,
    style: Style,
    saved: (u16, u16, Style),
    top: u16,
    bottom: u16,
    /// The cursor stands after the last column: the next character starts a new line.
    wrap: bool,
    pub cursor: bool,
    /// The normal screen while a program shows the other one.
    normal: Option<Vec<Vec<Cell>>>,
    state: State,
    params: String,
    utf8: Vec<u8>,
    /// What the terminal answers, for the shell: the cursor position and what kind of terminal this is.
    pub replies: String,
}

fn colour(n: u16) -> Color {
    Color::Indexed(n.min(255) as u8)
}

impl Vt {
    pub fn new(columns: u16, rows: u16) -> Self {
        let mut vt = Self { cursor: true, ..Self::default() };
        vt.resize(columns, rows);
        vt
    }

    pub fn cell(&self, x: u16, y: u16) -> Cell {
        self.grid.get(y as usize).and_then(|r| r.get(x as usize)).copied().unwrap_or(BLANK)
    }

    /// A row as text, for tests.
    #[cfg(test)]
    pub fn line(&self, y: u16) -> String {
        let row = self.grid.get(y as usize).map_or(&[][..], Vec::as_slice);
        row.iter().filter(|c| c.c != '\0').map(|c| c.c).collect::<String>().trim_end().to_string()
    }

    pub fn resize(&mut self, columns: u16, rows: u16) {
        let (columns, rows) = (columns.max(1), rows.max(1));
        if (columns, rows) == (self.columns, self.rows) {
            return;
        }
        // Rows go off the top when the screen gets lower, so the cursor's row stays.
        let extra = (self.y + 1).saturating_sub(rows) as usize;
        self.grid.drain(..extra.min(self.grid.len()));
        self.y -= extra as u16;
        self.grid.resize(rows as usize, vec![BLANK; columns as usize]);
        for row in &mut self.grid {
            row.resize(columns as usize, BLANK);
        }
        if let Some(normal) = &mut self.normal {
            normal.resize(rows as usize, vec![BLANK; columns as usize]);
            for row in normal {
                row.resize(columns as usize, BLANK);
            }
        }
        (self.columns, self.rows, self.top, self.bottom) = (columns, rows, 0, rows - 1);
        self.x = self.x.min(columns - 1);
        self.y = self.y.min(rows - 1);
        self.wrap = false;
    }

    pub fn feed(&mut self, data: &[u8]) {
        for &b in data {
            self.byte(b);
        }
    }

    fn byte(&mut self, b: u8) {
        match self.state {
            State::Text => self.text(b),
            State::Escape => self.escape(b),
            State::Csi => match b {
                0x1b => self.state = State::Escape,
                0x20..=0x3f => self.params.push(b as char),
                0x40..=0x7e => {
                    self.state = State::Text;
                    let params = std::mem::take(&mut self.params);
                    self.csi(b as char, &params);
                }
                0x00..=0x1f => self.control(b),
                _ => self.state = State::Text,
            },
            State::String => match b {
                0x07 => self.state = State::Text,
                0x1b => self.state = State::StringEscape,
                _ => {}
            },
            State::StringEscape => self.state = if b == b'\\' { State::Text } else { State::String },
            State::Charset => self.state = State::Text,
        }
    }

    fn text(&mut self, b: u8) {
        if !self.utf8.is_empty() || b >= 0x80 {
            self.utf8.push(b);
            let need = match self.utf8[0] {
                0xc0..=0xdf => 2,
                0xe0..=0xef => 3,
                0xf0..=0xf7 => 4,
                _ => 1,
            };
            if self.utf8.len() >= need {
                let bytes = std::mem::take(&mut self.utf8);
                let c = std::str::from_utf8(&bytes).ok().and_then(|s| s.chars().next()).unwrap_or('\u{fffd}');
                self.put(c);
            }
            return;
        }
        match b {
            0x1b => self.state = State::Escape,
            0x20..=0x7e => self.put(b as char),
            _ => self.control(b),
        }
    }

    fn control(&mut self, b: u8) {
        match b {
            b'\r' => (self.x, self.wrap) = (0, false),
            b'\n' | 0x0b | 0x0c => self.line_feed(),
            0x08 => {
                self.x = self.x.saturating_sub(1);
                self.wrap = false;
            }
            b'\t' => self.x = ((self.x / 8 + 1) * 8).min(self.columns - 1),
            _ => {}
        }
    }

    fn escape(&mut self, b: u8) {
        self.state = State::Text;
        match b {
            b'[' => {
                self.state = State::Csi;
                self.params.clear();
            }
            b']' | b'P' | b'_' | b'^' | b'X' => self.state = State::String,
            b'(' | b')' | b'*' | b'+' => self.state = State::Charset,
            b'7' => self.saved = (self.x, self.y, self.style),
            b'8' => (self.x, self.y, self.style) = self.saved,
            b'D' => self.line_feed(),
            b'E' => {
                self.x = 0;
                self.line_feed();
            }
            b'M' if self.y == self.top => self.scroll_down(1),
            b'M' => self.y = self.y.saturating_sub(1),
            b'c' => {
                let (columns, rows) = (self.columns, self.rows);
                *self = Self::new(columns, rows);
            }
            _ => {}
        }
    }

    fn blank(&self) -> Cell {
        Cell { c: ' ', style: Style { bg: self.style.bg, ..Style::new() } }
    }

    fn put(&mut self, c: char) {
        let width = c.width().unwrap_or(0) as u16;
        if width == 0 {
            return;
        }
        if self.wrap || self.x + width > self.columns {
            self.x = 0;
            self.line_feed();
        }
        let (x, y) = (self.x as usize, self.y as usize);
        self.grid[y][x] = Cell { c, style: self.style };
        if width == 2 && x + 1 < self.columns as usize {
            self.grid[y][x + 1] = Cell { c: '\0', style: self.style };
        }
        if self.x + width >= self.columns {
            self.x = self.columns - 1;
            self.wrap = true;
        } else {
            self.x += width;
        }
    }

    fn line_feed(&mut self) {
        self.wrap = false;
        if self.y == self.bottom {
            self.scroll_up(1);
        } else if self.y + 1 < self.rows {
            self.y += 1;
        }
    }

    fn scroll_up(&mut self, n: u16) {
        let (top, bottom) = (self.top as usize, self.bottom as usize);
        let blank = vec![self.blank(); self.columns as usize];
        for _ in 0..n.min(self.bottom - self.top + 1) {
            self.grid.remove(top);
            self.grid.insert(bottom, blank.clone());
        }
    }

    fn scroll_down(&mut self, n: u16) {
        let (top, bottom) = (self.top as usize, self.bottom as usize);
        let blank = vec![self.blank(); self.columns as usize];
        for _ in 0..n.min(self.bottom - self.top + 1) {
            self.grid.remove(bottom);
            self.grid.insert(top, blank.clone());
        }
    }

    fn erase(&mut self, y: u16, from: u16, to: u16) {
        let blank = self.blank();
        if let Some(row) = self.grid.get_mut(y as usize) {
            for cell in row.iter_mut().take(to as usize).skip(from as usize) {
                *cell = blank;
            }
        }
    }

    fn csi(&mut self, last: char, params: &str) {
        let private = params.starts_with('?');
        let numbers: Vec<u16> = params.trim_start_matches(['?', '>', '=']).split([';', ':']).map(|n| n.parse().unwrap_or(0)).collect();
        let n = |i: usize| numbers.get(i).copied().unwrap_or(0);
        let count = n(0).max(1);
        let (columns, rows) = (self.columns, self.rows);
        if last != 'm' {
            self.wrap = false;
        }
        match last {
            'A' => self.y = self.y.saturating_sub(count).max(if self.y >= self.top { self.top } else { 0 }),
            'B' | 'e' => self.y = (self.y + count).min(if self.y <= self.bottom { self.bottom } else { rows - 1 }),
            'C' | 'a' => self.x = (self.x + count).min(columns - 1),
            'D' => self.x = self.x.saturating_sub(count),
            'E' => (self.x, self.y) = (0, (self.y + count).min(rows - 1)),
            'F' => (self.x, self.y) = (0, self.y.saturating_sub(count)),
            'G' | '`' => self.x = (count - 1).min(columns - 1),
            'd' => self.y = (count - 1).min(rows - 1),
            'H' | 'f' => (self.y, self.x) = ((n(0).max(1) - 1).min(rows - 1), (n(1).max(1) - 1).min(columns - 1)),
            'J' => {
                let (from, to) = match n(0) {
                    0 => {
                        self.erase(self.y, self.x, columns);
                        (self.y + 1, rows)
                    }
                    1 => {
                        self.erase(self.y, 0, self.x + 1);
                        (0, self.y)
                    }
                    _ => (0, rows),
                };
                for y in from..to {
                    self.erase(y, 0, columns);
                }
            }
            'K' => match n(0) {
                0 => self.erase(self.y, self.x, columns),
                1 => self.erase(self.y, 0, self.x + 1),
                _ => self.erase(self.y, 0, columns),
            },
            'X' => self.erase(self.y, self.x, (self.x + count).min(columns)),
            'P' | '@' => {
                let blank = self.blank();
                let row = &mut self.grid[self.y as usize];
                let at = self.x as usize;
                let count = (count as usize).min(row.len() - at);
                if last == 'P' {
                    row.drain(at..at + count);
                    row.extend(vec![blank; count]);
                } else {
                    row.splice(at..at, vec![blank; count]);
                    row.truncate(columns as usize);
                }
            }
            'L' | 'M' if (self.top..=self.bottom).contains(&self.y) => {
                let top = std::mem::replace(&mut self.top, self.y);
                if last == 'L' {
                    self.scroll_down(count);
                } else {
                    self.scroll_up(count);
                }
                self.top = top;
                self.x = 0;
            }
            'S' => self.scroll_up(count),
            'T' if !private => self.scroll_down(count),
            'r' if !private => {
                let bottom = if n(1) == 0 { rows } else { n(1).min(rows) };
                let top = n(0).max(1) - 1;
                if top < bottom - 1 {
                    (self.top, self.bottom, self.x, self.y) = (top, bottom - 1, 0, 0);
                }
            }
            's' if !private => self.saved = (self.x, self.y, self.style),
            'u' if !private => (self.x, self.y, self.style) = self.saved,
            'm' if !private && !params.starts_with('>') => self.sgr(&numbers),
            'h' | 'l' if private => {
                let on = last == 'h';
                for mode in &numbers {
                    match mode {
                        25 => self.cursor = on,
                        47 | 1047 | 1049 => self.other_screen(on),
                        _ => {}
                    }
                }
            }
            'n' if n(0) == 6 => self.replies.push_str(&format!("\x1b[{};{}R", self.y + 1, self.x + 1)),
            'n' if n(0) == 5 => self.replies.push_str("\x1b[0n"),
            'c' if !params.starts_with('>') && n(0) == 0 => self.replies.push_str("\x1b[?1;2c"),
            _ => {}
        }
    }

    fn other_screen(&mut self, on: bool) {
        match (on, self.normal.is_some()) {
            (true, false) => {
                self.saved = (self.x, self.y, self.style);
                let blank = vec![vec![BLANK; self.columns as usize]; self.rows as usize];
                self.normal = Some(std::mem::replace(&mut self.grid, blank));
            }
            (false, true) => {
                self.grid = self.normal.take().unwrap_or_default();
                (self.x, self.y, self.style) = self.saved;
            }
            _ => {}
        }
        (self.top, self.bottom) = (0, self.rows - 1);
    }

    fn sgr(&mut self, numbers: &[u16]) {
        let mut i = 0;
        while i < numbers.len() {
            let s = &mut self.style;
            match numbers[i] {
                0 => *s = Style::new(),
                1 => *s = s.add_modifier(Modifier::BOLD),
                2 => *s = s.add_modifier(Modifier::DIM),
                3 => *s = s.add_modifier(Modifier::ITALIC),
                4 => *s = s.add_modifier(Modifier::UNDERLINED),
                7 => *s = s.add_modifier(Modifier::REVERSED),
                9 => *s = s.add_modifier(Modifier::CROSSED_OUT),
                22 => *s = s.remove_modifier(Modifier::BOLD | Modifier::DIM),
                23 => *s = s.remove_modifier(Modifier::ITALIC),
                24 => *s = s.remove_modifier(Modifier::UNDERLINED),
                27 => *s = s.remove_modifier(Modifier::REVERSED),
                29 => *s = s.remove_modifier(Modifier::CROSSED_OUT),
                n @ 30..=37 => s.fg = Some(colour(n - 30)),
                n @ 40..=47 => s.bg = Some(colour(n - 40)),
                n @ 90..=97 => s.fg = Some(colour(n - 90 + 8)),
                n @ 100..=107 => s.bg = Some(colour(n - 100 + 8)),
                39 => s.fg = None,
                49 => s.bg = None,
                n @ (38 | 48) => {
                    let found = match numbers.get(i + 1) {
                        Some(5) => {
                            i += 2;
                            numbers.get(i).map(|&c| colour(c))
                        }
                        Some(2) => {
                            i += 4;
                            let c = |k: usize| numbers.get(i + k - 2).copied().unwrap_or(0).min(255) as u8;
                            Some(Color::Rgb(c(0), c(1), c(2)))
                        }
                        _ => None,
                    };
                    if n == 38 {
                        s.fg = found;
                    } else {
                        s.bg = found;
                    }
                }
                _ => {}
            }
            i += 1;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn vt(text: &str) -> Vt {
        let mut vt = Vt::new(10, 4);
        vt.feed(text.as_bytes());
        vt
    }

    fn screen(vt: &Vt) -> Vec<String> {
        (0..vt.rows).map(|y| vt.line(y)).collect()
    }

    #[test]
    fn text_goes_on_at_the_next_line_and_scrolls() {
        let vt = vt("one\r\ntwo\r\nthree\r\nfour\r\nfive");
        assert_eq!(screen(&vt), ["two", "three", "four", "five"]);
        let vt2 = self::vt("abcdefghijKL");
        assert_eq!(screen(&vt2)[..2], ["abcdefghij", "KL"]);
        assert_eq!((vt2.x, vt2.y), (2, 1));
    }

    #[test]
    fn a_shell_edits_its_line() {
        // A prompt, a word, two characters back, and the rest of the line erased.
        let vt = vt("$ hello\x08\x08\x1b[K");
        assert_eq!(vt.line(0), "$ hel");
        assert_eq!(vt.x, 5);
        let vt = self::vt("$ ab\x1b[1D\x1b[@");
        assert_eq!(vt.line(0), "$ a b", "a character made room for");
        let vt = self::vt("abcdef\r\x1b[2P");
        assert_eq!(vt.line(0), "cdef");
    }

    #[test]
    fn the_cursor_moves_and_the_screen_is_cleared() {
        let vt = vt("xxxx\r\nyyyy\x1b[2J\x1b[2;3Hz");
        assert_eq!(screen(&vt), ["", "  z", "", ""]);
        let vt = self::vt("a\x1b[3Gb\x1b[3dc");
        assert_eq!(screen(&vt), ["a b", "", "   c", ""]);
    }

    #[test]
    fn colours_and_letters_are_read() {
        let vt = vt("\x1b[1;31mR\x1b[0m\x1b[38;5;200mP\x1b[48;2;1;2;3mT\x1b[mn");
        assert_eq!(vt.cell(0, 0).style, Style::new().fg(Color::Indexed(1)).add_modifier(Modifier::BOLD));
        assert_eq!(vt.cell(1, 0).style.fg, Some(Color::Indexed(200)));
        assert_eq!(vt.cell(2, 0).style.bg, Some(Color::Rgb(1, 2, 3)));
        assert_eq!(vt.cell(3, 0).style, Style::new());
        let vt = self::vt("blå 日本");
        assert_eq!(vt.line(0), "blå 日本");
        assert_eq!(vt.x, 8, "a wide character takes two columns");
    }

    #[test]
    fn a_full_screen_program_leaves_the_shell_as_it_was() {
        let mut vt = vt("$ top");
        vt.feed(b"\x1b[?1049h\x1b[?25l\x1b[Hload 1.0");
        assert_eq!(vt.line(0), "load 1.0");
        assert!(!vt.cursor);
        vt.feed(b"\x1b[?1049l\x1b[?25h");
        assert_eq!(vt.line(0), "$ top");
        assert_eq!((vt.x, vt.y), (5, 0));
        assert!(vt.cursor);
    }

    #[test]
    fn a_scrolling_region_keeps_the_lines_outside_it() {
        let mut vt = vt("head\r\na\r\nb\r\nfoot");
        vt.feed(b"\x1b[2;3r\x1b[3;1H\nc");
        assert_eq!(screen(&vt), ["head", "b", "c", "foot"]);
        vt.feed(b"\x1b[2;1H\x1b[L");
        assert_eq!(screen(&vt), ["head", "", "b", "foot"]);
    }

    #[test]
    fn titles_and_strings_are_not_shown_and_questions_are_answered() {
        let mut vt = vt("\x1b]0;a title\x07$ \x1b]2;other\x1b\\ok\x1b(B");
        assert_eq!(vt.line(0), "$ ok");
        vt.feed(b"\x1b[6n\x1b[c");
        assert_eq!(vt.replies, "\x1b[1;5R\x1b[?1;2c");
    }

    #[test]
    fn a_smaller_screen_keeps_the_cursor_row() {
        let mut vt = vt("1\r\n2\r\n3\r\n4");
        vt.resize(6, 2);
        assert_eq!(screen(&vt), ["3", "4"]);
        assert_eq!(vt.y, 1);
        vt.resize(12, 5);
        assert_eq!(vt.line(1), "4");
        assert_eq!(vt.rows, 5);
    }

    #[test]
    fn characters_split_over_two_pieces_of_output_stay_whole() {
        let mut vt = Vt::new(10, 2);
        let bytes = "æ".as_bytes();
        vt.feed(&bytes[..1]);
        vt.feed(&bytes[1..]);
        assert_eq!(vt.line(0), "æ");
    }
}
