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
import { jsx as _jsx, jsxs as _jsxs, Fragment } from 'react/jsx-runtime'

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
  danger: 'var(--ui-danger, #dc2626)',
  run: '#3b82f6'  // run time marks on the 24h bar (blue)
}
const mono = 'ui-monospace, SFMono-Regular, Menlo, monospace'

function fmtRun(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  const diff = Math.round((d.getTime() - Date.now()) / 60000)
  let rel
  if (diff < 1) rel = '곧'
  else if (diff < 60) rel = `${diff}분 후`
  else if (diff < 1440) rel = `${Math.floor(diff / 60)}시간 ${diff % 60}분 후`
  else rel = `${Math.floor(diff / 1440)}일 후`
  const p = n => String(n).padStart(2, '0')
  return `${d.getMonth() + 1}/${d.getDate()} ${p(d.getHours())}:${p(d.getMinutes())} (${rel})`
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

const p2 = n => String(n).padStart(2, '0')
const hm = m => `${p2(Math.floor(m / 60))}:${p2(m % 60)}`

// 24h bar: hour grid, a blue line per run today, a gray dashed line at "now".
// marks: [{ m: minutesSinceMidnight, label?: string }]
function DayBar({ marks, height = 18, showLabels = false }) {
  const now = new Date()
  const nowM = now.getHours() * 60 + now.getMinutes()
  const many = marks.length > 300
  const grid = []
  for (let h = 0; h <= 24; h++) {
    grid.push(jsx('line', {
      key: 'g' + h, x1: h * 60, x2: h * 60, y1: h % 6 === 0 ? 0 : height * 0.55, y2: height,
      stroke: C.stroke, strokeWidth: 1, vectorEffect: 'non-scaling-stroke'
    }))
  }
  const lines = marks.map((mk, i) => jsx('line', {
    key: 'r' + i, x1: mk.m + 0.5, x2: mk.m + 0.5, y1: 2, y2: height - 2,
    stroke: C.run, strokeWidth: many ? 1 : 2, vectorEffect: 'non-scaling-stroke',
    children: many ? undefined : jsx('title', { children: `${hm(mk.m)}${mk.label ? ' · ' + mk.label : ''}` })
  }))
  return jsxs('div', {
    style: { display: 'flex', flexDirection: 'column', gap: 2 },
    children: [
      jsx('svg', {
        viewBox: `0 0 1440 ${height}`, preserveAspectRatio: 'none', width: '100%', height,
        style: { display: 'block', border: `1px solid ${C.stroke}`, borderRadius: 4 },
        children: [
          ...grid,
          ...lines,
          jsx('line', {
            key: 'now', x1: nowM, x2: nowM, y1: 0, y2: height, stroke: C.t3, strokeWidth: 1,
            strokeDasharray: '3 2', vectorEffect: 'non-scaling-stroke',
            children: jsx('title', { children: `지금 ${hm(nowM)}` })
          })
        ]
      }),
      showLabels && jsx('div', {
        style: { position: 'relative', height: 14, fontSize: 10, color: C.t3 },
        children: [0, 3, 6, 9, 12, 15, 18, 21, 24].map(h => jsx('span', {
          key: h,
          style: {
            position: 'absolute', left: `${(h / 24) * 100}%`, whiteSpace: 'nowrap',
            transform: h === 0 ? 'none' : h === 24 ? 'translateX(-100%)' : 'translateX(-50%)'
          },
          children: `${h}시`
        }))
      })
    ]
  })
}

function JobCard({ job }) {
  const [open, setOpen] = useState(false)
  const dim = !job.enabled
  return jsxs('div', {
    style: {
      border: `1px solid ${job.error ? C.danger : C.stroke}`, borderRadius: 8,
      padding: '10px 12px', opacity: dim ? 0.55 : 1, display: 'flex', flexDirection: 'column', gap: 6
    },
    children: [
      job.label && jsx('div', { style: { fontSize: 12, color: C.t3 }, children: `# ${job.label}` }),
      jsxs('div', {
        style: { display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap' },
        children: [
          jsx('code', { style: { fontFamily: mono, fontSize: 13, color: C.accent, whiteSpace: 'nowrap' }, children: job.schedule || '—' }),
          jsx('code', { style: { fontFamily: mono, fontSize: 13, color: C.t1, wordBreak: 'break-all', flex: 1 }, children: job.command }),
          !job.enabled && jsx(Chip, { children: '비활성(주석)' }),
          job.user && jsx(Chip, { children: job.user })
        ]
      }),
      job.error
        ? jsx('div', { style: { fontSize: 13, color: C.danger }, children: `✗ 파싱 오류: ${job.error}` })
        : jsxs(Fragment, {
          children: [
            jsx('div', { style: { fontSize: 13, color: C.t2 }, children: `⏰ ${job.schedule_text}` }),
            jsx('div', { style: { fontSize: 13, color: C.t2 }, children: `▶ ${job.command_text}` }),
            job.enabled && job.next_runs.length > 0 &&
              jsx('div', { style: { fontSize: 12, color: C.t3 }, children: `다음 실행: ${fmtRun(job.next_runs[0])}` }),
            job.enabled && job.schedule !== '@reboot' && (job.today_runs.length > 0
              ? jsx(DayBar, { marks: job.today_runs.map(m => ({ m })), height: 14 })
              : jsx('div', { style: { fontSize: 12, color: C.t3 }, children: '오늘은 실행 안 함' }))
          ]
        }),
      job.warnings.map((w, i) => jsx('div', { key: i, style: { fontSize: 12, color: C.warn }, children: `⚠ ${w}` })),
      !job.error && jsx('button', {
        type: 'button', onClick: () => setOpen(!open),
        style: { alignSelf: 'flex-start', fontSize: 12, color: C.t3, background: 'none', border: 0, padding: 0, cursor: 'pointer' },
        children: open ? '▾ 접기' : '▸ 자세히'
      }),
      open && jsxs('div', {
        style: { fontSize: 12, color: C.t3, display: 'flex', flexDirection: 'column', gap: 4, paddingLeft: 12 },
        children: [
          jsx('div', { children: '명령 단계:' }),
          ...job.command_steps.map((s, i) => jsx('div', { key: 's' + i, children: `${i + 1}. ${s}` })),
          job.next_runs.length > 1 && jsx('div', { style: { marginTop: 4 }, children: '다음 실행 시각:' }),
          ...(job.next_runs.length > 1 ? job.next_runs.map((r, i) => jsx('div', { key: 'r' + i, children: `· ${fmtRun(r)}` })) : []),
          job.stdin && jsx('div', { children: `표준입력: ${job.stdin}` }),
          jsx('div', { style: { fontFamily: mono }, children: `${job.source} : ${job.line_no}행` })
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
  if (status === 'error') return !!j.error
  if (status === 'warn') return j.warnings.length > 0
  return true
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

function CrontabPage({ ctx }) {
  const [source, setSource] = useState('user')
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('all')
  const { data, isLoading, error, refetch, isFetching } = useJobs(ctx, source)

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
            children: { user: 'crontab -l', system: '/etc/cron*', all: '전체' }[k]
          })),
          jsx('input', {
            value: q, onChange: e => setQ(e.target.value), placeholder: '검색…',
            style: { fontSize: 12, padding: '3px 8px', borderRadius: 6, border: `1px solid ${C.stroke}`, background: 'transparent', color: C.t1, width: 160 }
          }),
          jsx('button', { type: 'button', style: btn(false), onClick: () => refetch(), children: isFetching ? '…' : '새로고침' })
        ]
      }),
      s && jsxs('div', {
        style: { display: 'flex', gap: 8, flexWrap: 'wrap' },
        children: [
          ...[
            ['all', `전체 ${s.total}`, null],
            ['active', `활성 ${s.active}`, null],
            s.disabled > 0 && ['disabled', `비활성 ${s.disabled}`, null],
            s.errors > 0 && ['error', `오류 ${s.errors}`, C.danger],
            s.warnings > 0 && ['warn', `경고 ${s.warnings}`, C.warn]
          ].filter(Boolean).map(([k, text, color]) => jsx(FilterChip, {
            key: k, active: status === k, color, onClick: () => setStatus(k), children: text
          })),
          s.next && jsx(Chip, { children: `다음: ${fmtRun(s.next.at)} · ${s.next.label || s.next.command}`.slice(0, 90) })
        ]
      }),
      data && jsxs('div', {
        style: { display: 'flex', flexDirection: 'column', gap: 4 },
        children: [
          jsx('div', { style: { fontSize: 12, color: C.t3 }, children: '오늘 24시간 실행 시각 — 활성 작업만 (파란 선: 실행, 회색 점선: 지금)' }),
          jsx(DayBar, {
            height: 28, showLabels: true,
            marks: data.crontabs.flatMap(g => g.jobs.filter(j => j.enabled && !j.error)
              .flatMap(j => j.today_runs.map(m => ({ m, label: j.label || j.command }))))
          })
        ]
      }),
      isLoading && jsx('div', { style: { color: C.t3, fontSize: 13 }, children: '불러오는 중…' }),
      error && jsx('div', {
        style: { color: C.danger, fontSize: 13 },
        children: `백엔드에 연결하지 못했습니다: ${error.message || error}. config.yaml 의 plugins.enabled 에 crontab-monitor 를 넣고 게이트웨이를 재시작했는지 확인하세요.`
      }),
      data && data.errors.map((e, i) => jsx('div', { key: 'e' + i, style: { color: C.danger, fontSize: 13 }, children: `${e.source}: ${e.error}` })),
      data && s.total === 0 && data.errors.length === 0 &&
        jsx('div', { style: { color: C.t3, fontSize: 13 }, children: '등록된 크론 작업이 없습니다.' }),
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
          ...g.jobs.map(j => jsx(JobCard, { key: `${g.source}:${j.line_no}`, job: j }))
        ]
      })),
      data && data.run_parts && Object.keys(data.run_parts).length > 0 && jsxs('div', {
        style: { fontSize: 12, color: C.t3, display: 'flex', flexDirection: 'column', gap: 2 },
        children: [
          jsx('div', { children: 'run-parts 디렉터리 (/etc/cron.*):' }),
          ...Object.entries(data.run_parts).map(([k, v]) => jsx('div', { key: k, style: { fontFamily: mono }, children: `cron.${k}: ${v.join(', ') || '(비어 있음)'}` }))
        ]
      }),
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
    children: `⏰ ${fmtRun(next.at)}`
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
        data: { id: 'crontab-monitor.open', label: 'Open Crontab Monitor', keywords: ['cron', 'crontab', '크론'], run: () => host.navigate(PATH) }
      },
      { id: 'next', area: STATUSBAR_AREAS.right, order: 140, render: () => jsx(NextChip, { ctx }) }
    ])
  }
}
