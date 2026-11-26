import { SUSPECT_COLORS, TYPE_COLORS } from './GraphView.jsx'

const fmt = (n) => (n == null ? '–' : Number(n).toLocaleString())
const day = (iso) => (iso ? String(iso).slice(0, 10) : '')

function Counts({ s }) {
  if (!s) return <p className="muted">no interactions in this direction</p>
  return (
    <div className="counts">
      {['replies', 'retweets', 'quotes', 'mentions'].map((k) => (
        <span key={k} className={s[k] ? '' : 'zero'}><b>{s[k]}</b> {k}</span>
      ))}
      <span className="score">score {s.weighted_score}</span>
    </div>
  )
}

function Evidence({ items }) {
  if (!items?.length) return null
  return (
    <ul className="evidence">
      {items.slice(0, 8).map((e, i) => (
        <li key={i}>
          <span className="chip" style={{ background: TYPE_COLORS[e.type] }}>{e.type}</span>
          <span className="who">@{e.actor} → @{e.target}</span> <span className="muted">{day(e.created_at)}</span>
          {e.text && <p>{e.text.length > 160 ? e.text.slice(0, 160) + '…' : e.text}</p>}
          <a href={e.comment_url || e.post_url} target="_blank" rel="noreferrer">open on X ↗</a>
        </li>
      ))}
      {items.length > 8 && <li className="muted">+ {items.length - 8} more in the JSON result</li>}
    </ul>
  )
}

function Directed({ title, stats }) {
  return (
    <div className="block">
      <h4>{title}</h4>
      <Counts s={stats} />
      <Evidence items={stats?.evidence} />
    </div>
  )
}

function Overview({ result }) {
  const m = result.meta
  const o = m.options || {}
  return (
    <>
      <h3>Overview</h3>
      {result.suspect_links.map((l) => (
        <div key={l.a + l.b} className="block">
          <h4>@{l.a} ↔ @{l.b}</h4>
          <p className="muted">{l.total_interactions} interactions · score {l.weighted_score}</p>
          <Counts s={l.a_to_b} />
          <p className="muted">@{l.a} → @{l.b}</p>
          <Counts s={l.b_to_a} />
          <p className="muted">@{l.b} → @{l.a}</p>
        </div>
      ))}
      {result.common_interactors.length > 0 && (
        <div className="block">
          <h4>Common interactors</h4>
          {result.common_interactors.map((c) => (
            <p key={c.username}>@{c.username} <span className="muted">· {c.connected_suspects.map((x) => '@' + x).join(', ')} · score {c.weighted_score}</span></p>
          ))}
        </div>
      )}
      <div className="block">
        <h4>This run</h4>
        <p className="muted">
          twitterapi.io calls: <b>{m.api_requests_this_run}</b> (~{fmt(m.estimated_credits_this_run)} credits) · official X calls: <b>{m.official_x_requests_this_run}</b>
        </p>
        <p className="muted">
          served from MongoDB: {Object.entries(m.served_from_cache).map(([u, v]) => `@${u} ${v ? '✓' : '✗'}`).join('  ')}
        </p>
        <p className="muted">limits: {o.posts_limit} posts · {o.replies_per_post} replies/post · {o.retweeter_pages} retweeter pages · top {o.top_n}{o.fetch_quotes ? ` · ${o.quotes_per_post} quotes/post` : ''}</p>
        {m.warnings.map((w, i) => <p key={i} className="warn">⚠ {w}</p>)}
        {m.limitations.map((w, i) => <p key={i} className="muted small">{w}</p>)}
      </div>
    </>
  )
}

