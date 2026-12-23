//! Markdown for chat answers: headings, bold/italic/strike, inline code,
//! lists (bullets, numbers, tasks), quotes, rules, fenced code blocks with
//! light syntax highlighting, and tables. Tables that do not fit the width
//! become vertical "Header: value" blocks instead of being cut off.
//!
//! The output is plain ratatui lines, wrapped to the given width, so the chat
//! knows its exact line count for scrolling. Link URLs stay visible text, so
//! the terminal can open them. An unclosed code fence
//! (an answer still streaming in) renders as code up to the end.

use crate::theme::ACTIVE as T;
use ratatui::style::{Color, Modifier, Style};
use ratatui::text::{Line, Span};

type Seg = (String, Style);

/// Renders `text` to lines of at most `width` columns, each starting with
/// `indent` spaces. `base` is the colour of ordinary text.
pub fn render(text: &str, width: usize, base: Color, indent: usize) -> Vec<Line<'static>> {
    let width = width.max(12);
    let pad = " ".repeat(indent);
    let avail = width.saturating_sub(indent).max(8);
    let plain = Style::new().fg(base);
    let mut out: Vec<Line<'static>> = Vec::new();
    let lines: Vec<&str> = text.lines().collect();
    let mut i = 0;
    let mut blank = false;
    while i < lines.len() {
        let raw = lines[i];
        let line = raw.trim_end();
        let trimmed = line.trim_start();
        // Fenced code block.
        if let Some(fence) = fence_of(trimmed) {
            let lang = trimmed[fence.len()..].trim().to_lowercase();
            let mut code = Vec::new();
            i += 1;
            while i < lines.len() && !lines[i].trim_start().starts_with(fence) {
                code.push(lines[i]);
                i += 1;
            }
            i += 1; // the closing fence (or the end)
            code_block(&mut out, &pad, avail, &lang, &code);
            blank = false;
            continue;
        }
        // Table: a row of cells followed by a |---| separator.
        if is_row(trimmed) && i + 1 < lines.len() && is_separator(lines[i + 1].trim()) {
            let header = cells(trimmed);
            let mut rows = Vec::new();
            i += 2;
            while i < lines.len() && is_row(lines[i].trim()) {
                rows.push(cells(lines[i].trim()));
                i += 1;
            }
            table(&mut out, &pad, avail, plain, &header, &rows);
            blank = false;
            continue;
        }
        i += 1;
        if trimmed.is_empty() {
            if !blank && !out.is_empty() {
                out.push(Line::default());
            }
            blank = true;
            continue;
        }
        blank = false;
        // Heading.
        let hashes = trimmed.chars().take_while(|c| *c == '#').count();
        if (1..=6).contains(&hashes) && trimmed[hashes..].starts_with(' ') {
            let (color, mods) = match hashes {
                1 => (T.accent, Modifier::BOLD | Modifier::UNDERLINED),
                2 => (T.accent, Modifier::BOLD),
                _ => (T.info, Modifier::BOLD),
            };
            let segs = inline(trimmed[hashes..].trim(), Style::new().fg(color).add_modifier(mods));
            push_wrapped(&mut out, &pad, avail, segs, "", "");
            continue;
        }
        // Horizontal rule.
        if is_rule(trimmed) {
            out.push(Line::from(vec![Span::raw(pad.clone()), Span::styled("─".repeat(avail.min(60)), Style::new().fg(T.border))]));
            continue;
        }
        // Quote.
        if let Some(q) = trimmed.strip_prefix('>') {
            let style = Style::new().fg(T.muted).add_modifier(Modifier::ITALIC);
            let segs = inline(q.trim_start(), style);
            push_prefixed(&mut out, &pad, avail, segs, "│ ", "│ ", T.border);
            continue;
        }
        // Lists: bullets, task boxes, numbers; nesting from the leading spaces.
        let depth = (line.len() - trimmed.len()) / 2;
        let nest = "  ".repeat(depth.min(4));
        if let Some(rest) = bullet(trimmed) {
            let (mark, rest) = match rest {
                r if r.starts_with("[ ] ") => ("☐ ", &r[4..]),
                r if r.starts_with("[x] ") || r.starts_with("[X] ") => ("☑ ", &r[4..]),
                r => ("• ", r),
            };
            let first = format!("{nest}{mark}");
            let cont = " ".repeat(first.chars().count());
            push_prefixed(&mut out, &pad, avail, inline(rest, plain), &first, &cont, T.accent);
            continue;
        }
        if let Some((n, rest)) = numbered(trimmed) {
            let first = format!("{nest}{n}. ");
            let cont = " ".repeat(first.chars().count());
            push_prefixed(&mut out, &pad, avail, inline(rest, plain), &first, &cont, T.accent);
            continue;
        }
        push_wrapped(&mut out, &pad, avail, inline(trimmed, plain), "", "");
    }
    while out.last().is_some_and(|l| l.spans.is_empty()) {
        out.pop();
    }
    out
}

