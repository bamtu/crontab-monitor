# crontab-monitor

A Hermes plugin that shows the cron jobs of the Hermes host in the Webapp.

## Features

- Job list from `crontab -l` (optionally `/etc/crontab` and `/etc/cron.d`)
- Plain-English schedule for each job (e.g. `30 9 * * 1-5` → At 09:30 on weekdays)
- Main action of each command (e.g. Run shell script /opt/backup.sh)
- On/off switch per job
- Failed jobs highlighted in red
- 7-day × 24-hour view of when jobs run
- Next run, last run and configuration warnings

## What it accesses

- **Commands:** `crontab -l` and `journalctl` to read; `crontab -` to write, only when you flip a job's switch. Run as argument lists, never through a shell.
- **Reads:** `/etc/crontab`, `/etc/cron.d/*`, the `/etc/cron.{hourly,daily,weekly,monthly}` folder listings, the cron log (the journal, or the last 4 MB of `/var/log/syslog`, `/var/log/cron.log` or `/var/log/cron`), and whether each job's script exists and is executable.
- **Writes:** the switch comments or uncomments one line of the gateway user's own crontab, after checking the line is unchanged. The previous crontab is saved first to `~/.hermes/crontab-monitor/backups/` (last 20 kept). System crontabs are never written.
- **Does not:** make network requests, read credentials, create, delete or run jobs, or start background processes.
- **Agent tools:** results of `crontab_list` and `crontab_explain` include job commands, which may contain secrets such as tokens in URLs. Like any tool result, they are sent to your model provider and saved in the session history.

Python standard library only.

## Files

| File | Purpose |
|---|---|
| `plugin.yaml`, `__init__.py` | Plugin manifest, agent tools |
| `crontab_core.py` | Parsing, descriptions, run history, on/off |
| `dashboard/` | API used by the Webapp |
| `desktop/plugin.js` | Webapp page |
| `tests/` | Tests |

## License

MIT
