import { cidrRanges } from '../lib/format.js'

// Each client range with how many addresses it covers and its first and last address.
export default function ClientRanges({ cidrs }) {
  const ranges = cidrRanges(Array.isArray(cidrs) ? cidrs.join(',') : cidrs)
  if (!ranges.length) return null
  return (
    <table className="range-table" data-testid="client-ranges">
      <thead><tr><th>Range</th><th>Addresses</th><th>First</th><th>Last</th></tr></thead>
      <tbody>
        {ranges.map((r, i) => (
          <tr key={`${r.cidr}-${i}`}>
            <td className="mono">{r.cidr}</td>
            {r.error
              ? <td colSpan={3} className="text-error">{r.error}</td>
              : <>
                  <td>{r.addresses.toLocaleString('en-US')}</td>
                  <td className="mono">{r.first}</td>
                  <td className="mono">{r.last}</td>
                </>}
          </tr>
        ))}
      </tbody>
    </table>
  )
}
