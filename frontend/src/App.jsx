import { useCallback, useEffect, useRef, useState } from 'react'
import { deleteCache, getCache, getJob, getPlan, getUsage, startJob } from './api.js'
import GraphView from './GraphView.jsx'
import Details from './Details.jsx'

const DEFAULTS = {
  posts_limit: 50,
  replies_per_post: 60,
  retweeter_pages: 2,
  top_n: 5,
  fetch_replies: true,
  fetch_retweeters: true,
  fetch_quotes: false,
  quotes_per_post: 20,
  force_refresh: false,
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

function Num({ label, value, onChange, min = 1, max, step = 1, hint }) {
  return (
    <label className="field">
      <span>{label}{hint && <small> {hint}</small>}</span>
      <input type="number" min={min} max={max} step={step} value={value}
        onChange={(e) => onChange(e.target.value === '' ? '' : Number(e.target.value))} />
    </label>
  )
}

function Check({ label, checked, onChange, warn }) {
  return (
    <label className={'check' + (warn ? ' warn' : '')}>
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} /> {label}
    </label>
  )
}

export default function App() {
  const [names, setNames] = useState([])
  const [draft, setDraft] = useState('')
  const [o, setO] = useState(DEFAULTS)
  const [busy, setBusy] = useState(false)
  const [progress, setProgress] = useState([])
  const [error, setError] = useState(null)
  const [plan, setPlan] = useState(null)
  const [result, setResult] = useState(null)
  const [selected, setSelected] = useState(null)
  const [cache, setCache] = useState([])
  const [usage, setUsage] = useState(null)
  const alive = useRef(true)
  const set = (k) => (v) => setO((p) => ({ ...p, [k]: v }))

  const refresh = useCallback(async () => {
    try {
      const [c, u] = await Promise.all([getCache(), getUsage()])
      if (alive.current) {
        setCache(c)
        setUsage(u)
      }
    } catch { /* backend offline: shown on first action */ }
  }, [])
  useEffect(() => {
    alive.current = true
    refresh()
    return () => { alive.current = false }
  }, [refresh])

  const clean = (x) => x.trim().replace(/^https?:\/\/(www\.)?(x|twitter)\.com\//i, '').split(/[/?]/)[0].replace(/^@/, '').toLowerCase()
  const addNames = (text) => {
    const found = text.split(/[\s,]+/).map(clean).filter(Boolean)
    if (found.length) setNames((p) => [...new Set([...p, ...found])])
    setDraft('')
  }

  const body = (extra = {}) => ({
    usernames: draft.trim() ? [...new Set([...names, ...draft.split(/[\s,]+/).map(clean).filter(Boolean)])] : names,
    posts_limit: Number(o.posts_limit) || DEFAULTS.posts_limit,
    replies_per_post: Number(o.replies_per_post) || DEFAULTS.replies_per_post,
    retweeter_pages: Number(o.retweeter_pages) || DEFAULTS.retweeter_pages,
    top_n: Number(o.top_n) || DEFAULTS.top_n,
    quotes_per_post: Number(o.quotes_per_post) || DEFAULTS.quotes_per_post,
    fetch_replies: o.fetch_replies,
    fetch_retweeters: o.fetch_retweeters,
    fetch_quotes: o.fetch_quotes,
    force_refresh: o.force_refresh,
    cache_only: false,
    ...extra,
  })

  const estimate = async () => {
    setError(null)
    try {
      const b = body()
      if (b.usernames.length < 1) throw new Error('add at least one username')
      setPlan(await getPlan(b))
    } catch (e) { setError(e.message) }
  }

  const run = async ({ cacheOnly = false } = {}) => {
    setError(null)
    setPlan(null)
    const b = body({ cache_only: cacheOnly })
    if (b.usernames.length < 1) return setError('add at least one username')
    try {
      if (!cacheOnly) {
        const p = await getPlan(b)
        if ((p.twitterapi_calls > 0 || o.force_refresh) &&
          !window.confirm(`This run needs ~${p.twitterapi_calls} twitterapi.io calls (≈ ${p.credits_estimate.toLocaleString()} credits)` +
            `${o.force_refresh ? ' — FORCE REFRESH re-fetches everything' : ''}.\nRest comes from MongoDB. Continue?`)) return
      }
      setBusy(true)
      setProgress([])
      const job = await startJob(b)
      for (;;) {
        await sleep(1500)
        const j = await getJob(job.job_id)
        if (!alive.current) return
        setProgress(j.progress)
        if (j.status === 'completed') {
          setResult(j.result)
          setSelected(null)
          break
        }
        if (j.status === 'failed') throw new Error(j.error || 'job failed')
      }
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
      refresh()
    }
  }

  const removeCache = async (u) => {
    if (!window.confirm(`Delete cached data for @${u}? Next run re-fetches it (costs credits).`)) return
    await deleteCache(u)
    refresh()
  }

  return (
    <div className="app">
      <header>
        <h1>X Interaction Graph</h1>
        {usage && (
          <span className="usage" title="Counted in MongoDB per UTC day">
            today: {usage.requests} calls · ~{usage.credits_estimate.toLocaleString()} credits
            {usage.daily_credit_budget ? ` / ${usage.daily_credit_budget.toLocaleString()} budget` : ''}
          </span>
        )}
      </header>

      <aside className="side">
        <h2>Users</h2>
        <div className="chips">
          {names.map((n) => (
            <span key={n} className="chip-user">@{n}<button onClick={() => setNames(names.filter((x) => x !== n))}>×</button></span>
          ))}
        </div>
        <input className="name-input" placeholder="username or x.com link, Enter to add" value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); addNames(draft) } }}
          onBlur={() => draft.trim() && addNames(draft)} />

        <h2>Limits</h2>
        <div className="grid">
          <Num label="Posts per user" value={o.posts_limit} onChange={set('posts_limit')} max={1000} step={10} />
          <Num label="Replies per post" value={o.replies_per_post} onChange={set('replies_per_post')} max={500} step={20} hint="(20/page)" />
          <Num label="Retweeter pages" value={o.retweeter_pages} onChange={set('retweeter_pages')} max={10} hint="(~100/page)" />
          <Num label="Top interactors" value={o.top_n} onChange={set('top_n')} max={50} hint="(free)" />
        </div>
        <Check label="Replies (who commented)" checked={o.fetch_replies} onChange={set('fetch_replies')} />
        <Check label="Retweeters (who reposted)" checked={o.fetch_retweeters} onChange={set('fetch_retweeters')} />
        <Check label="Quote tweets (extra credits)" checked={o.fetch_quotes} onChange={set('fetch_quotes')} />
        {o.fetch_quotes && <Num label="Quotes per post" value={o.quotes_per_post} onChange={set('quotes_per_post')} max={200} step={20} />}
        <Check label="Force refresh (ignore cache, spends credits)" checked={o.force_refresh} onChange={set('force_refresh')} warn />
        <p className="muted small">Raising a limit later fetches only the missing pages. Top interactors is a pure read of cached data.</p>

        <div className="buttons">
          <button className="primary" disabled={busy} onClick={() => run()}>{busy ? 'Running…' : 'Run'}</button>
          <button disabled={busy} onClick={() => run({ cacheOnly: true })} title="Never calls any API">Cache only (free)</button>
          <button disabled={busy} onClick={estimate}>Estimate cost</button>
        </div>

        {plan && (
          <div className="box">
            <b>{plan.twitterapi_calls} twitterapi.io calls</b> (~{plan.credits_estimate.toLocaleString()} credits) · {plan.official_x_calls} official X call(s)
            {plan.users.flatMap((u) => u.notes.map((n, i) => <p key={u.username + i} className="muted small">@{u.username}: {n}</p>))}
            {plan.twitterapi_calls === 0 && <p className="muted small">Everything is already in MongoDB.</p>}
          </div>
        )}
        {error && <div className="box err">{error}</div>}
        {busy && progress.length > 0 && <pre className="progress">{progress.slice(-6).map((l) => l.slice(20)).join('\n')}</pre>}

        <h2>Cache (MongoDB)</h2>
        {cache.length === 0 && <p className="muted small">empty</p>}
        {cache.map((c) => (
          <div key={c.username} className="cache-row">
            <button className="link" onClick={() => setNames((p) => [...new Set([...p, c.username])])} title="add to users">@{c.username}</button>
            <span className="muted small">{c.posts_cached} posts · {c.replies_cached} replies · {c.retweeters_cached} rt{c.quotes_cached ? ` · ${c.quotes_cached} quotes` : ''}</span>
            <button className="x" onClick={() => removeCache(c.username)} title="delete cache">×</button>
          </div>
        ))}
      </aside>

      <main>
        {result
          ? <GraphView graph={result.graph} selected={selected} onSelect={setSelected} />
          : <div className="graph-empty">Add two (or more) usernames and press <b>Run</b>.<br />Big circles = your users, small circles = their top interactors.</div>}
      </main>

      <aside className="detail"><Details result={result} selected={selected} onSelect={setSelected} /></aside>
    </div>
  )
}