fn fence_of(t: &str) -> Option<&'static str> {
    if t.starts_with("```") {
        Some("```")
    } else if t.starts_with("~~~") {
        Some("~~~")
    } else {
        None
    }
}

fn is_rule(t: &str) -> bool {
    let c: String = t.chars().filter(|c| !c.is_whitespace()).collect();
    c.len() >= 3 && (c.chars().all(|x| x == '-') || c.chars().all(|x| x == '*') || c.chars().all(|x| x == '_'))
}

fn bullet(t: &str) -> Option<&str> {
    for m in ["- ", "* ", "+ "] {
        if let Some(r) = t.strip_prefix(m) {
            return Some(r);
        }
    }
    None
}

fn numbered(t: &str) -> Option<(&str, &str)> {
    let digits = t.chars().take_while(|c| c.is_ascii_digit()).count();
    if digits == 0 || digits > 4 {
        return None;
    }
    let rest = &t[digits..];
    let rest = rest.strip_prefix(". ").or_else(|| rest.strip_prefix(") "))?;
    Some((&t[..digits], rest))
}

fn is_row(t: &str) -> bool {
    t.starts_with('|') && t.len() > 1
}

fn is_separator(t: &str) -> bool {
    is_row(t) && t.contains('-') && t.chars().all(|c| matches!(c, '|' | '-' | ':' | ' '))
}

fn cells(t: &str) -> Vec<String> {
    let t = t.trim().trim_start_matches('|');
    let t = t.strip_suffix('|').unwrap_or(t);
    t.split('|').map(|c| c.trim().to_string()).collect()
}

