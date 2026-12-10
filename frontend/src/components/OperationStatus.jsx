import { useEffect, useRef, useState } from 'react'
import { duration } from '../lib/format.js'
import { advice, capital, kindLabel, progress, quietNote } from '../lib/guidance.js'
import HeldNotice from './HeldNotice.jsx'

const MARK = { done: '✓', running: '●', failed: '✕', pending: '○' }

function Steps({ steps }) {
  return (
    <ol className="op-steps">
      {steps.map(s => (
        <li key={s.idx} className={`op-step op-step-${s.status}`}>
          <span className="op-step-mark" aria-hidden="true">{MARK[s.status] || '○'}</span>{s.name}
        </li>
      ))}
    </ol>
  )
}

// Minutes since the operation last reported anything, measured while this page is open.
function useQuietMinutes(op) {
  const signature = op ? op.steps.map(s => `${s.status}:${s.output.length}`).join('|') : ''
  const changed = useRef(Date.now())
  const [minutes, setMinutes] = useState(0)
  useEffect(() => { changed.current = Date.now(); setMinutes(0) }, [signature])
  useEffect(() => {
    const timer = setInterval(() => setMinutes(Math.floor((Date.now() - changed.current) / 60000)), 15000)
    return () => clearInterval(timer)
  }, [])
  return minutes
}

// The top of the cluster page: what is happening now, or what stopped and what to do about it.
export default function OperationStatus({ cluster, operation, held }) {
  const quiet = useQuietMinutes(operation?.status === 'running' ? operation : null)
  const p = progress(operation)

  if (cluster.state === 'defined') {
    return (
      <div className="op-status" data-testid="operation-status">
        <div className="op-status-title">This cluster is defined but not built.</div>
        <div className="text-muted text-small">Bring up reserves the machines (billing starts then), creates the nodes and starts the brokers. Nothing exists in the cloud until you do.</div>
      </div>
    )
  }

  if (operation?.status === 'running' && p) {
    const note = quietNote(quiet)
    return (
      <div className="op-status op-status-running" data-testid="operation-status" role="status">
        <div className="op-status-title">
          <span className="op-spinner" aria-hidden="true" />
          {kindLabel(operation.kind)}: step {p.index} of {p.total}
          <span className="text-muted text-small">{duration(operation.started_at, null)} so far</span>
        </div>
        <Steps steps={p.steps} />
        <div className="op-status-step">{p.step}</div>
        {p.line && <pre className="op-status-line">{p.line}</pre>}
        {p.hint && <div className="text-muted text-small">{p.hint}</div>}
        {note && <div className="alert alert-warning mt-8" style={{ marginBottom: 0 }}>{note}</div>}
        <div className="text-muted text-small mt-4">You can leave this page; the operation carries on. Full output is under Operations, below.</div>
      </div>
    )
  }

  // A failed change to a running cluster leaves it running; the failure is shown until something else is run.
  const changeFailed = cluster.state === 'running' && operation?.status === 'failed'
  if ((cluster.state === 'failed' || changeFailed) && operation?.error && p) {
    return (
      <div className="op-status op-status-failed" data-testid="operation-status" role="alert">
        <div className="op-status-title">{capital(operation.kind)} failed at step {p.index} of {p.total}: {p.step}</div>
        <Steps steps={p.steps} />
        <div className="op-status-error">{operation.error}</div>
        {held && <div className="mt-4"><HeldNotice held={held} /></div>}
        <div className="op-status-step mt-8">What you can do</div>
        <ul className="op-advice">
          {advice(operation.error, held, { running: changeFailed }).map(line => <li key={line}>{line}</li>)}
        </ul>
      </div>
    )
  }
  return null
}
