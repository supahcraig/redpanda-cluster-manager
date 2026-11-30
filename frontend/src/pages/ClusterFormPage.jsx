import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { createCluster, getCluster, updateCluster } from '../api.js'
import KeyValueRows from '../components/KeyValueRows.jsx'
import { useMeta } from '../context/MetaContext.jsx'
import { capacity } from '../lib/format.js'
import { flatToRows, nestedToRows, rowsToFlat, rowsToNested } from '../lib/kv.js'

const EMPTY = { name: '', vcpus: 16, disks: 2, brokers: 3, zone: 'any', version: '', cidrs: '', cores: '', memory: '' }

export default function ClusterFormPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const meta = useMeta()
  const [form, setForm] = useState(EMPTY)
  const [properties, setProperties] = useState([])
  const [overrides, setOverrides] = useState([])
  const [loaded, setLoaded] = useState(!id)
  const [error, setError] = useState(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!id) return
    getCluster(id).then(c => {
      const d = c.definition
      setForm({
        name: d.name, vcpus: Number(d.machine_type.replace('n2d-standard-', '')), disks: d.disks, brokers: d.brokers,
        zone: d.zones[0], version: d.redpanda_version, cidrs: d.client_cidrs.join(', '),
        cores: d.cores ?? '', memory: d.memory_gi ?? '',
      })
      setProperties(flatToRows(d.cluster_properties))
      setOverrides(nestedToRows(d.overrides))
      setLoaded(true)
    }).catch(e => setError(e.message))
  }, [id])

  // A new cluster starts with the install's default client ranges.
  const [prefilled, setPrefilled] = useState(false)
  useEffect(() => {
    if (id || prefilled || !meta) return
    setPrefilled(true)
    if (meta.default_client_cidrs?.length) setForm(f => (f.cidrs ? f : { ...f, cidrs: meta.default_client_cidrs.join(', ') }))
  }, [id, meta, prefilled])

  const allowed = useMemo(() => meta?.allowed_disks?.[form.vcpus] || [], [meta, form.vcpus])
  const version = form.version || meta?.redpanda_versions?.[0] || ''
  const diskGb = meta?.disk_gb || 375

  function setMachine(vcpus) {
    const counts = meta.allowed_disks[vcpus] || []
    // keep the disk count if the new size offers it, else the smallest it does offer
    setForm(f => ({ ...f, vcpus, disks: counts.includes(f.disks) ? f.disks : counts[0] }))
  }

  async function submit(e) {
    e.preventDefault()
    setError(null)
    setSaving(true)
    const definition = {
      name: form.name.trim(), machine_type: `n2d-standard-${form.vcpus}`, brokers: Number(form.brokers),
      disks: Number(form.disks), storage_type: 'local-nvme', zones: [form.zone], redpanda_version: version,
      client_cidrs: form.cidrs.split(',').map(s => s.trim()).filter(Boolean),
      cluster_properties: rowsToFlat(properties), overrides: rowsToNested(overrides),
      cores: form.cores === '' ? null : Number(form.cores), memory_gi: form.memory === '' ? null : Number(form.memory),
    }
    try {
      const saved = id ? await updateCluster(id, definition) : await createCluster(definition)
      navigate(`/clusters/${saved.id}`)
    } catch (err) {
      setError(err.message)
      setSaving(false)
    }
  }

  if (!meta || !loaded) return error ? <div className="alert alert-error">{error}</div> : <div className="text-muted">Loading…</div>

  const raw = form.disks * diskGb
  const field = (name) => ({ id: name, value: form[name], onChange: e => setForm(f => ({ ...f, [name]: e.target.value })) })

  return (
    <form onSubmit={submit}>
      <div className="page-header">
        <h1 className="page-title">{id ? `Edit ${form.name}` : 'New Cluster'}</h1>
      </div>

      {error && <div className="alert alert-error">{error}</div>}

      <div className="card mb-16">
        <div className="card-header">Cluster</div>
        <div className="card-body">
          <div className="form-row">
            <div className="form-group flex-1">
              <label className="form-label" htmlFor="name">Name</label>
              <input className="form-input" {...field('name')} disabled={!!id} required maxLength={20}
                pattern="[a-z]([a-z0-9\-]{0,18}[a-z0-9])?" placeholder="kafka-etl-a" />
              <div className="form-hint">Up to 20 lower-case letters, digits or hyphens. It cannot be changed later.</div>
            </div>
            <div className="form-group flex-1">
              <label className="form-label" htmlFor="zone">Zone</label>
              <select className="form-select" {...field('zone')}>
                <option value="any">Any zone in {meta.region}</option>
                {meta.zones.map(z => <option key={z} value={z}>{z}</option>)}
              </select>
              <div className="form-hint">
                Region {meta.region}. “Any zone” takes the first zone that has the machines; the cluster's page shows which.
              </div>
            </div>
            <div className="form-group flex-1">
              <label className="form-label" htmlFor="version">Redpanda version</label>
              <select className="form-select" id="version" value={version}
                onChange={e => setForm(f => ({ ...f, version: e.target.value }))}>
                {meta.redpanda_versions.map(v => <option key={v} value={v}>{v}</option>)}
              </select>
            </div>
          </div>
        </div>
      </div>

      <div className="card mb-16">
        <div className="card-header">Brokers</div>
        <div className="card-body">
          <div className="form-row">
            <div className="form-group flex-1">
              <label className="form-label" htmlFor="vcpus">Machine type</label>
              <select className="form-select" id="vcpus" value={`n2d-standard-${form.vcpus}`}
                onChange={e => setMachine(Number(e.target.value.replace('n2d-standard-', '')))}>
                {meta.machine_sizes.map(s => (
                  <option key={s} value={`n2d-standard-${s}`}>n2d-standard-{s}</option>
                ))}
              </select>
              <div className="form-hint">{form.vcpus} vCPUs, {form.vcpus * 4} GB memory per broker node.</div>
            </div>
            <div className="form-group flex-1">
              <label className="form-label" htmlFor="brokers">Brokers</label>
              <input className="form-input" type="number" min="1" required {...field('brokers')} />
            </div>
            <div className="form-group flex-1">
              <label className="form-label" htmlFor="disks">Local NVMe disks per broker</label>
              <select className="form-select" id="disks" value={form.disks}
                onChange={e => setForm(f => ({ ...f, disks: Number(e.target.value) }))}>
                {allowed.map(n => <option key={n} value={n}>{capacity(n, diskGb)}</option>)}
              </select>
              <div className="form-hint">Only the counts GCP offers for this machine size. They are striped into one volume.</div>
            </div>
          </div>

          <div className="section-label mt-16">What each broker gets</div>
          <div className="derived-grid" data-testid="derived">
            <div className="metric-card"><div className="metric-label">Redpanda cores</div><div className="metric-value">{form.cores || Math.max(1, form.vcpus - 2)} cores</div></div>
            <div className="metric-card"><div className="metric-label">Redpanda memory</div><div className="metric-value">{form.memory || form.vcpus * 3} Gi</div></div>
            <div className="metric-card"><div className="metric-label">Raw local NVMe</div><div className="metric-value">{raw.toLocaleString('en-US')} GB</div></div>
            <div className="metric-card"><div className="metric-label">Data volume</div><div className="metric-value">{Math.floor(raw * 0.98).toLocaleString('en-US')} Gi</div></div>
          </div>

          <div className="form-row mt-16">
            <div className="form-group flex-1">
              <label className="form-label" htmlFor="cores">Redpanda cores (optional)</label>
              <input className="form-input" type="number" min="1" placeholder={`${Math.max(1, form.vcpus - 2)}`} {...field('cores')} />
            </div>
            <div className="form-group flex-1">
              <label className="form-label" htmlFor="memory">Redpanda memory in Gi (optional)</label>
              <input className="form-input" type="number" min="1" placeholder={`${form.vcpus * 3}`} {...field('memory')} />
            </div>
          </div>
        </div>
      </div>

      <div className="card mb-16">
        <div className="card-header">Clients</div>
        <div className="card-body">
          <div className="form-group">
            <label className="form-label" htmlFor="cidrs">Client ranges</label>
            <input className="form-input" {...field('cidrs')} placeholder="10.1.0.0/16, 10.68.0.0/14" />
            <div className="form-hint">
              The address ranges of the machines that will connect to this cluster (for example an OMB rig's nodes and pods),
              comma-separated. A firewall rule lets them reach its Kafka port and broker metrics.
            </div>
            {form.cidrs.trim() === '' && (
              <div className="alert alert-warning mt-8" style={{ marginBottom: 0 }}>
                With no client ranges, no firewall rule is made and nothing outside the host cluster can connect to this
                cluster, even from the same VPC.
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="card mb-16">
        <div className="card-header">Configuration</div>
        <div className="card-body">
          <div className="section-label">Cluster properties</div>
          <div className="form-hint mb-8">Redpanda cluster properties, for example default_topic_replications = 1.</div>
          <KeyValueRows rows={properties} onChange={setProperties} noun="cluster property"
            keyPlaceholder="default_topic_replications" valuePlaceholder="1" />

          <div className="section-label mt-20">Raw overrides</div>
          <div className="form-hint mb-8">
            Any other value of the Redpanda resource, as a dotted path, for example config.node.developer_mode = true.
            Fields the tool manages (replicas, node placement, storage, ports, TLS, SASL) are ignored and reported.
          </div>
          <KeyValueRows rows={overrides} onChange={setOverrides} noun="raw override"
            keyPlaceholder="logging.logLevel" valuePlaceholder="debug" />
        </div>
      </div>

      <div className="flex gap-8">
        <button type="submit" className="btn btn-primary" disabled={saving}>Save definition</button>
        <button type="button" className="btn btn-ghost" onClick={() => navigate(id ? `/clusters/${id}` : '/')}>Cancel</button>
      </div>
    </form>
  )
}
