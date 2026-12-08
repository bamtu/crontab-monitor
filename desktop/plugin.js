// crontab-monitor — Webapp / Desktop half (Hermes Desktop Plugin SDK).
// Plain ESM, loaded uncompiled: no JSX, only these three imports are allowed.
import {
  host,
  useQuery,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  PALETTE_AREA,
  STATUSBAR_AREAS
} from '@hermes/plugin-sdk'
import { useState, useMemo } from 'react'
import { jsx as _jsx, jsxs as _jsxs } from 'react/jsx-runtime'

// React wants `key` as jsx()'s third argument, not inside props.
const withKey = fn => (type, props) => {
  if (props && 'key' in props) {
    const { key, ...rest } = props
    return fn(type, rest, key)
  }
  return fn(type, props)
}
const jsx = withKey(_jsx)
const jsxs = withKey(_jsxs)

const PATH = '/crontab'
const C = {
  t1: 'var(--ui-text-primary, inherit)',
  t2: 'var(--ui-text-secondary, inherit)',
  t3: 'var(--ui-text-tertiary, #888)',
  stroke: 'var(--ui-stroke-secondary, rgba(127,127,127,.25))',
  accent: 'var(--ui-accent, #3b82f6)',
  warn: 'var(--ui-warning, #d97706)',
  fail: '#e5484d',   // failed job border / text
  run: '#3b82f6'     // run marks on the time bars (blue)
}
const mono = 'ui-monospace, SFMono-Regular, Menlo, monospace'
const p2 = n => String(n).padStart(2, '0')
const hm = m => `${p2(Math.floor(m / 60))}:${p2(m % 60)}`

// Times are shown in the server's wall-clock time (as written in the ISO
// string), so they match the crontab even if the browser is in another zone.
function fmtWhen(iso) {
  if (!iso) return ''
  const wall = `${Number(iso.slice(5, 7))}/${Number(iso.slice(8, 10))} ${iso.slice(11, 16)}`
  const diff = Math.round((Date.parse(iso) - Date.now()) / 60000)
  const abs = Math.abs(diff)
  if (abs < 1) return `${wall} (now)`
  let span
  if (abs < 60) span = `${abs} min`
  else if (abs < 1440) span = `${Math.floor(abs / 60)}h ${abs % 60}m`
  else span = `${Math.floor(abs / 1440)}d ${Math.floor((abs % 1440) / 60)}h`
  return `${wall} (${diff > 0 ? `in ${span}` : `${span} ago`})`
}

function serverNowMinute(data) {
  if (!data || !data.generated_at) return null
  const g = data.generated_at
  const base = Number(g.slice(11, 13)) * 60 + Number(g.slice(14, 16))
  const elapsed = Math.floor((Date.now() - Date.parse(g)) / 60000)
  return (base + Math.max(0, elapsed)) % 1440
}

function Chip({ children, color }) {
  return jsx('span', {
    style: {
      fontSize: 11, padding: '1px 6px', borderRadius: 999,
      border: `1px solid ${color || C.stroke}`, color: color || C.t3, whiteSpace: 'nowrap'
    },
    children
  })
}

function FilterChip({ active, color, onClick, children }) {
  const c = color || C.accent
  return jsx('button', {
    type: 'button', onClick, 'aria-pressed': active,
    style: {
      fontSize: 11, padding: '1px 8px', borderRadius: 999, cursor: 'pointer', whiteSpace: 'nowrap',
      border: `1px solid ${active ? c : C.stroke}`, color: active ? c : (color || C.t3),
      background: active ? `color-mix(in srgb, ${c} 12%, transparent)` : 'transparent'
    },
    children
  })
}

function Switch({ on, disabled, busy, title, onChange }) {
  return jsx('button', {
    type: 'button', role: 'switch', 'aria-checked': on, disabled: disabled || busy, title,
    onClick: () => onChange(!on),
    style: {
      width: 30, height: 16, borderRadius: 999, padding: 2, flex: 'none', border: 0,
      background: on ? C.accent : 'rgba(127,127,127,.35)',
      opacity: disabled ? 0.4 : busy ? 0.6 : 1, cursor: disabled ? 'not-allowed' : 'pointer',
      display: 'flex', justifyContent: on ? 'flex-end' : 'flex-start', transition: 'all .15s'
    },
    children: jsx('span', { style: { width: 12, height: 12, borderRadius: 999, background: '#fff', display: 'block' } })
  })
}

