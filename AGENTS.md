# xnloom agent rules

xnloom is a stand-alone product of Xnett: it must build, test and run without any other system of the maintainer's. Read
`docs/development.md` (layout and commands), `docs/architecture.md` and `CONTRIBUTING.md` before changing it.

- Tests: `.venv/bin/ruff check src tests && .venv/bin/python -m pytest -q`; the interface `cd ui && npm run build && npx playwright
  test` and `ui/webkit.sh`; everything without a display `packaging/test.sh`. Run what your change touches, all of it before a
  release. No test needs a key or a model; never make one that does.
- A change to how the harness works with a model is measured with `evals/run.py` before and after (docs/releasing.md); never
  claim it is better without that.
- Clients speak only the Harness Protocol (`docs/protocol.md`); version 1 stays compatible.
- Users read what you write: interface, errors and documentation in plain English. Update `docs/` and `CHANGELOG.md` with every
  change a user notices. Never describe a feature before it works.
- Nothing private, anywhere (code, tests, fixtures, screenshots, commit messages): no host names, addresses of private networks,
  user names, keys, tokens, real conversations or personal data. Use documentation addresses (`203.0.113.7`, `build-box`).
- Built-in skills come from the xnloom skills repository (`packaging/sync-skills.sh`), built-in model profiles from xnloom model
  profiles (`packaging/sync-profiles.sh`). Change them there, not here.
- Commit as `Xnett <45281117+r0lfi@users.noreply.github.com>`, one purpose per commit, on a `feature/` or `fix/` branch. No
  `Co-Authored-By` trailers and no model names. Pushing, tags, releases and any change of a repository's visibility are the
  maintainer's decision.
