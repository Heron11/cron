#!/usr/bin/env python3
"""
Poll scheduled job scripts on a schedule.

Jobs live in the ``jobs/`` directory next to this file (override with ``--dir``).
Each job declares its own run interval in a line near the top of the file:

  # @cron: interval=6h
  # @cron: interval=3600
  # @cron: interval=2d

Units: s (seconds), m (minutes), h (hours), d (days). If omitted, the number is seconds.

This scheduler never polls more than once per hour (minimum 3600s between rounds).
Use --once for a single round (e.g. system crontab hourly: 0 * * * * ... --once).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

MIN_POLL_SECONDS = 3600  # hourly at most
STATE_NAME = ".cron_scheduler_state.json"
CRON_LINE = re.compile(
    r"^\s*#\s*@cron:\s*interval\s*=\s*(\d+)\s*([smhd])?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Job:
    path: Path
    interval_seconds: int


@dataclass
class JobOutcome:
    job: Job
    status: Literal["skipped", "dry_run", "ok", "failed", "due"]
    detail: str
    exit_code: int | None = None


def _parse_interval_unit(num: int, unit: str | None) -> int:
    if not unit:
        return num
    u = unit.lower()
    if u == "s":
        return num
    if u == "m":
        return num * 60
    if u == "h":
        return num * 3600
    if u == "d":
        return num * 86400
    raise ValueError(f"bad unit: {unit!r}")


def parse_job_from_script(path: Path, max_lines: int = 80) -> Job | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        print(f"cron_scheduler: skip {path}: {e}", file=sys.stderr)
        return None
    for line in text.splitlines()[:max_lines]:
        m = CRON_LINE.match(line)
        if not m:
            continue
        num_s, unit = m.group(1), m.group(2)
        try:
            sec = _parse_interval_unit(int(num_s), unit)
        except ValueError as e:
            print(f"cron_scheduler: bad interval in {path}: {e}", file=sys.stderr)
            return None
        if sec < 1:
            print(f"cron_scheduler: interval must be >= 1s in {path}", file=sys.stderr)
            return None
        return Job(path=path, interval_seconds=sec)
    return None


def load_state(path: Path) -> dict[str, float]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    out: dict[str, float] = {}
    for k, v in raw.items():
        if isinstance(k, str) and isinstance(v, (int, float)):
            out[k] = float(v)
    return out


def save_state(path: Path, state: dict[str, float]) -> None:
    """Atomically replace state file so a crash mid-write cannot corrupt JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, indent=2, sort_keys=True) + "\n"
    fd, tmp_path = tempfile.mkstemp(
        prefix=".cron_scheduler_state_",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def effective_poll_interval(requested: int) -> int:
    """Enforce at-most-hourly polling (minimum 3600s between rounds)."""
    return max(MIN_POLL_SECONDS, requested)


def interruptible_sleep(seconds: float, shutdown_event: threading.Event) -> None:
    """Sleep in small steps so SIGINT/SIGTERM can stop the wait early."""
    deadline = time.time() + seconds
    while True:
        if shutdown_event.is_set():
            return
        remaining = deadline - time.time()
        if remaining <= 0:
            return
        if shutdown_event.wait(timeout=min(1.0, remaining)):
            return


def install_signal_handlers(shutdown_event: threading.Event) -> None:
    """First signal: request graceful stop. Second: exit immediately."""

    def handler(signum: int, frame: object | None) -> None:
        if shutdown_event.is_set():
            sys.stderr.write("\ncron_scheduler: force exit\n")
            os._exit(130)
        shutdown_event.set()

    signal.signal(signal.SIGINT, handler)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handler)


def discover_jobs(jobs_dir: Path) -> list[Job]:
    jobs: list[Job] = []
    for p in sorted(jobs_dir.glob("*.py")):
        job = parse_job_from_script(p)
        if job is None:
            print(
                f"cron_scheduler: skip {p.name} (no '# @cron: interval=…' in first lines)",
                file=sys.stderr,
            )
            continue
        jobs.append(job)
    return jobs


def human_interval(sec: float) -> str:
    if sec >= 86400:
        return f"{sec / 86400:.1f}d"
    if sec >= 3600:
        return f"{sec / 3600:.1f}h"
    if sec >= 60:
        return f"{sec / 60:.0f}m"
    return f"{sec:.0f}s"


def human_poll(sec: int) -> str:
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h}h")
    if m or not parts:
        parts.append(f"{m}m")
    if s and not h:
        parts.append(f"{s}s")
    return " ".join(parts) if parts else "0s"


