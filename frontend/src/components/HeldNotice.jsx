import { since } from '../lib/format.js'

// Machines that are reserved and billing but not running a ready cluster.
export default function HeldNotice({ held }) {
  if (!held) return null
  return (
    <span className="held-notice">
      Holding {held.machines} machine{held.machines === 1 ? '' : 's'} for {since(held.since)} (billing)
    </span>
  )
}
