import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  addBrokers, bringDown, bringUp, deleteCluster, failBroker, getCluster, getConnection, getOperation, getResource, getStatus,
  listOperations, removeBroker, restoreBrokers, retry,
} from '../api.js'
import BrandIcon from '../components/BrandIcon.jsx'
import BrokerControls from '../components/BrokerControls.jsx'
import ClientRanges from '../components/ClientRanges.jsx'
import CopyField from '../components/CopyField.jsx'
import OperationLog from '../components/OperationLog.jsx'
import OperationStatus from '../components/OperationStatus.jsx'
import RpkTerminal from '../components/RpkTerminal.jsx'
import StateBadge from '../components/StateBadge.jsx'
import ZoneBadge from '../components/ZoneBadge.jsx'
import { useMeta } from '../context/MetaContext.jsx'
import {
  CROSS_ZONE_NOTE, DELETE_WARNING, DOWN_WARNING, actionsFor, capacity, isBusy, zoneSentence, zoneSpread,
} from '../lib/format.js'

const BUSY_MS = 2000
const IDLE_MS = 10000

function Card({ title, aside, children }) {
  return (
    <div className="card mb-16">
      <div className="card-header">
        <h2 className="card-title">{title}</h2>
        {aside}
      </div>
      {children}
    </div>
  )
}

