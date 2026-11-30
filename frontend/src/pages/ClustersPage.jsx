import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { bringDown, bringUp, getStatus, listClusters, retry } from '../api.js'
import HeldNotice from '../components/HeldNotice.jsx'
import StateBadge from '../components/StateBadge.jsx'
import ZoneBadge from '../components/ZoneBadge.jsx'
import { DOWN_WARNING, actionsFor, capacity } from '../lib/format.js'

const REFRESH_MS = 5000

export default function ClustersPage() {
  const navigate = useNavigate()
  const [clusters, setClusters] = useState(null)
  const [held, setHeld] = useState({})
  const [error, setError] = useState(null)

  const load = useCallback(async () => {
    try {
      const rows = await listClusters()
      setClusters(rows)
      setError(null)
      const failed = rows.filter(c => c.state === 'failed')
      const statuses = await Promise.all(failed.map(c => getStatus(c.id).catch(() => null)))
      setHeld(Object.fromEntries(failed.map((c, i) => [c.id, statuses[i]?.held])))
    } catch (e) {
      setError(e.message)
    }
  }, [])

  useEffect(() => {
    load()
    const timer = setInterval(load, REFRESH_MS)
    return () => clearInterval(timer)
  }, [load])

  async function act(e, fn, id, warning) {
    e.stopPropagation()
    if (warning && !window.confirm(warning)) return
    try {
      await fn(id)
      await load()
    } catch (err) {
      setError(err.message)
    }
  }

  return (
    <div>
      <div className="page-header">
        <h1 className="page-title">Clusters</h1>
        <Link to="/clusters/new" className="btn btn-primary">+ New Cluster</Link>
      </div>

      {error && <div className="alert alert-error">{error}</div>}

      {clusters === null ? (
        !error && <div className="text-muted">Loading clusters…</div>
      ) : clusters.length === 0 ? (
        <div className="card">
          <div className="empty-state">
            <p>No clusters yet. <Link to="/clusters/new">Define a cluster.</Link></p>
          </div>
        </div>
      ) : (
        <div className="card">
          <table className="data-table">
            <thead>
              <tr>
                <th>Cluster</th>
                <th>State</th>
                <th>Machine</th>
                <th className="num">Brokers</th>
                <th>Local NVMe per broker</th>
                <th className="num">Total vCPU</th>
                <th>Kafka port</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {clusters.map(c => {
                const actions = actionsFor(c.state)
                return (
                  <tr key={c.id} style={{ cursor: 'pointer' }} onClick={() => navigate(`/clusters/${c.id}`)}>
                    <td>
                      <span className="cluster-name">{c.name}</span>
                      <ZoneBadge cluster={c} />
                    </td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      <StateBadge state={c.state} />
                      {held[c.id] && <div className="mt-4"><HeldNotice held={held[c.id]} /></div>}
                    </td>
                    <td>{c.definition.machine_type}</td>
                    <td className="num">{c.definition.brokers}</td>
                    <td>{capacity(c.definition.disks)}</td>
                    <td className="num">{(c.derived.vcpus * c.definition.brokers).toLocaleString('en-US')}</td>
                    <td>{c.kafka_nodeport}</td>
                    <td style={{ whiteSpace: 'nowrap', textAlign: 'right' }}>
                      {actions.includes('up') && (
                        <button type="button" className="btn btn-primary btn-sm" onClick={e => act(e, bringUp, c.id)}>Bring up</button>
                      )}
                      {actions.includes('retry') && (
                        <button type="button" className="btn btn-primary btn-sm" onClick={e => act(e, retry, c.id)}>Retry</button>
                      )}
                      {actions.includes('down') && (
                        <button type="button" className="btn btn-secondary btn-sm" style={{ marginLeft: 6 }}
                          onClick={e => act(e, bringDown, c.id, DOWN_WARNING)}>Bring down</button>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
