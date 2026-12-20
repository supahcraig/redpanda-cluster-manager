import { useState } from 'react'
import { checkRange, splitRanges } from '../lib/ranges.js'

// A field of ranges as chips. Enter, a comma or a space makes what is typed a chip; a pasted list makes several.
// Each range is checked as it is added, and a refused one stays in the field with the reason under it.
// `draft` and `setDraft` are the text not yet made a chip, held by the parent so a submit can take it too.
export default function RangeChips({ id, label, chips, onChange, held, draft, setDraft, disabled }) {
  const [refused, setRefused] = useState(null)

  function take(texts) {
    const next = [...chips]
    for (const text of texts) {
      const { cidr, error } = checkRange(text, held)
      if (error) {
        onChange(next)
        setRefused(error)
        setDraft(text)
        return false
      }
      if (!next.includes(cidr)) next.push(cidr)
    }
    onChange(next)
    setRefused(null)
    setDraft('')
    return true
  }

  function onKeyDown(e) {
    if ((e.key === 'Enter' || e.key === ',' || e.key === ' ') && draft.trim()) {
      e.preventDefault()
      take([draft])
    } else if (e.key === ',' || e.key === ' ') {
      e.preventDefault()
    } else if (e.key === 'Backspace' && !draft && chips.length) {
      onChange(chips.slice(0, -1))
    }
  }

  function onPaste(e) {
    const texts = splitRanges(e.clipboardData.getData('text'))
    if (texts.length < 2) return
    e.preventDefault()
    take(draft.trim() ? [draft, ...texts] : texts)
  }

  return (
    <div role="group" aria-label={label}>
      <div className="chip-input" onClick={() => document.getElementById(id)?.focus()}>
        {chips.map(c => (
          <span key={c} className="chip-value" data-testid="chip">
            {c}
            <button type="button" className="chip-remove" aria-label={`Remove ${c} from the new ranges`} disabled={disabled}
              onClick={() => onChange(chips.filter(x => x !== c))}>×</button>
          </span>
        ))}
        <input id={id} className="chip-input-field" value={draft} disabled={disabled} placeholder={chips.length ? '' : '10.1.0.0/16'}
          onChange={e => { setDraft(e.target.value); setRefused(null) }} onKeyDown={onKeyDown} onPaste={onPaste} />
      </div>
      {refused && <div className="form-hint range-bad" data-testid="range-refused">{refused}</div>}
    </div>
  )
}

// Adds what is still typed to the chips, for a submit: { chips }, or { error } when it is refused.
export function withDraft(chips, draft, held) {
  if (!draft.trim()) return { chips }
  const { cidr, error } = checkRange(draft, held)
  if (error) return { error }
  return { chips: chips.includes(cidr) ? chips : [...chips, cidr] }
}