/// Inline markup to styled segments: `code`, **bold**, __bold__, *italic*,
/// _italic_, ~~strike~~, [text](url) and <url>.
pub fn inline(text: &str, base: Style) -> Vec<Seg> {
    let chars: Vec<char> = text.chars().collect();
    let mut segs: Vec<Seg> = Vec::new();
    let mut cur = String::new();
    let mut bold = false;
    let mut italic = false;
    let mut strike = false;
    let style = |b: bool, i: bool, s: bool| {
        let mut st = base;
        if b {
            st = st.add_modifier(Modifier::BOLD);
        }
        if i {
            st = st.add_modifier(Modifier::ITALIC);
        }
        if s {
            st = st.add_modifier(Modifier::CROSSED_OUT);
        }
        st
    };
    let flush = |cur: &mut String, segs: &mut Vec<Seg>, st: Style| {
        if !cur.is_empty() {
            segs.push((std::mem::take(cur), st));
        }
    };
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        let next = chars.get(i + 1).copied();
        // Inline code: up to the matching backtick, taken literally.
        if c == '`' {
            if let Some(end) = chars[i + 1..].iter().position(|x| *x == '`') {
                flush(&mut cur, &mut segs, style(bold, italic, strike));
                let code: String = chars[i + 1..i + 1 + end].iter().collect();
                segs.push((code, Style::new().fg(T.warning).bg(T.key_bg)));
                i += end + 2;
                continue;
            }
        }
        // [text](url)
        if c == '[' {
            if let Some(close) = chars[i + 1..].iter().position(|x| *x == ']') {
                let after = i + 1 + close + 1;
                if chars.get(after) == Some(&'(') {
                    if let Some(end) = chars[after + 1..].iter().position(|x| *x == ')') {
                        let label: String = chars[i + 1..i + 1 + close].iter().collect();
                        let url: String = chars[after + 1..after + 1 + end].iter().collect();
                        flush(&mut cur, &mut segs, style(bold, italic, strike));
                        let link = Style::new().fg(T.accent).add_modifier(Modifier::UNDERLINED);
                        if label.trim() == url.trim() || label.trim().is_empty() {
                            segs.push((url, link));
                        } else {
                            segs.push((label, style(bold, italic, strike).add_modifier(Modifier::UNDERLINED)));
                            segs.push((format!(" ({url})"), link));
                        }
                        i = after + end + 2;
                        continue;
                    }
                }
            }
        }
        // <https://…>
        if c == '<' {
            let rest: String = chars[i + 1..].iter().collect();
            if rest.starts_with("http://") || rest.starts_with("https://") {
                if let Some(end) = rest.find('>') {
                    flush(&mut cur, &mut segs, style(bold, italic, strike));
                    let link = Style::new().fg(T.accent).add_modifier(Modifier::UNDERLINED);
                    segs.push((rest[..end].to_string(), link));
                    i += rest[..end].chars().count() + 2;
                    continue;
                }
            }
        }
        if (c == '*' || c == '_') && next == Some(c) {
            // __ only between non-word characters, so snake__case stays.
            if c == '*' || boundary(&chars, i, 2) {
                flush(&mut cur, &mut segs, style(bold, italic, strike));
                bold = !bold;
                i += 2;
                continue;
            }
        }
        if c == '~' && next == Some('~') {
            flush(&mut cur, &mut segs, style(bold, italic, strike));
            strike = !strike;
            i += 2;
            continue;
        }
        if (c == '*' || c == '_') && boundary(&chars, i, 1) {
            // A lone `*` between spaces (2 * 3) is not emphasis.
            let opens = next.is_some_and(|n| !n.is_whitespace());
            let closes = i > 0 && !chars[i - 1].is_whitespace();
            if (italic && closes) || (!italic && opens && has_closer(&chars, i, c)) {
                flush(&mut cur, &mut segs, style(bold, italic, strike));
                italic = !italic;
                i += 1;
                continue;
            }
        }
        cur.push(c);
        i += 1;
    }
    flush(&mut cur, &mut segs, style(bold, italic, strike));
    segs
}

/// `_` marks only at word boundaries (not inside snake_case); `*` anywhere.
fn boundary(chars: &[char], i: usize, len: usize) -> bool {
    if chars[i] == '*' {
        return true;
    }
    let before = i.checked_sub(1).map(|j| chars[j]);
    let after = chars.get(i + len).copied();
    let word = |c: Option<char>| c.is_some_and(|c| c.is_alphanumeric());
    !(word(before) && word(after))
}

fn has_closer(chars: &[char], i: usize, c: char) -> bool {
    chars[i + 1..].iter().enumerate().any(|(k, x)| *x == c && k > 0 && !chars[i + k].is_whitespace())
}

