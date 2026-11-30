import { newRow } from '../lib/kv.js'

// Editable {_id, key, value} rows. `noun` names a row for labels: "cluster property", "raw override".
export default function KeyValueRows({ rows, onChange, noun, keyPlaceholder, valuePlaceholder }) {
  const set = (id, field, value) => onChange(rows.map(r => (r._id === id ? { ...r, [field]: value } : r)))
  return (
    <div>
      {rows.map((row, i) => (
        <div className="form-row" key={row._id} style={{ marginBottom: 6, alignItems: 'center' }}>
          <input className="form-input" style={{ flex: 2 }} aria-label={`${noun} ${i + 1} name`}
            placeholder={keyPlaceholder} value={row.key} onChange={e => set(row._id, 'key', e.target.value)} />
          <input className="form-input" style={{ flex: 1 }} aria-label={`${noun} ${i + 1} value`}
            placeholder={valuePlaceholder} value={row.value} onChange={e => set(row._id, 'value', e.target.value)} />
          <button type="button" className="btn btn-ghost btn-sm" aria-label={`Remove ${noun} ${i + 1}`}
            onClick={() => onChange(rows.filter(r => r._id !== row._id))}>×</button>
        </div>
      ))}
      <button type="button" className="btn btn-secondary btn-sm" onClick={() => onChange([...rows, newRow()])}>
        Add {noun}
      </button>
    </div>
  )
}
