---
name: rust-development
description: "Write and fix Rust: ownership and lifetime errors, error types, async, and cargo."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Rust
  permissions: "read, edit, run"
  triggers: ["rust", "cargo", "borrow checker", "clippy", "tokio", "lifetime"]
---
# Rust

- Run `cargo check` while you work; `cargo clippy --all-targets -- -D warnings`, `cargo fmt --check` and `cargo test` before you finish.
- Read the whole compiler message, with its notes: the suggestion is often right, but check what it means for ownership first.
- Borrow errors: shorten the borrow (a block, or take the value out first), borrow separate fields, or pass an index. Use `clone()` where the
  cost does not matter and say so; use `Rc<RefCell<_>>` only when ownership is really shared.
- Take `&str`, `&[T]` and `impl AsRef<Path>` as arguments; return owned values.
- Libraries return their own error type; programs add context to errors. `unwrap()` only where failure is impossible, with `expect("why")`.
- Async: no blocking work on the executor (`spawn_blocking`), no `std::sync` guard held across `.await`, a timeout on everything from the network.
- `unsafe` needs a `// SAFETY:` comment that says why it holds. Try to do without.