// One 24h row: hour grid, a blue line per run, optional dashed "now" line.
function DayRow({ runs, height, nowM, labels }) {
  const many = runs.length > 300
  const grid = []
  for (let h = 0; h <= 24; h++) {
    grid.push(jsx('line', {
      key: 'g' + h, x1: h * 60, x2: h * 60, y1: h % 6 === 0 ? 0 : height * 0.55, y2: height,
      stroke: C.stroke, strokeWidth: 1, vectorEffect: 'non-scaling-stroke'
    }))
  }
  return jsx('svg', {
    viewBox: `0 0 1440 ${height}`, preserveAspectRatio: 'none', width: '100%', height,
    style: { display: 'block', border: `1px solid ${C.stroke}`, borderRadius: 3, flex: 1, minWidth: 0 },
    children: [
      ...grid,
      ...runs.map((m, i) => jsx('line', {
        key: 'r' + i, x1: m + 0.5, x2: m + 0.5, y1: 1, y2: height - 1,
        stroke: C.run, strokeWidth: many ? 1 : 2, vectorEffect: 'non-scaling-stroke',
        children: many ? undefined : jsx('title', { children: `${hm(m)}${labels && labels[i] ? ' · ' + labels[i] : ''}` })
      })),
      nowM != null && jsx('line', {
        key: 'now', x1: nowM, x2: nowM, y1: 0, y2: height, stroke: C.t3, strokeWidth: 1,
        strokeDasharray: '3 2', vectorEffect: 'non-scaling-stroke',
        children: jsx('title', { children: `Now ${hm(nowM)}` })
      })
    ]
  })
}

function HourAxis({ indent }) {
  return jsx('div', {
    style: { position: 'relative', height: 14, fontSize: 10, color: C.t3, marginLeft: indent },
    children: [0, 3, 6, 9, 12, 15, 18, 21, 24].map(h => jsx('span', {
      key: h,
      style: {
        position: 'absolute', left: `${(h / 24) * 100}%`, whiteSpace: 'nowrap',
        transform: h === 0 ? 'none' : h === 24 ? 'translateX(-100%)' : 'translateX(-50%)'
      },
      children: `${p2(h)}:00`
    }))
  })
}

// 7 rows × 24h. rows: [{ label, runs: [min], labels?: [str] }]; row 0 is today.
function WeekGrid({ rows, rowHeight, labelWidth, nowM, axis }) {
  return jsxs('div', {
    style: { display: 'flex', flexDirection: 'column', gap: 2 },
    children: [
      ...rows.map((r, i) => jsxs('div', {
        key: i, style: { display: 'flex', alignItems: 'center', gap: 6 },
        children: [
          jsx('div', {
            style: { width: labelWidth, flex: 'none', fontSize: rowHeight < 10 ? 9 : 11, lineHeight: 1, color: C.t3, whiteSpace: 'nowrap' },
            children: r.label
          }),
          jsx(DayRow, { runs: r.runs, labels: r.labels, height: rowHeight, nowM: i === 0 ? nowM : null })
        ]
      })),
      axis && jsx(HourAxis, { indent: labelWidth + 6 })
    ]
  })
}