/// Word-wraps styled segments into lines of `avail` columns.
fn wrap_segs(segs: &[Seg], avail: usize) -> Vec<Vec<Seg>> {
    let avail = avail.max(4);
    let mut lines: Vec<Vec<Seg>> = vec![Vec::new()];
    let mut used = 0usize;
    for (text, style) in segs {
        // Split into words and the spaces between them, keeping the style.
        let mut word = String::new();
        let mut pieces: Vec<String> = Vec::new();
        for ch in text.chars() {
            if ch == ' ' {
                if !word.is_empty() {
                    pieces.push(std::mem::take(&mut word));
                }
                pieces.push(" ".into());
            } else {
                word.push(ch);
            }
        }
        if !word.is_empty() {
            pieces.push(word);
        }
        for p in pieces {
            let n = p.chars().count();
            if p == " " {
                if used == 0 {
                    continue; // no space at the start of a wrapped line
                }
                if used + 1 > avail {
                    lines.push(Vec::new());
                    used = 0;
                    continue;
                }
            } else if used + n > avail && used > 0 {
                // Drop the trailing space of the full line.
                if let Some(last) = lines.last_mut() {
                    if last.last().is_some_and(|(t, _)| t == " ") {
                        last.pop();
                    }
                }
                lines.push(Vec::new());
                used = 0;
            }
            if n > avail {
                // A word longer than the line: cut it into line-sized pieces.
                let chars: Vec<char> = p.chars().collect();
                for chunk in chars.chunks(avail) {
                    if used > 0 {
                        lines.push(Vec::new());
                    }
                    let s: String = chunk.iter().collect();
                    used = s.chars().count();
                    lines.last_mut().unwrap().push((s, *style));
                }
                continue;
            }
            used += n;
            let line = lines.last_mut().unwrap();
            match line.last_mut() {
                Some((t, st)) if st == style => t.push_str(&p),
                _ => line.push((p, *style)),
            }
        }
    }
    lines
}

fn push_wrapped(out: &mut Vec<Line<'static>>, pad: &str, avail: usize, segs: Vec<Seg>, first: &str, cont: &str) {
    push_prefixed(out, pad, avail, segs, first, cont, T.muted);
}

fn push_prefixed(out: &mut Vec<Line<'static>>, pad: &str, avail: usize, segs: Vec<Seg>, first: &str, cont: &str, mark: Color) {
    let room = avail.saturating_sub(first.chars().count()).max(4);
    for (n, segs) in wrap_segs(&segs, room).into_iter().enumerate() {
        let mut spans = vec![Span::raw(pad.to_string())];
        let prefix = if n == 0 { first } else { cont };
        if !prefix.is_empty() {
            spans.push(Span::styled(prefix.to_string(), Style::new().fg(mark)));
        }
        spans.extend(segs.into_iter().map(|(t, s)| Span::styled(t, s)));
        out.push(Line::from(spans));
    }
}

fn code_block(out: &mut Vec<Line<'static>>, pad: &str, avail: usize, lang: &str, code: &[&str]) {
    let bar = Style::new().fg(T.border);
    let label = if lang.is_empty() { "code".to_string() } else { lang.to_string() };
    out.push(Line::from(vec![Span::raw(pad.to_string()), Span::styled("┌ ", bar), Span::styled(label, Style::new().fg(T.muted))]));
    let room = avail.saturating_sub(2).max(4);
    for l in code {
        let expanded = l.replace('\t', "    ");
        let segs = highlight(&expanded, lang);
        // Code is cut at the width, not word-wrapped, so its layout stays.
        let mut rows: Vec<Vec<Seg>> = vec![Vec::new()];
        let mut used = 0;
        for (t, s) in segs {
            for ch in t.chars() {
                if used == room {
                    rows.push(Vec::new());
                    used = 0;
                }
                let row = rows.last_mut().unwrap();
                match row.last_mut() {
                    Some((txt, st)) if *st == s => txt.push(ch),
                    _ => row.push((ch.to_string(), s)),
                }
                used += 1;
            }
        }
        for (n, row) in rows.into_iter().enumerate() {
            let mut spans = vec![Span::raw(pad.to_string()), Span::styled(if n == 0 { "│ " } else { "┊ " }, bar)];
            spans.extend(row.into_iter().map(|(t, s)| Span::styled(t, s)));
            out.push(Line::from(spans));
        }
    }
    out.push(Line::from(vec![Span::raw(pad.to_string()), Span::styled("└", bar)]));
}

