import { stateBadge, stateLabel } from '../lib/format.js'

export default function StateBadge({ state }) {
  return <span className={stateBadge(state)}>{stateLabel(state)}</span>
}
