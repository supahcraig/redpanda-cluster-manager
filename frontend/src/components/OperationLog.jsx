import { duration } from '../lib/format.js'

const STEP_BADGE = { pending: 'badge-pending', running: 'badge-initializing', done: 'badge-completed', failed: 'badge-failed' }
const OP_BADGE = { running: 'badge-initializing', done: 'badge-completed', failed: 'badge-failed' }

// The latest operation in full (every step with its output) and the earlier ones as one line each.
export default function OperationLog({ operations, current }) {
  if (!operations.length) return <div className="empty-state"><p>Nothing has been run on this cluster yet.</p></div>
  return (
    <div>
      {current && (
        <div>
          <div className="step-row">
            <div className="step-head">
              <strong>{current.kind}</strong>
              <span className={`badge ${OP_BADGE[current.status]}`}>{current.status}</span>
              <span className="text-muted text-small">{duration(current.started_at, current.finished_at)}</span>
            </div>
            {current.error && <div className="alert alert-error mt-8" style={{ marginBottom: 0 }}>{current.error}</div>}
          </div>
          {current.steps.map(step => (
            <div className="step-row" key={step.idx}>
              <div className="step-head">
                <span className={`badge ${STEP_BADGE[step.status]}`}>{step.status}</span>
                <span>{step.name}</span>
              </div>
              {step.output && <pre className="log-viewer step-output">{step.output}</pre>}
            </div>
          ))}
        </div>
      )}
      {operations.slice(1).map(op => (
        <div className="step-row" key={op.id}>
          <div className="step-head">
            <span>{op.kind}</span>
            <span className={`badge ${OP_BADGE[op.status]}`}>{op.status}</span>
            <span className="text-muted text-small">{duration(op.started_at, op.finished_at)}</span>
            {op.error && <span className="text-muted text-small">{op.error}</span>}
          </div>
        </div>
      ))}
    </div>
  )
}
