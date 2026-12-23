# Contributing

Version 0.1.0a6 is an alpha candidate. Contributions remain closed pending a maintainer announcement.

Once contributions open, follow these steps.

- Read [Development](docs/development.md) for the layout, and [Architecture](docs/architecture.md) for how the parts fit.
- Every change comes with tests, and `packaging/test.sh` passes. A change to the harness also runs `evals/run.py` before and after
  against a local model, and says what `evals/compare.py` found.
- Clients use only the [Harness Protocol](docs/protocol.md). A change to it keeps older clients working within version 1.
- Write for the person who uses it: say what happens, plainly, in the interface and in errors.
- No telemetry, no calls to services the user did not choose, no secrets in logs, tests or examples.
- Contributions are made under the project's licence, Apache-2.0 (its section 5); no separate agreement is needed.
