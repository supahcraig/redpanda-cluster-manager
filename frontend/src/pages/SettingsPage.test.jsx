import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { vi } from 'vitest'
import * as api from '../api.js'
import { MetaProvider } from '../context/MetaContext.jsx'
import SettingsPage from './SettingsPage.jsx'

vi.mock('../api.js')

const GCP = { cloud: 'gcp', project_id: 'my-project', region: 'us-central1', zones: ['us-central1-a'], vpc_id: 'omb-vpc',
  host_cluster: 'cm-host', default_client_cidrs: ['10.1.0.0/16', '10.68.0.0/14'], redpanda_versions: ['v26.3.1'] }
const AWS = { cloud: 'aws', project_id: '', region: 'us-east-1', zones: ['us-east-1b'], vpc_id: 'vpc-0abc',
  host_cluster: 'cm-host', default_client_cidrs: ['10.0.0.0/16'], redpanda_versions: ['v26.3.1'] }

const NONE = { callers: [], address: null, state: 'none', applied: true, live_ranges: [], error: null }
const nodes = { name: 'omb nodes', ranges: ['10.1.0.0/16'], added_at: '2026-12-17T10:00:00' }
const omb = { name: 'OMB benchmark tool', ranges: ['10.0.0.0/24', '10.0.1.0/24'], added_at: '2026-12-17T10:00:00' }
const TWO = { callers: [omb], address: 'http://10.3.0.50', state: 'ready', applied: true, live_ranges: ['10.0.0.0/24', '10.0.1.0/24'], error: null }
const READY = { callers: [nodes], address: 'http://10.3.0.50', state: 'ready', applied: true, live_ranges: ['10.1.0.0/16'], error: null }

async function show(view = NONE, meta = GCP) {
  api.getMeta.mockResolvedValue(meta)
  api.listCallers.mockResolvedValue(view)
  render(<MemoryRouter><MetaProvider><SettingsPage /></MetaProvider></MemoryRouter>)
  const section = (await screen.findByRole('heading', { name: 'API callers' })).closest('section')
  await waitFor(() => expect(section).not.toHaveTextContent('Loading…'))     // the callers arrive after the page does
  return section
}

beforeEach(() => { vi.resetAllMocks() })

test("this install's network is shown, each value with a copy button", async () => {
  const section = await show()
  const network = within(section).getByRole('group', { name: "This install's network" })
  expect(network).toHaveTextContent('GCP')
  for (const [name, value] of [['project', 'my-project'], ['region', 'us-central1'], ['VPC', 'omb-vpc']]) {
    expect(within(network).getByText(value)).toBeInTheDocument()
    expect(within(network).getByRole('button', { name: `Copy ${name}` })).toBeEnabled()
  }
})

test('on AWS there is no project to show', async () => {
  const section = await show(NONE, AWS)
  const network = within(section).getByRole('group', { name: "This install's network" })
  expect(network).toHaveTextContent('AWS')
  expect(within(network).getByText('vpc-0abc')).toBeInTheDocument()
  expect(within(network).queryByRole('button', { name: 'Copy project' })).toBeNull()
})

test('with no callers it says so, and there is no address', async () => {
  const section = await show()
  expect(section).toHaveTextContent('No callers yet')
  expect(within(section).queryByRole('button', { name: 'Copy private address' })).toBeNull()
})

test('it says where the ranges come from, what a caller gets, and what a range needs to reach here', async () => {
  const section = await show()
  expect(section).toHaveTextContent('shown in OMB under Settings, "This install\'s network"')
  expect(section).toHaveTextContent('the whole API')
  expect(section).toHaveTextContent(/same VPC, or a peered one/)
})

const chips = (section) => within(within(section).getByRole('group', { name: 'New ranges' })).queryAllByTestId('chip').map(c => c.textContent.replace('×', ''))

test('the name field says what it is for', async () => {
  const section = await show()
  const field = within(section).getByLabelText('Who is calling')
  expect(field).toHaveAttribute('maxLength', '40')
  expect(section).toHaveTextContent('A label for you, such as OMB benchmark tool. It is shown in this list and nowhere else; it does not affect access.')
})

test('ranges are typed as chips: Enter, comma or space adds one', async () => {
  const section = await show()
  const field = within(section).getByLabelText('Ranges')
  await userEvent.type(field, '10.0.0.0/24{Enter}10.0.1.0/24,10.0.2.0/24 ')
  expect(chips(section)).toEqual(['10.0.0.0/24', '10.0.1.0/24', '10.0.2.0/24'])
  expect(field).toHaveValue('')
})

