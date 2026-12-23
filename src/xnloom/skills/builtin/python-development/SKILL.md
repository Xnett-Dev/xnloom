---
name: python-development
description: "Write and fix Python code and packages: typing, errors, tests with pytest, environments and dependencies."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Python
  permissions: "read, edit, run"
  triggers: ["python", "pytest", "pip", "virtualenv", "venv", "traceback", "pyproject", "django", "fastapi"]
---
# Python

- Use the project's environment (`.venv`, uv, poetry) and its supported version (`requires-python`). Never install into the system's Python.
- Read a traceback from the bottom: the last line says what, the last frame in the project's own code says where.
- Prefer the standard library: `pathlib`, `dataclasses`, `itertools`, `subprocess.run([...], check=True, timeout=...)` with a list, never `shell=True`
  with text from outside.
- Catch the narrowest exception, where something sensible can be done about it. `except Exception: pass` hides the next bug.
- Typical traps: mutable default arguments, closures over a loop variable, changing a list while walking it, naive datetimes, `is` for values,
  a blocking call inside `async def`.
- Open files with `encoding="utf-8"` and a `with` block. Write important files to a temporary name and `os.replace` them.
- Tests: one behaviour each, plain `assert`, `tmp_path` and `monkeypatch` over mocks of your own code. Run one with `pytest path::name -q`.
- Slow? Measure with `python -m cProfile -s cumtime` before you change anything.
