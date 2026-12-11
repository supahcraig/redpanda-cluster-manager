import { useState } from 'react'

// Puts text on the clipboard. Browsers only provide navigator.clipboard on HTTPS and localhost, and this UI is
// usually served over plain HTTP at an IP address, so the older selection-based copy is the fallback.
export async function copyText(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch { /* refused: try the fallback */ }
  }
  const scratch = document.createElement('textarea')
  scratch.className = 'copy-scratch'
  scratch.value = text
  scratch.setAttribute('readonly', '')
  scratch.style.cssText = 'position:fixed;top:0;left:0;opacity:0'
  const focused = document.activeElement
  document.body.appendChild(scratch)
  try {
    scratch.focus()
    scratch.select()
    return document.execCommand('copy')
  } catch {
    return false
  } finally {
    scratch.remove()
    focused?.focus?.()
  }
}

// A value with a button that copies it. `name` labels the button: "Copy seed brokers".
export default function CopyField({ name, value, children }) {
  const [result, setResult] = useState(null)
  async function copy() {
    setResult(await copyText(value) ? 'Copied' : 'Not copied')   // not copied: the text is on screen to select
    setTimeout(() => setResult(null), 1500)
  }
  return (
    <div className="copy-field">
      {children || <code>{value || '—'}</code>}
      <button type="button" className="btn btn-ghost btn-sm" aria-label={`Copy ${name}`} disabled={!value} onClick={copy}>
        {result || 'Copy'}
      </button>
    </div>
  )
}