test('a pasted list of ranges becomes several chips', async () => {
  const section = await show()
  const field = within(section).getByLabelText('Ranges')
  await userEvent.click(field)
  await userEvent.paste('10.0.0.0/24, 10.0.1.0/24\n10.0.2.0/24  10.0.0.0/24')
  expect(chips(section)).toEqual(['10.0.0.0/24', '10.0.1.0/24', '10.0.2.0/24'])
})

test('a refused range is not made a chip, and says why', async () => {
  const section = await show(READY)
  const field = within(section).getByLabelText('Ranges')
  for (const [typed, says] of [
    ['0.0.0.0/0', 'every address'], ['10.1.0.5/16', 'did you mean 10.1.0.0/16?'], ['10.1.0.0', 'prefix length'],
    ['fd00::/8', 'IPv4'], ['banana', 'not a valid range'], ['10.1.0.0/16', 'already allowed, as omb nodes'],
  ]) {
    await userEvent.clear(field)
    await userEvent.type(field, `${typed}{Enter}`)
    expect(within(section).getByTestId('range-refused')).toHaveTextContent(says)
    expect(chips(section)).toEqual([])
    expect(field).toHaveValue(typed)                       // left there to fix
  }
  await userEvent.clear(field)
  await userEvent.type(field, '10.2.0.0/16{Enter}')
  expect(within(section).queryByTestId('range-refused')).toBeNull()
})

test('a chip is removed with its ×', async () => {
  const section = await show()
  await userEvent.type(within(section).getByLabelText('Ranges'), '10.0.0.0/24 10.0.1.0/24 ')
  await userEvent.click(within(section).getByRole('button', { name: 'Remove 10.0.0.0/24 from the new ranges' }))
  expect(chips(section)).toEqual(['10.0.1.0/24'])
})

test('a caller is added with a name and its ranges', async () => {
  const section = await show()
  api.addCaller.mockResolvedValue(TWO)
  await userEvent.type(within(section).getByLabelText('Who is calling'), 'OMB benchmark tool')
  await userEvent.type(within(section).getByLabelText('Ranges'), '10.0.0.0/24 10.0.1.0/24')    // the last one not yet a chip
  await userEvent.click(within(section).getByRole('button', { name: 'Add caller' }))
  expect(api.addCaller).toHaveBeenCalledWith('OMB benchmark tool', ['10.0.0.0/24', '10.0.1.0/24'])
  expect(await within(section).findByRole('button', { name: 'Remove OMB benchmark tool' })).toBeInTheDocument()
  expect(within(section).getByLabelText('Who is calling')).toHaveValue('')
  expect(chips(section)).toEqual([])
})

test('the listed caller shows each of its ranges as a chip', async () => {
  const section = await show(TWO)
  const row = within(section).getByText('OMB benchmark tool').closest('tr')
  expect(within(row).getAllByTestId('chip').map(c => c.textContent.replace('×', ''))).toEqual(['10.0.0.0/24', '10.0.1.0/24'])
})

test('typing an existing caller adds the ranges to it', async () => {
  const section = await show(TWO)
  api.addCallerRange.mockResolvedValue(TWO)
  await userEvent.type(within(section).getByLabelText('Who is calling'), 'OMB benchmark tool')
  await userEvent.type(within(section).getByLabelText('Ranges'), '10.0.2.0/24 10.0.3.0/24 ')
  await userEvent.click(within(section).getByRole('button', { name: 'Add to OMB benchmark tool' }))
  expect(api.addCallerRange.mock.calls).toEqual([['OMB benchmark tool', '10.0.2.0/24'], ['OMB benchmark tool', '10.0.3.0/24']])
  expect(api.addCaller).not.toHaveBeenCalled()
})

test('the default client ranges are offered, and one click adds a chip', async () => {
  const section = await show()
  await userEvent.click(within(section).getByRole('button', { name: 'Add 10.1.0.0/16' }))
  expect(chips(section)).toEqual(['10.1.0.0/16'])
  expect(api.addCaller).not.toHaveBeenCalled()
  expect(within(section).queryByRole('button', { name: 'Add 10.1.0.0/16' })).toBeNull()       // offered once
})

test('a range that is already a caller\'s is not offered again', async () => {
  const section = await show(READY)
  expect(within(section).queryByRole('button', { name: 'Add 10.1.0.0/16' })).toBeNull()
  expect(within(section).getByRole('button', { name: 'Add 10.68.0.0/14' })).toBeInTheDocument()
})

