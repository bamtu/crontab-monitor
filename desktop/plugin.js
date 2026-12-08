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
import { jsx, jsxs, Fragment } from 'react/jsx-runtime'

const PATH = '/crontab'
const C = {
  t1: 'var(--ui-text-primary, inherit)',
  t2: 'var(--ui-text-secondary, inherit)',
  t3: 'var(--ui-text-tertiary, #888)',
  stroke: 'var(--ui-stroke-secondary, rgba(127,127,127,.25))',
  accent: 'var(--ui-accent, #3b82f6)',
  warn: 'var(--ui-warning, #d97706)',
  danger: 'var(--ui-danger, #dc2626)'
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
              jsx('div', { style: { fontSize: 12, color: C.t3 }, children: `다음 실행: ${fmtRun(job.next_runs[0])}` })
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

function ExplainBox({ ctx }) {
  const [line, setLine] = useState('')
  const [res, setRes] = useState(null)
  const run = async () => {
    if (!line.trim()) return
    try {
      setRes(await ctx.rest('/explain', { method: 'POST', body: { line } }))
    } catch (e) {
      setRes({ error: String(e && e.message || e) })
    }
  }
  return jsxs('div', {
    style: { border: `1px dashed ${C.stroke}`, borderRadius: 8, padding: 10, display: 'flex', flexDirection: 'column', gap: 6 },
    children: [
      jsx('div', { style: { fontSize: 12, color: C.t3 }, children: '크론 표현식 해석기 — 예: */15 9-18 * * 1-5 /opt/check.sh' }),
      jsxs('div', {
        style: { display: 'flex', gap: 6 },
        children: [
          jsx('input', {
            value: line, onChange: e => setLine(e.target.value),
            onKeyDown: e => { if (e.key === 'Enter') run() },
            placeholder: '0 3 * * * /home/me/backup.sh',
            style: { flex: 1, fontFamily: mono, fontSize: 13, padding: '4px 8px', borderRadius: 6, border: `1px solid ${C.stroke}`, background: 'transparent', color: C.t1 }
          }),
          jsx('button', {
            type: 'button', onClick: run,
            style: { fontSize: 13, padding: '4px 10px', borderRadius: 6, border: `1px solid ${C.stroke}`, background: 'transparent', color: C.t1, cursor: 'pointer' },
            children: '해석'
          })
        ]
      }),
      res && (res.error
        ? jsx('div', { style: { fontSize: 13, color: C.danger }, children: res.error })
        : jsxs('div', {
          style: { fontSize: 13, color: C.t2, display: 'flex', flexDirection: 'column', gap: 2 },
          children: [
            jsx('div', { children: `⏰ ${res.schedule_text}` }),
            res.command_text && jsx('div', { children: `▶ ${res.command_text}` }),
            (res.next_runs || []).slice(0, 3).map((r, i) => jsx('div', { key: i, style: { fontSize: 12, color: C.t3 }, children: `· ${fmtRun(r)}` })),
            (res.warnings || []).map((w, i) => jsx('div', { key: 'w' + i, style: { fontSize: 12, color: C.warn }, children: `⚠ ${w}` }))
          ]
        }))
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

function CrontabPage({ ctx }) {
  const [source, setSource] = useState('user')
  const [q, setQ] = useState('')
  const [showDisabled, setShowDisabled] = useState(true)
  const { data, isLoading, error, refetch, isFetching } = useJobs(ctx, source)

  const groups = useMemo(() => {
    if (!data) return []
    const needle = q.trim().toLowerCase()
    return data.crontabs.map(c => ({
      ...c,
      jobs: c.jobs.filter(j =>
        (showDisabled || j.enabled) &&
        (!needle || [j.command, j.schedule, j.label, j.schedule_text, j.command_text]
          .some(s => s && s.toLowerCase().includes(needle))))
    }))
  }, [data, q, showDisabled])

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
          jsx('label', {
            style: { fontSize: 12, color: C.t3, display: 'flex', gap: 4, alignItems: 'center' },
            children: [jsx('input', { key: 'cb', type: 'checkbox', checked: showDisabled, onChange: e => setShowDisabled(e.target.checked) }), '비활성 포함']
          }),
          jsx('button', { type: 'button', style: btn(false), onClick: () => refetch(), children: isFetching ? '…' : '새로고침' })
        ]
      }),
      s && jsxs('div', {
        style: { display: 'flex', gap: 8, flexWrap: 'wrap' },
        children: [
          jsx(Chip, { children: `전체 ${s.total}` }),
          jsx(Chip, { color: C.accent, children: `활성 ${s.active}` }),
          s.disabled > 0 && jsx(Chip, { children: `비활성 ${s.disabled}` }),
          s.errors > 0 && jsx(Chip, { color: C.danger, children: `오류 ${s.errors}` }),
          s.warnings > 0 && jsx(Chip, { color: C.warn, children: `경고 ${s.warnings}` }),
          s.next && jsx(Chip, { children: `다음: ${fmtRun(s.next.at)} · ${s.next.label || s.next.command}`.slice(0, 90) })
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
      jsx(ExplainBox, { ctx })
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
