import importlib.util
import sys
from datetime import datetime
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "crontab_core", Path(__file__).resolve().parent.parent / "crontab_core.py")
core = importlib.util.module_from_spec(_spec)
sys.modules["crontab_core"] = core
_spec.loader.exec_module(core)

NOW = datetime(2026, 12, 8, 10, 7)  # Tuesday


@pytest.mark.parametrize("expr,text", [
    ("* * * * *", "매분"),
    ("*/5 * * * *", "5분마다"),
    ("0 3 * * *", "매일 03:00"),
    ("30 9 * * 1-5", "평일(월~금) 09:30"),
    ("0 0 1 * *", "매월 1일 00:00"),
    ("0 0 * * 6,0", "주말(토·일) 00:00"),
    ("0 9,18 * * *", "매일 09:00, 18:00"),
    ("15,45 * * * *", "매시 15분, 45분"),
    ("*/10 9-18 * * mon-fri", "평일(월~금) 9~18시 동안 10분마다"),
    ("0 4 * 1,7 sun", "1월, 7월 매주 일요일 04:00"),
    ("0 0 1,15 * 1", "매월 1일, 15일 또는 매주 월요일 00:00"),
    ("@daily", "매일 00:00"),
    ("@reboot", "시스템 부팅(cron 시작) 시 1회"),
])
def test_describe_schedule(expr, text):
    assert core.describe_schedule(expr) == text


def test_next_runs_basic():
    runs = core.next_runs("30 9 * * 1-5", 3, now=NOW)
    assert [r.strftime("%m-%d %H:%M") for r in runs] == ["12-09 09:30", "12-10 09:30", "12-11 09:30"]


def test_next_runs_dom_dow_or():
    runs = core.next_runs("0 0 1,15 * 1", 2, now=NOW)
    assert [r.strftime("%m-%d") for r in runs] == ["12-14", "12-15"]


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
    jobs = r["jobs"]
    assert len(jobs) == 4
    backup, ping, bad, reboot = jobs
    assert backup["label"] == "nightly db backup"
    assert backup["schedule_text"] == "매일 03:00"
    assert "셸 스크립트 실행: /opt/backup.sh" in backup["command_text"]
    assert backup["next_runs"][0].startswith("2026-12-09T03:00")
    assert backup["warnings"] == []
    assert ping["enabled"] is False and ping["next_runs"] == []
    assert bad["error"]
    assert reboot["schedule"] == "@reboot" and reboot["next_runs"] == []


def test_percent_warning():
    r = core.parse_crontab("0 1 * * * tar czf /b/$(date +%F).tgz /data > /dev/null", now=NOW)
    assert any("%" in w for w in r["jobs"][0]["warnings"])


def test_system_crontab_user_column():
    r = core.parse_crontab("17 * * * * root cd / && run-parts --report /etc/cron.hourly", has_user=True, now=NOW)
    j = r["jobs"][0]
    assert j["user"] == "root"
    assert "run-parts" not in j["command_text"] or "일괄 실행" in j["command_text"]


def test_explain_line():
    assert core.explain_line("*/15 * * * *")["schedule_text"] == "15분마다"
    j = core.explain_line("0 2 * * 0 find /tmp -mtime +7 -delete")
    assert j["schedule_text"] == "매주 일요일 02:00"
    assert "오래된 파일 삭제" in j["command_text"]
    assert "error" in core.explain_line("99 * * * *")
