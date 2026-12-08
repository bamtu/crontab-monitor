"""crontab-monitor core: read, parse, explain and toggle crontab entries.

Pure standard library, no Hermes imports, so it can be loaded from both the
agent half (``__init__.py``) and the backend half (``dashboard/plugin_api.py``)
and unit-tested on its own.

The only write is ``set_job_enabled``: it comments or uncomments one line of
the gateway user's own crontab, after checking the line is unchanged and
saving a backup. System crontabs (/etc/crontab, /etc/cron.d) are read-only.
"""

from __future__ import annotations

import glob
import os
import re
import shlex
import subprocess
import time as _time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

try:  # Python 3.9+
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore

# ---------------------------------------------------------------------------
# Field definitions
# ---------------------------------------------------------------------------

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DOWS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
MONTH_NAMES = {n.lower(): i for i, n in enumerate(MONTHS, start=1)}
DOW_NAMES = {n.lower(): i for i, n in enumerate(DOWS)}

# name, min, max, names
FIELDS = [
    ("minute", 0, 59, {}),
    ("hour", 0, 23, {}),
    ("day of month", 1, 31, {}),
    ("month", 1, 12, MONTH_NAMES),
    ("day of week", 0, 7, DOW_NAMES),  # 0 and 7 are both Sunday
]

MACROS = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

ENV_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")


class CronParseError(ValueError):
    pass


class CrontabWriteError(RuntimeError):
    pass


@dataclass
class CronField:
    name: str
    raw: str
    values: list[int]
    is_star: bool          # literally "*" (or "*/1")
    step: Optional[int]    # "*/n" form → n, else None


@dataclass
class CronJob:
    line_no: int
    raw: str
    schedule: str                    # "*/5 * * * *" or "@reboot"
    command: str
    user: Optional[str] = None       # system crontabs only
    source: str = "user"             # "user" or a file path
    enabled: bool = True             # False → commented-out job
    toggleable: bool = False         # True for jobs in the user's own crontab
    label: Optional[str] = None      # comment line right above the job
    schedule_text: str = ""          # plain-English schedule
    command_text: str = ""           # one-line summary of the command
    command_steps: list[str] = field(default_factory=list)
    stdin: Optional[str] = None      # text after an unescaped %
    next_runs: list[str] = field(default_factory=list)
    week_runs: list[list[int]] = field(default_factory=list)  # 7 days from today, minutes since 00:00
    warnings: list[str] = field(default_factory=list)
    error: Optional[str] = None      # parse error
    status: str = "unknown"          # "ok" | "failed" | "unknown"
    failure: Optional[str] = None    # why status is "failed"
    last_run: Optional[str] = None   # from the cron log
    runs_seen: int = 0               # CMD lines seen in the cron log window
    failures_seen: int = 0           # failed runs seen in the cron log window

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Schedule parsing
# ---------------------------------------------------------------------------

def _to_int(token: str, names: dict[str, int], fname: str) -> int:
    t = token.lower()
    if t in names:
        return names[t]
    if not t.isdigit():
        raise CronParseError(f"{fname}: '{token}' is not a valid value")
    return int(t)


def parse_field(raw: str, index: int) -> CronField:
    fname, lo, hi, names = FIELDS[index]
    values: set[int] = set()
    is_star = raw in ("*", "*/1")
    step_of_star: Optional[int] = None
    for part in raw.split(","):
        if not part:
            raise CronParseError(f"{fname}: empty item in '{raw}'")
        step = 1
        if "/" in part:
            base, step_s = part.split("/", 1)
            if not step_s.isdigit() or int(step_s) == 0:
                raise CronParseError(f"{fname}: invalid step '/{step_s}'")
            step = int(step_s)
        else:
            base = part
        if base == "*":
            start, end = lo, (6 if index == 4 else hi)
            if "/" in part and raw == part:
                step_of_star = step
        elif "-" in base:
            a, b = base.split("-", 1)
            start, end = _to_int(a, names, fname), _to_int(b, names, fname)
        else:
            start = _to_int(base, names, fname)
            end = hi if "/" in part else start  # "5/10" == "5-max/10"
        if not (lo <= start <= hi and lo <= end <= hi):
            raise CronParseError(f"{fname}: '{part}' is out of range ({lo}-{hi})")
        if start > end:
            raise CronParseError(f"{fname}: range '{part}' starts after it ends")
        values.update(range(start, end + 1, step))
    if index == 4 and 7 in values:
        values.discard(7)
        values.add(0)
    return CronField(fname, raw, sorted(values), is_star, step_of_star)


def parse_schedule(expr: str) -> list[CronField]:
    expr = expr.strip()
    expr = MACROS.get(expr.lower(), expr)
    parts = expr.split()
    if len(parts) != 5:
        raise CronParseError(f"expected 5 time fields, got {len(parts)}: '{expr}'")
    return [parse_field(p, i) for i, p in enumerate(parts)]


