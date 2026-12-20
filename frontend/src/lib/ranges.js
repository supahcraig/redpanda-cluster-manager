// The checks the API makes on a caller range (backend/callers.py, check_cidr), with its wording, so a range can be
// refused as it is typed. The API stays the judge: this only saves a round trip.
export function checkRange(raw, held = {}) {
  const text = (raw || '').trim()
  if (!text.includes('/')) {
    return { error: `${text || 'nothing'} is not a valid range: give a prefix length, for example 10.1.0.0/16, or /32 for one address` }
  }
  const [address, bits] = text.split('/')
  if (address.includes(':')) return { error: `${text} is not an IPv4 range; the load balancer takes IPv4 ranges only` }
  const octets = address.split('.')
  const good = octets.length === 4 && octets.every(o => /^(0|[1-9]\d{0,2})$/.test(o) && Number(o) <= 255) &&
    /^(0|[1-9]\d?)$/.test(bits) && Number(bits) <= 32
  if (!good) return { error: `${text} is not a valid range, for example 10.1.0.0/16` }
  const prefix = Number(bits)
  if (prefix === 0) return { error: 'a /0 range would open the API to every address, and the API has no login' }
  const ip = octets.reduce((n, o) => n * 256 + Number(o), 0)
  const size = 2 ** (32 - prefix)
  const network = Math.floor(ip / size) * size
  if (network !== ip) {
    const dotted = [24, 16, 8, 0].map(s => Math.floor(network / 2 ** s) % 256).join('.')
    return { error: `${text} has address bits set beyond its prefix; did you mean ${dotted}/${prefix}?` }
  }
  if (held[text]) return { error: `${text} is already allowed, as ${held[text]}` }
  return { cidr: text }
}

// The ranges in pasted text: separated by commas, spaces or new lines.
export const splitRanges = (text) => (text || '').split(/[\s,]+/).filter(Boolean)
