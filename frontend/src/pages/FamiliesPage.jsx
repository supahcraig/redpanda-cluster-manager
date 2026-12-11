import { useCallback, useEffect, useState } from 'react'
import { addFamily, listFamilies, removeFamily } from '../api.js'
import { useReloadMeta } from '../context/MetaContext.jsx'

// The EC2 families a broker can be placed on. What each size has comes from EC2, so nothing here is typed in but a name.
export default function FamiliesPage() {
  const reloadMeta = useReloadMeta()
  const [families, setFamilies] = useState(null)
  const [name, setName] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => listFamilies().then(setFamilies).catch(e => { setFamilies([]); setError(e.message) }), [])
  useEffect(() => { load() }, [load])

  async function add(e) {
    e.preventDefault()
    setError(null)
    setBusy(true)
    try {
      const added = await addFamily(name.trim())
      setFamilies(f => [...f, added])
      setName('')
      reloadMeta()
    } catch (err) {
      setError(err.message)
    }
    setBusy(false)
  }

  async function remove(family) {
    if (!window.confirm(`Remove ${family} from the list? Clusters already defined with ${family} are not affected; `
      + 'it only stops being offered for new ones.')) return
    setError(null)
    try {
      await removeFamily(family)
      setFamilies(f => f.filter(x => x.name !== family))
      reloadMeta()
    } catch (err) {
      setError(err.message)
    }
  }

  if (!families) return <div className="text-muted">Loading…</div>

  return (
    <div>
      <div className="page-header"><h1 className="page-title">Machine families</h1></div>
      <div className="alert alert-info">
        The EC2 instance families a new cluster can use. Sizes, memory and disks are read from EC2, so a family works
        as soon as AWS offers it in this region. Only sizes with local NVMe disks are listed; bare-metal sizes are left out.
      </div>
      {error && <div className="alert alert-error" role="alert">{error}</div>}

      <form className="card mb-16" onSubmit={add}>
        <div className="card-body">
          <div className="form-row" style={{ alignItems: 'flex-end' }}>
            <div className="form-group flex-1">
              <label className="form-label" htmlFor="family">Family to add</label>
              <input className="form-input" id="family" value={name} onChange={e => setName(e.target.value)}
                placeholder="i7ie" required />
              <div className="form-hint">The part of an instance type before the dot: i4i, m7gd, i3en.</div>
            </div>
            <div className="form-group">
              <button type="submit" className="btn btn-primary" disabled={busy || !name.trim()}>Add family</button>
            </div>
          </div>
        </div>
      </form>

      {families.length === 0 && <div className="text-muted">No families yet. Add one to define a cluster.</div>}
      {families.map(f => (
        <div className="card mb-16" key={f.name}>
          <div className="card-header">
            <h2 className="card-title">{f.name}</h2>
            <button type="button" className="btn btn-danger btn-sm" aria-label={`Remove ${f.name}`} onClick={() => remove(f.name)}>Remove</button>
          </div>
          <table className="table">
            <thead><tr><th>Size</th><th>vCPUs</th><th>Memory</th><th>Local NVMe</th><th>Architecture</th></tr></thead>
            <tbody>
              {f.sizes.map(s => (
                <tr key={s.type}>
                  <td>{s.type}</td><td>{s.vcpus} vCPUs</td><td>{s.memory_gib} GiB</td>
                  <td>{s.disks} × {s.disk_gb.toLocaleString('en-US')} GB</td><td>{s.arch}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  )
}
