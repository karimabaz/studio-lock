# Contributing to Studio Lock

Thank you for helping. Bug reports, ideas and fixes are all welcome.

## Before you open a pull request

1. **Agree to the contributor agreement.** Read [CLA.md](CLA.md), then post this comment on your pull request:

   > I have read the Studio Lock Contributor Agreement (CLA.md, version 1.0) and I agree to it.

   You only need to do this once, and nothing can be merged without it.
2. **Keep it one file.** Studio Lock is a single file that uses only Python's standard library, Python 3.8 or newer. Please don't add packages.
3. **Run the tests:** `python -m unittest discover tests`. Add a test for anything you fix or add.
4. **Keep the promises:**
   - Nothing is sent off the computer, and there is no telemetry.
   - A running job is never stopped.
   - The person's kept share of the computer is never used.
5. **Write plainly.** Short sentences and everyday words in messages, docs and comments. No em dashes or en dashes.

## Reporting a bug

Open an issue that says what you ran, what you expected and what happened, plus the output of `python studio_lock.py selftest`. Remove anything private first.
