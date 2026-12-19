import { useState } from 'react'

// Add brokers to a running cluster, or remove its highest-numbered ones. A three-zone cluster changes three at a
// time, one in each zone, so its spread stays even. Failing a broker on purpose is in the broker table.
export default function BrokerControls({ brokers, spread = 1, onAdd, onRemove }) {
  const [count, setCount] = useState(spread)
  const [skipDrain, setSkipDrain] = useState(false)
  const pods = Array.from({ length: Math.min(spread, brokers) }, (_, i) => `redpanda-${brokers - 1 - i}`)
  const names = pods.join(', ')
  const canSkip = spread === 1 && brokers >= 3
  const skipping = skipDrain && canSkip
  const last = brokers <= spread

  function add() {
    const n = Number(count)
    if (!Number.isInteger(n) || n < 1 || n % spread) return
    const each = spread > 1 ? ` (${n / spread} in each zone)` : ''
    onAdd(n, `Add ${n} broker${n === 1 ? '' : 's'}${each}? ${n === 1 ? 'One more machine is' : `${n} more machines are`} reserved, and bill from the moment ${n === 1 ? 'it is' : 'they are'} secured.`)
  }

  function remove() {
    const them = pods.length > 1
    onRemove(skipping, skipping
      ? `Remove ${names} without draining? It is stopped at once and its machine deleted. Data that exists only on it is lost: a topic with replication factor 1 loses the partitions that were on it.`
      : `Remove ${names}? ${them ? 'Their' : 'Its'} data is moved to the other brokers first, then ${them ? 'they are' : 'it is'} stopped and ${them ? 'their machines' : 'its machine'} deleted. The drain can take a while.`)
  }

  const valid = Number.isInteger(Number(count)) && Number(count) >= 1 && Number(count) % spread === 0
  return (
    <div className="broker-controls">
      <div className="broker-control">
        <label className="text-small" htmlFor="brokers-to-add">Brokers to add</label>
        <input id="brokers-to-add" className="form-input broker-count" type="number" min={spread} step={spread} value={count}
          onChange={e => setCount(e.target.value)} />
        <button type="button" className="btn btn-secondary btn-sm" onClick={add} disabled={!valid}>Add brokers</button>
      </div>
      <div className="broker-control">
        <button type="button" className="btn btn-secondary btn-sm" onClick={remove} disabled={last}>Remove {names}</button>
        <label className="text-small broker-skip">
          <input type="checkbox" checked={skipping} disabled={!canSkip} onChange={e => setSkipDrain(e.target.checked)} />
          Remove without draining
        </label>
      </div>
      <div className="text-muted text-small">
        {spread > 1
          ? (last
            ? 'One broker in each zone is the smallest a three-zone cluster can be. Bring down stops them and releases their machines.'
            : 'Brokers are added and removed three at a time, one in each zone, so the spread stays even. Removal takes the three highest-numbered brokers, always drained first, and only if they are one in each zone. To see a broker fail, use Fail on its row.')
          : brokers <= 1
            ? 'This is the only broker. Bring down stops it and releases its machine.'
            : <>Removal always takes the highest-numbered broker. By default its data is moved to the others first; without draining, data that is only on it is lost.{!canSkip && ' Removing without draining needs three or more brokers: with two, the one left could not complete the removal.'}</>}
      </div>
    </div>
  )
}
