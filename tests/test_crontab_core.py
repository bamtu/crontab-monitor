import importlib.util
import os
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "crontab_core", Path(__file__).resolve().parent.parent / "crontab_core.py")
core = importlib.util.module_from_spec(_spec)
sys.modules["crontab_core"] = core
_spec.loader.exec_module(core)

NOW = datetime(2026, 12, 8, 10, 7)  # Tuesday


@pytest.mark.parametrize("expr,text", [
    ("* * * * *", "Every minute"),
    ("*/5 * * * *", "Every 5 minutes"),
    ("0 3 * * *", "At 03:00 every day"),
    ("30 9 * * 1-5", "At 09:30 on weekdays (Mon–Fri)"),
    ("0 0 1 * *", "At 00:00 on day 1 of the month"),
    ("0 0 * * 6,0", "At 00:00 on weekends (Sat, Sun)"),
    ("0 9,18 * * *", "At 09:00, 18:00 every day"),
    ("15,45 * * * *", "Every hour at :15, :45"),
    ("*/10 9-18 * * mon-fri", "Every 10 minutes from 09:00 to 18:59 on weekdays (Mon–Fri)"),
    ("0 4 * 1,7 sun", "At 04:00 on Sun in Jan, Jul"),
    ("0 0 1,15 * 1", "At 00:00 on days 1, 15 of the month or on Mon"),
    ("@daily", "At 00:00 every day"),
    ("@reboot", "Once at system boot (when cron starts)"),
])
def test_describe_schedule(expr, text):
    assert core.describe_schedule(expr) == text


@pytest.mark.parametrize("cmd,summary", [
    ("/root/.hermes/scripts/x.sh >> /root/l.log 2>&1", "Run shell script /root/.hermes/scripts/x.sh"),
    ("sleep 30 && /opt/start.sh > /tmp/w.log 2>&1", "Run shell script /opt/start.sh"),
    ("cd /srv/app && python3 manage.py cleanup >> a.log 2>&1", "Run Python script manage.py"),
    ("flock -n /tmp/b.lock /opt/backup.sh > /dev/null 2>&1", "Run shell script /opt/backup.sh"),
    ("curl -fsS https://example.com/ping > /dev/null", "HTTP request https://example.com/ping"),
    ("find /tmp -type f -mtime +7 -delete", "Delete files older than 7 days in /tmp"),
])
def test_command_summary_is_main_action_only(cmd, summary):
    assert core.describe_command(cmd)["summary"] == summary


def test_next_runs_basic():
    runs = core.next_runs("30 9 * * 1-5", 3, now=NOW)
    assert [r.strftime("%m-%d %H:%M") for r in runs] == ["12-09 09:30", "12-10 09:30", "12-11 09:30"]


def test_next_runs_dom_dow_or():
    runs = core.next_runs("0 0 1,15 * 1", 2, now=NOW)
    assert [r.strftime("%m-%d") for r in runs] == ["12-14", "12-15"]


def test_week_runs():
    w = core.week_runs("30 9 * * 1-5", now=NOW)  # Tue..Mon
    assert len(w) == 7
    assert [bool(d) for d in w] == [True, True, True, True, False, False, True]
    assert w[0] == [9 * 60 + 30]
    assert len(core.week_runs("*/15 * * * *", now=NOW)[0]) == 96
    assert core.week_days(NOW)[0]["label"] == "Today"
    assert core.week_days(NOW)[1]["label"] == "Wed 12/9"


def test_sunday_7():
    assert core.parse_field("7", 4).values == [0]


@pytest.mark.parametrize("bad", ["60 * * * *", "* 24 * * *", "* * 0 * *", "*/0 * * * *", "5-1 * * * *", "* * * *"])
def test_invalid(bad):
    with pytest.raises(core.CronParseError):
        core.parse_schedule(bad)


SAMPLE = """\
# Edit this file to introduce tasks to be run by cron.
MAILTO=""
PATH=/usr/local/bin:/usr/bin:/bin

# nightly db backup
0 3 * * * /opt/backup.sh >> /var/log/backup.log 2>&1
#*/5 * * * * curl -s https://example.com/ping
date +%F > /tmp/x
@reboot /opt/start.sh
"""


def test_parse_crontab():
    r = core.parse_crontab(SAMPLE, now=NOW)
    assert r["env"] == {"MAILTO": "", "PATH": "/usr/local/bin:/usr/bin:/bin"}
    backup, ping, bad, reboot = [j.to_dict() for j in r["jobs"]]
    assert backup["label"] == "nightly db backup"
    assert backup["schedule_text"] == "At 03:00 every day"
    assert backup["command_text"] == "Run shell script /opt/backup.sh"
    assert backup["next_runs"][0].startswith("2026-12-09T03:00")
    assert backup["warnings"] == []
    assert backup["toggleable"] is True
    assert ping["enabled"] is False and ping["next_runs"] == []
    assert bad["error"] and bad["toggleable"] is False
    assert reboot["schedule"] == "@reboot" and reboot["next_runs"] == []


def test_percent_warning():
    j = core.parse_crontab("0 1 * * * tar czf /b/$(date +%F).tgz /data > /dev/null", now=NOW)["jobs"][0]
    assert any("%" in w for w in j.warnings)


def test_system_crontab_user_column_not_toggleable():
    j = core.parse_crontab("17 * * * * root cd / && run-parts --report /etc/cron.hourly",
                           source="/etc/crontab", has_user=True, now=NOW)["jobs"][0]
    assert j.user == "root"
    assert j.toggleable is False


def test_explain_line():
    assert core.explain_line("*/15 * * * *")["schedule_text"] == "Every 15 minutes"
    j = core.explain_line("0 2 * * 0 find /tmp -mtime +7 -delete")
    assert j["schedule_text"] == "At 02:00 on Sun"
    assert "error" in core.explain_line("99 * * * *")


