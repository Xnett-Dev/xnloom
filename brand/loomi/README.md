# Loomi

Loomi (from *loom*) is xnloom's mascot: the harness drawn as it works, weaving models, memory, skills, tools, context and
helpers together. **Loomi is not an assistant, an agent or a model.** It never answers, never decides anything and never
pretends that something happens: every state it shows comes from a real event of the
[Harness Protocol](../../docs/protocol.md). The assistants (and any harness you connect to) work as they did before.

The xnloom mark and the Xnett mark stay as they are. Loomi is added beside them, never instead of them.

## The figure

Two rounded bars, crossed at 45°, in the blue gradient of the mark; a dark-blue ring with a thin accent edge; a dark well and
one cyan pupil that blinks. It floats gently above a soft shadow. Professional and calm: no limbs, no mouth, no purple, no extra
colours, a restrained glow.

| Look | When | Pose |
|---|---|---|
| idle | nothing runs | open eye, an occasional blink |
| thinking | the model is asked or reasons; context, memory, model choice, the final answer | the eye looks around, a thread runs along the ring |
| working | a tool runs, helpers work, checks run, an error is untangled | the bars sway (weave), the thread runs faster |
| learning | a session or a learning worker of the harness learns | the thread circles slowly, the pupil breathes |
| completed | the answer is complete (shown for 1.8 s, then idle) | a happy eye, one small hop, a bright ring |
| waiting | a question waits for you | two dots, an amber ring |
| error | the task failed | a flat eye, a red ring, tilted bars |

Colours (from `src/xnloom/loomi.json`, `palette`): the bars `#1150f0` → `#19a9ff` → `#1cc4ff` (the mark's own), the ring
`#0530c8` with an edge of the accent `#35b7f3`, the pupil `#7fdcff`; amber `#f59f0a` and red `#ec5151` only for waiting and error,
the same as the interface's warning and error colours.

## States and messages

One file, [`src/xnloom/loomi.json`](../../src/xnloom/loomi.json), says which event gives which state and message. The app
(`ui/src/loomi/machine.ts`) and the terminal interface (`tui/src/loomi.rs`) both follow it, and both must pass the same cases
([`tests/loomi_cases.json`](../../tests/loomi_cases.json)). The state belongs to one task of one session: there is no global state.

| Event of the harness | State | Message |
|---|---|---|
| (none, or the task stopped by you) | idle | Ready to weave. |
| `started` | routing | Finding the right thread... |
| `routed` | context | Gathering threads... |
| `model_call`, `delta` (thinking), `status` | thinking | **Looming...** |
| `model_call` after a tool failed | recovery | Untangling... |
| `delta` (answer text) | finalizing | Finalizing the weave... |
| `tool_started` (any tool) | tool | Weaving... |
| `read_file`, `web_fetch` | tool | Following the thread... |
| `list_files`, `repo_map` | tool | Exploring the weave... |
| `search_files`, `search_code` | tool | Pattern matching... |
| `write_file`, `edit_file` | tool | Building the weave... |
| `git_commit` | tool | Connecting the pieces... |
| `search_memory`, `remember` | memory | Weaving memories... |
| `memory_saved` | memory | Strengthening the weave... |
| `read_skill`, `skill_used` | context | Weaving knowledge... |
| `web_search` | context | Weaving context... |
| `compacted` | context | Tightening the threads... |
| `plan`, `update_plan` | thinking | Thread by thread... |
| `discard` | thinking | Reweaving... |
| `delegate`, `helper_started`, a helper's tool | delegation | Connecting threads... |
| a second helper at once | delegation | Spinning up workers... |
| the last helper is done | thinking | Bringing threads together... |
| `diagnostics`, `answer_check`, the tests before the answer | verification | Checking the weave... |
| `retry`, `sent_back`, `tool_repaired` | recovery | Untangling... |
| `loop_detected` | recovery | Untangling complexity... |
| `fallback` | routing | Finding the right thread... |
| `approval` (until every question is answered) | waiting | Waiting for your thread... |
| `finished` completed | completed | All threads connected. |
| `finished` failed, partial, interrupted | error | A loose thread... (with the real reason beside it) |
| a session `queued` (`GET /sessions`) | thinking | Preparing the loom... |
| a session `learning` | learning | Learning new patterns... |
| the harness's learning worker runs (`GET /activity`) | learning | Refining the weave... |

Events Loomi does not know (`usage`, `measured`, `output`, `file_changed` and any new one) change nothing. "Stitching ideas
together..." and "Weaving intelligence..." are kept for when an event exists that means them; they are never shown before.

Loomi's line comes **on top of** the technical status, never instead of it: under "Looming..." the status card still says
"Asking qwen3-coder:30b", with every step, its time, the tokens, the speed and the model. The Minimal mode shows only the
technical line, as before Loomi.

## Files

| File | Use |
|---|---|
| `loomi-<look>.svg` | each look, moving (CSS inside; it stands still where the reader's system asks for less motion): README, website, docs |
| `static/loomi-<look>.svg` | each look, still: release notes, installer, splash, print |
| `png/loomi-<look>-256.png`, `png/loomi-idle-512.png` | the same as pictures, on a transparent background |
| `terminal/<size>/<look>.json` | the terminal frames: `micro` (2 lines), `compact` (4) and `welcome` (8), each with half blocks and their colours, the shape alone for a terminal without colour, and plain ASCII |
| `make.py` | draws all of the above but the PNG files from `src/xnloom/loomi.json` and `ui/src/loomi/loomi.css` |

```
python brand/loomi/make.py            # the SVG files and the terminal frames
python brand/loomi/make.py --check    # exit 1 when a file is not current (tests/test_loomi.py runs it)
(cd ui && node ../brand/render.mjs loomi)   # the PNG files
```

A terminal frame file holds `palette` (one letter per colour) and `frames`, each with `ms` (how long it shows), `unicode`,
`fg` and `bg` (a row of characters and the letters of their colours, `.` for none), `mono` (the shape without colour) and
`ascii` with `ascii_fg`. Every frame of a file has the same size, so a figure never moves what is around it.

## Rules of use

- Write the name **Loomi**, with a capital L, and say what it is: the harness at work. Never call it an assistant or an AI.
- Use the files as they are: do not recolour, outline, stretch, rotate (beyond its own error tilt) or put it on a busy picture.
  Give it room of at least a quarter of its width on every side.
- Show it small and in one place at a time: beside the status of the answer that runs, not on every message.
- Never show a state that did not happen: no Loomi "working" in a screenshot without the work, no messages made up for show.
- Motion uses transform and opacity only, stops when the window is hidden or the figure is out of view, and stops completely
  where the system or the settings ask for less motion. All figures share one clock (a cycle of 9.6 s), so many sessions at
  once cost no more than one.
