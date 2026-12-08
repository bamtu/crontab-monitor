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

## Scope

- The on/off switch only comments or uncomments one line of the gateway user's own crontab. It checks the line is unchanged first and keeps a backup of the previous crontab. System crontabs are read-only.
- Run history is read from the local cron log.
- No network requests. Python standard library only.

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
