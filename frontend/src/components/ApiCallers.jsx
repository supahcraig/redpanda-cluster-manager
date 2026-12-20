import { useCallback, useEffect, useState } from 'react'
import { addCaller, addCallerRange, listCallers, removeCaller, removeCallerRange } from '../api.js'
import CopyField from './CopyField.jsx'
import RangeChips, { withDraft } from './RangeChips.jsx'

const CLOUDS = { gcp: 'GCP', aws: 'AWS' }

// Lets another tool on the private network call this API. The values go between two apps by hand, so each one
// here has a copy button and says where it goes.
export default function ApiCallers({ meta }) {
  const [view, setView] = useState(null)
  const [name, setName] = useState('')
  const [chips, setChips] = useState([])
  const [draft, setDraft] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => listCallers().then(setView).catch(e => setError(e.message)), [])
  useEffect(() => { load() }, [load])
  // An address being assigned, or a change not applied yet, settles without the user doing anything.
  const settling = view && (view.state === 'assigning' || view.state === 'unknown' || !view.applied)
  useEffect(() => {
    if (!settling) return undefined
    const timer = setInterval(load, 5000)
    return () => clearInterval(timer)
  }, [settling, load])

  async function change(action) {
    setError(null)
    setBusy(true)
    try {
      setView(await action())
      return true
    } catch (err) {
      setError(err.message)
      return false
    } finally {
      setBusy(false)
    }
  }

  const callers = view?.callers || []
  const held = Object.fromEntries(callers.flatMap(c => c.ranges.map(r => [r, c.name])))
  const existing = callers.find(c => c.name === name.trim())
  const suggestions = (meta.default_client_cidrs || []).filter(c => !held[c] && !chips.includes(c))

  async function add(e) {
    e.preventDefault()
    const taken = withDraft(chips, draft, held)
    if (taken.error) { setError(taken.error); return }
    setChips(taken.chips)
    setDraft('')
    // Ranges for a caller that exists are added one at a time; the list shows whichever went in before a refusal.
    const done = await change(existing
      ? async () => { let v; for (const r of taken.chips) v = await addCallerRange(existing.name, r); return v }
      : () => addCaller(name.trim(), taken.chips))
    if (done) { setName(''); setChips([]) } else load()
  }

  const gone = (ranges) => `${ranges.join(', ')} will no longer be able to call this API on its private address.`

  function remove(caller) {
    if (!window.confirm(`Remove ${caller.name}? ${gone(caller.ranges)}`)) return
    change(() => removeCaller(caller.name))
  }

  function removeRange(caller, range) {
    const last = caller.ranges.length === 1
    const ask = last
      ? `${range} is the last range of ${caller.name}, so ${caller.name} is removed too. ${gone([range])}`
      : `Remove ${range} from ${caller.name}? ${gone([range])}`
    if (!window.confirm(ask)) return
    change(() => removeCallerRange(caller.name, range))
  }
  const network = [['cloud', CLOUDS[meta.cloud] || meta.cloud], ['project', meta.project_id], ['region', meta.region], ['VPC', meta.vpc_id]]
    .filter(([, value]) => value)

  return (
    <section className="card mt-16" aria-labelledby="api-callers">
      <div className="card-header"><h2 className="card-title" id="api-callers">API callers</h2></div>
      <div className="card-body">
        <p className="text-muted">
          Lets another tool on the private network, such as OMB, read this install&apos;s clusters and their connection
          details. The API has no login: a caller gets the whole API, including bringing clusters up and down and
          running rpk. Keep each range only as wide as it needs to be.
        </p>

        <div role="group" aria-label="This install's network" className="mb-16">
          <div className="section-label">This install&apos;s network</div>
          <div className="text-muted text-small">Compare these with what OMB shows, to confirm both are on the same network.</div>
          <div className="connection-grid">
            {network.map(([label, value]) => (
              <div key={label} style={{ display: 'contents' }}>
                <span className="text-muted">{label === 'VPC' ? 'VPC' : label[0].toUpperCase() + label.slice(1)}</span>
                {label === 'cloud' ? <span>{value}</span> : <CopyField name={label} value={value} />}
              </div>
            ))}
          </div>
        </div>

        <div className="section-label">Callers</div>
        <div className="text-muted text-small">
          The ranges to enter are shown in OMB under Settings, &quot;This install&apos;s network&quot;. A range can only
          reach the private address if its network can route here: the same VPC, or a peered one.
        </div>
        {error && <div className="alert alert-error" role="alert">{error}</div>}
        {!view && !error && <div className="text-muted">Loading…</div>}
        {view && callers.length === 0 && <div className="text-muted">No callers yet. Add one and this install is given a private address.</div>}
        {callers.length > 0 && (
          <table className="table">
            <thead><tr><th>Who is calling</th><th>Ranges</th><th /></tr></thead>
            <tbody>
              {callers.map(c => (
                <tr key={c.name}>
                  <td>{c.name}</td>
                  <td>
                    <div className="chip-list">
                      {c.ranges.map(r => (
                        <span key={r} className="chip-value" data-testid="chip">
                          {r}
                          <button type="button" className="chip-remove" aria-label={`Remove ${r} from ${c.name}`} disabled={busy}
                            onClick={() => removeRange(c, r)}>×</button>
                        </span>
                      ))}
                    </div>
                  </td>
                  <td style={{ textAlign: 'right' }}>
                    <button type="button" className="btn btn-danger btn-sm" aria-label={`Remove ${c.name}`} disabled={busy} onClick={() => remove(c)}>Remove</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        <form onSubmit={add}>
          <div className="form-row" style={{ alignItems: 'flex-end' }}>
            <div className="form-group flex-1">
              <label className="form-label" htmlFor="caller-name">Who is calling</label>
              <input className="form-input" id="caller-name" value={name} onChange={e => setName(e.target.value)}
                placeholder="OMB benchmark tool" maxLength={40} required aria-describedby="caller-name-hint" />
              <div className="form-hint" id="caller-name-hint">
                A label for you, such as OMB benchmark tool. It is shown in this list and nowhere else; it does not affect access.
              </div>
            </div>
            <div className="form-group flex-2">
              <label className="form-label" htmlFor="caller-ranges">Ranges</label>
              <RangeChips id="caller-ranges" label="New ranges" chips={chips} onChange={setChips} held={held}
                draft={draft} setDraft={setDraft} disabled={busy} />
              <div className="form-hint">
                Every range the tool calls from. Enter, a comma or a space adds one; a pasted list adds them all.
              </div>
            </div>
            <div className="form-group">
              <button type="submit" className="btn btn-primary" disabled={busy || !name.trim() || (!chips.length && !draft.trim())}>
                {existing ? `Add to ${existing.name}` : 'Add caller'}
              </button>
            </div>
          </div>
        </form>
        {suggestions.length > 0 && (
          <div className="mb-16">
            <span className="text-muted text-small">This install&apos;s default client ranges: </span>
            {suggestions.map(c => (
              <button type="button" key={c} className="btn btn-ghost btn-sm" aria-label={`Add ${c}`} disabled={busy}
                onClick={() => setChips([...chips, c])}>+ {c}</button>
            ))}
          </div>
        )}

        <div className="section-label">Private address</div>
        {view && <Address view={view} />}
      </div>
    </section>
  )
}

function Address({ view }) {
  return (
    <div>
      {!view.applied && (
        <div className="alert alert-warning" role="alert">
          <strong>Not applied yet.</strong>{' '}
          {view.live_ranges
            ? <>The private address currently admits {view.live_ranges.length ? view.live_ranges.join(', ') : 'no one'}, which is not what the list above says. </>
            : null}
          It is tried again with the next change, and when the control plane restarts.
          {view.error && <div className="text-small">{view.error}</div>}
        </div>
      )}
      {view.state === 'none' && view.applied && <div className="text-muted">None: there are no callers yet.</div>}
      {view.state === 'assigning' && <div className="text-muted">The address is still being assigned. This takes a minute or two.</div>}
      {view.address && (
        <div>
          <CopyField name="private address" value={view.address} />
          <div className="text-muted text-small">Paste this into OMB, Settings, Cluster manager address.</div>
          <div className="text-muted text-small" data-testid="address-timing">
            A new address can take a few minutes to start working after it appears here: on AWS its name is not found
            at first, and on either cloud the load balancer is still being set up. If OMB&apos;s test fails right
            after the address appears, wait two or three minutes and test again.
          </div>
        </div>
      )}
    </div>
  )
}
