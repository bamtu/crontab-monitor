"""crontab-monitor backend routes → mounted at /api/plugins/crontab-monitor/.

Hermes imports this file on its own (not as part of a package), so the shared
code is loaded from the plugin root by file path instead of a relative import.

GET  /jobs    — parsed crontab entries (crontab -l, optionally /etc/crontab, /etc/cron.d)
POST /toggle  — comment / uncomment one job in the gateway user's own crontab
"""

from __future__ import annotations

import importlib.util
import sys
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

_CORE_PATH = Path(__file__).resolve().parent.parent / "crontab_core.py"
_MOD_NAME = "crontab_monitor_core"


def _load_core():
    if _MOD_NAME in sys.modules:
        return sys.modules[_MOD_NAME]
    spec = importlib.util.spec_from_file_location(_MOD_NAME, _CORE_PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[_MOD_NAME] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


core = _load_core()
router = APIRouter()
_write_lock = threading.Lock()


@router.get("/health")
async def health():
    return {"ok": True, "plugin": "crontab-monitor"}


@router.get("/jobs")
def jobs(
    source: str = Query("user", pattern="^(user|system|all)$"),
    next: int = Query(5, ge=0, le=50),
):
    return core.collect(source=source, next_count=next)


class ToggleBody(BaseModel):
    line_no: int
    raw: str
    enabled: bool


@router.post("/toggle")
def toggle(body: ToggleBody):
    """Enable (uncomment) or disable (comment out) one job of the user crontab.

    `raw` must match the line as it is now, so a crontab edited elsewhere since
    the page loaded is never overwritten. The previous crontab is backed up.
    """
    with _write_lock:
        try:
            return core.set_job_enabled(body.line_no, body.raw, body.enabled)
        except core.CrontabWriteError as e:
            raise HTTPException(status_code=409, detail=str(e))
