# Cron

A small, open-source toolkit for running scheduled tasks against your projects—without having to remember every **cron** detail every time.

This README explains **what cron is**, **how crontab entries work**, and **how this repository fits in** so you can wire jobs up with confidence.

**Adding job scripts (format, `@cron` line, exit codes, compatibility):** see **[`JOBS.md`](JOBS.md)** — written for humans and **AI agents** that generate or edit `jobs/*.py` files.

---

## What is cron?

**Cron** is a time-based job scheduler built into Unix-like systems (Linux, macOS, BSD). You give it a **schedule** (when) and a **command** (what). The system runs that command in the background at the times you specify.

Typical uses:

- Running backups, sync, or builds on a fixed cadence  
- Calling a script that triggers CI, agents, or notifications  
- Housekeeping: log rotation, cache cleanup, health checks  

Cron does not replace a process manager (systemd, launchd, PM2). It **starts** a command at scheduled times; if the command exits, cron does not restart it unless the next scheduled time arrives.

---

## Crontab: where schedules live

Your personal schedule is stored in a **crontab** (cron table). Each line is one job.

```text
* * * * * command
│ │ │ │ │
│ │ │ │ └─── day of week (0–7, Sunday = 0 or 7)
│ │ │ └───── month (1–12)
│ │ └─────── day of month (1–31)
│ └───────── hour (0–23)
└─────────── minute (0–59)
```

**Examples**

| Expression | Meaning |
|------------|---------|
| `0 * * * *` | At minute 0 of every hour |
| `0 9 * * 1-5` | Weekdays at 09:00 |
| `*/15 * * * *` | Every 15 minutes |
| `0 0 1 * *` | Midnight on the first day of each month |

To edit your crontab:

```bash
crontab -e
```

List what is installed:

```bash
crontab -l
```

**Tips**

- Use **absolute paths** to the interpreter and script (`/usr/bin/python3`, `/home/you/projects/Cron/cron_scheduler.py`) so cron finds them regardless of `PATH`.  
- Cron’s environment is minimal: set env vars inside the crontab line or in a wrapper script if needed.  
- Redirect output to a log file if you need to debug: `>> /path/to/cron.log 2>&1`  

On **macOS**, cron still works, but some users prefer **launchd** plist files for GUI-friendly scheduling; crontab remains a valid choice for command-line workflows.

---

## What this project provides

This repository is a **pattern** you can copy:

1. **`cron_scheduler.py`** — Polls a **`jobs/`** directory on a fixed cadence (by default at most **once per hour**), reads each job’s interval from a line in the script, tracks last success in a small state file, and runs due jobs.  
2. **`jobs/*.py`** — One script per task. Each file declares how often it should run, for example:

   ```python
   # @cron: interval=3h
   ```

3. You can still call **`cron_scheduler.py --once`** from **system cron** every hour; the scheduler decides which jobs are actually due.

That way you manage **many tasks** in one place, with per-job intervals, without writing a separate crontab line for every script.

---

## Do I need to keep a terminal open?

It depends how you run the scheduler:

| Approach | Terminal window | Typical use |
|----------|-----------------|-------------|
| **`python3 cron_scheduler.py`** (loop mode) | **Yes** — the process must keep running. Close the window or kill the process and polling stops. | Local dev, watching the UI |
| **`python3 cron_scheduler.py --once`** on a timer (e.g. system **cron**) | **No** — each run is short; the OS starts the script when needed. | Servers, laptops, “wake up hourly” |

Use **loop mode** for a long-lived process that checks jobs on the built-in poll interval. Use **`--once` + cron** if you prefer the OS to wake the scheduler periodically (for example every hour). For an always-on background service, wire the loop into whatever process manager you use (systemd, supervisord, etc.).

### Background mode (close the terminal, keep polling)

A Python script **cannot** restart itself after you kill it or after reboot—something outside the process has to start it again. This repo includes a small **shell wrapper** so you can:

