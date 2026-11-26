import { useEffect, useMemo, useRef, useState } from 'react'
import { forceSimulation, forceLink, forceManyBody, forceCollide, forceX, forceY } from 'd3-force'

export const SUSPECT_COLORS = ['#f97316', '#14b8a6', '#8b5cf6', '#ec4899', '#eab308', '#3b82f6']
export const TYPE_COLORS = { reply: '#3b82f6', retweet: '#22c55e', quote: '#a855f7', mention: '#94a3b8' }

function dominantType(e) {
  const s = { reply: e.replies * 3, quote: e.quotes * 3, retweet: e.retweets * 2, mention: e.mentions }
  return Object.entries(s).sort((a, b) => b[1] - a[1])[0][0]
}

function edgeGeometry(s, t, curv = 0.16) {
  const dx = t.x - s.x
  const dy = t.y - s.y
  const dist = Math.hypot(dx, dy) || 1
  const cx = (s.x + t.x) / 2 - (dy / dist) * dist * curv
  const cy = (s.y + t.y) / 2 + (dx / dist) * dist * curv
  const unit = (x, y) => {
    const l = Math.hypot(x, y) || 1
    return [x / l, y / l]
  }
  const [ax, ay] = unit(cx - s.x, cy - s.y)
  const [bx, by] = unit(cx - t.x, cy - t.y)
  const sx = s.x + ax * s.r
  const sy = s.y + ay * s.r
  const ex = t.x + bx * (t.r + 3)
  const ey = t.y + by * (t.r + 3)
  return {
    d: `M${sx},${sy} Q${cx},${cy} ${ex},${ey}`,
    lx: 0.25 * sx + 0.5 * cx + 0.25 * ex,
    ly: 0.25 * sy + 0.5 * cy + 0.25 * ey,
  }
}

