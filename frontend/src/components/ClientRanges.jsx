import { cidrRanges } from '../lib/format.js'

// One line per client range: how many addresses it covers, and its first and last address.
export default function ClientRanges({ cidrs }) {
  const ranges = cidrRanges(Array.isArray(cidrs) ? cidrs.join(',') : cidrs)
  if (!ranges.length) return null
  return (
    <div className="range-lines" data-testid="client-ranges">
      {ranges.map((r, i) => (
        <div key={`${r.cidr}-${i}`} className={r.error ? 'range-bad' : 'range-ok'}>
          {r.error
            ? `${r.cidr}: ${r.error}`
            : `${r.cidr}: ${r.addresses.toLocaleString('en-US')} address${r.addresses === 1 ? '' : 'es'}, ${r.first} – ${r.last}`}
        </div>
      ))}
    </div>
  )
}