1. **Detach from the terminal** (`nohup`) — closing the window does **not** stop the scheduler.
2. **Restart automatically** if `cron_scheduler.py` exits (crash, error) — the wrapper waits 15 seconds and starts it again.

From the repo root:

```bash
chmod +x scripts/start-background.sh scripts/stop-background.sh scripts/scheduler-daemon.sh
./scripts/start-background.sh
```

- **Log:** `.cron/scheduler.log` (gitignored)  
- **Stop:** `./scripts/stop-background.sh` (if a stray `python` remains: `pkill -f cron_scheduler.py`)  
- **Live UI:** On **macOS**, `start-background.sh` opens a **new Terminal** running `cron_scheduler.py --watch` — the same banner, colors, and job list as the main scheduler, refreshing every few seconds (read-only; the background worker still runs jobs). Set **`CRON_OPEN_WATCH=0`** to skip opening that window.

**Limits:** This does **not** survive **logout** or **reboot** unless you also register a login item or OS-level service. For “start at boot and always restart,” use your platform’s service manager (systemd, Windows Task Scheduler, macOS LaunchAgent, etc.) to run `scripts/start-background.sh` or `python3 cron_scheduler.py`.

### Rich UI (colors, banner, spinners)

The Python scheduler only enables the **fancy terminal UI** when **stdout is a TTY** (an interactive terminal). Background mode uses `nohup` and writes to a **log file**, so there is no TTY — you get plain text in `.cron/scheduler.log`.

To give users the **same experience as `python3 cron_scheduler.py`** in a real window:

```bash
bash scripts/start-ui.sh
```

On **macOS**, this opens **Terminal.app** with a proper TTY so the full UI works. On **Linux**, it prints the command to run (or runs it in the current terminal if it is interactive).

Use **background** for “close the window and keep polling”; use **start-ui** (or foreground `python3 cron_scheduler.py`) when you want the polished display.

**Watch-only dashboard** (no scheduler process): `bash scripts/open-watch-ui.sh` — same look as `--watch`, opens a new Terminal on macOS. If you add shell helpers, `cronview` can point at this script.

---

## State file and graceful shutdown

- **Where:** `jobs/.cron_scheduler_state.json` (next to your job scripts). It stores **one timestamp per job**: the last time that job **exited successfully** (exit code `0`).
- **Why:** On each poll, the scheduler compares “now” to that timestamp so a job only runs again after its `# @cron: interval=…` has elapsed. **Restarting the computer or the scheduler does not reset those times** as long as the file is still on disk.
- **Writes:** The file is updated with an **atomic replace** so a crash or power loss during a write should not corrupt it.
- **Shutdown:** **SIGINT** (Ctrl+C) or **SIGTERM** stops the scheduler gracefully: the current sleep between polls is interrupted, **and** any job that has not started yet in this round is skipped until the next poll. Jobs already finished **this round** have already saved their timestamps.  
  If a job is **killed mid-run** (or the machine loses power), that job’s last run time is **not** advanced, so it may run again on the next poll—safer than marking a failed job as “done.”

---

## Quick start

1. Clone or copy this repo.  
2. Add a Python file under `jobs/` with a `# @cron: interval=…` line (`6h`, `30m`, `3600`, `2d`, etc.).  
3. Run the scheduler:

   ```bash
   python3 cron_scheduler.py --once --no-ui
   ```

   Use `--no-ui` when output is not a terminal (e.g. cron logs). In an interactive terminal you can omit it for a richer display.

4. Optional: register an hourly system cron entry that runs `--once` from your project directory.

---

## Environment and trust

Jobs you schedule can run arbitrary code. Only schedule scripts you trust, use dedicated service accounts where possible, and review third-party tasks before enabling them.

---

## License

Add a `LICENSE` file when you publish; pick one that matches your goals (e.g. MIT, Apache-2.0). This README stays permissive and documentation-focused so newcomers can adopt the pattern quickly.
