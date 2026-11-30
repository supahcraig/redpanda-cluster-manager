// Key/value rows, the row model of the OMB UI's DriverForm: {_id, key, value}.
let nextId = 1
export const newRow = (key = '', value = '') => ({ _id: nextId++, key, value })

// "1" -> 1, "true" -> true, '["a"]' -> ["a"], anything else stays a string.
export function typed(text) {
  const t = text.trim()
  if (t === 'true') return true
  if (t === 'false') return false
  if (t !== '' && !Number.isNaN(Number(t))) return Number(t)
  if (/^[[{]/.test(t)) {
    try { return JSON.parse(t) } catch { /* keep as text */ }
  }
  return text
}

const shown = (value) => (typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value))

// Rows -> {key: value}. Rows without a key are dropped.
export function rowsToFlat(rows) {
  return Object.fromEntries(rows.filter(r => r.key.trim()).map(r => [r.key.trim(), typed(r.value)]))
}

// Rows with dotted keys -> nested object: "a.b" = 1 -> {a: {b: 1}}.
export function rowsToNested(rows) {
  const out = {}
  for (const [path, value] of Object.entries(rowsToFlat(rows))) {
    const keys = path.split('.')
    let node = out
    for (const k of keys.slice(0, -1)) {
      if (typeof node[k] !== 'object' || node[k] === null || Array.isArray(node[k])) node[k] = {}
      node = node[k]
    }
    node[keys[keys.length - 1]] = value
  }
  return out
}

export const flatToRows = (obj) => Object.entries(obj || {}).map(([k, v]) => newRow(k, shown(v)))

export function nestedToRows(obj, prefix = '') {
  return Object.entries(obj || {}).flatMap(([k, v]) =>
    v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length
      ? nestedToRows(v, `${prefix}${k}.`)
      : [newRow(`${prefix}${k}`, shown(v))])
}
