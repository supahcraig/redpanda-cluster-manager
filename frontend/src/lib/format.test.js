import { capacity, parseUtc, since, stateBadge, stateLabel, zoneLabel, actionsFor } from './format.js'

test('capacity names the disks and the total', () => {
  expect(capacity(4)).toBe('4 x 375 GB (1,500 GB)')
  expect(capacity(1)).toBe('1 x 375 GB (375 GB)')
  expect(capacity(24)).toBe('24 x 375 GB (9,000 GB)')
})

test('zoneLabel shows the zone actually secured', () => {
  expect(zoneLabel({ zone: 'us-central1-f', definition: { zones: ['any'] } })).toBe('us-central1-f')
  expect(zoneLabel({ zone: null, definition: { zones: ['us-central1-c'] } })).toBe('us-central1-c')
})

test('zoneLabel says when the zone is not chosen yet', () => {
  expect(zoneLabel({ zone: null, definition: { zones: ['any'] } })).toBe('Any zone (chosen at bring-up)')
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
