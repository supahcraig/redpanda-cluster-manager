import { render, screen, waitFor, within, act } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { vi } from 'vitest'
import * as api from '../api.js'
import Layout from '../components/Layout.jsx'
import { MetaProvider } from '../context/MetaContext.jsx'
import ClustersPage from './ClustersPage.jsx'

vi.mock('../api.js')

const META = { region: 'us-central1', project_id: 'proj-1', zones: ['us-central1-a', 'us-central1-c'] }
const cluster = (over) => ({
  id: 1, name: 't1', state: 'running', kafka_nodeport: 31100, zones: ['us-central1-c'], zone: 'us-central1-c',
  definition: { name: 't1', machine_type: 'n2d-standard-16', brokers: 3, disks: 4, zones: ['us-central1-c'] },
  derived: { vcpus: 16, cores: 14, memory_gi: 48, raw_gb: 1500, pvc_gi: 1470 }, ...over,
})

function show() {
  return render(<MemoryRouter><MetaProvider><Layout><ClustersPage /></Layout></MetaProvider></MemoryRouter>)
}

beforeEach(() => {
  vi.resetAllMocks()
  api.getMeta.mockResolvedValue(META)
  api.getStatus.mockResolvedValue({ held: null })
})

test('the region is in the header on every page', async () => {
  api.listClusters.mockResolvedValue([])
  show()
  expect(await screen.findByTestId('region')).toHaveTextContent('us-central1')
  expect(screen.getByTestId('region')).toHaveTextContent('proj-1')
})

test("the control plane's version is at the foot of the nav on every page", async () => {
  api.listClusters.mockResolvedValue([])
  api.getMeta.mockResolvedValue({ ...META, build: { version: '0.1.10', commit: '689fbf7e17f2a93ff2afbaebb580129be7e43bb2', built: '2026-12-18T23:10:00Z' } })
  show()
  const version = await screen.findByTestId('version')
  expect(version).toHaveTextContent('v0.1.10 · 689fbf7')
  expect(version).toHaveAttribute('title', expect.stringContaining('commit 689fbf7e17f2a93ff2afbaebb580129be7e43bb2'))
})

test('no version is shown before the install says what it is', async () => {
  api.listClusters.mockResolvedValue([])
  show()
  await screen.findByTestId('region')
  expect(screen.queryByTestId('version')).toBeNull()
})

test('an empty list offers a new cluster', async () => {
  api.listClusters.mockResolvedValue([])
  show()
  expect(await screen.findByText(/No clusters yet/)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: /Define a cluster/ })).toHaveAttribute('href', '/clusters/new')
})

test('one row per cluster with its shape and zone', async () => {
  api.listClusters.mockResolvedValue([cluster(), cluster({ id: 2, name: 't2', state: 'defined', zones: [], zone: null,
    definition: { name: 't2', machine_type: 'n2d-standard-8', brokers: 5, disks: 2, zones: ['any'] } })])
  show()
  const row = (await screen.findByText('t1')).closest('tr')
  expect(within(row).getByText('Running')).toBeInTheDocument()
  expect(within(row).getByText('n2d-standard-16')).toBeInTheDocument()
  expect(within(row).getByText('4 x 375 GB (1,500 GB)')).toBeInTheDocument()
  expect(within(row).getByTestId('zone')).toHaveTextContent('us-central1-c')
  const row2 = screen.getByText('t2').closest('tr')
  expect(within(row2).getByTestId('zone')).toHaveTextContent('Any zone (chosen at bring-up)')
  expect(within(row2).getByText('Down')).toBeInTheDocument()
})

test('a cluster that is down offers Bring up, a running one Bring down', async () => {
  api.listClusters.mockResolvedValue([cluster(), cluster({ id: 2, name: 't2', state: 'defined' })])
  api.bringUp.mockResolvedValue({ id: 9 })
  show()
  const down = (await screen.findByText('t2')).closest('tr')
  expect(within(screen.getByText('t1').closest('tr')).getByRole('button', { name: 'Bring down' })).toBeInTheDocument()
  expect(within(screen.getByText('t1').closest('tr')).queryByRole('button', { name: 'Bring up' })).toBeNull()
  await userEvent.click(within(down).getByRole('button', { name: 'Bring up' }))
  expect(api.bringUp).toHaveBeenCalledWith(2)
})

test('bring down asks first and says the data is lost', async () => {
  api.listClusters.mockResolvedValue([cluster()])
  api.bringDown.mockResolvedValue({ id: 9 })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  show()
  await userEvent.click(await screen.findByRole('button', { name: 'Bring down' }))
  expect(confirm.mock.calls[0][0]).toMatch(/local NVMe.*lost/i)
  expect(api.bringDown).not.toHaveBeenCalled()
  confirm.mockReturnValue(true)
  await userEvent.click(screen.getByRole('button', { name: 'Bring down' }))
  expect(api.bringDown).toHaveBeenCalledWith(1)
})

test('a failed cluster shows the machines it is holding', async () => {
  api.listClusters.mockResolvedValue([cluster({ state: 'failed' })])
  api.getStatus.mockResolvedValue({ held: { machines: 3, since: new Date(Date.now() - 25 * 60000).toISOString() } })
  show()
  expect(await screen.findByText(/Holding 3 machines for 25 min/)).toBeInTheDocument()
})

test('an API error is shown', async () => {
  api.listClusters.mockRejectedValue(new Error('boom'))
  show()
  expect(await screen.findByText(/boom/)).toBeInTheDocument()
})

test('the list refetches every 5 seconds', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  api.listClusters.mockResolvedValue([])
  show()
  await waitFor(() => expect(api.listClusters).toHaveBeenCalledTimes(1))
  await act(async () => { vi.advanceTimersByTime(5000) })
  await waitFor(() => expect(api.listClusters).toHaveBeenCalledTimes(2))
  vi.useRealTimers()
})
