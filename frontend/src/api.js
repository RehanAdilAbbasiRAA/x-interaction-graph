const BASE = import.meta.env.VITE_API_BASE || ''

async function call(path, options) {
  const res = await fetch(BASE + path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  if (!res.ok) {
    let msg = res.statusText
    try {
      const body = await res.json()
      msg = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail ?? body)
    } catch { /* keep statusText */ }
    throw new Error(`${res.status} ${msg}`)
  }
  return res.json()
}

export const startJob = (body) => call('/api/v1/analysis', { method: 'POST', body: JSON.stringify(body) })
export const getJob = (id) => call(`/api/v1/analysis/${id}`)
export const getPlan = (body) => call('/api/v1/plan', { method: 'POST', body: JSON.stringify(body) })
export const getCache = () => call('/api/v1/cache')
export const deleteCache = (u) => call(`/api/v1/cache/${encodeURIComponent(u)}`, { method: 'DELETE' })
export const getUsage = () => call('/api/v1/usage')