# ---------------------------------------------------------------------------
# Plain-English description of a schedule
# ---------------------------------------------------------------------------

def _ranges(values: list[int]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for v in values:
        if out and v == out[-1][1] + 1:
            out[-1] = (out[-1][0], v)
        else:
            out.append((v, v))
    return out


def _join(values: list[int], fmt=str) -> str:
    parts = []
    for a, b in _ranges(values):
        if a == b:
            parts.append(fmt(a))
        elif b == a + 1:
            parts.append(f"{fmt(a)}, {fmt(b)}")
        else:
            parts.append(f"{fmt(a)}–{fmt(b)}")
    return ", ".join(parts)


def _hours(values: list[int]) -> str:
    """'during 09:00–18:59' style text for an hour set."""
    rs = _ranges(values)
    if len(rs) == 1:
        a, b = rs[0]
        return f"from {a:02d}:00 to {b:02d}:59"
    return "during hours " + _join(values, fmt=lambda x: f"{x:02d}")


def _describe_days(dom: CronField, month: CronField, dow: CronField) -> str:
    """Suffix like ' on weekdays (Mon–Fri)'; '' means every day."""
    month_txt = "" if month.is_star else f" in {_join(month.values, fmt=lambda m: MONTHS[m - 1])}"

    def dow_txt() -> str:
        v = dow.values
        if v == [1, 2, 3, 4, 5]:
            return "on weekdays (Mon–Fri)"
        if v == [0, 6]:
            return "on weekends (Sat, Sun)"
        return "on " + ", ".join(DOWS[i] for i in v)

    def dom_txt() -> str:
        if dom.step:
            return f"every {dom.step} days of the month (from day {dom.values[0]})"
        n = len(dom.values)
        return f"on day{'s' if n > 1 else ''} {_join(dom.values)} of the month"

    if dom.is_star and dow.is_star:
        return month_txt
    if dom.is_star:
        return f" {dow_txt()}{month_txt}"
    if dow.is_star:
        return f" {dom_txt()}{month_txt}"
    # Both restricted: cron fires when EITHER matches.
    return f" {dom_txt()} or {dow_txt()}{month_txt}"


def _describe_time(minute: CronField, hour: CronField) -> tuple[str, bool]:
    """(text, is_clock_time)."""
    m, h = minute, hour
    mm = lambda x: f":{x:02d}"  # noqa: E731
    if m.is_star and h.is_star:
        return "Every minute", False
    if m.is_star:
        return f"Every minute {_hours(h.values)}", False
    if m.step:
        start = f" (starting at :{m.values[0]:02d})" if m.values[0] else ""
        base = f"Every {m.step} minutes{start}"
        return (base if h.is_star else f"{base} {_hours(h.values)}"), False
    if h.is_star:
        return f"Every hour at {_join(m.values, fmt=mm)}", False
    if h.step:
        hrs = ", ".join(f"{x:02d}" for x in h.values)
        return f"Every {h.step} hours at {_join(m.values, fmt=mm)} ({hrs}h)", False
    times = [f"{hh:02d}:{mi:02d}" for hh in h.values for mi in m.values]
    if len(times) <= 6:
        return "At " + ", ".join(times), True
    return f"Every hour at {_join(m.values, fmt=mm)} {_hours(h.values)}", False


def describe_schedule(expr: str) -> str:
    if expr.strip().lower() == "@reboot":
        return "Once at system boot (when cron starts)"
    minute, hour, dom, month, dow = parse_schedule(expr)
    time, clock = _describe_time(minute, hour)
    days = _describe_days(dom, month, dow)
    if not days and clock:
        days = " every day"
    return f"{time}{days}"


# ---------------------------------------------------------------------------
# Run times
# ---------------------------------------------------------------------------

def _now(now: Optional[datetime], tz: Optional[str]) -> datetime:
    if now is not None:
        return now
    if tz and ZoneInfo:
        try:
            return datetime.now(ZoneInfo(tz))
        except Exception:
            pass
    return datetime.now().astimezone()


def _matches_day(d: datetime, dom: CronField, dow: CronField) -> bool:
    dom_ok = d.day in dom.values
    cron_dow = (d.weekday() + 1) % 7  # python Mon=0 → cron Mon=1, Sun=0
    dow_ok = cron_dow in dow.values
    if dom.is_star or dow.is_star:   # vixie cron: OR only when both restricted
        return dom_ok and dow_ok
    return dom_ok or dow_ok


def next_runs(expr: str, count: int = 5, now: Optional[datetime] = None,
              tz: Optional[str] = None) -> list[datetime]:
    if expr.strip().lower() == "@reboot":
        return []
    minute, hour, dom, month, dow = parse_schedule(expr)
    t = _now(now, tz).replace(second=0, microsecond=0) + timedelta(minutes=1)
    out: list[datetime] = []
    guard = 0
    while len(out) < count and guard < 200_000:
        guard += 1
        if t.month not in month.values:
            y, mo = (t.year + 1, 1) if t.month == 12 else (t.year, t.month + 1)
            t = t.replace(year=y, month=mo, day=1, hour=0, minute=0)
            continue
        if not _matches_day(t, dom, dow):
            t = (t + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if t.hour not in hour.values:
            t = (t + timedelta(hours=1)).replace(minute=0)
            continue
        if t.minute not in minute.values:
            t = t + timedelta(minutes=1)
            continue
        out.append(t)
        t = t + timedelta(minutes=1)
    return out


def runs_on_day(expr: str, day: datetime) -> list[int]:
    """Minutes since midnight at which *expr* fires on *day*'s date."""
    if expr.strip().lower() == "@reboot":
        return []
    minute, hour, dom, month, dow = parse_schedule(expr)
    if day.month not in month.values or not _matches_day(day, dom, dow):
        return []
    return [h * 60 + m for h in hour.values for m in minute.values]


def week_runs(expr: str, now: Optional[datetime] = None, tz: Optional[str] = None) -> list[list[int]]:
    """Run minutes for each of the 7 days starting today (index 0 = today)."""
    start = _now(now, tz).replace(hour=12, minute=0, second=0, microsecond=0)
    return [runs_on_day(expr, start + timedelta(days=i)) for i in range(7)]


def week_days(now: Optional[datetime] = None) -> list[dict[str, str]]:
    start = _now(now, None)
    out = []
    for i in range(7):
        d = start + timedelta(days=i)
        out.append({"date": d.strftime("%Y-%m-%d"), "dow": DOWS[(d.weekday() + 1) % 7],
                    "label": "Today" if i == 0 else f"{DOWS[(d.weekday() + 1) % 7]} {d.month}/{d.day}"})
    return out


# ---------------------------------------------------------------------------
# Command explanation
# ---------------------------------------------------------------------------

_KNOWN = {
    "curl": "HTTP request", "wget": "HTTP request / download",
    "rsync": "Sync files (rsync)", "cp": "Copy files", "mv": "Move files", "rm": "Remove files",
    "tar": "Archive files (tar)", "gzip": "Compress (gzip)", "zip": "Compress (zip)",
    "find": "Find files", "mysqldump": "Back up MySQL database", "pg_dump": "Back up PostgreSQL database",
    "pg_dumpall": "Back up all PostgreSQL databases", "mongodump": "Back up MongoDB",
    "docker": "Docker", "docker-compose": "Docker Compose", "kubectl": "Kubernetes",
    "systemctl": "Control systemd service", "service": "Control service",
    "certbot": "Renew TLS certificates (certbot)", "logrotate": "Rotate logs (logrotate)",
    "run-parts": "Run every script in a directory", "git": "Git",
    "apt": "Package manager (apt)", "apt-get": "Package manager (apt)", "yum": "Package manager (yum)",
    "npm": "npm", "make": "Run make", "echo": "Print text", "touch": "Touch file",
    "hermes": "Hermes", "aws": "AWS CLI", "gsutil": "Google Cloud Storage", "reboot": "Reboot",
    "shutdown": "Shut down", "sync": "Flush disk buffers", "ntpdate": "Sync clock",
}
_INTERPRETERS = {"python": "Python script", "node": "Node.js script", "php": "PHP script",
                 "ruby": "Ruby script", "perl": "Perl script", "bash": "shell script",
                 "sh": "shell script", "zsh": "shell script"}
_SUBCOMMAND = ("docker", "docker-compose", "systemctl", "service", "git", "kubectl", "npm", "hermes", "aws")

_WRAPPERS = {
    "flock": "no overlapping runs (flock)", "timeout": "time limit (timeout)",
    "nice": "low CPU priority (nice)", "ionice": "low I/O priority (ionice)",
    "sudo": "as root (sudo)", "nohup": "nohup", "env": None, "exec": None,
    "chronic": "output only on failure (chronic)", "cronic": "output only on failure (cronic)",
}


def split_percent(cmd: str) -> tuple[str, Optional[str]]:
    """cron turns the first unescaped % into newline: text after it is stdin."""
    out, i = [], 0
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and i + 1 < len(cmd) and cmd[i + 1] == "%":
            out.append("%")
            i += 2
            continue
        if c == "%":
            return "".join(out), cmd[i + 1:].replace("%", "\n")
        out.append(c)
        i += 1
    return "".join(out), None


def _tokens(segment: str) -> list[str]:
    try:
        return shlex.split(segment, posix=True)
    except ValueError:
        return segment.split()


def _strip_wrappers(toks: list[str]) -> tuple[list[str], list[str]]:
    """Drop leading VAR=x assignments and wrappers (flock, timeout, nice …)."""
    notes: list[str] = []
    while toks and ENV_RE.match(toks[0]) and not toks[0].startswith("="):
        notes.append(f"set {toks[0].split('=')[0]}")
        toks = toks[1:]
    while toks and os.path.basename(toks[0]) in _WRAPPERS:
        w = os.path.basename(toks[0])
        if _WRAPPERS[w]:
            notes.append(_WRAPPERS[w])
        toks = toks[1:]
        if w in ("flock", "timeout"):
            while toks and toks[0].startswith("-"):
                toks = toks[1:]
            toks = toks[1:]  # lock file / duration
        else:
            while toks and toks[0].startswith("-"):
                opt = toks.pop(0)
                if opt in ("-n", "-c", "-u") and toks:
                    toks.pop(0)
    return toks, notes


def _describe_segment(seg: str) -> Optional[str]:
    toks, notes = _strip_wrappers(_tokens(seg))
    if not toks:
        return " · ".join(notes) or None
    exe = toks[0]
    base = os.path.basename(exe)
    interp = re.sub(r"[0-9.]+$", "", base)
    args = [t for t in toks[1:] if not t.startswith("-")]
    if base == "cd":
        main = f"Change directory to {args[0] if args else '~'}"
    elif base == "sleep":
        main = f"Wait {args[0]}s" if args else "Wait"
    elif interp == "python" and "-m" in toks:
        i = toks.index("-m") + 1
        main = f"Run Python module {toks[i] if i < len(toks) else '?'}"
    elif interp in _INTERPRETERS:
        main = f"Run {_INTERPRETERS[interp]}" + (f" {args[0]}" if args else "")
    elif base in ("curl", "wget"):
        url = next((a for a in toks if re.match(r"https?://", a)), "")
        main = f"{_KNOWN[base]} {url}".strip()
    elif base in _SUBCOMMAND:
        sub = " ".join(args[:2])
        main = f"{_KNOWN[base]}: {sub}".rstrip(": ")
    elif base == "find" and "-delete" in toks:
        age = ""
        if "-mtime" in toks and toks.index("-mtime") + 1 < len(toks):
            age = f" older than {toks[toks.index('-mtime') + 1].lstrip('+')} days"
        main = f"Delete files{age} in {args[0] if args else '.'}"
    elif base in _KNOWN:
        main = _KNOWN[base]
    elif exe.endswith(".sh"):
        main = f"Run shell script {exe}"
    elif exe.endswith(".py"):
        main = f"Run Python script {exe}"
    elif "/" in exe:
        main = f"Run {exe}"
    else:
        main = f"Run '{base}'"
    return " · ".join([main] + notes)


_REDIR_RE = re.compile(r"(\d?)(>>|>)\s*(&\d|\S+)")
_JOINERS = {"&&": "then, if OK:", "||": "then, if it failed:", ";": "then:", "|": "piped into:"}
_FILLER = re.compile(r"^(Change directory to |Wait )")


def redirect_targets(cmd: str) -> tuple[Optional[tuple[str, str]], Optional[tuple[str, str]]]:
    """((op, stdout_target) | None, (op, stderr_target) | None)."""
    body, _ = split_percent(cmd)
    out = err = None
    for fd, op, target in _REDIR_RE.findall(body):
        if (fd or "1") == "1":
            out = (op, target)
        elif fd == "2":
            err = (op, target)
    return out, err


def describe_command(cmd: str) -> dict[str, Any]:
    """summary: the main action only (e.g. 'Run shell script /x.sh').
    steps: every step, for the details view. Output redirects are not described."""
    body, stdin = split_percent(cmd)
    steps: list[str] = []
    clean = _REDIR_RE.sub("", body).replace("&>", " ")
    pending = ""
    for p in re.split(r"\s*(\&\&|\|\||;|\|)\s*", clean):
        if p in _JOINERS:
            pending = _JOINERS[p]
            continue
        if not p.strip():
            continue
        d = _describe_segment(p.strip())
        if d:
            steps.append(f"{pending} {d}".strip() if pending else d)
        pending = ""
    if stdin is not None:
        steps.append("Text after '%' is sent as stdin")

    def core_of(s: str) -> str:
        return re.sub(r"^(then, if OK:|then, if it failed:|then:|piped into:) ", "", s)

    main = [s for s in steps if not _FILLER.match(core_of(s)) and not s.startswith("Text after")] or steps
    summary = core_of(main[0]).split(" · ")[0] if main else "Run command"
    return {"summary": summary, "steps": steps, "stdin": stdin}


# ---------------------------------------------------------------------------
# Warnings / lint
# ---------------------------------------------------------------------------

def lint_job(job: CronJob, env: dict[str, str]) -> list[str]:
    w: list[str] = []
    if job.error:
        return w
    body, stdin = split_percent(job.command)
    if stdin is not None:
        w.append("Unescaped '%' — cron turns it into a newline (write date +\\%F, not date +%F)")
    if job.schedule != "@reboot" and not re.search(r">|&>", body):
        if env.get("MAILTO") == "":
            w.append('No output redirect and MAILTO="" — output and errors are thrown away; log to a file')
        else:
            w.append("No output redirect — output goes to local mail (MAILTO) or is lost; log to a file")
    if job.schedule.strip() in ("* * * * *", "*/1 * * * *"):
        w.append("Runs every minute — make sure that is intended")
    if not job.schedule.startswith("@"):
        parts = job.schedule.split()
        if len(parts) == 5 and parts[2] not in ("*", "*/1") and parts[4] not in ("*", "*/1"):
            w.append("Both day-of-month and day-of-week are set — cron runs when EITHER matches")
    toks = _tokens(body.strip())
    exe = next((t for t in toks if not ENV_RE.match(t)), "")
    if exe and "/" not in exe and exe != "cd" and "PATH" not in env:
        w.append(f"'{exe}' is called without a path and no PATH is set — cron's PATH is only /usr/bin:/bin")
    if re.search(r"(^|\s)sudo\s", body):
        w.append("sudo inside a crontab usually fails (no terminal for a password)")
    return w


# ---------------------------------------------------------------------------
# Failure detection
# ---------------------------------------------------------------------------

def main_executable(cmd: str) -> Optional[str]:
    """Absolute path of the first script/program the job runs, if it names one."""
    body, _ = split_percent(cmd)
    clean = _REDIR_RE.sub("", body)
    for seg in re.split(r"\s*(?:\&\&|\|\||;|\|)\s*", clean):
        toks, _ = _strip_wrappers(_tokens(seg.strip()))
        if not toks:
            continue
        base = os.path.basename(toks[0])
        if base in ("cd", "sleep", "true", ":"):
            continue
        if re.sub(r"[0-9.]+$", "", base) in _INTERPRETERS:
            script = next((t for t in toks[1:] if not t.startswith("-")), None)
            return script if script and script.startswith("/") else None
        return toks[0] if toks[0].startswith("/") else None
    return None


def static_failure(cmd: str) -> Optional[str]:
    """A reason the job cannot run at all (missing / non-executable script)."""
    exe = main_executable(cmd)
    if not exe:
        return None
    if not os.path.exists(exe):
        return f"File not found: {exe}"
    toks = _tokens(split_percent(cmd)[0])
    via_interpreter = any(re.sub(r"[0-9.]+$", "", os.path.basename(t)) in _INTERPRETERS for t in toks)
    if not via_interpreter and os.path.isfile(exe) and not os.access(exe, os.X_OK):
        return f"Not executable (chmod +x): {exe}"
    return None


# Debian/Ubuntu: the job's own process logs "CRON[1062]: (root) CMD (/x.sh)"; with
# cron -L 4+ its parent then logs
# "CRON[1060]: (CRON) error (grandchild #1062 failed with exit status 3)".
# RHEL: "CROND[123]: (root) CMD (/x.sh)".
_LOG_CMD = re.compile(r"\bCROND?\[(\d+)\]: \(([^)]*)\) CMD \((.*)\)\s*$", re.I)
_LOG_FAIL = re.compile(r"\bCROND?\[(\d+)\]: \(CRON\) error \(grandchild #(\d+) "
                       r"(failed with exit status (\d+)|terminated by signal (\d+))", re.I)
_SYSLOG_TS = re.compile(r"^([A-Z][a-z]{2})\s+(\d{1,2}) (\d\d):(\d\d):(\d\d)")
_ISO_TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?([+-]\d\d:?\d\d|Z)?")

_log_cache: dict[str, Any] = {"at": 0.0, "events": None, "source": None}


def _parse_ts(line: str, now: datetime) -> Optional[datetime]:
    m = _ISO_TS.match(line)
    if m:
        tz = (m.group(2) or "").replace("Z", "+00:00")
        if tz and ":" not in tz:
            tz = tz[:3] + ":" + tz[3:]
        try:
            return datetime.fromisoformat(m.group(1) + tz)
        except ValueError:
            return None
    m = _SYSLOG_TS.match(line)
    if m:
        try:
            mon = MONTHS.index(m.group(1)) + 1
        except ValueError:
            return None
        year = now.year - (1 if mon > now.month else 0)
        try:
            return datetime(year, mon, int(m.group(2)), int(m.group(3)), int(m.group(4)),
                            int(m.group(5)), tzinfo=now.tzinfo)
        except ValueError:
            return None
    return None


def parse_cron_log(lines: list[str], now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """Turn cron log lines into run events: {at, pid, user, command, exit}."""
    now = _now(now, None)
    runs: dict[str, dict[str, Any]] = {}
    order: list[dict[str, Any]] = []
    for line in lines:
        m = _LOG_CMD.search(line)
        if m:
            ev = {"at": _parse_ts(line, now), "pid": m.group(1), "user": m.group(2),
                  "command": m.group(3).strip(), "exit": None}
            runs[m.group(1)] = ev
            order.append(ev)
            continue
        m = _LOG_FAIL.search(line)
        if m:
            ev = runs.get(m.group(2)) or runs.get(m.group(1))  # grandchild pid, else same pid
            if ev is not None:
                ev["exit"] = m.group(4) or f"signal {m.group(5)}"
    return order


def read_cron_log(now: Optional[datetime] = None, cache_seconds: int = 30) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Recent cron run events from the journal or syslog. Returns (events, source)."""
    if _log_cache["events"] is not None and _time.time() - _log_cache["at"] < cache_seconds:
        return _log_cache["events"], _log_cache["source"]
    lines: list[str] = []
    source = None
    try:
        p = subprocess.run(["journalctl", "--no-pager", "-o", "short-iso", "--since", "-7 days",
                            "-t", "CRON", "-t", "cron", "-t", "CROND", "-t", "crond"],
                           capture_output=True, text=True, timeout=10)
        if p.returncode == 0 and p.stdout.strip() and "-- No entries --" not in p.stdout:
            lines, source = p.stdout.splitlines(), "journalctl"
    except (OSError, subprocess.SubprocessError):
        pass
    if not lines:
        for path in ("/var/log/cron.log", "/var/log/cron", "/var/log/syslog"):
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    fh.seek(0, os.SEEK_END)
                    size = fh.tell()
                    fh.seek(max(0, size - 4_000_000))
                    lines = [ln for ln in fh.read().splitlines() if "CRON" in ln.upper()]
                if lines:
                    source = path
                    break
            except OSError:
                continue
    events = parse_cron_log(lines, now=now)
    _log_cache.update(at=_time.time(), events=events, source=source)
    return events, source


def _norm(cmd: str) -> str:
    return re.sub(r"\s+", " ", cmd).strip()


def apply_run_history(job: CronJob, events: list[dict[str, Any]], default_user: Optional[str]) -> None:
    """Fill last_run / status from cron log events and static checks."""
    reason = static_failure(job.command)
    mine = [e for e in events if _norm(e["command"]) == _norm(job.command)
            and (job.user is None or default_user is None or e["user"] in (job.user, default_user))]
    if job.user:
        mine = [e for e in mine if e["user"] == job.user] or mine
    job.runs_seen = len(mine)
    job.failures_seen = sum(1 for e in mine if e["exit"] is not None)
    if mine:
        last = mine[-1]
        job.last_run = last["at"].isoformat() if last["at"] else None
        if last["exit"] is not None:
            reason = reason or f"Last run failed (exit {last['exit']})"
        elif not reason:
            job.status = "ok"
    if reason:
        job.status = "failed"
        job.failure = reason


# ---------------------------------------------------------------------------
# Crontab file parsing
# ---------------------------------------------------------------------------

def _looks_like_job(text: str, has_user: bool) -> bool:
    try:
        _split_job(text, has_user)
        return True
    except CronParseError:
        return False


def _split_job(text: str, has_user: bool) -> tuple[str, Optional[str], str]:
    text = text.strip()
    if text.startswith("@"):
        parts = text.split(None, 2 if has_user else 1)
        macro = parts[0].lower()
        if macro != "@reboot" and macro not in MACROS:
            raise CronParseError(f"unknown macro '{parts[0]}'")
        if has_user:
            if len(parts) < 3:
                raise CronParseError("missing user or command")
            return macro, parts[1], parts[2]
        if len(parts) < 2:
            raise CronParseError("missing command")
        return macro, None, parts[1]
    n = 6 if has_user else 5
    parts = text.split(None, n)
    if len(parts) < n + 1:
        raise CronParseError("not enough fields")
    sched = " ".join(parts[:5])
    parse_schedule(sched)  # validate
    if has_user:
        return sched, parts[5], parts[6]
    return sched, None, parts[5]


_BOILERPLATE = ("edit this file", "m h ", "for more information", "do not edit", "the tables are",
                "this is", "each task to run", "indicating with", "and day of week", "notice that",
                "output of the crontab", "for example, you can", "at 5 a.m every week", "email to the user",
                "to define the time", "telling cron", "daemon's notion", "sunday=0", "example of job",
                ".----", "|  .---", "|  |", "*  *  *")


def parse_crontab(text: str, source: str = "user", has_user: bool = False,
                  next_count: int = 5, now: Optional[datetime] = None) -> dict[str, Any]:
    env: dict[str, str] = {}
    jobs: list[CronJob] = []
    pending_comment: list[str] = []
    for i, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            pending_comment = []
            continue
        if stripped.startswith("#"):
            inner = stripped.lstrip("#").strip()
            if inner and _looks_like_job(inner, has_user):
                job = _build_job(i, line, inner, source, has_user, env, next_count, now)
                job.enabled = False
                job.next_runs = []
                job.label = " ".join(pending_comment) or None
                jobs.append(job)
                pending_comment = []
            elif inner and not inner.lower().startswith(_BOILERPLATE):
                pending_comment.append(inner)
            continue
        m = ENV_RE.match(stripped)
        if m and not stripped.startswith("@"):
            env[m.group(1)] = m.group(2).strip().strip('"').strip("'")
            pending_comment = []
            continue
        job = _build_job(i, line, stripped, source, has_user, env, next_count, now)
        job.label = " ".join(pending_comment) or None
        pending_comment = []
        jobs.append(job)
    for j in jobs:
        j.toggleable = source == "user" and not j.error
    return {"source": source, "env": env, "jobs": jobs}


def _build_job(line_no: int, raw: str, text: str, source: str, has_user: bool,
               env: dict[str, str], next_count: int, now: Optional[datetime]) -> CronJob:
    try:
        sched, user, cmd = _split_job(text, has_user)
    except CronParseError as e:
        return CronJob(line_no=line_no, raw=raw, schedule="", command=text, source=source, error=str(e))
    job = CronJob(line_no=line_no, raw=raw, schedule=sched, command=cmd, user=user, source=source)
    try:
        tz = env.get("CRON_TZ") or env.get("TZ")
        job.schedule_text = describe_schedule(sched)
        job.next_runs = [d.isoformat() for d in next_runs(sched, next_count, now=now, tz=tz)]
        job.week_runs = week_runs(sched, now=now, tz=tz)
    except CronParseError as e:
        job.error = str(e)
    d = describe_command(cmd)
    job.command_text = d["summary"]
    job.command_steps = d["steps"]
    job.stdin = d["stdin"]
    job.warnings = lint_job(job, env)
    return job


# ---------------------------------------------------------------------------
# Reading / writing crontabs
# ---------------------------------------------------------------------------

def read_user_crontab(user: Optional[str] = None) -> tuple[str, Optional[str]]:
    """Run ``crontab -l``. Returns (text, error)."""
    cmd = ["crontab", "-l"] + (["-u", user] if user else [])
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except FileNotFoundError:
        return "", "crontab command not found (is the cron package installed?)"
    except subprocess.TimeoutExpired:
        return "", "crontab -l timed out"
    if p.returncode != 0:
        if "no crontab" in (p.stderr or "").lower():
            return "", None
        return "", (p.stderr or "").strip() or f"crontab -l failed (exit {p.returncode})"
    return p.stdout, None


def _backup_dir() -> Path:
    home = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")
    return home / "crontab-monitor" / "backups"


def _write_user_crontab(text: str) -> None:
    if not text.endswith("\n"):
        text += "\n"
    try:
        p = subprocess.run(["crontab", "-"], input=text, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        raise CrontabWriteError(f"could not run crontab: {e}") from e
    if p.returncode != 0:
        raise CrontabWriteError((p.stderr or "").strip() or f"crontab - failed (exit {p.returncode})")


def toggled_line(line: str, enabled: bool) -> str:
    if enabled:
        return re.sub(r"^(\s*)#+\s?", r"\1", line, count=1)
    return "#" + line


def set_job_enabled(line_no: int, raw: str, enabled: bool, keep_backups: int = 20) -> dict[str, Any]:
    """Comment (disable) or uncomment (enable) one job in the user's crontab.

    *raw* must equal the current text of line *line_no*, so a crontab edited
    since the page loaded is never overwritten. A backup of the previous
    crontab is written first.
    """
    text, err = read_user_crontab()
    if err:
        raise CrontabWriteError(err)
    lines = text.splitlines()
    if not (1 <= line_no <= len(lines)) or lines[line_no - 1].rstrip() != raw.rstrip():
        raise CrontabWriteError("The crontab changed since it was loaded. Refresh and try again.")
    current = lines[line_no - 1]
    is_comment = current.strip().startswith("#")
    if enabled == (not is_comment):
        return {"changed": False, "line": current}
    new = toggled_line(current, enabled)
    probe = new.strip().lstrip("#").strip() if not enabled else new.strip()
    if not _looks_like_job(probe, False):
        raise CrontabWriteError("That line is not a cron job.")

    bdir = _backup_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    (bdir / f"crontab-{stamp}.txt").write_text(text, encoding="utf-8")
    for old in sorted(bdir.glob("crontab-*.txt"))[:-keep_backups]:
        try:
            old.unlink()
        except OSError:
            pass

    lines[line_no - 1] = new
    _write_user_crontab("\n".join(lines))
    _log_cache["events"] = None
    return {"changed": True, "line": new}


def system_crontab_files() -> list[str]:
    files = []
    if os.path.isfile("/etc/crontab"):
        files.append("/etc/crontab")
    for f in sorted(glob.glob("/etc/cron.d/*")):
        name = os.path.basename(f)
        if os.path.isfile(f) and not name.startswith(".") and "." not in name.replace("-", ""):
            files.append(f)
    return files


def run_parts_dirs() -> dict[str, list[str]]:
    out = {}
    for period in ("hourly", "daily", "weekly", "monthly"):
        d = f"/etc/cron.{period}"
        if os.path.isdir(d):
            out[period] = sorted(x for x in os.listdir(d) if not x.startswith("."))
    return out


def _current_user() -> Optional[str]:
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_name
    except Exception:
        return os.environ.get("USER")


def collect(source: str = "user", next_count: int = 5, now: Optional[datetime] = None,
            with_history: bool = True) -> dict[str, Any]:
    """Collect crontabs. source: 'user' | 'system' | 'all'."""
    result: dict[str, Any] = {"crontabs": [], "errors": [], "run_parts": {}}
    parsed_tabs = []
    if source in ("user", "all"):
        text, err = read_user_crontab()
        if err:
            result["errors"].append({"source": "user", "error": err})
        parsed = parse_crontab(text, source="user", next_count=next_count, now=now)
        parsed["raw"] = text
        parsed_tabs.append(parsed)
    if source in ("system", "all"):
        for path in system_crontab_files():
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError as e:
                result["errors"].append({"source": path, "error": str(e)})
                continue
            parsed = parse_crontab(text, source=path, has_user=True, next_count=next_count, now=now)
            parsed["raw"] = text
            parsed_tabs.append(parsed)
        result["run_parts"] = run_parts_dirs()

    events, log_source = read_cron_log(now=now) if with_history else ([], None)
    me = _current_user()
    for tab in parsed_tabs:
        for j in tab["jobs"]:
            if j.enabled and not j.error:
                apply_run_history(j, events, me)
        tab["jobs"] = [j.to_dict() for j in tab["jobs"]]
        result["crontabs"].append(tab)

    jobs = [j for c in result["crontabs"] for j in c["jobs"]]
    upcoming = sorted(((j["next_runs"][0], j) for j in jobs if j["enabled"] and j["next_runs"]),
                      key=lambda x: x[0])
    result["summary"] = {
        "total": len(jobs),
        "active": sum(1 for j in jobs if j["enabled"] and not j["error"]),
        "disabled": sum(1 for j in jobs if not j["enabled"]),
        "failed": sum(1 for j in jobs if j["status"] == "failed"),
        "errors": sum(1 for j in jobs if j["error"]),
        "warnings": sum(len(j["warnings"]) for j in jobs),
        "next": ({"at": upcoming[0][0], "command": upcoming[0][1]["command"],
                  "label": upcoming[0][1]["label"]} if upcoming else None),
    }
    result["history_source"] = log_source
    result["week"] = week_days(now)
    result["generated_at"] = _now(now, None).isoformat()
    return result


def explain_line(line: str, next_count: int = 5) -> dict[str, Any]:
    """Explain one crontab line, or a bare 5-field / @macro schedule."""
    line = line.strip()
    is_bare = line.lower() == "@reboot" or line.lower() in MACROS or (
        not line.startswith("@") and len(line.split()) == 5)
    if is_bare:
        try:
            return {"schedule": line, "schedule_text": describe_schedule(line),
                    "next_runs": [d.isoformat() for d in next_runs(line, next_count)]}
        except CronParseError as e:
            return {"schedule": line, "error": str(e)}
    parsed = parse_crontab(line, next_count=next_count)
    if not parsed["jobs"]:
        return {"error": "could not read that as a crontab line"}
    return parsed["jobs"][0].to_dict()


def format_text(data: dict[str, Any]) -> str:
    """Plain-text rendering for the slash command / agent tool."""
    lines: list[str] = []
    s = data["summary"]
    lines.append(f"{s['total']} cron jobs ({s['active']} active, {s['disabled']} disabled, "
                 f"{s['failed']} failed, {s['errors']} invalid)")
    for c in data["crontabs"]:
        if not c["jobs"]:
            continue
        lines.append(f"\n[{c['source']}]")
        for j in c["jobs"]:
            if j["error"]:
                lines.append(f"  ✗ line {j['line_no']}: {j['raw'].strip()}  — invalid: {j['error']}")
                continue
            state = "" if j["enabled"] else " (disabled)"
            label = f" — {j['label']}" if j["label"] else ""
            user = f" [{j['user']}]" if j["user"] else ""
            lines.append(f"  • {j['schedule']}{user}  {j['command']}{state}{label}")
            lines.append(f"      when: {j['schedule_text']}")
            lines.append(f"      what: {j['command_text']}")
            if j["status"] == "failed":
                lines.append(f"      ✗ FAILED: {j['failure']}")
            if j["last_run"]:
                lines.append(f"      last run: {j['last_run'][:16].replace('T', ' ')}")
            if j["next_runs"]:
                lines.append(f"      next run: {j['next_runs'][0][:16].replace('T', ' ')}")
            for w in j["warnings"]:
                lines.append(f"      ⚠ {w}")
    for e in data["errors"]:
        lines.append(f"\nError ({e['source']}): {e['error']}")
    if s["total"] == 0 and not data["errors"]:
        lines.append("No crontab jobs found.")
    return "\n".join(lines)
