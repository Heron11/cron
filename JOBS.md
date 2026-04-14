# Job scripts — format and scheduler compatibility

This document is for **humans and AI agents** that add or edit scheduled jobs. If you follow these rules, `cron_scheduler.py` will **discover**, **schedule**, and **record** your job correctly.

---

## 1. Where jobs live

| Rule | Detail |
|------|--------|
| **Directory** | Files must live under the scheduler’s jobs directory (default: **`jobs/`** next to `cron_scheduler.py`, overridable with `--dir`). |
| **File type** | Only **`*.py`** files are scanned. Other extensions are ignored. |
| **One job per file** | Each file is one schedulable unit. Do not put multiple unrelated tasks in one file unless you intend one schedule for all of them. |

---

## 2. Mandatory schedule line (`@cron`)

The scheduler does **not** read docstrings or JSON for intervals. It only recognizes a **single-line comment** that matches a **strict** pattern.

### Exact format

Put the **`# @cron:`** schedule line in the **first 80 lines** of the file (lines after that are **not** scanned). If you include more than one matching line, the **first valid** one wins — see below.

**Pattern (informal):**

```text
# @cron: interval=<number><optional unit>
```

**Formal rules** (see `CRON_LINE` in `cron_scheduler.py`):

- Optional leading whitespace, then **`#`**, optional spaces, then **`@cron:`**.
- Then **`interval`** (letters are **case-insensitive** because the whole pattern uses `re.IGNORECASE` — e.g. `INTERVAL=` is valid).
- Then **`=`** with optional spaces around it.
- Then a **non-negative integer** (`\d+`). **`0` is rejected**; the job interval must be **≥ 1 second** after unit conversion.
- Then **optional** whitespace and an optional unit: **`s`**, **`m`**, **`h`**, or **`d`** (unit letter is case-insensitive).
- If you **omit** the unit, the number is interpreted as **seconds**.
- **No** decimal point (only digits).
- The line must be a **normal single-line comment**. Do **not** put the schedule inside a multi-line `"""` string only — it must appear as a `# ...` line the parser can read.

### Valid examples

```python
# @cron: interval=3600
# @cron: interval=1h
# @cron: interval=15m
# @cron: interval=7d
# @cron: interval=3H
```

### Invalid examples (will **not** be picked up)

```python
# Missing @cron / wrong key
# schedule: every=1h

# Wrong syntax (spaces inside token, wrong key name)
# @cron: every 1h
# cron: interval=1h          # missing @ before cron

# Multi-line only — schedule not on a # line
"""
@cron: interval=1h
"""

# Too late in file (line 81+)
# @cron: interval=1h
```

If no valid line is found in the first 80 lines, the file is **skipped** (not treated as a job).

**Multiple `# @cron:` lines:** The parser scans **top to bottom** and returns the **first** line that **both** matches the regex **and** parses to a valid interval (≥ 1s). If the **first** regex match has an **invalid** value (e.g. fails unit parsing, or interval is **0** or negative after conversion), the implementation **aborts that file** and does **not** try a later line — fix or remove the bad line.

---

## 3. Interval semantics

| Unit | Meaning |
|------|---------|
| **`s`** | Seconds |
| **`m`** | Minutes |
| **`h`** | Hours |
| **`d`** | Days |
| *(none)* | Number is **seconds** |

**Minimum interval:** `1` second (larger values are typical in practice).

**Scheduler poll frequency:** Between poll rounds, the scheduler sleeps for **`effective_poll_interval(requested)`**, which is **`max(3600, requested)`** seconds (`MIN_POLL_SECONDS` is **3600** in code). The CLI default **`--poll-interval`** is **3600**, so the default sleep is **one hour**. You can raise **`--poll-interval`** above 3600 (e.g. 7200) to poll less often; you **cannot** set it below 3600 — it is clamped up to **3600**.

That means:

- A job with **`interval=30m`** is valid, but **due** checks only happen when the next poll runs (by default **no more than once per hour**).
- Very short job intervals (e.g. **1m**) are still **valid** syntax, but runs will only be considered **as often as polls occur** (and only when `(now - last_success) >= interval`).

Agents should prefer **clear** intervals (`1h`, `6h`, `1d`) and align expectations with default **hourly** polling unless the project passes a larger **`--poll-interval`** or changes the code.

---

## 4. How the job is executed

| Aspect | Behavior |
|--------|----------|
| **Command** | **`sys.executable`** (the interpreter running `cron_scheduler.py`) with **absolute path** to the job file as the argument — not a hardcoded `python3` string. In practice this is often `python3` or a venv Python. |
| **Working directory** | **`job.path.parent`** (the directory containing the script, e.g. `jobs/`), **not** the repo root. If your script assumes cwd is repo root, **`cd` inside the script** or use **`pathlib`** from `__file__`. |
| **Order** | In each poll, **due** jobs are run **one after another** in sorted filename order (see `discover_jobs` + loop in `run_tick`). The next job in the same tick does not start until the previous subprocess **exits**. |
| **Success** | Exit code **`0`**. The scheduler then **sets** that job’s key in the state dict to **`time.time()`** and writes the file atomically. |
| **Failure** | Any **non-zero** exit code: **state is not** updated for that job. |

Agents should ensure scripts **exit 0** on success and **non-zero** on failure.

**Scheduler `--dry-run`:** When the **scheduler** is started with **`--dry-run`**, it does **not** execute job subprocesses and does **not** update the state file. This does not change how you author `jobs/*.py` files.

---

## 5. State and idempotency

- State file path: **`<jobs_dir>/.cron_scheduler_state.json`** where **`jobs_dir`** is the `--dir` argument (default **`jobs/`** next to `cron_scheduler.py`). The filename is the constant **`STATE_NAME`** in code (not configurable via CLI).
- Keys are **`str(job.path.resolve())`** (absolute paths); values are **float** timestamps (seconds since epoch) updated only after **exit code 0**.
- **Single scheduler process:** Jobs in one tick run **sequentially**, so one long job **delays** the next job in the same round; it does **not** run two jobs in parallel. **Overlapping runs** of the **same** job can still happen if **multiple** scheduler processes are running (e.g. duplicate daemons); use **one** worker or external locking if that is a problem.

---

## 6. Compatibility checklist (for agents)

Use this before opening a PR or generating a job file:

- [ ] File is **`jobs/<name>.py`** (or under the configured `--dir`).
- [ ] **One** intended `# @cron: interval=…` line in the **first 80 lines** (or ensure the **first** regex match is the one you want).
- [ ] Interval uses **digits only** + optional **`s`/`m`/`h`/`d`**; value **≥ 1** second after conversion. **No** earlier line that matches the regex but fails validation (or the **whole file** is skipped).
- [ ] Script runs under the scheduler’s **`sys.executable`** and exits **`0`** on success.
- [ ] Script does **not** assume cwd is the repo root unless it changes directory or uses paths relative to `__file__`.

---

## 7. Relationship to system `crontab`

This project’s **`@cron`** line is **only** for **`cron_scheduler.py`**. It is **not** the same syntax as Linux/macOS **`crontab`** five-field schedules. System cron, if used, should typically invoke **`cron_scheduler.py --once`** on a timer; per-job timing still comes from **`@cron`** inside each `jobs/*.py` file.

---

## 8. Quick reference

```python
#!/usr/bin/env python3
"""Example job — replace body with real work."""
# @cron: interval=6h

def main() -> None:
    # ... work ...
    raise SystemExit(0)

if __name__ == "__main__":
    main()
```

Place the **`# @cron:`** line early (e.g. right after the module docstring) so it is never pushed below line 80 by large headers.
