export const DISK_GB = 375

const STATES = {
  defined: ['Down', 'badge-pending'],
  building: ['Bringing up', 'badge-initializing'],
  running: ['Running', 'badge-running'],
  changing: ['Changing', 'badge-initializing'],
  stopping: ['Bringing down', 'badge-cooldown'],
  failed: ['Failed', 'badge-failed'],
  deleting: ['Deleting', 'badge-cancelled'],
}

export const stateLabel = (state) => (STATES[state] || [state])[0]
export const stateBadge = (state) => `badge ${(STATES[state] || [null, 'badge-pending'])[1]}`
export const isBusy = (state) => ['building', 'changing', 'stopping', 'deleting'].includes(state)

const ACTIONS = { defined: ['up', 'edit', 'delete'], running: ['down', 'delete'], failed: ['retry', 'down', 'delete'] }
export const actionsFor = (state) => ACTIONS[state] || []

export function capacity(disks, diskGb = DISK_GB) {
  return `${disks} x ${diskGb} GB (${(disks * diskGb).toLocaleString('en-US')} GB)`
}

// The zones a cluster's machines are in, or else what its definition asks for.
export function zoneLabel(cluster) {
  if (cluster.zones?.length) return cluster.zones.join(', ')
  const asked = cluster.definition?.zones || []
  return !asked.length || asked[0] === 'any' ? 'Any zone (chosen at bring-up)' : asked.join(', ')
}

// How many zones a cluster's brokers are spread over: 1, or 3. Brokers are added and removed that many at a time.
export const zoneSpread = (cluster) => ((cluster.definition?.zones || []).length === 3 ? 3 : 1)

export const CROSS_ZONE_NOTE = 'Traffic between zones is billed per gigabyte, and replication multiplies it: each ' +
  'message is copied to brokers in the other zones. Under load, a three-zone cluster costs more than its machines.'

// The API sends naive UTC timestamps.
export function parseUtc(ts) {
  return new Date(/Z$|[+-]\d\d:\d\d$/.test(ts) ? ts : ts + 'Z')
}

export function since(ts, now = new Date()) {
  const minutes = Math.floor((now - parseUtc(ts)) / 60000)
  if (minutes < 1) return 'under a minute'
  if (minutes < 60) return `${minutes} min`
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

export const DOWN_WARNING = 'Bring this cluster down? Its nodes are deleted and all data on their local NVMe disks is lost. The definition is kept.'
export const DELETE_WARNING = 'Delete this cluster? Its nodes, its definition and all data on their local NVMe disks are lost.'

// How long an operation took, or has been running.
export function duration(start, end, now = new Date()) {
  const seconds = Math.max(0, Math.round(((end ? parseUtc(end) : now) - parseUtc(start)) / 1000))
  if (seconds < 60) return `${seconds} s`
  const minutes = Math.floor(seconds / 60)
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

// The definition's zones, in words, with the zone that was secured if it differs.
export function zoneSentence(cluster) {
  const asked = cluster.definition?.zones || []
  if (asked[0] === 'any') return cluster.zones?.length ? `Any zone, secured in ${cluster.zones[0]}` : 'Any zone (chosen at bring-up)'
  if (asked.length === 3) return `Three zones: ${asked.join(', ')}, brokers spread evenly`
  return asked[0]
}

// What an EC2 size comes with: "16 vCPUs, 128 GiB, 1 × 3,750 GB NVMe, x86_64".
export const sizeLabel = (s) =>
  `${s.vcpus} vCPUs, ${s.memory_gib} GiB, ${s.disks} × ${s.disk_gb.toLocaleString('en-US')} GB NVMe, ${s.arch}`

// What Redpanda is given on an EC2 size. The backend (clouds/aws.py) has the same rules and is the authority.
export function awsBroker(s) {
  const raw = s.disks * s.disk_gb
  return {
    vcpus: s.vcpus, cores: Math.max(1, s.vcpus - 2), memory: Math.floor(s.memory_gib * 0.75), raw,
    volume: Math.floor(raw * 1e9 / 2 ** 30 * 0.98),     // EC2's GB are 10^9 bytes; a volume's Gi are 2^30
  }
}

// The size a new cluster starts on: 16 vCPUs if the family has one, as the GCP form does.
export const startingSize = (family) => (family?.sizes.find(s => s.vcpus === 16) || family?.sizes[0])?.type || ''

// The control plane's own build, for the foot of the nav: a release reads "v0.1.10 · 689fbf7", a commit after
// one "v0.1.10+689fbf7" (the commit is already in it), and a build made outside the workflow or make "dev build".
export function buildLabel(build) {
  if (!build || !build.version) return null
  const short = (build.commit || '').slice(0, 7)
  const label = build.version === 'dev' ? 'dev build'
    : `v${build.version}${short && !build.version.includes('+') ? ` · ${short}` : ''}`
  const title = [`Control plane ${build.version}`, build.commit && `commit ${build.commit}`,
    build.built && `built ${build.built}`].filter(Boolean).join('\n')
  return { label, title }
}

// What an IPv4 range covers: how many addresses, and the first and last. A host address with a prefix counts as
// its network, as the API takes it (10.1.2.3/16 is 10.1.0.0/16). Anything else gives { cidr, error }.
export function cidrRange(text) {
  const cidr = text.trim()
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?:\/(\d{1,2}))?$/.exec(cidr)
  const octets = m ? m.slice(1, 5).map(Number) : []
  const prefix = m && m[5] !== undefined ? Number(m[5]) : 32
  if (!m || octets.some(o => o > 255) || prefix > 32) return { cidr, error: 'not an IPv4 range' }
  const ip = octets.reduce((n, o) => n * 256 + o, 0)
  const size = 2 ** (32 - prefix)
  const first = Math.floor(ip / size) * size
  const dotted = (n) => [24, 16, 8, 0].map(s => Math.floor(n / 2 ** s) % 256).join('.')
  return { cidr, addresses: size, first: dotted(first), last: dotted(first + size - 1) }
}

// The ranges in a comma-separated field.
export const cidrRanges = (text) => text.split(',').map(s => s.trim()).filter(Boolean).map(cidrRange)
