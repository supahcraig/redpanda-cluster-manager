import {
  buildLabel, capacity, cidrRange, cidrRanges, parseUtc, since, stateBadge, stateLabel, zoneLabel, zoneSentence, zoneSpread, actionsFor,
} from './format.js'

test('capacity names the disks and the total', () => {
  expect(capacity(4)).toBe('4 x 375 GB (1,500 GB)')
  expect(capacity(1)).toBe('1 x 375 GB (375 GB)')
  expect(capacity(24)).toBe('24 x 375 GB (9,000 GB)')
})

test('zoneLabel shows the zone actually secured', () => {
  expect(zoneLabel({ zones: ['us-central1-f'], definition: { zones: ['any'] } })).toBe('us-central1-f')
  expect(zoneLabel({ zones: [], definition: { zones: ['us-central1-c'] } })).toBe('us-central1-c')
})

test('zoneLabel says when the zone is not chosen yet', () => {
  expect(zoneLabel({ zones: [], definition: { zones: ['any'] } })).toBe('Any zone (chosen at bring-up)')
})

test('every state has a label and a badge class', () => {
  for (const s of ['defined', 'building', 'running', 'changing', 'stopping', 'failed', 'deleting']) {
    expect(stateLabel(s)).toMatch(/\w/)
    expect(stateBadge(s)).toMatch(/^badge badge-/)
  }
  expect(stateLabel('defined')).toBe('Down')
  expect(stateLabel('building')).toBe('Bringing up')
})

test('timestamps from the API are naive UTC', () => {
  expect(parseUtc('2026-11-30T10:00:00').toISOString()).toBe('2026-11-30T10:00:00.000Z')
  expect(parseUtc('2026-11-30T10:00:00Z').toISOString()).toBe('2026-11-30T10:00:00.000Z')
})

test('since gives a short duration', () => {
  const now = new Date('2026-11-30T12:30:00Z')
  expect(since('2026-11-30T12:29:30', now)).toBe('under a minute')
  expect(since('2026-11-30T12:05:00', now)).toBe('25 min')
  expect(since('2026-11-30T09:00:00', now)).toBe('3 h 30 min')
})

test('the actions offered depend on the state', () => {
  expect(actionsFor('defined')).toEqual(['up', 'edit', 'delete'])
  expect(actionsFor('running')).toEqual(['down', 'delete'])
  expect(actionsFor('failed')).toEqual(['retry', 'down', 'delete'])
  expect(actionsFor('building')).toEqual([])
})

test('buildLabel names a release, a commit after one, and a dev build', () => {
  const commit = '689fbf7e17f2a93ff2afbaebb580129be7e43bb2'
  expect(buildLabel({ version: '0.1.10', commit, built: '2026-12-18T23:10:00Z' })).toEqual({
    label: 'v0.1.10 · 689fbf7', title: `Control plane 0.1.10\ncommit ${commit}\nbuilt 2026-12-18T23:10:00Z` })
  expect(buildLabel({ version: '0.1.10+689fbf7', commit }).label).toBe('v0.1.10+689fbf7')
  expect(buildLabel({ version: '0.1.10+689fbf7.local.dirty', commit }).label).toBe('v0.1.10+689fbf7.local.dirty')
  expect(buildLabel({ version: 'dev', commit: '', built: '' })).toEqual({ label: 'dev build', title: 'Control plane dev' })
  expect(buildLabel(undefined)).toBeNull()
  expect(buildLabel({})).toBeNull()
})

test('a three-zone cluster is shown in all its zones', () => {
  const three = ['us-central1-a', 'us-central1-b', 'us-central1-c']
  expect(zoneLabel({ zones: three, definition: { zones: three } })).toBe('us-central1-a, us-central1-b, us-central1-c')
  expect(zoneLabel({ zones: [], definition: { zones: three } })).toBe('us-central1-a, us-central1-b, us-central1-c')
  expect(zoneSentence({ zones: [], definition: { zones: three } })).toMatch(/^Three zones: us-central1-a, us-central1-b, us-central1-c/)
  expect(zoneSpread({ definition: { zones: three } })).toBe(3)
  expect(zoneSpread({ definition: { zones: ['any'] } })).toBe(1)
})

test('a client range gives its address count and its first and last address', () => {
  expect(cidrRange('10.1.0.0/16')).toEqual({ cidr: '10.1.0.0/16', addresses: 65536, first: '10.1.0.0', last: '10.1.255.255' })
  expect(cidrRange('10.68.0.0/14')).toEqual({ cidr: '10.68.0.0/14', addresses: 262144, first: '10.68.0.0', last: '10.71.255.255' })
  expect(cidrRange(' 10.0.128.0/18 ')).toMatchObject({ addresses: 16384, first: '10.0.128.0', last: '10.0.191.255' })
  expect(cidrRange('10.1.2.3/16')).toMatchObject({ first: '10.1.0.0', last: '10.1.255.255' })
  expect(cidrRange('192.168.1.7')).toMatchObject({ addresses: 1, first: '192.168.1.7', last: '192.168.1.7' })
  expect(cidrRange('0.0.0.0/0')).toMatchObject({ addresses: 4294967296, first: '0.0.0.0', last: '255.255.255.255' })
  expect(cidrRange('10.0.0.0/33').error).toBe('not an IPv4 range')
  expect(cidrRange('10.0.300.0/24').error).toBe('not an IPv4 range')
  expect(cidrRange('fd00::/8').error).toBe('not an IPv4 range')
  expect(cidrRanges('10.1.0.0/16, ,10.2.0.0/24').map(r => r.addresses)).toEqual([65536, 256])
})