const KEYWORDS: &[&str] = &[
    // shell
    "if",
    "then",
    "else",
    "elif",
    "fi",
    "for",
    "in",
    "do",
    "done",
    "while",
    "case",
    "esac",
    "function",
    "return",
    "export",
    "local",
    "sudo",
    // python
    "def",
    "class",
    "import",
    "from",
    "as",
    "with",
    "try",
    "except",
    "finally",
    "raise",
    "lambda",
    "pass",
    "yield",
    "async",
    "await",
    "not",
    "and",
    "or",
    "is",
    "None",
    "True",
    "False",
    "self",
    // rust / c-like / js / go
    "fn",
    "let",
    "mut",
    "pub",
    "struct",
    "enum",
    "impl",
    "trait",
    "match",
    "use",
    "mod",
    "const",
    "static",
    "loop",
    "break",
    "continue",
    "where",
    "type",
    "crate",
    "super",
    "dyn",
    "move",
    "ref",
    "unsafe",
    "var",
    "new",
    "this",
    "switch",
    "default",
    "interface",
    "package",
    "func",
    "go",
    "defer",
    "true",
    "false",
    "null",
    "nil",
    "void",
    "int",
    "string",
    "bool",
    // sql
    "SELECT",
    "FROM",
    "WHERE",
    "INSERT",
    "UPDATE",
    "DELETE",
    "JOIN",
    "LEFT",
    "GROUP",
    "BY",
    "ORDER",
    "LIMIT",
    "AND",
    "OR",
    "NOT",
    "NULL",
    "INTO",
    "VALUES",
    "SET",
    "CREATE",
    "TABLE",
    "AS",
    "ON",
];

/// A small lexer: comments, strings, numbers and keywords. Good enough for
/// shell, Python, Rust, JS/TS, Go, SQL, YAML, TOML and JSON in a chat.
pub fn highlight(line: &str, lang: &str) -> Vec<Seg> {
    let text = Style::new().fg(T.text);
    let comment = Style::new().fg(T.muted).add_modifier(Modifier::ITALIC);
    let string = Style::new().fg(T.success);
    let number = Style::new().fg(T.warning);
    let keyword = Style::new().fg(T.accent).add_modifier(Modifier::BOLD);
    let key = Style::new().fg(T.info);
    let hash_comment = matches!(
        lang,
        "" | "sh" | "bash" | "shell" | "zsh" | "console" | "python" | "py" | "yaml" | "yml" | "toml" | "ini" | "conf" | "dockerfile" | "ruby" | "rb" | "perl" | "make" | "makefile"
    );
    let slash_comment = !hash_comment || lang.is_empty();
    let dash_comment = matches!(lang, "sql" | "lua" | "haskell");
    if lang == "diff" {
        let st = match line.chars().next() {
            Some('+') => Style::new().fg(T.success),
            Some('-') => Style::new().fg(T.error),
            Some('@') => Style::new().fg(T.info),
            _ => text,
        };
        return vec![(line.to_string(), st)];
    }
    let chars: Vec<char> = line.chars().collect();
    let mut segs: Vec<Seg> = Vec::new();
    let mut push = |s: String, st: Style| {
        if s.is_empty() {
            return;
        }
        match segs.last_mut() {
            Some((t, x)) if *x == st => t.push_str(&s),
            _ => segs.push((s, st)),
        }
    };
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        let rest_from = |j: usize| chars[j..].iter().collect::<String>();
        let at_comment = (hash_comment && c == '#' && (i == 0 || chars[i - 1].is_whitespace()))
            || (slash_comment && c == '/' && chars.get(i + 1) == Some(&'/'))
            || (dash_comment && c == '-' && chars.get(i + 1) == Some(&'-'));
        if at_comment {
            push(rest_from(i), comment);
            break;
        }
        if c == '"' || c == '\'' || c == '`' {
            let mut j = i + 1;
            while j < chars.len() && chars[j] != c {
                if chars[j] == '\\' {
                    j += 1;
                }
                j += 1;
            }
            let end = (j + 1).min(chars.len());
            let s: String = chars[i..end].iter().collect();
            // A JSON / YAML key: a string followed by ':'.
            let is_key = chars[end..].iter().find(|x| !x.is_whitespace()) == Some(&':');
            push(s, if is_key { key } else { string });
            i = end;
            continue;
        }
        if c.is_ascii_digit() && (i == 0 || !chars[i - 1].is_alphanumeric() && chars[i - 1] != '_') {
            let mut j = i;
            while j < chars.len() && (chars[j].is_ascii_alphanumeric() || chars[j] == '.' || chars[j] == '_') {
                j += 1;
            }
            push(chars[i..j].iter().collect(), number);
            i = j;
            continue;
        }
        if c.is_alphabetic() || c == '_' {
            let mut j = i;
            while j < chars.len() && (chars[j].is_alphanumeric() || chars[j] == '_') {
                j += 1;
            }
            let w: String = chars[i..j].iter().collect();
            // YAML/TOML keys at the start of a line.
            let is_key = matches!(lang, "yaml" | "yml" | "toml")
                && chars[..i].iter().all(|x| x.is_whitespace() || *x == '-')
                && chars[j..].iter().find(|x| **x != ' ').is_some_and(|x| *x == ':' || *x == '=');
            let st = if is_key {
                key
            } else if KEYWORDS.contains(&w.as_str()) {
                keyword
            } else {
                text
            };
            push(w, st);
            i = j;
            continue;
        }
        push(c.to_string(), text);
        i += 1;
    }
    segs
}

