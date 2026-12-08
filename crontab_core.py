"""crontab-monitor core: read, parse and explain crontab entries.

Pure standard library, no Hermes imports, so it can be loaded from both the
agent half (``__init__.py``) and the backend half (``dashboard/plugin_api.py``)
and unit-tested on its own.

Read-only by design: nothing here writes or installs a crontab.
"""

from __future__ import annotations

import glob
import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from typing import Any, Optional

try:  # Python 3.9+
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore

# ---------------------------------------------------------------------------
# Field definitions
# ---------------------------------------------------------------------------

MONTH_NAMES = {n: i for i, n in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
DOW_NAMES = {n: i for i, n in enumerate(["sun", "mon", "tue", "wed", "thu", "fri", "sat"])}

# name, min, max, names
FIELDS = [
    ("minute", 0, 59, {}),
    ("hour", 0, 23, {}),
    ("day", 1, 31, {}),
    ("month", 1, 12, MONTH_NAMES),
    ("weekday", 0, 7, DOW_NAMES),  # 0 and 7 are both Sunday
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

DOW_KO = ["일", "월", "화", "수", "목", "금", "토"]

ENV_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")


class CronParseError(ValueError):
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
    label: Optional[str] = None      # comment line right above the job
    schedule_text: str = ""          # Korean description of the schedule
    command_text: str = ""           # one-line Korean summary of the command
    command_steps: list[str] = field(default_factory=list)
    stdin: Optional[str] = None      # text after an unescaped %
    next_runs: list[str] = field(default_factory=list)
    today_runs: list[int] = field(default_factory=list)  # minutes since 00:00 today
    warnings: list[str] = field(default_factory=list)
    error: Optional[str] = None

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
        raise CronParseError(f"{fname}: '{token}' 은(는) 올바른 값이 아닙니다")
    return int(t)


def parse_field(raw: str, index: int) -> CronField:
    fname, lo, hi, names = FIELDS[index]
    values: set[int] = set()
    is_star = raw in ("*", "*/1")
    step_of_star: Optional[int] = None
    for part in raw.split(","):
        if not part:
            raise CronParseError(f"{fname}: 빈 항목이 있습니다 ('{raw}')")
        step = 1
        if "/" in part:
            base, step_s = part.split("/", 1)
            if not step_s.isdigit() or int(step_s) == 0:
                raise CronParseError(f"{fname}: 잘못된 간격 '/{step_s}'")
            step = int(step_s)
        else:
            base = part
        if base == "*":
            start, end = lo, (6 if fname == "weekday" else hi)
            if "/" in part and raw == part:
                step_of_star = step
        elif "-" in base:
            a, b = base.split("-", 1)
            start, end = _to_int(a, names, fname), _to_int(b, names, fname)
        else:
            start = _to_int(base, names, fname)
            end = hi if "/" in part else start  # "5/10" == "5-max/10"
        if not (lo <= start <= hi and lo <= end <= hi):
            raise CronParseError(f"{fname}: '{part}' 이(가) 범위({lo}-{hi})를 벗어났습니다")
        if start > end:
            raise CronParseError(f"{fname}: 범위 '{part}' 의 시작이 끝보다 큽니다")
        values.update(range(start, end + 1, step))
    if fname == "weekday" and 7 in values:
        values.discard(7)
        values.add(0)
    return CronField(fname, raw, sorted(values), is_star, step_of_star)


def parse_schedule(expr: str) -> list[CronField]:
    expr = expr.strip()
    expr = MACROS.get(expr.lower(), expr)
    parts = expr.split()
    if len(parts) != 5:
        raise CronParseError(f"시간 필드는 5개여야 합니다 (현재 {len(parts)}개): '{expr}'")
    return [parse_field(p, i) for i, p in enumerate(parts)]


# ---------------------------------------------------------------------------
# Korean description of a schedule
# ---------------------------------------------------------------------------

def _ranges(values: list[int]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for v in values:
        if out and v == out[-1][1] + 1:
            out[-1] = (out[-1][0], v)
        else:
            out.append((v, v))
    return out


def _join_nums(values: list[int], unit: str = "", fmt=str) -> str:
    parts = []
    for a, b in _ranges(values):
        if a == b:
            parts.append(f"{fmt(a)}{unit}")
        elif b == a + 1:
            parts.append(f"{fmt(a)}{unit}, {fmt(b)}{unit}")
        else:
            parts.append(f"{fmt(a)}~{fmt(b)}{unit}")
    return ", ".join(parts)


def _describe_days(dom: CronField, month: CronField, dow: CronField) -> str:
    month_txt = "" if month.is_star else f"{_join_nums(month.values, '월')} "
    dom_star, dow_star = dom.is_star, dow.is_star

    def dow_txt() -> str:
        v = dow.values
        if v == [1, 2, 3, 4, 5]:
            return "평일(월~금)"
        if v == [0, 6]:
            return "주말(토·일)"
        if dow.step:
            return f"{dow.step}일 간격 요일({'·'.join(DOW_KO[i] for i in v)})"
        return "매주 " + "·".join(DOW_KO[i] for i in v) + "요일"

    def dom_txt() -> str:
        if dom.step:
            return f"{dom.step}일마다({dom.values[0]}일부터)"
        return "매월 " + _join_nums(dom.values, "일") if not month_txt else _join_nums(dom.values, "일")

    if dom_star and dow_star:
        return f"{month_txt}매일" if month_txt else "매일"
    if dom_star:
        return f"{month_txt}{dow_txt()}".strip()
    if dow_star:
        return f"{month_txt}{dom_txt()}".strip()
    # Both restricted: cron fires when EITHER matches.
    return f"{month_txt}{dom_txt()} 또는 {dow_txt()}".strip()


def _describe_time(minute: CronField, hour: CronField) -> str:
    m, h = minute, hour
    if m.is_star and h.is_star:
        return "매분"
    if m.is_star:
        return f"{_join_nums(h.values, '시')} 동안 매분"
    if m.step and h.is_star:
        start = m.values[0]
        return f"{m.step}분마다" + (f" ({start}분부터)" if start else "")
    if m.step:
        return f"{_join_nums(h.values, '시')} 동안 {m.step}분마다"
    if h.is_star:
        return "매시 " + _join_nums(m.values, "분", fmt=lambda x: f"{x:02d}")
    if h.step:
        mins = _join_nums(m.values, "분", fmt=lambda x: f"{x:02d}")
        return f"{h.step}시간마다 {mins} ({'·'.join(str(x) for x in h.values)}시)"
    times = [f"{hh:02d}:{mm:02d}" for hh in h.values for mm in m.values]
    if len(times) <= 6:
        return ", ".join(times)
    mins = _join_nums(m.values, "분", fmt=lambda x: f"{x:02d}")
    return f"{_join_nums(h.values, '시')} 매시 {mins}"


def describe_schedule(expr: str) -> str:
    e = expr.strip().lower()
    if e == "@reboot":
        return "시스템 부팅(cron 시작) 시 1회"
    fields = parse_schedule(expr)
    minute, hour, dom, month, dow = fields
    days = _describe_days(dom, month, dow)
    time = _describe_time(minute, hour)
    # "매일 5분마다" reads oddly: periodic times already imply every day.
    if days == "매일" and not re.match(r"^\d\d:\d\d", time):
        return time
    return f"{days} {time}"


# ---------------------------------------------------------------------------
# Next run times
# ---------------------------------------------------------------------------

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
    if now is None:
        now = datetime.now(ZoneInfo(tz)) if (tz and ZoneInfo) else datetime.now().astimezone()
    t = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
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


def runs_on_day(expr: str, now: Optional[datetime] = None, tz: Optional[str] = None) -> list[int]:
    """Minutes since midnight at which *expr* fires on today's date (for the 24h bar)."""
    if expr.strip().lower() == "@reboot":
        return []
    minute, hour, dom, month, dow = parse_schedule(expr)
    if now is None:
        now = datetime.now(ZoneInfo(tz)) if (tz and ZoneInfo) else datetime.now().astimezone()
    if now.month not in month.values or not _matches_day(now, dom, dow):
        return []
    return [h * 60 + m for h in hour.values for m in minute.values]


def humanize_delta(target: datetime, now: Optional[datetime] = None) -> str:
    now = now or datetime.now(target.tzinfo)
    secs = int((target - now).total_seconds())
    if secs < 60:
        return "1분 이내"
    mins = secs // 60
    if mins < 60:
        return f"{mins}분 후"
    hours, mins = divmod(mins, 60)
    if hours < 24:
        return f"{hours}시간 {mins}분 후" if mins else f"{hours}시간 후"
    days, hours = divmod(hours, 24)
    return f"{days}일 {hours}시간 후" if hours else f"{days}일 후"


# ---------------------------------------------------------------------------
# Command explanation
# ---------------------------------------------------------------------------

_KNOWN = {
    "python": "Python 스크립트 실행", "python3": "Python 스크립트 실행",
    "node": "Node.js 스크립트 실행", "php": "PHP 스크립트 실행", "ruby": "Ruby 스크립트 실행",
    "perl": "Perl 스크립트 실행", "bash": "셸 스크립트 실행", "sh": "셸 스크립트 실행",
    "zsh": "셸 스크립트 실행",
    "curl": "HTTP 요청", "wget": "HTTP 요청/다운로드",
    "rsync": "파일 동기화(rsync)", "cp": "파일 복사", "mv": "파일 이동", "rm": "파일 삭제",
    "tar": "압축/아카이브(tar)", "gzip": "압축(gzip)", "zip": "압축(zip)",
    "find": "파일 검색", "mysqldump": "MySQL DB 백업", "pg_dump": "PostgreSQL DB 백업",
    "pg_dumpall": "PostgreSQL 전체 백업", "mongodump": "MongoDB 백업",
    "docker": "Docker 명령", "docker-compose": "Docker Compose 명령", "kubectl": "Kubernetes 명령",
    "systemctl": "systemd 서비스 제어", "service": "서비스 제어",
    "certbot": "SSL 인증서 갱신(certbot)", "logrotate": "로그 회전(logrotate)",
    "run-parts": "디렉터리 안의 스크립트 일괄 실행", "git": "Git 명령",
    "apt": "패키지 관리(apt)", "apt-get": "패키지 관리(apt)", "yum": "패키지 관리(yum)",
    "npm": "npm 명령", "make": "make 실행", "echo": "문자열 출력", "touch": "파일 생성/시각 갱신",
    "hermes": "Hermes 명령", "aws": "AWS CLI", "gsutil": "Google Cloud Storage", "reboot": "재부팅",
    "shutdown": "시스템 종료", "sync": "디스크 버퍼 플러시", "ntpdate": "시간 동기화",
}

_WRAPPERS = {
    "flock": "중복 실행 방지(flock)", "timeout": "실행 시간 제한(timeout)",
    "nice": "낮은 CPU 우선순위(nice)", "ionice": "낮은 I/O 우선순위(ionice)",
    "sudo": "root 권한(sudo)", "nohup": "nohup", "env": None, "exec": None,
    "chronic": "실패할 때만 출력(chronic)", "cronic": "실패할 때만 출력(cronic)",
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


def _describe_segment(seg: str) -> Optional[str]:
    toks = _tokens(seg)
    notes: list[str] = []
    # leading VAR=value assignments
    while toks and ENV_RE.match(toks[0]) and not toks[0].startswith("="):
        notes.append(f"환경변수 {toks[0].split('=')[0]} 설정")
        toks = toks[1:]
    # wrappers (flock /tmp/x.lock cmd, timeout 30 cmd, nice -n 10 cmd ...)
    while toks and os.path.basename(toks[0]) in _WRAPPERS:
        w = os.path.basename(toks[0])
        if _WRAPPERS[w]:
            notes.append(_WRAPPERS[w])
        toks = toks[1:]
        # skip wrapper options / args
        if w in ("flock",):
            while toks and toks[0].startswith("-"):
                toks = toks[1:]
            toks = toks[1:]  # lock file
        elif w in ("timeout",):
            while toks and toks[0].startswith("-"):
                toks = toks[1:]
            toks = toks[1:]  # duration
        else:
            while toks and toks[0].startswith("-"):
                opt = toks.pop(0)
                if opt in ("-n", "-c", "-u") and toks:
                    toks.pop(0)
    if not toks:
        return ", ".join(notes) or None
    exe = toks[0]
    base = os.path.basename(exe)
    args = [t for t in toks[1:] if not t.startswith("-")]
    if base == "cd":
        main = f"{args[0] if args else '~'} 디렉터리로 이동"
    elif base == "sleep":
        main = f"{args[0] if args else ''}초 대기".lstrip("초 ") or "대기"
    elif re.match(r"python\d?(\.\d+)?$", base) and "-m" in toks:
        mod = toks[toks.index("-m") + 1] if toks.index("-m") + 1 < len(toks) else "?"
        main = f"Python 모듈 {mod} 실행"
    elif re.match(r"python\d?(\.\d+)?$", base) or base in ("node", "php", "ruby", "perl", "bash", "sh", "zsh"):
        target = args[0] if args else ""
        main = f"{_KNOWN.get(re.sub(r'[0-9.]+$', '', base) or base, base + ' 실행')}: {target}".rstrip(": ")
    elif base in ("curl", "wget"):
        url = next((a for a in toks if re.match(r"https?://", a)), "")
        main = f"{_KNOWN[base]} {url}".strip()
    elif base in ("docker", "docker-compose", "systemctl", "service", "git", "kubectl", "npm", "hermes", "aws"):
        sub = " ".join(args[:2])
        main = f"{_KNOWN[base]}: {sub}".rstrip(": ")
    elif base == "find" and "-delete" in toks:
        days = ""
        if "-mtime" in toks and toks.index("-mtime") + 1 < len(toks):
            days = f" ({toks[toks.index('-mtime') + 1].lstrip('+')}일 지난 파일)"
        main = f"{args[0] if args else '.'} 에서 오래된 파일 삭제{days}"
    elif base in _KNOWN:
        main = _KNOWN[base]
    elif exe.endswith(".sh"):
        main = f"셸 스크립트 실행: {exe}"
    elif exe.endswith(".py"):
        main = f"Python 스크립트 실행: {exe}"
    elif "/" in exe:
        main = f"프로그램 실행: {exe}"
    else:
        main = f"'{base}' 실행"
    return ", ".join(notes + [main])


_REDIR_RE = re.compile(r"(\d?)(>>|>)\s*(&\d|\S+)")


def describe_command(cmd: str) -> dict[str, Any]:
    body, stdin = split_percent(cmd)
    steps: list[str] = []
    io_notes: list[str] = []

    # redirections (simple, top-level detection)
    redirs = _REDIR_RE.findall(body)
    stdout_target = None
    stderr_target = None
    for fd, op, target in redirs:
        fd = fd or "1"
        if fd == "1":
            stdout_target = (op, target)
        elif fd == "2":
            stderr_target = (op, target)
    if stdout_target:
        op, target = stdout_target
        if target == "/dev/null":
            io_notes.append("표준출력 버림")
        else:
            io_notes.append(f"출력을 {target} 에 {'추가 기록' if op == '>>' else '덮어쓰기'}")
    if stderr_target:
        op, target = stderr_target
        if target == "&1":
            io_notes.append("에러도 같은 곳에 기록")
        elif target == "/dev/null":
            io_notes.append("에러 출력 버림")
        else:
            io_notes.append(f"에러를 {target} 에 기록")
    if "&>" in body:
        io_notes.append("출력과 에러를 함께 리다이렉트")

    clean = _REDIR_RE.sub("", body).replace("&>", " ")
    # split by && ; || | (not inside quotes — best-effort)
    parts = re.split(r"\s*(\&\&|\|\||;|\|)\s*", clean)
    joiner_text = {"&&": "성공하면 →", "||": "실패하면 →", ";": "그다음 →", "|": "결과를 넘겨 →"}
    pending = ""
    for p in parts:
        if p in joiner_text:
            pending = joiner_text[p]
            continue
        if not p.strip():
            continue
        d = _describe_segment(p.strip())
        if d:
            steps.append(f"{pending} {d}".strip() if pending else d)
        pending = ""
    if stdin is not None:
        steps.append("'%' 뒤 텍스트를 표준입력으로 전달")
    summary_core = [s for s in steps if not re.search(r"디렉터리로 이동$|초 대기$|^'%'", s)] or steps
    summary = summary_core[0] if summary_core else "명령 실행"
    summary = re.sub(r"^(성공하면|실패하면|그다음|결과를 넘겨) → ", "", summary)
    if len(summary_core) > 1:
        summary += f" 외 {len(summary_core) - 1}단계"
    if io_notes:
        summary += f" ({', '.join(io_notes)})"
    return {"summary": summary, "steps": steps + io_notes, "stdin": stdin}


# ---------------------------------------------------------------------------
# Warnings / lint
# ---------------------------------------------------------------------------

def lint_job(job: CronJob, env: dict[str, str]) -> list[str]:
    w: list[str] = []
    if job.error:
        return w
    body, stdin = split_percent(job.command)
    if stdin is not None:
        w.append("이스케이프되지 않은 '%' 가 있습니다. cron은 이를 줄바꿈으로 바꿉니다 (date +%F 등은 \\% 로 써야 함)")
    if job.schedule != "@reboot" and not re.search(r">|&>", body):
        if env.get("MAILTO") == "":
            w.append("출력 리다이렉트가 없고 MAILTO=\"\" 라서 출력과 에러가 모두 버려집니다. 로그 파일 지정을 권장")
        else:
            w.append("출력 리다이렉트가 없습니다. 출력이 로컬 메일(MAILTO)로 가거나 버려집니다. 로그 파일 지정을 권장")
    if job.schedule.strip() in ("* * * * *", "*/1 * * * *"):
        w.append("매분 실행됩니다. 의도한 것인지 확인하세요")
    if job.schedule.strip() != "@reboot" and not job.schedule.startswith("@"):
        parts = job.schedule.split()
        if len(parts) == 5 and parts[2] not in ("*", "*/1") and parts[4] not in ("*", "*/1"):
            w.append("'일'과 '요일'이 모두 지정되어 있어 둘 중 하나만 맞아도 실행됩니다(OR)")
    toks = _tokens(body.strip())
    exe = next((t for t in toks if not ENV_RE.match(t)), "")
    if exe and "/" not in exe and exe not in ("cd",) and "PATH" not in env:
        w.append(f"'{exe}' 를 상대 경로로 호출합니다. cron의 PATH는 /usr/bin:/bin 뿐이라 못 찾을 수 있습니다")
    if re.search(r"(^|\s)sudo\s", body):
        w.append("crontab 안의 sudo는 비밀번호 입력 때문에 실패할 수 있습니다")
    return w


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
            raise CronParseError(f"알 수 없는 매크로 '{parts[0]}'")
        if has_user:
            if len(parts) < 3:
                raise CronParseError("사용자 또는 명령이 없습니다")
            return macro, parts[1], parts[2]
        if len(parts) < 2:
            raise CronParseError("명령이 없습니다")
        return macro, None, parts[1]
    n = 6 if has_user else 5
    parts = text.split(None, n)
    if len(parts) < n + 1:
        raise CronParseError("필드가 부족합니다")
    sched = " ".join(parts[:5])
    parse_schedule(sched)  # validate
    if has_user:
        return sched, parts[5], parts[6]
    return sched, None, parts[5]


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
            elif inner and not inner.lower().startswith(("edit this file", "m h ", "for more information",
                                                          "do not edit", "the tables are", "this is")):
                pending_comment.append(inner)
            continue
        m = ENV_RE.match(stripped)
        if m and not stripped.startswith("@"):
            val = m.group(2).strip().strip('"').strip("'")
            env[m.group(1)] = val
            pending_comment = []
            continue
        job = _build_job(i, line, stripped, source, has_user, env, next_count, now)
        job.label = " ".join(pending_comment) or None
        pending_comment = []
        jobs.append(job)
    return {"source": source, "env": env, "jobs": [j.to_dict() for j in jobs]}


def _build_job(line_no: int, raw: str, text: str, source: str, has_user: bool,
               env: dict[str, str], next_count: int, now: Optional[datetime]) -> CronJob:
    try:
        sched, user, cmd = _split_job(text, has_user)
    except CronParseError as e:
        return CronJob(line_no=line_no, raw=raw, schedule="", command=text, source=source,
                       error=str(e))
    job = CronJob(line_no=line_no, raw=raw, schedule=sched, command=cmd, user=user, source=source)
    try:
        job.schedule_text = describe_schedule(sched)
        tz = env.get("CRON_TZ") or env.get("TZ")
        job.next_runs = [d.isoformat() for d in next_runs(sched, next_count, now=now, tz=tz)]
        job.today_runs = runs_on_day(sched, now=now, tz=tz)
    except CronParseError as e:
        job.error = str(e)
    d = describe_command(cmd)
    job.command_text = d["summary"]
    job.command_steps = d["steps"]
    job.stdin = d["stdin"]
    job.warnings = lint_job(job, env)
    return job


# ---------------------------------------------------------------------------
# Reading crontabs from the system
# ---------------------------------------------------------------------------

def read_user_crontab(user: Optional[str] = None) -> tuple[str, Optional[str]]:
    """Run ``crontab -l``. Returns (text, error)."""
    cmd = ["crontab", "-l"] + (["-u", user] if user else [])
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except FileNotFoundError:
        return "", "crontab 명령을 찾을 수 없습니다 (cron 패키지가 설치되어 있는지 확인)"
    except subprocess.TimeoutExpired:
        return "", "crontab -l 이 시간 초과되었습니다"
    if p.returncode != 0:
        if "no crontab" in (p.stderr or "").lower():
            return "", None
        return "", (p.stderr or "").strip() or f"crontab -l 실패 (exit {p.returncode})"
    return p.stdout, None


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


def collect(source: str = "user", next_count: int = 5, now: Optional[datetime] = None) -> dict[str, Any]:
    """Collect crontabs. source: 'user' | 'system' | 'all'."""
    result: dict[str, Any] = {"crontabs": [], "errors": [], "run_parts": {}}
    if source in ("user", "all"):
        text, err = read_user_crontab()
        if err:
            result["errors"].append({"source": "user", "error": err})
        parsed = parse_crontab(text, source="user", next_count=next_count, now=now)
        parsed["raw"] = text
        result["crontabs"].append(parsed)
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
            result["crontabs"].append(parsed)
        result["run_parts"] = run_parts_dirs()

    jobs = [j for c in result["crontabs"] for j in c["jobs"]]
    upcoming = sorted(
        ((j["next_runs"][0], j) for j in jobs if j["enabled"] and j["next_runs"]),
        key=lambda x: x[0],
    )
    result["summary"] = {
        "total": len(jobs),
        "active": sum(1 for j in jobs if j["enabled"] and not j["error"]),
        "disabled": sum(1 for j in jobs if not j["enabled"]),
        "errors": sum(1 for j in jobs if j["error"]),
        "warnings": sum(len(j["warnings"]) for j in jobs),
        "next": ({"at": upcoming[0][0], "command": upcoming[0][1]["command"],
                  "label": upcoming[0][1]["label"]} if upcoming else None),
    }
    result["generated_at"] = (now or datetime.now().astimezone()).isoformat()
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
        return {"error": "crontab 줄로 해석할 수 없습니다"}
    return parsed["jobs"][0]


def format_text(data: dict[str, Any]) -> str:
    """Plain-text rendering for the slash command / agent tool."""
    lines: list[str] = []
    s = data["summary"]
    lines.append(f"크론 작업 {s['total']}개 (활성 {s['active']}, 비활성 {s['disabled']}, 오류 {s['errors']})")
    for c in data["crontabs"]:
        if not c["jobs"]:
            continue
        lines.append(f"\n[{c['source']}]")
        for j in c["jobs"]:
            state = "" if j["enabled"] else " (비활성)"
            if j["error"]:
                lines.append(f"  ✗ L{j['line_no']}: {j['raw'].strip()}  — 오류: {j['error']}")
                continue
            label = f" — {j['label']}" if j["label"] else ""
            user = f" [{j['user']}]" if j["user"] else ""
            lines.append(f"  • {j['schedule']}{user}  {j['command']}{state}{label}")
            lines.append(f"      ⏰ {j['schedule_text']}")
            lines.append(f"      ▶ {j['command_text']}")
            if j["next_runs"]:
                lines.append(f"      다음 실행: {j['next_runs'][0][:16].replace('T', ' ')}")
            for w in j["warnings"]:
                lines.append(f"      ⚠ {w}")
    for e in data["errors"]:
        lines.append(f"\n오류 ({e['source']}): {e['error']}")
    if s["total"] == 0 and not data["errors"]:
        lines.append("등록된 crontab 작업이 없습니다.")
    return "\n".join(lines)
