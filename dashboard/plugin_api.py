"""crontab-monitor backend routes → mounted at /api/plugins/crontab-monitor/.

Hermes imports this file on its own (not as part of a package), so the shared
parser is loaded from the plugin root by file path instead of a relative import.

All routes are read-only. They run `crontab -l` as the OS user the Hermes
gateway runs as, and read /etc/crontab and /etc/cron.d/* when asked.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from fastapi import APIRouter, Query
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


@router.get("/health")
async def health():
    return {"ok": True, "plugin": "crontab-monitor"}


@router.get("/jobs")
def jobs(
    source: str = Query("user", pattern="^(user|system|all)$"),
    next: int = Query(5, ge=0, le=50),
):
    """Parsed crontab entries with Korean schedule/command descriptions."""
    return core.collect(source=source, next_count=next)


class ExplainBody(BaseModel):
    line: str
    next: int = 5


@router.post("/explain")
def explain(body: ExplainBody):
    """Explain one crontab line or a bare schedule like '*/5 * * * *'."""
    return core.explain_line(body.line[:2000], next_count=max(0, min(body.next, 50)))
