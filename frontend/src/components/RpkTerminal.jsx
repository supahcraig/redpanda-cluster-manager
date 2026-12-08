import { useEffect, useRef, useState } from 'react'
import { runRpk } from '../api.js'

const QUICK = ['cluster info', 'cluster health', 'topic list', 'cluster config status']

// A command line for the cluster: each command runs `rpk` inside one of its brokers, where rpk is already set up.
export default function RpkTerminal({ clusterId }) {
  const [entries, setEntries] = useState([])     // { command, output, exitCode, error, broker }
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const history = useRef([])
  const cursor = useRef(0)
  const screen = useRef(null)
  const input = useRef(null)

  useEffect(() => {
    if (screen.current) screen.current.scrollTop = screen.current.scrollHeight
  }, [entries, busy])
  useEffect(() => { if (!busy && input.current) input.current.focus({ preventScroll: true }) }, [busy])

  async function run(text) {
    const command = text.trim().replace(/^rpk\s+/, '')
    if (!command || busy) return
    history.current = [...history.current.filter(c => c !== command), command]
    cursor.current = history.current.length
    setValue('')
    setBusy(true)
    let entry
    try {
      const r = await runRpk(clusterId, command)
      entry = { command: r.command, output: r.output, exitCode: r.exit_code, broker: r.broker }
    } catch (e) {
      entry = { command: `rpk ${command}`, output: '', error: e.message }
    }
    setEntries(list => [...list, entry].slice(-50))
    setBusy(false)
  }

  function onKeyDown(e) {
    if (e.key === 'Enter') { e.preventDefault(); run(value) }
    if (e.key === 'ArrowUp' && history.current.length) {
      e.preventDefault()
      cursor.current = Math.max(0, cursor.current - 1)
      setValue(history.current[cursor.current])
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      cursor.current = Math.min(history.current.length, cursor.current + 1)
      setValue(history.current[cursor.current] || '')
    }
  }

  return (
    <div className="rpk">
      <div className="rpk-quick">
        <span className="text-muted text-small">Try:</span>
        {QUICK.map(c => <button key={c} type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={() => run(c)}>{c}</button>)}
        {entries.length > 0 && <button type="button" className="btn btn-secondary btn-sm rpk-clear" onClick={() => setEntries([])}>Clear</button>}
      </div>
      <div className="rpk-screen" ref={screen} onClick={() => input.current && input.current.focus()}>
        {entries.length === 0 && !busy && (
          <div className="rpk-hint">Commands run inside one of this cluster's brokers, where rpk is already connected to it. Type what follows "rpk", for example: topic create orders -p 3</div>
        )}
        {entries.map((e, i) => (
          <div key={i} className="rpk-entry">
            <div className="rpk-command"><span className="rpk-prompt">$</span> {e.command}</div>
            {e.output && <pre className="rpk-output">{e.output}</pre>}
            {e.error && <div className="rpk-error">{e.error}</div>}
            {!e.error && e.exitCode !== 0 && (
              <div className="rpk-error">{e.exitCode == null ? 'stopped before it finished' : `exit code ${e.exitCode}`}</div>
            )}
          </div>
        ))}
        {busy && <div className="rpk-hint">running…</div>}
        <div className="rpk-line">
          <span className="rpk-prompt">$ rpk</span>
          <input ref={input} className="rpk-input" aria-label="rpk command" value={value} disabled={busy} spellCheck={false}
            autoComplete="off" autoCapitalize="off" placeholder="cluster info"
            onChange={e => setValue(e.target.value)} onKeyDown={onKeyDown} />
        </div>
      </div>
      <div className="text-muted text-small rpk-note">Each command is cut off after 30 seconds, so ones that wait for input or run until interrupted (such as topic consume without -n) cannot finish here. Up and down arrows recall earlier commands.</div>
    </div>
  )
}
