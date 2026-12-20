import { checkRange, splitRanges } from './ranges.js'

test('a range is checked as the API checks it, with its wording', () => {
  expect(checkRange(' 10.1.0.0/16 ')).toEqual({ cidr: '10.1.0.0/16' })
  expect(checkRange('10.1.2.3/32')).toEqual({ cidr: '10.1.2.3/32' })
  expect(checkRange('10.1.0.0').error).toBe('10.1.0.0 is not a valid range: give a prefix length, for example 10.1.0.0/16, or /32 for one address')
  expect(checkRange('').error).toMatch(/^nothing is not a valid range/)
  expect(checkRange('0.0.0.0/0').error).toBe('a /0 range would open the API to every address, and the API has no login')
  expect(checkRange('10.1.0.5/16').error).toBe('10.1.0.5/16 has address bits set beyond its prefix; did you mean 10.1.0.0/16?')
  expect(checkRange('fd00::/8').error).toBe('fd00::/8 is not an IPv4 range; the load balancer takes IPv4 ranges only')
  for (const bad of ['10.1.0.0/33', '10.256.0.0/16', '010.1.0.0/16', 'banana/8', '10.1.0/16', '10.1.0.0/'])
    expect(checkRange(bad).error).toBe(`${bad} is not a valid range, for example 10.1.0.0/16`)
  expect(checkRange('10.1.0.0/16', { '10.1.0.0/16': 'omb' }).error).toBe('10.1.0.0/16 is already allowed, as omb')
})

test('pasted ranges are split on commas, spaces and new lines', () => {
  expect(splitRanges('10.0.0.0/24, 10.0.1.0/24\n10.0.2.0/24\t ,')).toEqual(['10.0.0.0/24', '10.0.1.0/24', '10.0.2.0/24'])
  expect(splitRanges('')).toEqual([])
})