export default function GraphView({ graph, selected, onSelect }) {
  const wrapRef = useRef(null)
  const svgRef = useRef(null)
  const simRef = useRef(null)
  const nodesRef = useRef([])
  const linksRef = useRef([])
  const dragRef = useRef(null)
  const neighborsRef = useRef({})
  const panRef = useRef(null)
  const viewRef = useRef({ x: 0, y: 0, k: 1 })
  const [, setTick] = useState(0)
  const [size, setSize] = useState({ w: 900, h: 620 })
  const [view, setViewState] = useState({ x: 0, y: 0, k: 1 })
  const [hover, setHover] = useState(null)
  const [badImg, setBadImg] = useState(() => new Set())

  const setView = (v) => {
    viewRef.current = v
    setViewState(v)
  }

  // ---- track container size (rounded so tiny resizes do not restart the layout)
  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const ro = new ResizeObserver(([entry]) => {
      const w = Math.max(360, Math.round(entry.contentRect.width / 40) * 40)
      const h = Math.max(380, Math.round(entry.contentRect.height / 40) * 40)
      setSize((p) => (p.w === w && p.h === h ? p : { w, h }))
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  // ---- wheel zoom (needs non-passive listener to stop page scroll)
  useEffect(() => {
    const svg = svgRef.current
    if (!svg) return
    const onWheel = (e) => {
      e.preventDefault()
      const rect = svg.getBoundingClientRect()
      const mx = e.clientX - rect.left
      const my = e.clientY - rect.top
      const { x, y, k } = viewRef.current
      const k2 = Math.min(4, Math.max(0.25, k * Math.exp(-e.deltaY * 0.0015)))
      setView({ k: k2, x: mx - ((mx - x) * k2) / k, y: my - ((my - y) * k2) / k })
    }
    svg.addEventListener('wheel', onWheel, { passive: false })
    return () => svg.removeEventListener('wheel', onWheel)
  }, [])

  // ---- build nodes/links + run force layout whenever the graph or size changes
  const meta = useMemo(() => {
    const suspects = graph.nodes.filter((n) => n.is_suspect).map((n) => n.id)
    const score = {}
    const touches = {}
    for (const e of graph.edges) {
      score[e.source] = (score[e.source] || 0) + e.weighted_score
      score[e.target] = (score[e.target] || 0) + e.weighted_score
      for (const [a, b] of [[e.source, e.target], [e.target, e.source]]) {
        if (suspects.includes(a)) (touches[b] ||= new Set()).add(a)
      }
    }
    return { suspects, score, touches }
  }, [graph])

  useEffect(() => {
    const { w, h } = size
    const { suspects, score, touches } = meta
    const n = suspects.length
    const bigR = n <= 2 ? 46 : n <= 4 ? 40 : 34
    const nodes = graph.nodes.map((nd) => {
      const si = suspects.indexOf(nd.id)
      const isSuspect = si >= 0
      const linked = touches[nd.id]
      const r = isSuspect ? bigR : 15 + Math.min(14, Math.sqrt(score[nd.id] || 1) * 2.2)
      const node = {
        id: nd.id,
        label: nd.label || nd.id,
        picture: nd.profile_picture,
        isSuspect,
        r,
        color: isSuspect ? SUSPECT_COLORS[si % SUSPECT_COLORS.length] : '#64748b',
        common: !isSuspect && linked && linked.size >= 2,
        ringColor: !isSuspect && linked && linked.size === 1 ? SUSPECT_COLORS[suspects.indexOf([...linked][0]) % SUSPECT_COLORS.length] : null,
        x: w / 2 + (Math.random() - 0.5) * 80,
        y: h / 2 + (Math.random() - 0.5) * 80,
      }
      if (isSuspect) {
        // big nodes pinned on an ellipse: 2 users = left/right, more users spread around
        const ang = n === 1 ? 0 : n === 2 ? Math.PI * (1 + si) : (2 * Math.PI * si) / n - Math.PI / 2
        const rx = n === 1 ? 0 : w * 0.3
        const ry = n === 1 ? 0 : h * 0.26
        node.fx = node.x = w / 2 + Math.cos(ang) * rx
        node.fy = node.y = h / 2 + Math.sin(ang) * ry
      }
      return node
    })
    const byId = Object.fromEntries(nodes.map((nd) => [nd.id, nd]))
    const links = graph.edges
      .filter((e) => byId[e.source] && byId[e.target])
      .map((e) => ({ ...e, source: byId[e.source], target: byId[e.target], type: dominantType(e) }))
    nodesRef.current = nodes
    linksRef.current = links
    const nb = {}
    for (const l of links) {
      ;(nb[l.source.id] ||= new Set()).add(l.target.id)
      ;(nb[l.target.id] ||= new Set()).add(l.source.id)
    }
    neighborsRef.current = nb

    const sim = forceSimulation(nodes)
      .force('link', forceLink(links).id((d) => d.id).distance(120).strength(0.12))
      .force('charge', forceManyBody().strength((d) => (d.isSuspect ? -700 : -240)))
      .force('collide', forceCollide((d) => d.r + 16))
      .force('x', forceX(w / 2).strength(0.035))
      .force('y', forceY(h / 2).strength(0.035))
      .on('tick', () => setTick((t) => (t + 1) % 1e9))
    simRef.current = sim
    return () => sim.stop()
  }, [graph, size, meta])

  const toGraph = (e) => {
    const rect = svgRef.current.getBoundingClientRect()
    const { x, y, k } = viewRef.current
    return [(e.clientX - rect.left - x) / k, (e.clientY - rect.top - y) / k]
  }

  // ---- node drag / click
  const onNodeDown = (e, nd) => {
    e.stopPropagation()
    e.currentTarget.setPointerCapture(e.pointerId)
    dragRef.current = { id: nd.id, sx: e.clientX, sy: e.clientY, moved: false }
  }
  const onNodeMove = (e, nd) => {
    const d = dragRef.current
    if (!d || d.id !== nd.id) return
    if (!d.moved && Math.hypot(e.clientX - d.sx, e.clientY - d.sy) < 4) return
    d.moved = true
    const [gx, gy] = toGraph(e)
    nd.fx = gx
    nd.fy = gy
    simRef.current?.alphaTarget(0.25).restart()
  }
  const onNodeUp = (e, nd) => {
    const d = dragRef.current
    dragRef.current = null
    if (!d) return
    if (d.moved) {
      if (!nd.isSuspect) {
        nd.fx = null
        nd.fy = null
      }
      simRef.current?.alphaTarget(0)
    } else {
      onSelect({ type: 'node', id: nd.id })
    }
  }

  // ---- background pan
  const onBgDown = (e) => {
    e.currentTarget.setPointerCapture(e.pointerId)
    panRef.current = { sx: e.clientX, sy: e.clientY, ox: viewRef.current.x, oy: viewRef.current.y, moved: false }
  }
  const onBgMove = (e) => {
    const p = panRef.current
    if (!p) return
    const dx = e.clientX - p.sx
    const dy = e.clientY - p.sy
    if (Math.hypot(dx, dy) > 3) p.moved = true
    setView({ ...viewRef.current, x: p.ox + dx, y: p.oy + dy })
  }
  const onBgUp = () => {
    if (panRef.current && !panRef.current.moved) onSelect(null)
    panRef.current = null
  }

  const nodes = nodesRef.current
  const links = linksRef.current
  const neighbors = neighborsRef.current
  const focus = hover || (selected?.type === 'node' ? selected.id : null)
  const nodeDim = (id) => focus && id !== focus && !neighbors[focus]?.has(id)
  const linkDim = (l) => focus && l.source.id !== focus && l.target.id !== focus

  if (!graph.nodes.length) {
    return <div className="graph-empty">No interactions found in the cached data.</div>
  }

  return (
    <div className="graph-wrap" ref={wrapRef}>
      <svg ref={svgRef} width="100%" height="100%" className="graph-svg">
        <defs>
          {Object.entries(TYPE_COLORS).map(([t, c]) => (
            <marker key={t} id={`arrow-${t}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="11" markerHeight="11" markerUnits="userSpaceOnUse" orient="auto">
              <path d="M0,0 L10,5 L0,10 z" fill={c} />
            </marker>
          ))}
        </defs>
        <rect width="100%" height="100%" fill="transparent" onPointerDown={onBgDown} onPointerMove={onBgMove} onPointerUp={onBgUp} style={{ cursor: 'grab' }} />
        <g transform={`translate(${view.x},${view.y}) scale(${view.k})`}>
          {links.map((l, i) => {
            const g = edgeGeometry(l.source, l.target)
            const sel = selected?.type === 'edge' && selected.source === l.source.id && selected.target === l.target.id
            const width = 1.2 + Math.min(6, Math.sqrt(l.weighted_score) * 0.9)
            return (
              <g key={`${l.source.id}>${l.target.id}`} opacity={linkDim(l) ? 0.12 : 1}>
                <path d={g.d} fill="none" stroke={TYPE_COLORS[l.type]} strokeWidth={sel ? width + 2 : width} markerEnd={`url(#arrow-${l.type})`} strokeLinecap="round" opacity={0.85} />
                <path d={g.d} fill="none" stroke="transparent" strokeWidth={16} style={{ cursor: 'pointer' }} onClick={() => onSelect({ type: 'edge', source: l.source.id, target: l.target.id })} />
                <g transform={`translate(${g.lx},${g.ly})`} style={{ pointerEvents: 'none' }}>
                  <rect x={-10} y={-8} width={20} height={16} rx={8} className="edge-pill" />
                  <text textAnchor="middle" dy="0.34em" className="edge-count">{l.total}</text>
                </g>
              </g>
            )
          })}
          {nodes.map((nd, i) => {
            const sel = selected?.type === 'node' && selected.id === nd.id
            const ring = nd.isSuspect ? nd.color : nd.common ? '#eab308' : nd.ringColor || '#94a3b8'
            return (
              <g key={nd.id} transform={`translate(${nd.x},${nd.y})`} opacity={nodeDim(nd.id) ? 0.2 : 1} style={{ cursor: 'pointer' }}
                onPointerDown={(e) => onNodeDown(e, nd)} onPointerMove={(e) => onNodeMove(e, nd)} onPointerUp={(e) => onNodeUp(e, nd)}
                onPointerEnter={() => setHover(nd.id)} onPointerLeave={() => setHover(null)}>
                <clipPath id={`clip-${i}`}><circle r={nd.r} /></clipPath>
                <circle r={nd.r + (sel ? 5 : 0)} fill="var(--panel)" stroke={ring} strokeWidth={nd.isSuspect ? 5 : nd.common ? 4 : 3} />
                <text textAnchor="middle" dy="0.35em" className="node-initial" style={{ fontSize: nd.r * 0.9 }}>{(nd.label || '?').slice(0, 1).toUpperCase()}</text>
                {nd.picture && !badImg.has(nd.id) && <image href={nd.picture} onError={() => setBadImg((p) => new Set(p).add(nd.id))} x={-nd.r} y={-nd.r} width={nd.r * 2} height={nd.r * 2} clipPath={`url(#clip-${i})`} preserveAspectRatio="xMidYMid slice" />}
                <text y={nd.r + 16} textAnchor="middle" className={nd.isSuspect ? 'node-label big' : 'node-label'}>
                  {nd.isSuspect ? nd.label : `@${nd.id}`}
                </text>
                {nd.isSuspect && <text y={nd.r + 32} textAnchor="middle" className="node-sub">@{nd.id}</text>}
              </g>
            )
          })}
        </g>
      </svg>

      <div className="zoom-box">
        <button onClick={() => setView({ ...viewRef.current, k: Math.min(4, viewRef.current.k * 1.25) })}>+</button>
        <button onClick={() => setView({ ...viewRef.current, k: Math.max(0.25, viewRef.current.k / 1.25) })}>−</button>
        <button onClick={() => setView({ x: 0, y: 0, k: 1 })}>⟲</button>
      </div>
      <div className="legend">
        {Object.entries(TYPE_COLORS).map(([t, c]) => (
          <span key={t}><i style={{ background: c }} />{t}</span>
        ))}
        <span><i className="ring gold" />common to 2+ users</span>
        <span className="hint">arrow = who → whom · number = interactions · drag nodes · scroll to zoom</span>
      </div>
    </div>
  )
}
