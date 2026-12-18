import ApiCallers from '../components/ApiCallers.jsx'
import { useMeta } from '../context/MetaContext.jsx'

// Fixed at install. Shown so it is clear what this install manages.
export default function SettingsPage() {
  const meta = useMeta()
  if (!meta) return <div className="text-muted">Loading…</div>
  const rows = [
    ['Project', meta.project_id], ['Region', meta.region], ['Zones', (meta.zones || []).join(', ')],
    ['VPC', meta.vpc_id], ['Host Kubernetes cluster', meta.host_cluster],
    ['Default client ranges', (meta.default_client_cidrs || []).join(', ') || 'None'],
    ['Redpanda versions offered', (meta.redpanda_versions || []).join(', ')],
  ]
  return (
    <div>
      <div className="page-header"><h1 className="page-title">Settings</h1></div>
      <div className="alert alert-info">
        These are set when the cluster manager is installed. Another region or project is another install.
      </div>
      <div className="card">
        <div className="card-body">
          <div className="connection-grid">
            {rows.map(([label, value]) => (
              <div key={label} style={{ display: 'contents' }}>
                <span className="text-muted">{label}</span><span>{value || '—'}</span>
              </div>
            ))}
          </div>
        </div>
      </div>
      <ApiCallers meta={meta} />
    </div>
  )
}
