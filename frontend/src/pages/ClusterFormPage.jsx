import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { createCluster, getCluster, updateCluster } from '../api.js'
import ClientRanges from '../components/ClientRanges.jsx'
import KeyValueRows from '../components/KeyValueRows.jsx'
import { useMeta } from '../context/MetaContext.jsx'
import { CROSS_ZONE_NOTE, awsBroker, capacity, sizeLabel, startingSize } from '../lib/format.js'
import { flatToRows, nestedToRows, rowsToFlat, rowsToNested } from '../lib/kv.js'

const ANY = 'any'          // the definition's zones for "the first zone that has the machines"
const EMPTY = { name: '', machineType: '', vcpus: 16, disks: 2, brokers: 3, zones: [ANY], version: '', cidrs: '', cores: '', memory: '' }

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
  const [saved, setSaved] = useState(null)      // when editing: what the cluster's machine type has, as the backend derived it

  useEffect(() => {
    if (!id) return
    getCluster(id).then(c => {
      const d = c.definition
      setForm({
        name: d.name, machineType: d.machine_type, vcpus: Number(d.machine_type.replace('n2d-standard-', '')) || 16,
        disks: d.disks, brokers: d.brokers,
        zones: d.zones, version: d.redpanda_version, cidrs: d.client_cidrs.join(', '),
        cores: d.cores ?? '', memory: d.memory_gi ?? '',
      })
      setProperties(flatToRows(d.cluster_properties))
      setOverrides(nestedToRows(d.overrides))
      setSaved({ type: d.machine_type, ...c.derived })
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

  // AWS: the machine is an instance type, chosen as a family and a size. Its disks are part of the type.
  const isAws = meta?.cloud === 'aws'
  const families = useMemo(() => meta?.families || [], [meta])
  const family = form.machineType.split('.')[0]
  const listed = families.find(f => f.name === family)
  const size = listed?.sizes.find(s => s.type === form.machineType)
  useEffect(() => {
    if (isAws && !id && !form.machineType && families.length) setForm(f => ({ ...f, machineType: startingSize(families[0]) }))
  }, [isAws, id, form.machineType, families])

  const allowed = useMemo(() => meta?.allowed_disks?.[form.vcpus] || [], [meta, form.vcpus])
  const version = form.version || meta?.redpanda_versions?.[0] || ''
  const diskGb = meta?.disk_gb || 375

  function setMachine(vcpus) {
    const counts = meta.allowed_disks[vcpus] || []
    // keep the disk count if the new size offers it, else the smallest it does offer
    setForm(f => ({ ...f, vcpus, disks: counts.includes(f.disks) ? f.disks : counts[0] }))
  }

  // Zones: "any", or the zones ticked, which must be one or three. Never two.
  const any = form.zones.includes(ANY)
  const picked = any ? [] : form.zones
  const three = picked.length === 3
  const threeReason = meta?.three_zones?.reason
  const zonesValid = any || picked.length === 1 || three
  const brokerStep = three ? 3 : 1

  function setZones(zones) {
    // Three zones need a multiple of three brokers: round up to the next one.
    setForm(f => ({ ...f, zones, brokers: zones.length === 3 ? Math.max(3, Math.ceil(Number(f.brokers) / 3) * 3) : f.brokers }))
  }
  function toggleZone(zone, on) {
    const next = on ? [...picked, zone] : picked.filter(z => z !== zone)
    setZones(next.length ? meta.zones.filter(z => next.includes(z)) : [ANY])      // kept in the install's order
  }
  // A zone can be ticked unless three already are, or a second would need a third the install cannot give.
  const zoneDisabled = (zone) => !!meta.zone_problems?.[zone] ||
    (!picked.includes(zone) && (picked.length >= 3 || (picked.length >= 1 && !!threeReason)))

  async function submit(e) {
    e.preventDefault()
    setError(null)
    setSaving(true)
    const definition = {
      name: form.name.trim(), machine_type: isAws ? form.machineType : `n2d-standard-${form.vcpus}`, brokers: Number(form.brokers),
      ...(isAws ? {} : { disks: Number(form.disks) }), storage_type: 'local-nvme', zones: form.zones, redpanda_version: version,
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
  // What each broker gets. GCP: N2D standard, 4 GB and 3 Gi for Redpanda per vCPU. AWS: from the size, or, for a type
  // whose family is no longer listed, what the backend derived when the cluster was saved.
  const broker = !isAws
    ? { vcpus: form.vcpus, cores: Math.max(1, form.vcpus - 2), memory: form.vcpus * 3, raw, volume: Math.floor(raw * 0.98) }
    : size ? awsBroker(size)
      : saved?.type === form.machineType ? { vcpus: saved.vcpus, cores: saved.cores, memory: saved.memory_gi, raw: saved.raw_gb, volume: saved.pvc_gi }
        : { vcpus: 0, cores: 0, memory: 0, raw: 0, volume: 0 }
  const blocked = isAws && (!!meta.catalogue_error || !form.machineType)
  const field = (name) => ({ id: name, value: form[name], onChange: e => setForm(f => ({ ...f, [name]: e.target.value })) })

  return (
    <form onSubmit={submit}>
      <div className="page-header">
        <h1 className="page-title">{id ? `Edit ${form.name}` : 'New Cluster'}</h1>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {isAws && meta.catalogue_error && (
        <div className="alert alert-error" role="alert">
          The list of EC2 instance types could not be read, so a machine cannot be chosen: {meta.catalogue_error}
        </div>
      )}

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
            <div className="form-group flex-1" style={{ flex: 2 }}>
              <fieldset className="zone-picker" aria-describedby="zones-hint">
                <legend className="form-label">Zones</legend>
                <label className="zone-choice">
                  <input type="checkbox" checked={any} onChange={e => setZones(e.target.checked ? [ANY] : [meta.zones[0]])} />
                  {' '}Any zone in {meta.region}
                </label>
                {meta.zones.map(z => (
                  <label key={z} className="zone-choice" title={meta.zone_problems?.[z] || undefined}>
                    <input type="checkbox" checked={picked.includes(z)} disabled={zoneDisabled(z)}
                      onChange={e => toggleZone(z, e.target.checked)} />
                    {' '}{z}{meta.zone_problems?.[z] ? ` (${meta.zone_problems[z]})` : ''}
                  </label>
                ))}
              </fieldset>
              <div className="form-hint" id="zones-hint">
                Region {meta.region}. Tick one zone or three, never two; or “Any zone”, which takes the first zone that
                has the machines (the cluster's page shows which).
                {threeReason
                  ? ` Three zones are not possible here: ${threeReason}.`
                  : ' Three zones spread the brokers evenly over all three, with every zone reserved or none.'}
              </div>
              {picked.length === 2 && (
                <div className="alert alert-warning mt-8" role="alert" style={{ marginBottom: 0 }}>
                  Two zones cannot be used: a cluster is in one zone or three. Tick a third, or untick one.
                </div>
              )}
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

      {three && <div className="alert alert-info mb-16" data-testid="cross-zone-note">{CROSS_ZONE_NOTE}</div>}

      <div className="card mb-16">
        <div className="card-header">Brokers</div>
        <div className="card-body">
          {isAws && (
            <div className="form-row">
              <div className="form-group flex-1">
                <label className="form-label" htmlFor="family">Family</label>
                <select className="form-select" id="family" value={family}
                  onChange={e => setForm(f => ({ ...f, machineType: startingSize(families.find(x => x.name === e.target.value)) }))}>
                  {!listed && family && <option value={family}>{family}</option>}
                  {families.map(f => <option key={f.name} value={f.name}>{f.name}</option>)}
                </select>
                <div className="form-hint">
                  {!listed && family
                    ? `${family} is no longer in the list of machine families. This cluster keeps it; choosing another family replaces it.`
                    : 'The list is on the Machine families page.'}
                </div>
              </div>
              <div className="form-group flex-1" style={{ flex: 2 }}>
                <label className="form-label" htmlFor="size">Size</label>
                <select className="form-select" id="size" value={form.machineType}
                  onChange={e => setForm(f => ({ ...f, machineType: e.target.value }))}>
                  {!listed && form.machineType && <option value={form.machineType}>{form.machineType}</option>}
                  {(listed?.sizes || []).map(s => <option key={s.type} value={s.type}>{s.type}: {sizeLabel(s)}</option>)}
                </select>
                <div className="form-hint">The instance type decides the disks. They are striped into one volume.</div>
              </div>
              <div className="form-group flex-1">
                <label className="form-label" htmlFor="brokers">Brokers</label>
                <input className="form-input" type="number" min={brokerStep} step={brokerStep} required {...field('brokers')} />
                {three && <div className="form-hint">A multiple of 3: the same number in each zone.</div>}
              </div>
            </div>
          )}
          {!isAws && (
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
              <input className="form-input" type="number" min={brokerStep} step={brokerStep} required {...field('brokers')} />
                {three && <div className="form-hint">A multiple of 3: the same number in each zone.</div>}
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
          )}

          <div className="section-label mt-16">What each broker gets</div>
          <div className="derived-grid" data-testid="derived">
            <div className="metric-card"><div className="metric-label">Redpanda cores</div><div className="metric-value">{form.cores || broker.cores} cores</div></div>
            <div className="metric-card"><div className="metric-label">Redpanda memory</div><div className="metric-value">{form.memory || broker.memory} Gi</div></div>
            <div className="metric-card"><div className="metric-label">Raw local NVMe</div><div className="metric-value">{broker.raw.toLocaleString('en-US')} GB</div></div>
            <div className="metric-card"><div className="metric-label">Data volume</div><div className="metric-value">{broker.volume.toLocaleString('en-US')} Gi</div></div>
          </div>

          <div className="form-row mt-16">
            <div className="form-group flex-1">
              <label className="form-label" htmlFor="cores">Redpanda cores (optional)</label>
              <input className="form-input" type="number" min="1" placeholder={`${broker.cores}`} {...field('cores')} />
            </div>
            <div className="form-group flex-1">
              <label className="form-label" htmlFor="memory">Redpanda memory in Gi (optional)</label>
              <input className="form-input" type="number" min="1" placeholder={`${broker.memory}`} {...field('memory')} />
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
            <ClientRanges cidrs={form.cidrs} />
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
        <button type="submit" className="btn btn-primary" disabled={saving || blocked || !zonesValid}>Save definition</button>
        <button type="button" className="btn btn-ghost" onClick={() => navigate(id ? `/clusters/${id}` : '/')}>Cancel</button>
      </div>
    </form>
  )
}