function JobCard({ ctx, job, week, nowM, onChanged }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const failed = job.status === 'failed' || !!job.error

  const toggle = async on => {
    setBusy(true)
    setErr(null)
    try {
      await ctx.rest('/toggle', { method: 'POST', body: { line_no: job.line_no, raw: job.raw, enabled: on } })
      if (host.notify) host.notify({ kind: 'info', message: `Cron job ${on ? 'enabled' : 'disabled'}` })
      await onChanged()
    } catch (e) {
      setErr(String((e && e.message) || e))
    } finally {
      setBusy(false)
    }
  }

  return jsxs('div', {
    style: {
      border: failed ? `2px solid ${C.fail}` : `1px solid ${C.stroke}`, borderRadius: 8,
      padding: failed ? '9px 11px' : '10px 12px', display: 'flex', flexDirection: 'column', gap: 6
    },
    children: [
      job.label && jsx('div', { style: { fontSize: 12, color: C.t3, opacity: job.enabled ? 1 : 0.6 }, children: `# ${job.label}` }),
      jsxs('div', {
        style: { display: 'flex', gap: 8, alignItems: 'center' },
        children: [
          jsx(Switch, {
            on: job.enabled, busy, disabled: !job.toggleable,
            title: job.toggleable ? (job.enabled ? 'Disable (comment out)' : 'Enable') : 'System crontabs are read-only',
            onChange: toggle
          }),
          jsxs('div', {
            style: { display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap', flex: 1, minWidth: 0, opacity: job.enabled ? 1 : 0.55 },
            children: [
              jsx('code', { style: { fontFamily: mono, fontSize: 13, color: C.accent, whiteSpace: 'nowrap' }, children: job.schedule || '—' }),
              jsx('code', { style: { fontFamily: mono, fontSize: 13, color: C.t1, wordBreak: 'break-all', flex: 1 }, children: job.command }),
              !job.enabled && jsx(Chip, { children: 'Disabled' }),
              job.user && jsx(Chip, { children: job.user })
            ]
          })
        ]
      }),
      err && jsx('div', { style: { fontSize: 12, color: C.fail }, children: err }),
      job.error
        ? jsx('div', { style: { fontSize: 13, color: C.fail }, children: `✗ Invalid line: ${job.error}` })
        : jsxs('div', {
          style: { display: 'flex', flexDirection: 'column', gap: 4, opacity: job.enabled ? 1 : 0.55 },
          children: [
            job.enabled && job.status === 'failed' &&
              jsx('div', { style: { fontSize: 13, color: C.fail, fontWeight: 600 }, children: `✗ Failed: ${job.failure}` }),
            jsx('div', { style: { fontSize: 13, color: C.t2 }, children: `⏰ ${job.schedule_text}` }),
            jsx('div', { style: { fontSize: 13, color: C.t2 }, children: `▶ ${job.command_text}` }),
            job.enabled && (job.last_run || job.next_runs.length > 0) && jsx('div', {
              style: { fontSize: 12, color: C.t3 },
              children: [
                job.last_run && `Last run: ${fmtWhen(job.last_run)}`,
                job.next_runs.length > 0 && `Next run: ${fmtWhen(job.next_runs[0])}`
              ].filter(Boolean).join('  ·  ')
            }),
            job.enabled && job.schedule !== '@reboot' && week && jsx(WeekGrid, {
              rowHeight: 6, labelWidth: 24, nowM,
              rows: week.map((d, i) => ({ label: d.dow, runs: job.week_runs[i] || [] }))
            })
          ]
        }),
      job.warnings.map((w, i) => jsx('div', { key: 'w' + i, style: { fontSize: 12, color: C.warn }, children: `⚠ ${w}` })),
      !job.error && jsx('button', {
        type: 'button', onClick: () => setOpen(!open),
        style: { alignSelf: 'flex-start', fontSize: 12, color: C.t3, background: 'none', border: 0, padding: 0, cursor: 'pointer' },
        children: open ? '▾ Less' : '▸ Details'
      }),
      open && jsxs('div', {
        style: { fontSize: 12, color: C.t3, display: 'flex', flexDirection: 'column', gap: 4, paddingLeft: 12 },
        children: [
          jsx('div', { children: 'Steps:' }),
          ...job.command_steps.map((s, i) => jsx('div', { key: 's' + i, children: `${i + 1}. ${s}` })),
          job.next_runs.length > 1 && jsx('div', { style: { marginTop: 4 }, children: 'Upcoming runs:' }),
          ...(job.next_runs.length > 1 ? job.next_runs.map((r, i) => jsx('div', { key: 'r' + i, children: `· ${fmtWhen(r)}` })) : []),
          job.runs_seen > 0 && jsx('div', { style: { marginTop: 4 }, children: `Cron log: ${job.runs_seen} runs, ${job.failures_seen} failed (last 7 days)` }),
          job.stdin && jsx('div', { children: `stdin: ${job.stdin}` }),
          jsx('div', { style: { fontFamily: mono }, children: `${job.source === 'user' ? 'crontab -l' : job.source}, line ${job.line_no}` })
        ]
      })
    ]
  })
}

function useJobs(ctx, source) {
  return useQuery({
    queryKey: ['crontab-monitor', 'jobs', source],
    queryFn: () => ctx.rest(`/jobs?source=${source}&next=5`),
    refetchInterval: 60_000
  })
}

function matchStatus(j, status) {
  if (status === 'active') return j.enabled && !j.error
  if (status === 'disabled') return !j.enabled
  if (status === 'failed') return j.status === 'failed'
  if (status === 'invalid') return !!j.error
  if (status === 'warn') return j.warnings.length > 0
  return true
}

function CrontabPage({ ctx }) {
  const [source, setSource] = useState('user')
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('all')
  const { data, isLoading, error, refetch, isFetching } = useJobs(ctx, source)
  const nowM = serverNowMinute(data)

  const groups = useMemo(() => {
    if (!data) return []
    const needle = q.trim().toLowerCase()
    return data.crontabs.map(c => ({
      ...c,
      jobs: c.jobs.filter(j =>
        matchStatus(j, status) &&
        (!needle || [j.command, j.schedule, j.label, j.schedule_text, j.command_text]
          .some(s => s && s.toLowerCase().includes(needle))))
    }))
  }, [data, q, status])

  // Week grid: every active, valid job, whatever filter is picked.
  const weekRows = useMemo(() => {
    if (!data || !data.week) return []
    const active = data.crontabs.flatMap(c => c.jobs.filter(j => j.enabled && !j.error && j.week_runs.length))
    return data.week.map((d, i) => {
      const runs = [], labels = []
      active.forEach(j => (j.week_runs[i] || []).forEach(m => { runs.push(m); labels.push(j.label || j.command) }))
      return { label: d.label, runs, labels }
    })
  }, [data])

  const s = data && data.summary
  const btn = active => ({
    fontSize: 12, padding: '3px 10px', borderRadius: 6, cursor: 'pointer',
    border: `1px solid ${active ? C.accent : C.stroke}`, color: active ? C.accent : C.t2, background: 'transparent'
  })

  return jsxs('div', {
    className: 'h-full',
    style: { height: '100%', overflow: 'auto', padding: 16, display: 'flex', flexDirection: 'column', gap: 12 },
    children: [
      jsxs('div', {
        style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' },
        children: [
          jsx('div', { style: { fontSize: 16, fontWeight: 600, color: C.t1, marginRight: 8 }, children: 'Crontab Monitor' }),
          ...['user', 'system', 'all'].map(k => jsx('button', {
            key: k, type: 'button', style: btn(source === k), onClick: () => setSource(k),
            children: { user: 'crontab -l', system: '/etc/cron*', all: 'All' }[k]
          })),
          jsx('input', {
            value: q, onChange: e => setQ(e.target.value), placeholder: 'Search…',
            style: { fontSize: 12, padding: '3px 8px', borderRadius: 6, border: `1px solid ${C.stroke}`, background: 'transparent', color: C.t1, width: 160 }
          }),
          jsx('button', { type: 'button', style: btn(false), onClick: () => refetch(), children: isFetching ? '…' : 'Refresh' })
        ]
      }),
      s && jsxs('div', {
        style: { display: 'flex', gap: 8, flexWrap: 'wrap' },
        children: [
          ...[
            ['all', `All ${s.total}`, null],
            ['active', `Active ${s.active}`, null],
            s.disabled > 0 && ['disabled', `Disabled ${s.disabled}`, null],
            s.failed > 0 && ['failed', `Failed ${s.failed}`, C.fail],
            s.errors > 0 && ['invalid', `Invalid ${s.errors}`, C.fail],
            s.warnings > 0 && ['warn', `Warnings ${s.warnings}`, C.warn]
          ].filter(Boolean).map(([k, text, color]) => jsx(FilterChip, {
            key: k, active: status === k, color, onClick: () => setStatus(k), children: text
          })),
          s.next && jsx(Chip, { children: `Next: ${fmtWhen(s.next.at)} · ${s.next.label || s.next.command}`.slice(0, 100) })
        ]
      }),
      weekRows.length > 0 && jsxs('div', {
        style: { display: 'flex', flexDirection: 'column', gap: 4 },
        children: [
          jsx('div', { style: { fontSize: 12, color: C.t3 }, children: 'Next 7 days — active jobs (blue: run, dashed: now)' }),
          jsx(WeekGrid, { rows: weekRows, rowHeight: 16, labelWidth: 64, nowM, axis: true })
        ]
      }),
      isLoading && jsx('div', { style: { color: C.t3, fontSize: 13 }, children: 'Loading…' }),
      error && jsx('div', {
        style: { color: C.fail, fontSize: 13 },
        children: `Could not reach the plugin backend: ${error.message || error}. Check that crontab-monitor is in plugins.enabled in config.yaml and restart the gateway.`
      }),
      data && data.errors.map((e, i) => jsx('div', { key: 'e' + i, style: { color: C.fail, fontSize: 13 }, children: `${e.source}: ${e.error}` })),
      data && s.total === 0 && data.errors.length === 0 &&
        jsx('div', { style: { color: C.t3, fontSize: 13 }, children: 'No cron jobs found.' }),
      ...groups.filter(g => g.jobs.length > 0).map(g => jsxs('div', {
        key: g.source,
        style: { display: 'flex', flexDirection: 'column', gap: 8 },
        children: [
          jsxs('div', {
            style: { fontSize: 12, color: C.t3, fontFamily: mono },
            children: [
              g.source === 'user' ? 'crontab -l' : g.source,
              Object.keys(g.env || {}).length > 0 && `  ·  ${Object.entries(g.env).map(([k, v]) => `${k}=${v}`).join('  ')}`
            ]
          }),
          ...g.jobs.map(j => jsx(JobCard, {
            key: `${g.source}:${j.line_no}`, ctx, job: j, week: data.week, nowM, onChanged: refetch
          }))
        ]
      })),
      data && data.run_parts && Object.keys(data.run_parts).length > 0 && jsxs('div', {
        style: { fontSize: 12, color: C.t3, display: 'flex', flexDirection: 'column', gap: 2 },
        children: [
          jsx('div', { children: 'run-parts folders (/etc/cron.*):' }),
          ...Object.entries(data.run_parts).map(([k, v]) => jsx('div', { key: k, style: { fontFamily: mono }, children: `cron.${k}: ${v.join(', ') || '(empty)'}` }))
        ]
      }),
      data && jsx('div', {
        style: { fontSize: 11, color: C.t3 },
        children: data.history_source
          ? `Run history from ${data.history_source}. Exit codes are logged only if cron runs with -L 5 or higher (Debian/Ubuntu).`
          : 'No cron log found — last run and exit status are unavailable. Missing or non-executable scripts are still flagged.'
      })
    ]
  })
}

function NextChip({ ctx }) {
  const { data } = useJobs(ctx, 'user')
  const next = data && data.summary && data.summary.next
  if (!next) return null
  return jsx('button', {
    type: 'button', onClick: () => host.navigate(PATH), title: next.command,
    style: { fontSize: 11, padding: '0 6px', color: C.t3, background: 'none', border: 0, cursor: 'pointer' },
    children: `⏰ ${fmtWhen(next.at)}`
  })
}

export default {
  id: 'crontab-monitor',
  name: 'Crontab Monitor',
  register(ctx) {
    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: PATH }, render: () => jsx(CrontabPage, { ctx }) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, data: { path: PATH, label: 'Crontab', codicon: 'watch' } },
      {
        id: 'open', area: PALETTE_AREA,
        data: { id: 'crontab-monitor.open', label: 'Open Crontab Monitor', keywords: ['cron', 'crontab', 'schedule'], run: () => host.navigate(PATH) }
      },
      { id: 'next', area: STATUSBAR_AREAS.right, order: 140, render: () => jsx(NextChip, { ctx }) }
    ])
  }
}
