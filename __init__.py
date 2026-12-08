"""crontab-monitor — agent half.

Registers:
  * tool ``crontab_list``    — the agent can answer "what cron jobs run here?"
  * tool ``crontab_explain`` — explain one crontab line / schedule
  * slash command ``/crontab`` — print the job list in chat (CLI, gateway, Webapp)

The Webapp/Desktop UI lives in ``desktop/plugin.js`` and talks to
``dashboard/plugin_api.py``. All three share ``crontab_core.py``.
"""

from __future__ import annotations

import json
import logging

try:
    from . import crontab_core as core
except ImportError:  # loaded outside a package (e.g. pytest collecting the repo root)
    import importlib.util as _ilu
    import sys as _sys
    from pathlib import Path as _Path

    _spec = _ilu.spec_from_file_location("crontab_monitor_core", _Path(__file__).with_name("crontab_core.py"))
    core = _ilu.module_from_spec(_spec)
    _sys.modules["crontab_monitor_core"] = core
    _spec.loader.exec_module(core)

logger = logging.getLogger(__name__)

CRONTAB_LIST_SCHEMA = {
    "name": "crontab_list",
    "description": (
        "List the cron jobs on the Hermes host (same as `crontab -l`, optionally plus "
        "/etc/crontab and /etc/cron.d). Each job comes with a plain-English description of its "
        "schedule and command, next run times, last run and failure status from the cron log, "
        "and lint warnings. Read-only."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "source": {
                "type": "string",
                "enum": ["user", "system", "all"],
                "description": "user = crontab -l of the gateway's OS user; system = /etc/crontab + /etc/cron.d; all = both.",
                "default": "user",
            },
            "next": {"type": "integer", "description": "How many upcoming run times per job.", "default": 3},
        },
    },
}

CRONTAB_EXPLAIN_SCHEMA = {
    "name": "crontab_explain",
    "description": "Explain one crontab line (e.g. '0 3 * * * /backup.sh') or a bare schedule ('*/5 * * * *'): what it means and its next run times.",
    "parameters": {
        "type": "object",
        "properties": {"line": {"type": "string", "description": "The crontab line or schedule."}},
        "required": ["line"],
    },
}


def _crontab_list(args: dict, **kwargs) -> str:
    try:
        source = args.get("source") or "user"
        if source not in ("user", "system", "all"):
            source = "user"
        n = int(args.get("next", 3) or 3)
        data = core.collect(source=source, next_count=max(0, min(n, 20)))
        for c in data["crontabs"]:
            c.pop("raw", None)  # keep the tool result small
        return json.dumps(data, ensure_ascii=False)
    except Exception as e:  # handlers must never raise
        return json.dumps({"error": f"crontab_list failed: {e}"}, ensure_ascii=False)


def _crontab_explain(args: dict, **kwargs) -> str:
    try:
        line = str(args.get("line", "")).strip()
        if not line:
            return json.dumps({"error": "line is required"})
        return json.dumps(core.explain_line(line), ensure_ascii=False)
    except Exception as e:
        return json.dumps({"error": f"crontab_explain failed: {e}"}, ensure_ascii=False)


def _slash_crontab(raw_args: str) -> str:
    arg = (raw_args or "").strip()
    if arg and arg not in ("user", "system", "all"):
        # `/crontab */5 * * * *` → explain it
        r = core.explain_line(arg)
        if r.get("error"):
            return f"Could not parse: {r['error']}"
        runs = ", ".join(x[:16].replace("T", " ") for x in r.get("next_runs", [])[:3])
        out = f"When: {r.get('schedule_text', '')}"
        if r.get("command_text"):
            out += f"\nWhat: {r['command_text']}"
        if runs:
            out += f"\nNext runs: {runs}"
        return out
    try:
        return core.format_text(core.collect(source=arg or "user", next_count=1))
    except Exception as e:
        return f"Could not read crontab: {e}"


def register(ctx):
    ctx.register_tool(name="crontab_list", toolset="crontab-monitor",
                      schema=CRONTAB_LIST_SCHEMA, handler=_crontab_list, emoji="⏰")
    ctx.register_tool(name="crontab_explain", toolset="crontab-monitor",
                      schema=CRONTAB_EXPLAIN_SCHEMA, handler=_crontab_explain, emoji="⏰")
    ctx.register_command("crontab", _slash_crontab,
                         description="List cron jobs (/crontab [user|system|all]) or explain a schedule (/crontab <schedule>)",
                         args_hint="[user|system|all|<schedule>]")
