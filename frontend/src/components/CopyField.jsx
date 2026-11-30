import { useState } from 'react'

// A value with a button that copies it. `name` labels the button: "Copy seed brokers".
export default function CopyField({ name, value, children }) {
  const [copied, setCopied] = useState(false)
  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch { /* clipboard unavailable: the text is on screen to select */ }
  }
  return (
    <div className="copy-field">
      {children || <code>{value || '—'}</code>}
      <button type="button" className="btn btn-ghost btn-sm" aria-label={`Copy ${name}`} disabled={!value} onClick={copy}>
        {copied ? 'Copied' : 'Copy'}
      </button>
    </div>
  )
}
