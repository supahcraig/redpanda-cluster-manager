import { useState } from 'react'

// Add brokers to a running cluster, or remove its highest-numbered one.
export default function BrokerControls({ brokers, onAdd, onRemove }) {
  const [count, setCount] = useState(1)
  const [skipDrain, setSkipDrain] = useState(false)
  const pod = `redpanda-${brokers - 1}`
  const canSkip = brokers >= 3
  const skipping = skipDrain && canSkip

  function add() {
    const n = Number(count)
    if (!Number.isInteger(n) || n < 1) return
    onAdd(n, `Add ${n} broker${n === 1 ? '' : 's'}? ${n === 1 ? 'One more machine is' : `${n} more machines are`} reserved, and bill from the moment ${n === 1 ? 'it is' : 'they are'} secured.`)
  }

  function remove() {
    onRemove(skipping, skipping
      ? `Remove ${pod} without draining? It is stopped at once and its machine deleted. Data that exists only on it is lost: a topic with replication factor 1 loses the partitions that were on it.`
      : `Remove ${pod}? Its data is moved to the other brokers first, then it is stopped and its machine deleted. The drain can take a while.`)
  }

  return (
    <div className="broker-controls">
      <div className="broker-control">
        <label className="text-small" htmlFor="brokers-to-add">Brokers to add</label>
        <input id="brokers-to-add" className="form-input broker-count" type="number" min="1" value={count}
          onChange={e => setCount(e.target.value)} />
        <button type="button" className="btn btn-secondary btn-sm" onClick={add}>Add brokers</button>
      </div>
      <div className="broker-control">
        <button type="button" className="btn btn-secondary btn-sm" onClick={remove} disabled={brokers <= 1}>Remove {pod}</button>
        <label className="text-small broker-skip">
          <input type="checkbox" checked={skipping} disabled={!canSkip} onChange={e => setSkipDrain(e.target.checked)} />
          Remove without draining
        </label>
      </div>
      <div className="text-muted text-small">
        {brokers <= 1
          ? 'This is the only broker. Bring down stops it and releases its machine.'
          : <>Removal always takes the highest-numbered broker. By default its data is moved to the others first; without draining, data that is only on it is lost.{!canSkip && ' Removing without draining needs three or more brokers: with two, the one left could not complete the removal.'}</>}
      </div>
    </div>
  )
}
