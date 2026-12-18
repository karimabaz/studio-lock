# Contributing to Studio Lock

Thank you for helping. Bug reports, ideas and fixes are all welcome.

## Before you open a pull request

1. **Nothing to sign.** By opening a pull request, you agree that your contribution is licensed under the Apache License 2.0 (this project's license) and also under the MIT License, and that you have the right to contribute it (see [CLA.md](CLA.md)). If any part isn't your own work, say where it came from and its license. If we ask, a quick "I agree" reply on your pull request confirms it. Everyone who reports a bug or sends a fix is credited in the changelog.
2. **Keep it one file.** Studio Lock is a single file that uses only Python's standard library, Python 3.8 or newer. Please don't add packages.
3. **Run the tests:** `python -m unittest discover tests`. Add a test for anything you fix or add.
4. **Keep the promises:**
   - Nothing is sent off the computer, and there is no telemetry.
   - Studio Lock never stops a running job on its own. The memory guard and the person's urgent work may only pause one (it resumes by itself), only the person stops jobs (break the glass), and a program a finished job left behind is stopped only once it sits idle.
   - The person comes first: agent jobs run at lower priority, and no job starts if it would take what the person is promised (version 4's memory floor, or Studio Lock 3's reserve).
5. **Write plainly.** Short sentences and everyday words in messages, docs and comments. No em dashes or en dashes.

## Reporting a bug

Open an issue that says what you ran, what you expected and what happened, plus the output of `python studio_lock.py selftest`. Remove anything private first.
