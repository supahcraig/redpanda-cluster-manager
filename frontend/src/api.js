const BASE = '/api'

async function request(method, path, body) {
  const opts = { method, headers: {} }
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  }
  const res = await fetch(`${BASE}${path}`, opts)
  if (res.status === 204) return null
  if (!res.ok) {
    const text = await res.text()
    let message = text
    try {
      const detail = JSON.parse(text).detail
      // FastAPI validation errors are a list of {loc, msg}
      message = Array.isArray(detail) ? detail.map(d => d.msg.replace(/^Value error, /, '')).join('; ') : (detail || text)
    } catch { /* use raw text */ }
    const err = new Error(message)
    err.status = res.status
    throw err
  }
  return res.json()
}

export const getMeta = () => request('GET', '/meta')
export const listFamilies = () => request('GET', '/families')
export const addFamily = (name) => request('POST', '/families', { name })
export const removeFamily = (name) => request('DELETE', `/families/${name}`)

// Private ranges allowed to call this API, and the private address they call it on.
export const listCallers = () => request('GET', '/callers')
export const addCaller = (name, ranges) => request('POST', '/callers', { name, ranges })
export const addCallerRange = (name, range) => request('POST', `/callers/${encodeURIComponent(name)}/ranges`, { range })
export const removeCallerRange = (name, range) =>
  request('DELETE', `/callers/${encodeURIComponent(name)}/ranges/${encodeURIComponent(range)}`)
export const removeCaller = (name) => request('DELETE', `/callers/${encodeURIComponent(name)}`)

export const listClusters = () => request('GET', '/clusters')
export const getCluster = (id) => request('GET', `/clusters/${id}`)
export const createCluster = (definition) => request('POST', '/clusters', definition)
export const updateCluster = (id, definition) => request('PUT', `/clusters/${id}`, definition)
export const deleteCluster = (id) => request('DELETE', `/clusters/${id}`)

export const bringUp = (id) => request('POST', `/clusters/${id}/up`)
export const bringDown = (id) => request('POST', `/clusters/${id}/down`)
export const addBrokers = (id, count) => request('POST', `/clusters/${id}/brokers/add`, { count })
export const removeBroker = (id, skipDrain) => request('POST', `/clusters/${id}/brokers/remove`, { skip_drain: skipDrain })
export const failBroker = (id, pod) => request('POST', `/clusters/${id}/brokers/fail`, { pod })
export const restoreBrokers = (id) => request('POST', `/clusters/${id}/brokers/restore`)
export const retry = (id) => request('POST', `/clusters/${id}/retry`)

export const getStatus = (id) => request('GET', `/clusters/${id}/status`)
export const getConnection = (id) => request('GET', `/clusters/${id}/connection`)
export const runRpk = (id, command) => request('POST', `/clusters/${id}/rpk`, { command })
export const getResource = (id) => request('GET', `/clusters/${id}/resource`)
export const listOperations = (id) => request('GET', `/clusters/${id}/operations`)
export const getOperation = (id) => request('GET', `/operations/${id}`)
