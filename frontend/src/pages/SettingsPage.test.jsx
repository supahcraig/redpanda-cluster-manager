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
const nodes = { name: 'omb nodes', cidr: '10.1.0.0/16', added_at: '2026-12-17T10:00:00' }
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

test('the default client ranges are offered, and one click adds one', async () => {
  const section = await show()
  api.addCaller.mockResolvedValue({ ...READY, state: 'assigning', address: null })
  await userEvent.click(within(section).getByRole('button', { name: 'Add 10.1.0.0/16' }))
  expect(api.addCaller).toHaveBeenCalledWith('default-10.1.0.0-16', '10.1.0.0/16')
  expect(await within(section).findByText('omb nodes')).toBeInTheDocument()       // the list is what the server sent back
})

test('a range that is already a caller is not offered again', async () => {
  const section = await show(READY)
  expect(within(section).queryByRole('button', { name: 'Add 10.1.0.0/16' })).toBeNull()
  expect(within(section).getByRole('button', { name: 'Add 10.68.0.0/14' })).toBeInTheDocument()
})

test('a caller is added with a name and a range', async () => {
  const section = await show()
  api.addCaller.mockResolvedValue(READY)
  await userEvent.type(within(section).getByLabelText('Name'), 'omb nodes')
  await userEvent.type(within(section).getByLabelText('Range'), '10.1.0.0/16')
  await userEvent.click(within(section).getByRole('button', { name: 'Add caller' }))
  expect(api.addCaller).toHaveBeenCalledWith('omb nodes', '10.1.0.0/16')
  expect(await within(section).findByRole('button', { name: 'Remove omb nodes' })).toBeInTheDocument()
  expect(within(section).getByLabelText('Name')).toHaveValue('')
})

test('a refused range shows why, and nothing is added', async () => {
  const section = await show()
  api.addCaller.mockRejectedValue(new Error('a /0 range would open the API to every address, and the API has no login'))
  await userEvent.type(within(section).getByLabelText('Name'), 'all')
  await userEvent.type(within(section).getByLabelText('Range'), '0.0.0.0/0')
  await userEvent.click(within(section).getByRole('button', { name: 'Add caller' }))
  expect(await within(section).findByRole('alert')).toHaveTextContent('every address')
  expect(section).toHaveTextContent('No callers yet')
})

test('a caller is removed after confirming', async () => {
  const section = await show(READY)
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.removeCaller.mockResolvedValue(NONE)
  await userEvent.click(within(section).getByRole('button', { name: 'Remove omb nodes' }))
  expect(api.removeCaller).toHaveBeenCalledWith('omb nodes')
  await waitFor(() => expect(section).toHaveTextContent('No callers yet'))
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