test('a range the server refuses shows why, and nothing is added', async () => {
  const section = await show()
  api.addCaller.mockRejectedValue(new Error('10.0.0.0/24 is already allowed, as someone else'))
  await userEvent.type(within(section).getByLabelText('Who is calling'), 'omb')
  await userEvent.type(within(section).getByLabelText('Ranges'), '10.0.0.0/24 ')
  await userEvent.click(within(section).getByRole('button', { name: 'Add caller' }))
  expect(await within(section).findByRole('alert')).toHaveTextContent('already allowed, as someone else')
  expect(section).toHaveTextContent('No callers yet')
  expect(chips(section)).toEqual(['10.0.0.0/24'])                 // kept, to change and try again
})

test('a caller is removed after a confirmation that lists every range losing access', async () => {
  const section = await show(TWO)
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.removeCaller.mockResolvedValue(NONE)
  await userEvent.click(within(section).getByRole('button', { name: 'Remove OMB benchmark tool' }))
  expect(confirm.mock.calls[0][0]).toMatch(/10\.0\.0\.0\/24, 10\.0\.1\.0\/24 will no longer be able to call this API/)
  expect(api.removeCaller).toHaveBeenCalledWith('OMB benchmark tool')
  await waitFor(() => expect(section).toHaveTextContent('No callers yet'))
})

test('one range is removed from a caller after confirming', async () => {
  const section = await show(TWO)
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.removeCallerRange.mockResolvedValue({ ...TWO, callers: [{ ...omb, ranges: ['10.0.1.0/24'] }] })
  await userEvent.click(within(section).getByRole('button', { name: 'Remove 10.0.0.0/24 from OMB benchmark tool' }))
  expect(confirm.mock.calls[0][0]).toMatch(/10\.0\.0\.0\/24 will no longer be able to call this API/)
  expect(api.removeCallerRange).toHaveBeenCalledWith('OMB benchmark tool', '10.0.0.0/24')
  await waitFor(() => expect(within(section).queryByRole('button', { name: 'Remove 10.0.0.0/24 from OMB benchmark tool' })).toBeNull())
})

test('removing a caller\'s last range says the caller goes too', async () => {
  const section = await show(READY)
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  await userEvent.click(within(section).getByRole('button', { name: 'Remove 10.1.0.0/16 from omb nodes' }))
  expect(confirm.mock.calls[0][0]).toMatch(/last range of omb nodes, so omb nodes is removed too/)
  expect(api.removeCallerRange).not.toHaveBeenCalled()
})

test('while the load balancer has no address yet, it says so', async () => {
  const section = await show({ ...READY, state: 'assigning', address: null })
  expect(section).toHaveTextContent('still being assigned')
  expect(within(section).queryByRole('button', { name: 'Copy private address' })).toBeNull()
})

test('the private address is shown as a URL to copy, with where to paste it', async () => {
  const section = await show(READY)
  expect(within(section).getByText('http://10.3.0.50')).toBeInTheDocument()
  expect(within(section).getByRole('button', { name: 'Copy private address' })).toBeEnabled()
  expect(section).toHaveTextContent('Paste this into OMB, Settings, Cluster manager address')
  expect(within(section).getByTestId('address-timing')).toHaveTextContent('wait two or three minutes and test again')
})

test('when the list and the load balancer disagree it says not applied yet, and what is still admitted', async () => {
  const section = await show({ callers: [], address: 'http://10.3.0.50', state: 'ready', applied: false,
    live_ranges: ['10.1.0.0/16'], error: 'saved, but not applied to the load balancer yet: the API server said no' })
  const warning = within(section).getByRole('alert')
  expect(warning).toHaveTextContent('Not applied yet')
  expect(warning).toHaveTextContent('10.1.0.0/16')
  expect(warning).toHaveTextContent('the API server said no')
})

test('when the load balancer cannot be read the callers are still listed', async () => {
  const section = await show({ callers: [nodes], address: null, state: 'unknown', applied: false, live_ranges: null,
    error: 'the load balancer could not be read: connection refused' })
  expect(within(section).getByText('omb nodes')).toBeInTheDocument()
  expect(within(section).getByRole('alert')).toHaveTextContent('connection refused')
})

test('the rest of the settings are still shown', async () => {
  await show()
  expect(screen.getByText('Host Kubernetes cluster')).toBeInTheDocument()
  expect(screen.getByText('Redpanda versions offered')).toBeInTheDocument()
})