# --- Terminal UI (TTY + not NO_COLOR + not --no-ui) ---

_ANSI = {
    "reset": "\033[0m",
    "bold": "\033[1m",
    "dim": "\033[2m",
    "cyan": "\033[36m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "red": "\033[31m",
    "magenta": "\033[35m",
    "white": "\033[97m",
    "fg245": "\033[38;5;245m",
    "fg39": "\033[38;5;39m",
    "fg40": "\033[38;5;40m",
    "fg214": "\033[38;5;214m",
    "fg203": "\033[38;5;203m",
}


class TermUi:
    """Rich terminal output when stdout is a TTY."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        self._spin_i = 0
        self._frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def c(self, key: str, text: str) -> str:
        if not self.enabled:
            return text
        return f"{_ANSI.get(key, '')}{text}{_ANSI['reset']}"

    def clear_line(self) -> None:
        if self.enabled:
            sys.stdout.write("\r\033[2K")
            sys.stdout.flush()

    def spin_frame(self, label: str) -> None:
        if not self.enabled:
            return
        ch = self._frames[self._spin_i % len(self._frames)]
        self._spin_i += 1
        sys.stdout.write(
            f"\r{_ANSI['dim']}{ch}{_ANSI['reset']} {_ANSI['cyan']}{label}{_ANSI['reset']}"
        )
        sys.stdout.flush()

    def stop_spinner(self) -> None:
        self.clear_line()

    def banner(self) -> None:
        if not self.enabled:
            return
        w = 46
        top = "╭" + "─" * w + "╮"
        bot = "╰" + "─" * w + "╯"
        title = "CRON SCHEDULER"
        print()
        print(f"  {self.c('fg39', top)}")
        print(
            f"  {self.c('dim', '│')}  {self.c('bold', self.c('white', title))}"
            + " " * (w - 4 - len(title))
            + f"{self.c('dim', '│')}"
        )
        print(f"  {self.c('dim', '╰' + '─' * w + '╯')}")
        print()

    def dashboard(self, jobs: list[Job], poll_sec: int, jobs_dir: Path) -> None:
        if not self.enabled:
            print(
                f"cron_scheduler: {len(jobs)} job(s); poll every {poll_sec}s",
                file=sys.stderr,
            )
            return
        n = len(jobs)
        poll_h = human_poll(poll_sec)
        print(
            f"  {self.c('fg245', 'Jobs')}"
            f"  {self.c('bold', self.c('fg39', str(n)))}"
            f"  {self.c('dim', '·')}"
            f"  {self.c('fg245', 'Poll')}"
            f"  {self.c('bold', self.c('cyan', poll_h))}"
        )
        print(
            f"  {self.c('dim', str(jobs_dir))}"
        )
        print()
        for j in jobs:
            every = human_interval(j.interval_seconds)
            print(
                f"  {self.c('green', '●')} "
                f"{self.c('white', j.path.name)}"
            )
            print(
                f"     {self.c('dim', f'every {every}')}"
            )
        print()

    def tick_header(self, round_label: str) -> None:
        if not self.enabled:
            return
        print(f"  {self.c('magenta', '▸')} {self.c('bold', round_label)}")
        print(f"  {self.c('dim', '─' * 44)}")

    def outcome_line(self, o: JobOutcome) -> None:
        if not self.enabled:
            self._plain_outcome(o)
            return
        name = o.job.path.name
        if o.status == "skipped":
            sym = self.c("yellow", "◌")
            tag = self.c("yellow", "WAIT")
            rest = self.c("dim", o.detail)
        elif o.status == "dry_run":
            sym = self.c("fg214", "◇")
            tag = self.c("fg214", "DRY")
            rest = self.c("dim", o.detail)
        elif o.status == "ok":
            sym = self.c("fg40", "●")
            tag = self.c("fg40", "OK ")
            rest = self.c("dim", "finished · state updated")
        elif o.status == "due":
            sym = self.c("cyan", "◆")
            tag = self.c("cyan", "DUE")
            rest = self.c("dim", o.detail)
        elif o.status == "failed":
            sym = self.c("fg203", "✕")
            tag = self.c("fg203", "ERR")
            rest = self.c("dim", o.detail)
        else:
            sym = self.c("fg203", "?")
            tag = self.c("fg203", "???")
            rest = self.c("dim", o.detail)
        print(f"  {sym}  {self.c('bold', name)}  [{tag}]  {rest}")

    def _plain_outcome(self, o: JobOutcome) -> None:
        if o.status == "skipped":
            print(f"cron_scheduler: skip {o.job.path.name} ({o.detail})")
        elif o.status == "dry_run":
            print(f"cron_scheduler: dry-run {o.job.path.name} — {o.detail}")
        elif o.status == "ok":
            print(f"cron_scheduler: ok {o.job.path.name}")
        elif o.status == "due":
            print(f"cron_scheduler: due {o.job.path.name} — {o.detail}")
        elif o.status == "failed":
            print(
                f"cron_scheduler: {o.job.path.name} exited {o.exit_code}; {o.detail}",
                file=sys.stderr,
            )
        else:
            print(f"cron_scheduler: {o.job.path.name} {o.status} {o.detail}")

    def summary_ok(self, ran: int, skipped: int, failed: int) -> None:
        if not self.enabled:
            return
        parts = []
        if ran:
            parts.append(f"{self.c('fg40', str(ran))} ran")
        if skipped:
            parts.append(f"{self.c('yellow', str(skipped))} skipped")
        if failed:
            parts.append(f"{self.c('fg203', str(failed))} failed")
        line = f"  {self.c('dim', '─' * 44)}\n  "
        line += self.c("bold", self.c("fg39", "Summary")) + "  "
        line += " · ".join(parts) if parts else self.c("dim", "nothing to do")
        if failed == 0 and ran + skipped + failed > 0:
            line += f"\n  {self.c('fg40', '✓')} {self.c('dim', 'All executed jobs completed cleanly')}"
        print(line)
        print()

    def next_poll(self, poll_sec: int) -> None:
        if not self.enabled:
            return
        when = time.strftime("%H:%M:%S", time.localtime(time.time() + poll_sec))
        print(
            f"  {self.c('dim', '⏳')} "
            f"{self.c('fg245', 'Next poll in')} "
            f"{self.c('cyan', human_poll(poll_sec))}"
            f"{self.c('dim', f'  (~{when})')}"
        )
        print()

    def run_subprocess_spinner(
        self, argv: list[str], cwd: str, job_name: str
    ) -> subprocess.CompletedProcess[str]:
        """Run subprocess with a spinner; capture output to avoid garbling."""
        if not self.enabled:
            return subprocess.run(argv, cwd=cwd)

        proc: subprocess.Popen[str] | None = None
        done = threading.Event()
        stop_spin = threading.Event()

        def spin() -> None:
            label = f"Running {job_name}"
            while not stop_spin.is_set():
                self.spin_frame(label)
                time.sleep(0.07)

        t = threading.Thread(target=spin, daemon=True)
        t.start()
        try:
            proc = subprocess.Popen(
                argv,
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            assert proc.stdout is not None
            out, _ = proc.communicate()
            code = proc.wait()
        finally:
            stop_spin.set()
            t.join(timeout=1.0)
            self.stop_spinner()

        if out:
            for line in out.splitlines():
                print(f"  {self.c('dim', '│')} {line}")
        return subprocess.CompletedProcess(argv, code, stdout=out or "", stderr="")


def ui_enabled(args: argparse.Namespace) -> bool:
    if getattr(args, "no_ui", False):
        return False
    if os.environ.get("NO_COLOR"):
        return False
    return sys.stdout.isatty()


def run_tick(
    jobs: list[Job],
    state_path: Path,
    dry_run: bool,
    ui: TermUi,
    now: float | None = None,
    shutdown_event: threading.Event | None = None,
) -> list[JobOutcome]:
    t = now if now is not None else time.time()
    state = load_state(state_path)
    outcomes: list[JobOutcome] = []

    for job in jobs:
        if shutdown_event is not None and shutdown_event.is_set():
            outcomes.append(
                JobOutcome(
                    job,
                    "skipped",
                    "scheduler stopping — deferred to next poll",
                )
            )
            continue

        key = str(job.path.resolve())
        last = state.get(key, 0.0)
        due = (t - last) >= job.interval_seconds
        if not due:
            remaining = job.interval_seconds - (t - last)
            outcomes.append(
                JobOutcome(
                    job,
                    "skipped",
                    f"next in ~{human_interval(remaining)}",
                )
            )
            continue

        if dry_run:
            outcomes.append(
                JobOutcome(
                    job,
                    "dry_run",
                    f"{sys.executable} {job.path}",
                )
            )
            continue

        argv = [sys.executable, str(job.path)]
        if ui.enabled:
            cp = ui.run_subprocess_spinner(argv, cwd=str(job.path.parent), job_name=job.path.name)
        else:
            cp = subprocess.run(argv, cwd=str(job.path.parent))

        if cp.returncode == 0:
            state[key] = time.time()
            save_state(state_path, state)
            outcomes.append(JobOutcome(job, "ok", "", exit_code=0))
        else:
            outcomes.append(
                JobOutcome(
                    job,
                    "failed",
                    f"exit {cp.returncode} · last run not updated",
                    exit_code=cp.returncode,
                )
            )
    return outcomes


def preview_tick(
    jobs: list[Job],
    state_path: Path,
    now: float | None = None,
) -> list[JobOutcome]:
    """Read-only status for --watch (does not run jobs; background worker does)."""
    t = now if now is not None else time.time()
    state = load_state(state_path)
    outcomes: list[JobOutcome] = []
    for job in jobs:
        key = str(job.path.resolve())
        last = state.get(key, 0.0)
        due = (t - last) >= job.interval_seconds
        if not due:
            remaining = job.interval_seconds - (t - last)
            outcomes.append(
                JobOutcome(
                    job,
                    "skipped",
                    f"next in ~{human_interval(remaining)}",
                )
            )
        else:
            outcomes.append(
                JobOutcome(
                    job,
                    "due",
                    "background worker will run this when it polls",
                )
            )
    return outcomes


def run_watch_loop(
    script_dir: Path,
    state_path: Path,
    poll_sec: int,
    watch_interval: float,
) -> None:
    """Live dashboard that refreshes; pairs with a background cron_scheduler process."""
    if not sys.stdout.isatty():
        print("cron_scheduler: --watch needs an interactive terminal (TTY)", file=sys.stderr)
        sys.exit(1)
    ui = TermUi(True)
    try:
        while True:
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.flush()
            jobs = discover_jobs(script_dir)
            if not jobs:
                ui.banner()
                print(f"  {ui.c('yellow', '!')} {ui.c('dim', 'No jobs in')} {script_dir}")
                print(
                    f"\n  {ui.c('dim', f'↻ every {watch_interval:g}s · Ctrl+C to close')}\n"
                )
                time.sleep(watch_interval)
                continue
            outcomes = preview_tick(jobs, state_path)
            ui.banner()
            ui.dashboard(jobs, poll_sec, script_dir)
            ui.tick_header("Live view · background scheduler is running")
            for o in outcomes:
                ui.outcome_line(o)
            due_n = sum(1 for o in outcomes if o.status == "due")
            wait_n = sum(1 for o in outcomes if o.status == "skipped")
            print(
                f"  {ui.c('dim', '─' * 44)}\n"
                f"  {ui.c('fg39', '●')} {ui.c('dim', 'Due now:')} {ui.c('bold', str(due_n))}"
                f"  {ui.c('dim', '· waiting:')} {wait_n}"
                f"\n  {ui.c('dim', f'↻ refresh every {watch_interval:g}s · Ctrl+C closes this window (scheduler keeps running)')}\n"
            )
            time.sleep(watch_interval)
    except KeyboardInterrupt:
        print(f"\n  {TermUi(True).c('yellow', 'Watch closed. Background scheduler is still running.')}\n")
        sys.exit(0)


def main() -> None:
    here = Path(__file__).resolve().parent
    default_jobs = here / "jobs"

    ap = argparse.ArgumentParser(
        description="Run jobs/*.py when their @cron intervals are due; poll at most hourly."
    )
    ap.add_argument(
        "--dir",
        type=Path,
        default=default_jobs,
        help=f"Directory containing job scripts (default: {default_jobs})",
    )
    ap.add_argument(
        "--poll-interval",
        type=int,
        default=MIN_POLL_SECONDS,
        metavar="SEC",
        help=f"Seconds between scheduler rounds (minimum {MIN_POLL_SECONDS}; default: {MIN_POLL_SECONDS})",
    )
    ap.add_argument(
        "--once",
        action="store_true",
        help="Single poll round then exit (for system crontab)",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would run and update state as if jobs succeeded",
    )
    ap.add_argument(
        "--no-ui",
        action="store_true",
        help="Plain log output (for cron, pipes, or NO_COLOR)",
    )
    ap.add_argument(
        "--watch",
        action="store_true",
        help="Live dashboard (read-only); shows same UI as the worker. Pair with background start.",
    )
    ap.add_argument(
        "--watch-interval",
        type=float,
        default=5.0,
        metavar="SEC",
        help="Seconds between screen refreshes for --watch (default: 5)",
    )
    args = ap.parse_args()

    script_dir = args.dir.expanduser().resolve()
    if not script_dir.is_dir():
        print(f"cron_scheduler: not a directory: {script_dir}", file=sys.stderr)
        sys.exit(1)

    poll = effective_poll_interval(args.poll_interval)
    if args.poll_interval < MIN_POLL_SECONDS:
        print(
            f"cron_scheduler: poll interval raised from {args.poll_interval}s to {poll}s (hourly cap)",
            file=sys.stderr,
        )

    state_path = script_dir / STATE_NAME

    if args.watch:
        if args.once or args.dry_run or args.no_ui:
            print(
                "cron_scheduler: --watch cannot be combined with --once, --dry-run, or --no-ui",
                file=sys.stderr,
            )
            sys.exit(2)
        run_watch_loop(script_dir, state_path, poll, args.watch_interval)
        return
    ui = TermUi(ui_enabled(args))

    shutdown_event: threading.Event | None = None
    if not args.once:
        shutdown_event = threading.Event()
        install_signal_handlers(shutdown_event)

    # Loading: discover jobs with spinner (TTY only)
    jobs: list[Job] = []
    if ui.enabled:
        ui.banner()
        work_done = threading.Event()
        spin_stop = threading.Event()

        def worker() -> None:
            nonlocal jobs
            jobs = discover_jobs(script_dir)
            work_done.set()

        tw = threading.Thread(target=worker, daemon=True)
        tw.start()
        while not work_done.is_set():
            ui.spin_frame("Scanning jobs")
            time.sleep(0.07)
        tw.join()
        ui.stop_spinner()
    else:
        jobs = discover_jobs(script_dir)

    if not jobs:
        if ui.enabled:
            print(f"  {ui.c('yellow', '!')} {ui.c('dim', 'No runnable jobs in')} {script_dir}")
            print(
                f"     {ui.c('dim', 'Add # @cron: interval=… to .py files in --dir')}"
            )
        else:
            print(
                "cron_scheduler: no runnable jobs (add # @cron: interval=… to .py files in --dir)",
                file=sys.stderr,
            )
        sys.exit(0)

    if ui.enabled:
        ui.dashboard(jobs, poll, script_dir)

    if args.once:
        label = "Poll (once)"
    else:
        label = "Poll loop — Ctrl+C to stop"
    ui.tick_header(label)

    outcomes = run_tick(
        jobs,
        state_path,
        args.dry_run,
        ui,
        shutdown_event=shutdown_event,
    )
    for o in outcomes:
        ui.outcome_line(o)

    ran = sum(1 for o in outcomes if o.status in ("ok", "dry_run"))
    skipped = sum(1 for o in outcomes if o.status == "skipped")
    failed = sum(1 for o in outcomes if o.status == "failed")
    ui.summary_ok(ran, skipped, failed)

    if args.once:
        if failed:
            sys.exit(1)
        return

    assert shutdown_event is not None

    if shutdown_event.is_set():
        if ui.enabled:
            print(
                f"\n  {TermUi(True).c('yellow', 'Stopped gracefully — state kept for any jobs that finished.')}\n"
            )
        else:
            print(
                "cron_scheduler: stopped gracefully (state saved for completed jobs)",
                file=sys.stderr,
            )
        sys.exit(0)

    def poll_round() -> bool:
        """Return False if a job failed (scheduler should exit with error)."""
        outcomes = run_tick(
            jobs,
            state_path,
            args.dry_run,
            ui,
            shutdown_event=shutdown_event,
        )
        for o in outcomes:
            ui.outcome_line(o)
        ran = sum(1 for o in outcomes if o.status in ("ok", "dry_run"))
        skipped = sum(1 for o in outcomes if o.status == "skipped")
        failed = sum(1 for o in outcomes if o.status == "failed")
        ui.summary_ok(ran, skipped, failed)
        return failed == 0

    if not ui.enabled:
        print(
            f"cron_scheduler: poll every {poll}s; send SIGINT or SIGTERM to stop",
            file=sys.stderr,
        )
        while True:
            interruptible_sleep(poll, shutdown_event)
            if shutdown_event.is_set():
                print(
                    "cron_scheduler: stopped gracefully (state saved for completed jobs)",
                    file=sys.stderr,
                )
                sys.exit(0)
            if not poll_round():
                sys.exit(1)

    while True:
        ui.next_poll(poll)
        interruptible_sleep(poll, shutdown_event)
        if shutdown_event.is_set():
            print(
                f"\n  {TermUi(True).c('yellow', 'Stopped gracefully — state kept for completed jobs.')}\n"
            )
            sys.exit(0)
        ui.tick_header(f"Poll · {time.strftime('%Y-%m-%d %H:%M:%S')}")
        if not poll_round():
            sys.exit(1)


if __name__ == "__main__":
    main()
