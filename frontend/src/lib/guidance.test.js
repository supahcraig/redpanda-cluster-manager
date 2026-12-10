import { advice, kindLabel, lastLine, progress, quietNote } from './guidance.js'

const step = (idx, name, status, output = '') => ({ idx, name, status, output })
const OP = (over = {}) => ({ kind: 'bring up', status: 'running', error: null, started_at: '2026-12-08T18:55:00', finished_at: null,
  steps: [step(0, 'Reserve capacity and create nodes', 'done'), step(1, 'Wait for nodes', 'running', 'a\n2 of 3 nodes ready\n\n'),
    step(2, 'Create namespace', 'pending')], ...over })

test('progress names the step in hand, its place and its latest line', () => {
  const p = progress(OP())
  expect(p).toMatchObject({ index: 2, total: 3, step: 'Wait for nodes', line: '2 of 3 nodes ready' })
  expect(p.hint).toMatch(/node/i)
})

test('progress of a failed operation points at the step that failed', () => {
  const failed = OP({ status: 'failed', steps: [step(0, 'Reserve capacity and create nodes', 'failed', 'x\nFAILED: no capacity\n'),
    step(1, 'Wait for nodes', 'pending')] })
  expect(progress(failed)).toMatchObject({ index: 1, total: 2, step: 'Reserve capacity and create nodes' })
})

test('no operation, no progress', () => { expect(progress(null)).toBeNull() })

test('the last line skips blanks and is cut to a readable length', () => {
  expect(lastLine('one\ntwo\n\n  \n')).toBe('two')
  expect(lastLine('')).toBe('')
  expect(lastLine('x'.repeat(500)).length).toBeLessThanOrEqual(201)
})

test('a stockout is explained as a shortage, with what to do', () => {
  const lines = advice('no zone in the region had capacity. us-central1-a: no capacity (...)', null)
  expect(lines.join(' ')).toMatch(/shortage/i)
  expect(lines.join(' ')).toMatch(/Nothing was created/)
  expect(lines.join(' ')).toMatch(/Retry/)
  expect(lines.join(' ')).toMatch(/Bring down, then Edit/)
})

test('a stockout that still holds machines says so and does not claim nothing was created', () => {
  const lines = advice('us-central1-c: no capacity', { machines: 3, since: '2026-12-08T18:00:00' })
  expect(lines.join(' ')).not.toMatch(/Nothing was created/)
  expect(lines.join(' ')).toMatch(/3 machines are reserved and billing/)
})

test('a refused permission says where to grant it', () => {
  const lines = advice("Reserve capacity and create nodes: Error 403: Required 'compute.reservations.create' permission", null)
  expect(lines.join(' ')).toMatch(/terraform\/install/)
  expect(lines.join(' ')).toMatch(/Retry/)
})

test('a control plane restart says retry continues', () => {
  expect(advice('control plane restarted', null).join(' ')).toMatch(/continues from the step/)
})

test('an internal error is called a fault in the control plane', () => {
  expect(advice('internal error: database is locked', null).join(' ')).toMatch(/fault in the control plane/)
})

test('any other failure still says what the buttons do', () => {
  const lines = advice('Wait for brokers: 0 of 2 brokers ready after 1800 s', { machines: 2, since: '2026-12-08T18:00:00' })
  expect(lines.join(' ')).toMatch(/Retry/)
  expect(lines.join(' ')).toMatch(/2 machines are reserved and billing/)
})

test('a long silence is pointed out, a short one is not', () => {
  expect(quietNote(2)).toBeNull()
  expect(quietNote(7)).toMatch(/No new output for 7 min/)
  expect(quietNote(7)).toMatch(/restart/i)
})

test('broker changes have their own labels and hints', () => {
  expect(kindLabel('add brokers')).toBe('Adding brokers')
  expect(kindLabel('remove broker')).toBe('Removing a broker')
  const op = { steps: [{ idx: 0, name: 'Drain the broker', status: 'running', output: 'broker 2: 40 partition replicas left to move\n' }] }
  expect(progress(op).hint).toMatch(/moves its data/i)
})

test('a failed change to a running cluster says it is still running', () => {
  const lines = advice('Reserve capacity and add nodes: us-central1-a: no capacity for more brokers', null, { running: true }).join(' ')
  expect(lines).toMatch(/still running/)
  expect(lines).not.toMatch(/Bring down, then Edit/)
  expect(advice('Drain the broker: no progress for 15 min', null, { running: true }).join(' ')).toMatch(/Remove without draining/)
})