function Grid({ rows }) {
  return (
    <div className="card-body">
      <div className="connection-grid">
        {rows.map(([label, value]) => (
          <div key={label} style={{ display: 'contents' }}>
            <span className="text-muted">{label}</span><span>{value}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

// Where the cluster's Console is: a link once it has an address, otherwise why not and what to do.
function ConsoleCell({ console }) {
  if (!console || console.state === 'none') return 'Not started'
  if (console.url) {
    return <a href={console.url} target="_blank" rel="noopener noreferrer" style={{ color: 'var(--accent)' }}>Open Console ↗</a>
  }
  if (console.state === 'starting') return 'Starting: its load balancer has no address yet (a minute or two)'
  return (
    <div>
      <div className="text-muted text-small">Not public. Run this, then open http://localhost:8080</div>
      <CopyField name="Console port-forward" value={console.port_forward} />
    </div>
  )
}

export default function ClusterDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const meta = useMeta()
  const [cluster, setCluster] = useState(null)
  const [status, setStatus] = useState(null)
  const [connection, setConnection] = useState(null)
  const [resource, setResource] = useState(null)
  const [operations, setOperations] = useState([])
  const [current, setCurrent] = useState(null)
  const [error, setError] = useState(null)
  const resourceFor = useRef(null)

  const load = useCallback(async () => {
    let c
    try {
      c = await getCluster(id)
    } catch (e) {
      if (e.status === 404) return navigate('/')      // deleted
      return setError(e.message)
    }
    setCluster(c)
    try {
      const [st, ops] = await Promise.all([getStatus(id), listOperations(id)])
      setStatus(st)
      setOperations(ops)
      setCurrent(ops.length ? await getOperation(ops[0].id) : null)
      // The brokers keep serving while brokers are added or removed, so the addresses stay on the page.
      setConnection(['running', 'changing'].includes(c.state) ? await getConnection(id) : null)
      if (resourceFor.current !== c.state) {         // the applied resource only changes when the state does
        setResource(await getResource(id))
        resourceFor.current = c.state
      }
      setError(null)
    } catch (e) {
      setError(e.message)
    }
  }, [id, navigate])

  const busy = cluster ? isBusy(cluster.state) : false
  useEffect(() => {
    load()
    const timer = setInterval(load, busy ? BUSY_MS : IDLE_MS)
    return () => clearInterval(timer)
  }, [load, busy])

  async function act(fn, warning) {
    if (warning && !window.confirm(warning)) return
    try {
      const result = await fn(id)
      if (fn === deleteCluster && result === null) return navigate('/')
      await load()
    } catch (e) {
      setError(e.message)
    }
  }

  if (!cluster) return error ? <div className="alert alert-error">{error}</div> : <div className="text-muted">Loading…</div>

  const d = cluster.definition
  // A failed change (adding or removing brokers) leaves the cluster running, and can be retried.
  const changeFailed = cluster.state === 'running' && current?.status === 'failed'
  const actions = actionsFor(cluster.state).concat(changeFailed ? ['retry'] : [])
  const brokers = status?.brokers || []
  const spread = zoneSpread(cluster)
  const heldDown = status?.held_down || []
  const running = cluster.state === 'running'

  return (
    <div>
      <div className="page-header">
        <div className="flex items-center gap-12" style={{ flexWrap: 'wrap' }}>
          <h1 className="page-title">{cluster.name}</h1>
          <StateBadge state={cluster.state} />
          <span className="zone-badge" data-testid="cluster-region"><span className="zone-badge-label">Region</span>{meta?.region || '…'}</span>
          <ZoneBadge cluster={cluster} />
        </div>
        <div className="flex gap-8">
          {connection?.console?.url && (
            <a className="btn btn-secondary" href={connection.console.url} target="_blank" rel="noopener noreferrer">
              <BrandIcon name="redpanda" />Console ↗
            </a>
          )}
          {connection?.grafana_path && (
            <a className="btn btn-secondary" href={connection.grafana_path} target="_blank" rel="noopener noreferrer">
              <BrandIcon name="grafana" />Grafana ↗
            </a>
          )}
          {actions.includes('up') && <button type="button" className="btn btn-primary" onClick={() => act(bringUp)}>Bring up</button>}
          {actions.includes('retry') && <button type="button" className="btn btn-primary" onClick={() => act(retry)}>Retry</button>}
          {actions.includes('edit') && <Link className="btn btn-secondary" to={`/clusters/${id}/edit`}>Edit</Link>}
          {actions.includes('down') && <button type="button" className="btn btn-secondary" onClick={() => act(bringDown, DOWN_WARNING)}>Bring down</button>}
          {actions.includes('delete') && <button type="button" className="btn btn-danger" onClick={() => act(deleteCluster, DELETE_WARNING)}>Delete</button>}
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      <OperationStatus cluster={cluster} operation={current} held={status?.held} />
      {spread > 1 && <div className="alert alert-info" data-testid="cross-zone-note">{CROSS_ZONE_NOTE}</div>}

      <div className="two-col">
        <Card title="Definition">
          <Grid rows={[
            ['Machine type', d.machine_type],
            ['Brokers', d.brokers],
            ['Local NVMe per broker', capacity(cluster.derived.disks || d.disks, cluster.derived.disk_gb || undefined)],
            ...(meta?.cloud === 'aws' ? [['Architecture', cluster.derived.arch]] : []),
            ['Zone', zoneSentence(cluster)],
            ['Redpanda version', d.redpanda_version],
            ['Redpanda per broker', `${d.cores || cluster.derived.cores} cores, ${d.memory_gi || cluster.derived.memory_gi} Gi`],
            ['Client ranges', d.client_cidrs.length ? <ClientRanges cidrs={d.client_cidrs} /> : 'None: no firewall rule'],
            ['Kafka NodePort', cluster.kafka_nodeport],
          ]} />
        </Card>

        <Card title="Storage">
          <Grid rows={[
            ['Storage type', 'Local NVMe'],
            ['Storage class', resource?.storage_class || '…'],
            ['Volume per broker', `${cluster.derived.pvc_gi.toLocaleString('en-US')} Gi`],
            ['Layout', `${d.disks} disk${d.disks === 1 ? '' : 's'} striped into one XFS volume`],
            ['Raw capacity, cluster', `${(cluster.derived.raw_gb * d.brokers).toLocaleString('en-US')} GB`],
            ['Persistence', 'Lost when a node is replaced or the cluster is brought down'],
          ]} />
        </Card>
      </div>

      {connection && (
        <Card title="Connection">
          <Grid rows={[
            ['Seed brokers', <CopyField key="s" name="seed brokers" value={connection.seed_brokers} />],
            ['Metrics scrape targets', <CopyField key="m" name="scrape targets" value={connection.scrape_targets} />],
            ['Redpanda Console', <ConsoleCell key="c" console={connection.console} />],
            ['Security', 'Plaintext, no authentication'],
            ['Grafana', <a key="g" href={connection.grafana_path} target="_blank" rel="noopener noreferrer" style={{ color: 'var(--accent)' }}>Grafana ↗</a>],
            ['Namespace', <CopyField key="n" name="namespace" value={connection.namespace} />],
          ]} />
        </Card>
      )}

      {cluster.state === 'running' && (
        <Card title="rpk" aside={<span className="text-muted text-small">Runs inside a broker of this cluster</span>}>
          <RpkTerminal clusterId={id} />
        </Card>
      )}

      <Card title="Brokers" aside={status && <span className="text-muted text-small">{status.brokers_ready} of {status.brokers_total} ready</span>}>
        {running && heldDown.length > 0 && (
          <div className="alert alert-warning" data-testid="held-down" style={{ margin: 16 }}>
            Failed on purpose: {heldDown.join(', ')} {heldDown.length === 1 ? 'is' : 'are'} cordoned, so {heldDown.length === 1 ? 'its broker stays' : 'their brokers stay'} down.
            The machines and reservations are kept. Brokers cannot be added or removed until they are restored.{' '}
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => act(restoreBrokers)}>Restore brokers</button>
          </div>
        )}
        {running && (
          <BrokerControls brokers={d.brokers} spread={spread}
            onAdd={(count, question) => act(() => addBrokers(id, count), question)}
            onRemove={(skipDrain, question) => act(() => removeBroker(id, skipDrain), question)} />
        )}
        {brokers.length === 0 ? (
          <div className="empty-state"><p>No brokers are running.</p></div>
        ) : (
          <table className="data-table">
            <thead><tr><th>Broker</th><th>State</th><th title="The zone of the broker's node, which is also its Redpanda rack">Zone (rack)</th><th>Node</th><th>Node IP</th><th>Pod IP</th>{running && <th />}</tr></thead>
            <tbody>
              {brokers.map(b => (
                <tr key={b.pod}>
                  <td>{b.pod}</td>
                  <td><span className={`badge ${b.ready ? 'badge-running' : 'badge-pending'}`}>{b.ready ? 'Ready' : 'Not ready'}</span></td>
                  <td>{b.zone || '—'}</td>
                  <td>{b.node || '—'}</td>
                  <td>{b.node_ip || '—'}</td>
                  <td>{b.pod_ip || '—'}</td>
                  {running && (
                    <td>
                      {b.ready && b.node && (
                        <button type="button" className="btn btn-ghost btn-sm" title="Stop this broker and keep it down, for failure testing"
                          onClick={() => act(() => failBroker(id, b.pod), `Fail ${b.pod}? Its machine ${b.node} is cordoned and the broker stopped. It stays down, with its data and machine kept, until you press Restore brokers. Clients see a broker${spread > 1 ? ` lost in ${b.zone}` : ' lost'}.`)}>
                          Fail
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card title="Configuration in use"
        aside={resource && <span className="text-muted text-small">{resource.applied ? 'As applied' : 'Not applied yet: this is what bring-up will apply'}</span>}>
        {resource && (
          <>
            <Grid rows={[
              ['Redpanda Operator', resource.operator_image || '—'],
              ['Redpanda Helm chart', resource.chart_version],
              ['Kubernetes', resource.kubernetes_version || '—'],
            ]} />
            {resource.ignored_overrides.length > 0 && (
              <div className="alert alert-warning" style={{ margin: '0 16px 12px' }}>
                Overrides ignored because the tool manages these fields: {resource.ignored_overrides.join(', ')}
              </div>
            )}
            <div style={{ padding: '0 16px 16px' }}>
              <CopyField name="Redpanda resource" value={resource.yaml}>
                <span className="section-label" style={{ margin: 0 }}>Redpanda resource</span>
              </CopyField>
              <pre className="log-viewer yaml-view mt-8">{resource.yaml}</pre>
            </div>
          </>
        )}
      </Card>

      <Card title="Operations">
        <OperationLog operations={operations} current={current} />
      </Card>
    </div>
  )
}