function SuspectCard({ result, id, onSelect }) {
  const acc = result.accounts[id]
  const p = acc.profile
  const color = SUSPECT_COLORS[Object.keys(result.accounts).indexOf(id) % SUSPECT_COLORS.length]
  const tops = result.top_interactors[id] || []
  return (
    <>
      <div className="profile">
        {p.profile_picture && <img src={p.profile_picture} alt="" onError={(e) => { e.currentTarget.style.display = "none" }} style={{ borderColor: color }} />}
        <div>
          <h3>{p.name}</h3>
          <a href={p.profile_url || `https://x.com/${id}`} target="_blank" rel="noreferrer">@{id} ↗</a>
        </div>
      </div>
      {p.bio && <p>{p.bio}</p>}
      <div className="kv">
        <span>followers<b>{fmt(p.followers)}</b></span>
        <span>following<b>{fmt(p.following)}</b></span>
        <span>posts<b>{fmt(p.posts_count)}</b></span>
        <span>joined<b>{day(p.created_at) || '–'}</b></span>
      </div>
      {p.location && <p className="muted">📍 {p.location}</p>}
      {p.website && <p className="muted"><a href={p.website} target="_blank" rel="noreferrer">{p.website}</a></p>}
      <p className="muted">{acc.posts_analyzed} posts analysed{acc.timeline_exhausted ? ' (whole timeline)' : ''}</p>
      <div className="block">
        <h4>Top {tops.length} interactors</h4>
        {tops.map((t) => (
          <button key={t.username} className="row" onClick={() => onSelect({ type: 'node', id: t.username })}>
            <span>@{t.username}</span>
            <span className="muted">in {t.inbound?.total || 0} · out {t.outbound?.total || 0} · score {t.weighted_score}</span>
          </button>
        ))}
        {!tops.length && <p className="muted">none found</p>}
      </div>
    </>
  )
}

function InteractorCard({ result, id }) {
  const suspects = Object.keys(result.accounts)
  const node = result.graph.nodes.find((n) => n.id === id)
  return (
    <>
      <div className="profile">
        {node?.profile_picture && <img src={node.profile_picture} alt="" onError={(e) => { e.currentTarget.style.display = "none" }} />}
        <div>
          <h3>{node?.label || id}</h3>
          <a href={`https://x.com/${id}`} target="_blank" rel="noreferrer">@{id} ↗</a>
        </div>
      </div>
      {suspects.map((s) => {
        const row = (result.top_interactors[s] || []).find((t) => t.username === id)
        if (!row) return null
        return (
          <div key={s} className="block">
            <h4>with @{s}</h4>
            <Directed title={`@${id} → @${s}`} stats={row.inbound} />
            <Directed title={`@${s} → @${id}`} stats={row.outbound} />
          </div>
        )
      })}
    </>
  )
}

function EdgeCard({ result, sel }) {
  const { source, target } = sel
  const accounts = result.accounts
  let stats = null
  if (accounts[source] && accounts[target]) {
    const l = result.suspect_links.find((x) => (x.a === source && x.b === target) || (x.a === target && x.b === source))
    stats = l && (l.a === source ? l.a_to_b : l.b_to_a)
  } else if (accounts[source]) {
    stats = (result.top_interactors[source] || []).find((t) => t.username === target)?.outbound
  } else if (accounts[target]) {
    stats = (result.top_interactors[target] || []).find((t) => t.username === source)?.inbound
  }
  const g = result.graph.edges.find((e) => e.source === source && e.target === target)
  return (
    <>
      <h3>@{source} → @{target}</h3>
      <Counts s={stats || g} />
      {!stats?.evidence?.length && <p className="muted small">No per-tweet evidence stored for links between two non-suspect users; counts only.</p>}
      <Evidence items={stats?.evidence} />
    </>
  )
}

export default function Details({ result, selected, onSelect }) {
  if (!result) return <p className="muted">Run an analysis to see profiles, evidence and links here.</p>
  let body
  if (!selected) body = <Overview result={result} />
  else if (selected.type === 'edge') body = <EdgeCard result={result} sel={selected} />
  else if (result.accounts[selected.id]) body = <SuspectCard result={result} id={selected.id} onSelect={onSelect} />
  else body = <InteractorCard result={result} id={selected.id} />
  return (
    <>
      {selected && <button className="back" onClick={() => onSelect(null)}>← overview</button>}
      {body}
    </>
  )
}