# --- failure detection -----------------------------------------------------

LOG = """\
2026-12-08T09:45:01+0000 host CRON[100]: (root) CMD (/opt/ok.sh >> /tmp/ok.log 2>&1)
2026-12-08T09:45:01+0000 host CRON[101]: (root) CMD (/opt/bad.sh)
2026-12-08T09:45:02+0000 host CRON[99]: (CRON) error (grandchild #101 failed with exit status 2)
Dec  8 10:00:01 host CRON[200]: (root) CMD (/opt/ok.sh >> /tmp/ok.log 2>&1)
2026-12-08T10:00:01.123456+00:00 host CRON[201]: (root) CMD (/opt/bad.sh)
"""


def test_parse_cron_log():
    ev = core.parse_cron_log(LOG.splitlines(), now=datetime(2026, 12, 8, 10, 7, tzinfo=timezone.utc))
    assert [e["command"] for e in ev] == ["/opt/ok.sh >> /tmp/ok.log 2>&1", "/opt/bad.sh",
                                         "/opt/ok.sh >> /tmp/ok.log 2>&1", "/opt/bad.sh"]
    assert ev[1]["exit"] == "2" and ev[0]["exit"] is None
    assert ev[2]["at"].hour == 10 and ev[3]["at"].minute == 0


def _job(cmd):
    return core.parse_crontab(f"*/15 * * * * {cmd}", now=NOW)["jobs"][0]


REAL_UBUNTU_LOG = """\
2026-12-08T12:07:01.440249+00:00 vm CRON[1063]: (root) CMD (/opt/demo/ok.sh >> /tmp/ok.log 2>&1)
2026-12-08T12:07:01.440351+00:00 vm CRON[1062]: (root) CMD (/opt/demo/fail.sh >> /tmp/fail.log 2>&1)
2026-12-08T12:07:01.443228+00:00 vm CRON[1060]: (CRON) error (grandchild #1062 failed with exit status 3)
"""


def test_real_ubuntu_log_format():
    """Captured from cron 3.0pl1-184ubuntu2 running with -L 5."""
    ev = core.parse_cron_log(REAL_UBUNTU_LOG.splitlines())
    assert [(e["command"].split()[0], e["exit"]) for e in ev] == [
        ("/opt/demo/ok.sh", None), ("/opt/demo/fail.sh", "3")]


def test_failed_last_run(tmp_path):
    script = tmp_path / "bad.sh"
    script.write_text("#!/bin/sh\nexit 2\n")
    script.chmod(0o755)
    lines = [f"2026-12-08T09:45:01+0000 h CRON[1]: (root) CMD ({script})",
             "2026-12-08T09:45:02+0000 h CRON[0]: (CRON) error (grandchild #1 failed with exit status 2)"]
    j = _job(str(script))
    core.apply_run_history(j, core.parse_cron_log(lines), "root")
    assert j.status == "failed" and "exit 2" in j.failure
    assert j.last_run.startswith("2026-12-08T09:45:01")

    # a later successful run clears it
    lines.append(f"2026-12-08T10:00:01+0000 h CRON[3]: (root) CMD ({script})")
    j = _job(str(script))
    core.apply_run_history(j, core.parse_cron_log(lines), "root")
    assert j.status == "ok" and j.failures_seen == 1 and j.runs_seen == 2


def test_static_failures(tmp_path):
    j = _job("/nope/missing.sh >> /tmp/x.log 2>&1")
    core.apply_run_history(j, [], "root")
    assert j.status == "failed" and j.failure == "File not found: /nope/missing.sh"

    s = tmp_path / "noexec.sh"
    s.write_text("echo hi\n")
    s.chmod(0o644)
    j = _job(str(s))
    core.apply_run_history(j, [], "root")
    assert j.status == "failed" and "Not executable" in j.failure

    j = _job(f"bash {s}")  # run through an interpreter: no +x needed
    core.apply_run_history(j, [], "root")
    assert j.status == "unknown"


# --- on/off toggle ---------------------------------------------------------

def test_toggled_line():
    assert core.toggled_line("0 3 * * * /x.sh", False) == "#0 3 * * * /x.sh"
    assert core.toggled_line("#0 3 * * * /x.sh", True) == "0 3 * * * /x.sh"
    assert core.toggled_line("# 0 3 * * * /x.sh", True) == "0 3 * * * /x.sh"


@pytest.mark.skipif(shutil.which("crontab") is None, reason="needs the crontab command")
def test_set_job_enabled_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    before = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    saved = before.stdout if before.returncode == 0 else None
    try:
        subprocess.run(["crontab", "-"], input="# job\n0 3 * * * /opt/x.sh\n", text=True, check=True)
        r = core.set_job_enabled(2, "0 3 * * * /opt/x.sh", False)
        assert r["changed"] and core.read_user_crontab()[0].splitlines()[1] == "#0 3 * * * /opt/x.sh"
        assert len(list((tmp_path / "crontab-monitor" / "backups").glob("*.txt"))) == 1

        with pytest.raises(core.CrontabWriteError):  # stale line text is refused
            core.set_job_enabled(2, "0 3 * * * /opt/x.sh", True)
        with pytest.raises(core.CrontabWriteError):  # a plain comment is not a job
            core.set_job_enabled(1, "# job", True)

        core.set_job_enabled(2, "#0 3 * * * /opt/x.sh", True)
        assert core.read_user_crontab()[0].splitlines()[1] == "0 3 * * * /opt/x.sh"
    finally:
        if saved is None:
            subprocess.run(["crontab", "-r"], capture_output=True)
        else:
            subprocess.run(["crontab", "-"], input=saved, text=True)