fn table(out: &mut Vec<Line<'static>>, pad: &str, avail: usize, plain: Style, header: &[String], rows: &[Vec<String>]) {
    let ncol = header.len().max(rows.iter().map(|r| r.len()).max().unwrap_or(0)).max(1);
    let plain_text = |s: &str| -> String { inline(s, plain).into_iter().map(|(t, _)| t).collect() };
    let head: Vec<String> = (0..ncol).map(|c| plain_text(header.get(c).map(String::as_str).unwrap_or(""))).collect();
    let body: Vec<Vec<String>> = rows.iter().map(|r| (0..ncol).map(|c| plain_text(r.get(c).map(String::as_str).unwrap_or(""))).collect()).collect();
    let mut widths: Vec<usize> = head.iter().map(|h| h.chars().count()).collect();
    for r in &body {
        for (c, v) in r.iter().enumerate() {
            widths[c] = widths[c].max(v.chars().count());
        }
    }
    let total: usize = widths.iter().sum::<usize>() + 3 * (ncol - 1);
    let bar = Style::new().fg(T.border);
    let bold = Style::new().fg(T.accent).add_modifier(Modifier::BOLD);
    if total <= avail {
        let row_line = |vals: &[String], style: Style| {
            let mut spans = vec![Span::raw(pad.to_string())];
            for (c, v) in vals.iter().enumerate() {
                if c > 0 {
                    spans.push(Span::styled(" │ ", bar));
                }
                let fill = widths[c].saturating_sub(v.chars().count());
                spans.push(Span::styled(format!("{v}{}", " ".repeat(fill)), style));
            }
            Line::from(spans)
        };
        out.push(row_line(&head, bold));
        let sep: Vec<String> = widths.iter().map(|w| "─".repeat(*w)).collect();
        out.push(Line::from(vec![Span::raw(pad.to_string()), Span::styled(sep.join("─┼─"), bar)]));
        for r in &body {
            out.push(row_line(r, plain));
        }
        return;
    }
    // Too wide: one block per row, "Header: value" per cell.
    for (n, r) in body.iter().enumerate() {
        if n > 0 {
            out.push(Line::from(vec![Span::raw(pad.to_string()), Span::styled("·".repeat(avail.min(24)), bar)]));
        }
        for (c, v) in r.iter().enumerate() {
            let label = if head[c].is_empty() { format!("{}", c + 1) } else { head[c].clone() };
            let segs = vec![(format!("{label}: "), bold), (v.clone(), plain)];
            for (k, line) in wrap_segs(&segs, avail.saturating_sub(2)).into_iter().enumerate() {
                let mut spans = vec![Span::raw(pad.to_string()), Span::raw(if k == 0 { "" } else { "  " })];
                spans.extend(line.into_iter().map(|(t, s)| Span::styled(t, s)));
                out.push(Line::from(spans));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn text(lines: &[Line]) -> Vec<String> {
        lines.iter().map(|l| l.spans.iter().map(|s| s.content.as_ref()).collect::<String>()).collect()
    }

    fn width_ok(lines: &[Line], w: usize) {
        for l in text(lines) {
            assert!(l.chars().count() <= w, "{l:?} wider than {w}");
        }
    }

    #[test]
    fn headings_lists_and_emphasis() {
        let md = "# Title\n\nSome **bold** and *italic* and `code`.\n\n- one\n- two\n  - nested\n1. first\n2) second\n- [x] done\n> quoted";
        let out = render(md, 60, T.text, 1);
        let t = text(&out);
        assert_eq!(t[0], " Title");
        assert!(t.contains(&" Some bold and italic and code.".to_string()), "{t:?}");
        assert!(t.contains(&" • one".to_string()));
        assert!(t.contains(&"   • nested".to_string()));
        assert!(t.contains(&" 1. first".to_string()));
        assert!(t.contains(&" 2. second".to_string()));
        assert!(t.contains(&" ☑ done".to_string()));
        assert!(t.contains(&" │ quoted".to_string()));
        let bold = out[2].spans.iter().find(|s| s.content == "bold").unwrap();
        assert!(bold.style.add_modifier.contains(Modifier::BOLD));
        let italic = out[2].spans.iter().find(|s| s.content == "italic").unwrap();
        assert!(italic.style.add_modifier.contains(Modifier::ITALIC));
    }

    #[test]
    fn snake_case_and_arithmetic_are_not_emphasis() {
        let segs = inline("my_var_name and 2 * 3 * 4", Style::new());
        let all: String = segs.iter().map(|(t, _)| t.as_str()).collect();
        assert_eq!(all, "my_var_name and 2 * 3 * 4");
        assert!(segs.iter().all(|(_, s)| !s.add_modifier.contains(Modifier::ITALIC)));
    }

    #[test]
    fn code_blocks_keep_layout_and_highlight() {
        let md = "```bash\nsudo systemctl restart nginx # restart\necho \"hi\"\n```";
        let out = render(md, 50, T.text, 1);
        let t = text(&out);
        assert_eq!(t[0], " ┌ bash");
        assert_eq!(t[1], " │ sudo systemctl restart nginx # restart");
        assert_eq!(t.last().unwrap(), " └");
        let kw = out[1].spans.iter().find(|s| s.content == "sudo").unwrap();
        assert_eq!(kw.style.fg, Some(T.accent));
        let comment = out[1].spans.iter().find(|s| s.content.starts_with('#')).unwrap();
        assert_eq!(comment.style.fg, Some(T.muted));
        // Long code lines are cut, not dropped.
        let long = render("```\nxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n```", 20, T.text, 1);
        width_ok(&long, 20);
        assert_eq!(text(&long).iter().filter(|l| l.contains('x')).count(), 2);
    }

    #[test]
    fn unclosed_fence_while_streaming_is_code() {
        let out = text(&render("Here:\n```python\ndef f():", 40, T.text, 0));
        assert!(out.iter().any(|l| l == "│ def f():"), "{out:?}");
    }

    #[test]
    fn tables_fit_or_become_vertical_blocks() {
        let md = "| Host | CPU | State |\n|---|---:|---|\n| web-server-1 | 12% | ok |\n| web-server-2 | 85% | **busy** |";
        let wide = text(&render(md, 60, T.text, 1));
        assert!(wide[0].contains("Host") && wide[0].contains("│"), "{wide:?}");
        assert!(wide[1].contains("┼"));
        assert!(wide[3].contains("busy") && !wide[3].contains("**"));
        let narrow = render(md, 24, T.text, 1);
        width_ok(&narrow, 24);
        let t = text(&narrow);
        assert!(t.contains(&" Host: web-server-1".to_string()), "{t:?}");
        assert!(t.contains(&" State: busy".to_string()), "{t:?}");
    }

    #[test]
    fn links_keep_their_url_visible_and_wrapping_holds() {
        let t = text(&render("See [the docs](https://example.org/x) now", 80, T.text, 0));
        assert_eq!(t[0], "See the docs (https://example.org/x) now");
        let long = "word ".repeat(40);
        let out = render(&long, 30, T.text, 1);
        width_ok(&out, 30);
        assert!(out.len() >= 7);
    }
}
