import { zoneLabel } from '../lib/format.js'

// Where a cluster is, or will be: every zone its machines are in. Shown wherever a cluster is named.
export default function ZoneBadge({ cluster }) {
  const asked = cluster.definition?.zones || []
  const pending = !cluster.zones?.length && asked[0] === 'any'
  const many = (cluster.zones?.length || asked.length) > 1
  return (
    <span className={'zone-badge' + (pending ? ' zone-badge-pending' : '')} data-testid="zone" title={many ? 'Zones' : 'Zone'}>
      <span className="zone-badge-label">{many ? 'Zones' : 'Zone'}</span>{zoneLabel(cluster)}
    </span>
  )
}
