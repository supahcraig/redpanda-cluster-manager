import { zoneLabel } from '../lib/format.js'

// Where a cluster is, or will be. Shown wherever a cluster is named.
export default function ZoneBadge({ cluster }) {
  const pending = !cluster.zone && cluster.definition?.zones?.[0] === 'any'
  return (
    <span className={'zone-badge' + (pending ? ' zone-badge-pending' : '')} data-testid="zone" title="Zone">
      <span className="zone-badge-label">Zone</span>{zoneLabel(cluster)}
    </span>
  )
}
