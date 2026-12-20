import { render, screen, waitFor, within, act, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { vi } from 'vitest'
import * as api from '../api.js'
import { MetaProvider } from '../context/MetaContext.jsx'
import ClusterDetailPage from './ClusterDetailPage.jsx'

vi.mock('../api.js')

const cluster = (over = {}) => ({
  id: 1, name: 't1', state: 'running', kafka_nodeport: 31100, zones: ['us-central1-c'], zone: 'us-central1-c',
  definition: { name: 't1', machine_type: 'n2d-standard-16', brokers: 2, disks: 4, storage_type: 'local-nvme',
    zones: ['any'], redpanda_version: 'v26.3.1', client_cidrs: ['10.1.0.0/16'], cluster_properties: {}, overrides: {} },
  derived: { vcpus: 16, cores: 14, memory_gi: 48, raw_gb: 1500, pvc_gi: 1470 }, ...over,
})
const STATUS = { nodes_ready: 2, brokers_ready: 1, brokers_total: 2, pvcs_pending: 0, held: null, brokers: [
  { pod: 'redpanda-0', ready: true, node: 'gke-cm-t1-a', node_ip: '10.2.0.8', pod_ip: '10.72.1.5', zone: 'us-central1-c' },
  { pod: 'redpanda-1', ready: false, node: 'gke-cm-t1-b', node_ip: '10.2.0.9', pod_ip: '10.72.2.5', zone: 'us-central1-f' },
] }
const CONNECTION = { seed_brokers: '10.2.0.8:31100,10.2.0.9:31100', scrape_targets: '10.72.1.5:9644,10.72.2.5:9644',
  grafana_path: 'http://localhost:3000', kafka_nodeport: 31100, namespace: 'cm-t1',
  console: { url: 'http://198.51.100.9:9000', state: 'ready', port_forward: 'kubectl -n cm-t1 port-forward svc/console 8080:8080' } }
const RESOURCE = { applied: true, yaml: 'kind: Redpanda\nmetadata:\n  namespace: cm-t1\n', ignored_overrides: [],
  chart_version: '26.3.1', storage_class: 'csi-driver-lvm-striped-xfs', kubernetes_version: 'v1.35.8-gke.1',
  operator_image: 'redpanda-operator:v26.3.1' }
const OP = { id: 5, kind: 'bring up', status: 'done', error: null, started_at: '2026-11-30T10:00:00', finished_at: '2026-11-30T10:06:00',
  steps: [{ idx: 0, name: 'Reserve capacity and create nodes', status: 'done', output: 'us-central1-c: capacity secured\n' },
    { idx: 1, name: 'Wait for brokers', status: 'done', output: '2 of 2 brokers ready\n' }] }

function mock(c = cluster(), { status = STATUS, ops = [OP], op = OP, resource = RESOURCE } = {}) {
  api.getMeta.mockResolvedValue({ region: 'us-central1' })
  api.getCluster.mockResolvedValue(c)
  api.getStatus.mockResolvedValue(status)
  api.getConnection.mockResolvedValue(CONNECTION)
  api.getResource.mockResolvedValue(resource)
  api.listOperations.mockResolvedValue(ops)
  api.getOperation.mockResolvedValue(op)
}

function show() {
  return render(
    <MemoryRouter initialEntries={['/clusters/1']}>
      <MetaProvider>
        <Routes>
          <Route path="/clusters/:id" element={<ClusterDetailPage />} />
          <Route path="/" element={<div>cluster list</div>} />
        </Routes>
      </MetaProvider>
    </MemoryRouter>,
  )
}

const card = (title) => screen.getByRole('heading', { name: title }).closest('.card')

beforeEach(() => { vi.resetAllMocks() })

test('the name, state, region and secured zone are at the top', async () => {
  mock()
  show()
  const head = (await screen.findByRole('heading', { name: 't1' })).closest('.page-header')
  expect(within(head).getByText('Running')).toBeInTheDocument()
  expect(within(head).getByTestId('zone')).toHaveTextContent('us-central1-c')
  expect(within(head).getByTestId('cluster-region')).toHaveTextContent('us-central1')
})

test("each broker's zone is shown as its rack", async () => {
  mock()
  show()
  const header = await screen.findByRole('columnheader', { name: 'Zone (rack)' })
  const row = (await screen.findByText('redpanda-0')).closest('tr')
  const column = [...header.parentNode.children].indexOf(header)
  expect(row.children[column]).toHaveTextContent('us-central1-c')
})

test('definition and storage are shown', async () => {
  mock()
  show()
  await screen.findByRole('heading', { name: 't1' })
  const defn = card('Definition')
  expect(defn).toHaveTextContent('n2d-standard-16')
  expect(defn).toHaveTextContent('4 x 375 GB (1,500 GB)')
  expect(defn).toHaveTextContent('v26.3.1')
  expect(defn).toHaveTextContent('Any zone, secured in us-central1-c')
  expect(within(defn).getByTestId('client-ranges')).toHaveTextContent('10.1.0.0/16: 65,536 addresses, 10.1.0.0 – 10.1.255.255')
  const storage = await waitFor(() => card('Storage'))
  await waitFor(() => expect(storage).toHaveTextContent('csi-driver-lvm-striped-xfs'))
  expect(storage).toHaveTextContent('1,470 Gi')
  expect(storage).toHaveTextContent('4 disks striped into one XFS volume')
})

test('the configuration in use shows versions and the applied resource', async () => {
  mock()
  show()
  const conf = await waitFor(() => card('Configuration in use'))
  await waitFor(() => expect(conf).toHaveTextContent('redpanda-operator:v26.3.1'))
  expect(conf).toHaveTextContent('26.3.1')
  expect(conf).toHaveTextContent('v1.35.8-gke.1')
  expect(conf).toHaveTextContent('namespace: cm-t1')
  expect(conf).toHaveTextContent('As applied')
  expect(within(conf).getByRole('button', { name: /Copy/ })).toBeInTheDocument()
})

test('ignored overrides are listed, and a cluster that is down shows a preview', async () => {
  mock(cluster({ state: 'defined', zones: [], zone: null }), { resource: { ...RESOURCE, applied: false, ignored_overrides: ['tls.enabled'] } })
  show()
  const conf = await waitFor(() => card('Configuration in use'))
  await waitFor(() => expect(conf).toHaveTextContent('tls.enabled'))
  expect(conf).toHaveTextContent('Not applied yet')
})

test('each broker shows its node and that node\'s zone', async () => {
  mock()
  show()
  const row = (await screen.findByText('redpanda-1')).closest('tr')
  expect(within(row).getByText('gke-cm-t1-b')).toBeInTheDocument()
  expect(within(row).getByText('us-central1-f')).toBeInTheDocument()
  expect(within(row).getByText('Not ready')).toBeInTheDocument()
  expect(card('Brokers')).toHaveTextContent('1 of 2 ready')
})

test('connection details can be copied, and only show for a running cluster', async () => {
  mock()
  const writeText = vi.fn().mockResolvedValue()
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  show()
  const conn = await waitFor(() => card('Connection'))
  await waitFor(() => expect(conn).toHaveTextContent('10.2.0.8:31100,10.2.0.9:31100'))
  expect(conn).toHaveTextContent('10.72.1.5:9644,10.72.2.5:9644')
  expect(within(conn).getByRole('link', { name: /Grafana/ })).toHaveAttribute('href', 'http://localhost:3000')
  expect(conn).toHaveTextContent('cm-t1')
  await userEvent.click(within(conn).getByRole('button', { name: 'Copy seed brokers' }))
  expect(writeText).toHaveBeenCalledWith('10.2.0.8:31100,10.2.0.9:31100')
})

// The UI is served over plain HTTP at an IP address, where browsers do not provide navigator.clipboard.
test('copying works where the browser has no clipboard API', async () => {
  mock()
  Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true })
  let copied = null
  document.execCommand = vi.fn(() => { copied = document.activeElement.value; return true })
  show()
  const conn = await waitFor(() => card('Connection'))
  const button = await within(conn).findByRole('button', { name: 'Copy seed brokers' })
  fireEvent.click(button)
  await waitFor(() => expect(button).toHaveTextContent('Copied'))
  expect(document.execCommand).toHaveBeenCalledWith('copy')
  expect(copied).toBe('10.2.0.8:31100,10.2.0.9:31100')
  expect(document.querySelector('textarea.copy-scratch')).toBeNull()
})

test('a copy the browser refuses says so', async () => {
  mock()
  Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true })
  document.execCommand = vi.fn(() => false)
  show()
  const conn = await waitFor(() => card('Connection'))
  const button = await within(conn).findByRole('button', { name: 'Copy seed brokers' })
  fireEvent.click(button)
  await waitFor(() => expect(button).toHaveTextContent('Not copied'))
})

test('Console and Grafana are buttons at the top, each with its icon', async () => {
  mock()
  show()
  const head = (await screen.findByRole('heading', { name: 't1' })).closest('.page-header')
  const consoleLink = await within(head).findByRole('link', { name: /Console/ })
  const grafana = within(head).getByRole('link', { name: /Grafana/ })
  expect(grafana).toHaveAttribute('href', 'http://localhost:3000')
  expect(grafana).toHaveAttribute('target', '_blank')
  expect(consoleLink.querySelector('svg[data-icon="redpanda"]')).not.toBeNull()
  expect(grafana.querySelector('svg[data-icon="grafana"]')).not.toBeNull()
})

test('a cluster that is down has no connection section', async () => {
  mock(cluster({ state: 'defined', zones: [], zone: null }), { ops: [] })
  show()
  await screen.findByRole('heading', { name: 't1' })
  expect(screen.queryByRole('heading', { name: 'Connection' })).toBeNull()
  expect(screen.getByTestId('zone')).toHaveTextContent('Any zone (chosen at bring-up)')
})

test('actions depend on the state', async () => {
  mock(cluster({ state: 'defined', zones: [], zone: null }), { ops: [] })
  show()
  await screen.findByRole('heading', { name: 't1' })
  expect(screen.getByRole('button', { name: 'Bring up' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Edit' })).toHaveAttribute('href', '/clusters/1/edit')
  expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Bring down' })).toBeNull()
})

test('a failed cluster shows the error, what it holds, and offers retry', async () => {
  const failed = { ...OP, status: 'failed', error: 'Wait for brokers: 0 of 2 brokers ready after 1800 s',
    steps: [OP.steps[0], { ...OP.steps[1], status: 'failed', output: 'FAILED: 0 of 2 brokers ready\n' }] }
  mock(cluster({ state: 'failed' }), { ops: [failed], op: failed,
    status: { ...STATUS, held: { machines: 2, since: new Date(Date.now() - 5 * 60000).toISOString() } } })
  api.retry.mockResolvedValue({ id: 5 })
  show()
  // at the top of the page and again in the operation log
  expect((await screen.findAllByText(/0 of 2 brokers ready after 1800 s/)).length).toBe(2)
  expect(await screen.findByText(/Holding 2 machines for 5 min/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(api.retry).toHaveBeenCalledWith('1')
})

test('bring down and delete ask first and say the data is lost', async () => {
  mock()
  api.bringDown.mockResolvedValue({ id: 6 })
  api.deleteCluster.mockResolvedValue(null)
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  show()
  await userEvent.click(await screen.findByRole('button', { name: 'Bring down' }))
  expect(confirm.mock.calls[0][0]).toMatch(/local NVMe.*lost/i)
  expect(api.bringDown).not.toHaveBeenCalled()
  confirm.mockReturnValue(true)
  await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
  expect(confirm.mock.calls[1][0]).toMatch(/local NVMe.*lost/i)
  expect(api.deleteCluster).toHaveBeenCalledWith('1')
})

test('deleting a cluster that is gone returns to the list', async () => {
  mock(cluster({ state: 'defined', zones: [], zone: null }), { ops: [] })
  api.deleteCluster.mockResolvedValue(null)
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  show()
  await userEvent.click(await screen.findByRole('button', { name: 'Delete' }))
  expect(await screen.findByText('cluster list')).toBeInTheDocument()
})

test('the operation log shows each step with its status and output', async () => {
  mock()
  show()
  const log = await waitFor(() => card('Operations'))
  await waitFor(() => expect(log).toHaveTextContent('us-central1-c: capacity secured'))
  expect(log).toHaveTextContent('bring up')
  expect(log).toHaveTextContent('Reserve capacity and create nodes')
  expect(log).toHaveTextContent('6 min')
})

test('it polls every 2 seconds while an operation runs', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const running = { ...OP, status: 'running', finished_at: null }
  mock(cluster({ state: 'building' }), { ops: [running], op: running })
  show()
  await screen.findByRole('heading', { name: 't1' })
  await act(async () => { vi.advanceTimersByTime(100) })          // let the first loads settle
  const before = api.getOperation.mock.calls.length
  await act(async () => { vi.advanceTimersByTime(1700) })
  expect(api.getOperation.mock.calls.length).toBe(before)          // not yet
  await act(async () => { vi.advanceTimersByTime(400) })
  await waitFor(() => expect(api.getOperation.mock.calls.length).toBe(before + 1))
  vi.useRealTimers()
})

const RUNNING_OP = { id: 6, kind: 'bring up', status: 'running', error: null, started_at: '2026-11-30T10:00:00', finished_at: null,
  steps: [{ idx: 0, name: 'Reserve capacity and create nodes', status: 'running', output: 'us-central1-a: no capacity (x)\nus-central1-b: asking for 3 x n2d-standard-4 with 2 local SSD(s) each\n' },
    { idx: 1, name: 'Wait for nodes', status: 'pending', output: '' }] }

test('while an operation runs, the top of the page says which step and what it last reported', async () => {
  mock(cluster({ state: 'building', zones: [], zone: null }), { ops: [RUNNING_OP], op: RUNNING_OP })
  show()
  const panel = await screen.findByTestId('operation-status')
  expect(panel).toHaveTextContent('Bringing up: step 1 of 2')
  expect(panel).toHaveTextContent('Reserve capacity and create nodes')
  expect(panel).toHaveTextContent('us-central1-b: asking for 3 x n2d-standard-4')
  expect(panel.compareDocumentPosition(card('Definition')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
})

test('a failure says which step failed and what to do next', async () => {
  const failed = { ...RUNNING_OP, status: 'failed', error: 'Reserve capacity and create nodes: no zone in the region had capacity. us-central1-a: no capacity',
    steps: [{ ...RUNNING_OP.steps[0], status: 'failed' }, RUNNING_OP.steps[1]] }
  mock(cluster({ state: 'failed', zones: [], zone: null }), { ops: [failed], op: failed })
  show()
  const panel = await screen.findByTestId('operation-status')
  expect(panel).toHaveTextContent('Bring up failed at step 1 of 2')
  expect(panel).toHaveTextContent('What you can do')
  expect(panel).toHaveTextContent(/shortage/i)
  expect(panel).toHaveTextContent('Nothing was created')
})

test('a cluster that is defined but not built says what bring up will do', async () => {
  mock(cluster({ state: 'defined', zones: [], zone: null }), { ops: [], op: null })
  show()
  expect(await screen.findByTestId('operation-status')).toHaveTextContent(/Bring up reserves the machines/)
})

// --- Console and rpk ---

test('a running cluster links to its Console in a new tab, at the top and under Connection', async () => {
  mock()
  show()
  const head = (await screen.findByRole('heading', { name: 't1' })).closest('.page-header')
  const top = await within(head).findByRole('link', { name: /Console/ })
  expect(top).toHaveAttribute('href', 'http://198.51.100.9:9000')
  expect(top).toHaveAttribute('target', '_blank')
  expect(within(card('Connection')).getByRole('link', { name: /Console/ })).toHaveAttribute('href', 'http://198.51.100.9:9000')
})

test('a cluster that is adding or removing brokers keeps its Console links and Connection card', async () => {
  mock(cluster({ state: 'changing' }))
  show()
  const head = (await screen.findByRole('heading', { name: 't1' })).closest('.page-header')
  expect(await within(head).findByRole('link', { name: /Console/ })).toHaveAttribute('href', 'http://198.51.100.9:9000')
  expect(within(card('Connection')).getByRole('link', { name: /Console/ })).toHaveAttribute('href', 'http://198.51.100.9:9000')
  expect(card('Connection')).toHaveTextContent('10.2.0.8:31100')
})

test('a Console whose address is not ready says so, and has no link', async () => {
  mock()
  api.getConnection.mockResolvedValue({ ...CONNECTION, console: { ...CONNECTION.console, url: null, state: 'starting' } })
  show()
  const conn = await waitFor(() => card('Connection'))
  await waitFor(() => expect(conn).toHaveTextContent(/Console.*starting/i))
  expect(screen.queryByRole('link', { name: /Console/ })).toBeNull()
})

test('a Console that is not public shows the port-forward command', async () => {
  mock()
  api.getConnection.mockResolvedValue({ ...CONNECTION, console: { ...CONNECTION.console, url: null, state: 'internal' } })
  show()
  const conn = await waitFor(() => card('Connection'))
  await waitFor(() => expect(conn).toHaveTextContent('kubectl -n cm-t1 port-forward svc/console 8080:8080'))
})

test('rpk commands run against the cluster and show their output', async () => {
  mock()
  api.runRpk.mockResolvedValue({ command: 'rpk topic list', exit_code: 0, output: 'NAME  PARTITIONS\norders  3\n', broker: 'redpanda-0' })
  show()
  const cli = await waitFor(() => card('rpk'))
  await userEvent.type(within(cli).getByLabelText('rpk command'), 'topic list{Enter}')
  expect(api.runRpk).toHaveBeenCalledWith('1', 'topic list')
  await waitFor(() => expect(cli.querySelector('.rpk-output')).toHaveTextContent('orders 3'))
  expect(cli).toHaveTextContent('rpk topic list')
  expect(within(cli).getByLabelText('rpk command')).toHaveValue('')
})

test('a failing rpk command shows its exit code, and a refused one shows the reason', async () => {
  mock()
  api.runRpk.mockResolvedValueOnce({ command: 'rpk nonsense', exit_code: 1, output: 'unknown command', broker: 'redpanda-0' })
  api.runRpk.mockRejectedValueOnce(new Error('no broker is ready to run the command'))
  show()
  const cli = await waitFor(() => card('rpk'))
  const input = within(cli).getByLabelText('rpk command')
  await userEvent.type(input, 'nonsense{Enter}')
  expect(await within(cli).findByText(/exit code 1/)).toBeInTheDocument()
  await userEvent.type(input, 'cluster info{Enter}')
  expect(await within(cli).findByText(/no broker is ready/)).toBeInTheDocument()
})

test('rpk has one-click commands and recalls earlier ones with the up arrow', async () => {
  mock()
  api.runRpk.mockResolvedValue({ command: 'rpk cluster info', exit_code: 0, output: 'ok', broker: 'redpanda-0' })
  show()
  const cli = await waitFor(() => card('rpk'))
  await userEvent.click(within(cli).getByRole('button', { name: 'cluster info' }))
  expect(api.runRpk).toHaveBeenCalledWith('1', 'cluster info')
  const input = within(cli).getByLabelText('rpk command')
  await waitFor(() => expect(input).not.toBeDisabled())
  await userEvent.type(input, '{ArrowUp}')
  expect(input).toHaveValue('cluster info')
})

test('a cluster that is not running has no rpk card', async () => {
  mock(cluster({ state: 'defined', zones: [], zone: null }), { ops: [], op: null })
  show()
  await screen.findByRole('heading', { name: 't1' })
  expect(screen.queryByRole('heading', { name: 'rpk' })).toBeNull()
})


// --- adding and removing brokers ---

test('brokers can be added to a running cluster, after saying the machines bill at once', async () => {
  mock()
  api.addBrokers.mockResolvedValue({ id: 7 })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  show()
  await screen.findByRole('heading', { name: 't1' })
  const count = within(card('Brokers')).getByRole('spinbutton', { name: 'Brokers to add' })
  await userEvent.clear(count)
  await userEvent.type(count, '2')
  await userEvent.click(within(card('Brokers')).getByRole('button', { name: 'Add brokers' }))
  expect(confirm.mock.calls[0][0]).toMatch(/Add 2 brokers/)
  expect(confirm.mock.calls[0][0]).toMatch(/bill/)
  expect(api.addBrokers).toHaveBeenCalledWith('1', 2)
})

test('removing a broker names the one that goes and drains it by default', async () => {
  mock()
  api.removeBroker.mockResolvedValue({ id: 8 })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  show()
  await screen.findByRole('heading', { name: 't1' })
  const brokers = card('Brokers')
  expect(within(brokers).getByRole('checkbox', { name: /Remove without draining/ })).not.toBeChecked()
  await userEvent.click(within(brokers).getByRole('button', { name: 'Remove redpanda-1' }))
  expect(confirm.mock.calls[0][0]).toMatch(/moved to the other brokers first/)
  expect(api.removeBroker).toHaveBeenCalledWith('1', false)
})

test('removing without draining has to be ticked, and says what is lost', async () => {
  mock(cluster({ definition: { ...cluster().definition, brokers: 3 } }))
  api.removeBroker.mockResolvedValue({ id: 8 })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  show()
  await screen.findByRole('heading', { name: 't1' })
  const brokers = card('Brokers')
  await userEvent.click(within(brokers).getByRole('checkbox', { name: /Remove without draining/ }))
  await userEvent.click(within(brokers).getByRole('button', { name: 'Remove redpanda-2' }))
  expect(confirm.mock.calls[0][0]).toMatch(/without draining/)
  expect(confirm.mock.calls[0][0]).toMatch(/lost/)
  expect(api.removeBroker).toHaveBeenCalledWith('1', true)
})

test('declining the question removes nothing', async () => {
  mock()
  vi.spyOn(window, 'confirm').mockReturnValue(false)
  show()
  await screen.findByRole('heading', { name: 't1' })
  await userEvent.click(within(card('Brokers')).getByRole('button', { name: 'Remove redpanda-1' }))
  expect(api.removeBroker).not.toHaveBeenCalled()
})

test('with two brokers the drain cannot be skipped, and the last broker cannot be removed', async () => {
  mock()
  const view = show()
  await screen.findByRole('heading', { name: 't1' })
  expect(within(card('Brokers')).getByRole('checkbox', { name: /Remove without draining/ })).toBeDisabled()
  expect(card('Brokers')).toHaveTextContent(/needs three or more brokers/)
  view.unmount()
  mock(cluster({ definition: { ...cluster().definition, brokers: 1 } }))
  show()
  await screen.findByRole('heading', { name: 't1' })
  expect(within(card('Brokers')).getByRole('button', { name: 'Remove redpanda-0' })).toBeDisabled()
  expect(card('Brokers')).toHaveTextContent(/Bring down/)
})

test('a cluster that is not running has no broker controls', async () => {
  mock(cluster({ state: 'defined', zones: [], zone: null }), { ops: [] })
  show()
  await screen.findByRole('heading', { name: 't1' })
  expect(within(card('Brokers')).queryByRole('button', { name: 'Add brokers' })).toBeNull()
})

test('a change that failed leaves the cluster running, says why, and offers retry', async () => {
  const failed = { id: 9, kind: 'remove broker', status: 'failed', started_at: '2026-12-10T10:00:00', finished_at: '2026-12-10T10:20:00',
    error: "Drain the broker: no progress for 15 min with 40 partition replicas still on broker 2. To give up its data, remove a broker again with 'Remove without draining' ticked.",
    steps: [{ idx: 0, name: 'Find the broker', status: 'done', output: '' }, { idx: 1, name: 'Drain the broker', status: 'failed', output: '' }] }
  mock(cluster(), { ops: [failed], op: failed })
  api.retry.mockResolvedValue({ id: 9 })
  show()
  const panel = await screen.findByTestId('operation-status')
  expect(panel).toHaveTextContent('Remove broker failed at step 2 of 2')
  expect(panel).toHaveTextContent(/still running/)
  expect(panel).toHaveTextContent(/Remove without draining/)
  expect(panel).not.toHaveTextContent(/Bring down removes/)
  expect(screen.getByRole('button', { name: 'Bring down' })).toBeInTheDocument()   // it is still a running cluster
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(api.retry).toHaveBeenCalledWith('1')
})

const THREE = ['us-central1-a', 'us-central1-b', 'us-central1-c']
const threeZone = (over = {}) => cluster({ zones: THREE, zone: null,
  definition: { ...cluster().definition, zones: THREE, brokers: 6 }, ...over })
const SIX = { nodes_ready: 6, brokers_ready: 6, brokers_total: 6, pvcs_pending: 0, held: null, held_down: [],
  brokers: Array.from({ length: 6 }, (_, i) => ({ pod: `redpanda-${i}`, ready: true, node: `gke-cm-t1-${i}`,
    node_ip: `10.2.0.${i}`, pod_ip: `10.72.${i}.5`, zone: THREE[i % 3] })) }

test('a three-zone cluster shows all its zones and the note on traffic between zones', async () => {
  mock(threeZone(), { status: SIX })
  show()
  expect(await screen.findByTestId('zone')).toHaveTextContent('Zonesus-central1-a, us-central1-b, us-central1-c')
  expect(within(card('Definition')).getByText(/Three zones: us-central1-a, us-central1-b, us-central1-c/)).toBeInTheDocument()
  expect(screen.getByTestId('cross-zone-note')).toHaveTextContent(/billed per gigabyte/)
})

test('a three-zone cluster adds and removes brokers three at a time', async () => {
  mock(threeZone(), { status: SIX })
  api.addBrokers.mockResolvedValue({ id: 8 })
  api.removeBroker.mockResolvedValue({ id: 9 })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  show()
  const brokers = await screen.findByRole('heading', { name: 'Brokers' })
  const controls = brokers.closest('.card')
  const count = within(controls).getByLabelText('Brokers to add')
  expect(count).toHaveValue(3)
  expect(count).toHaveAttribute('step', '3')
  await userEvent.clear(count)
  await userEvent.type(count, '4')
  expect(within(controls).getByRole('button', { name: 'Add brokers' })).toBeDisabled()
  await userEvent.clear(count)
  await userEvent.type(count, '3')
  await userEvent.click(within(controls).getByRole('button', { name: 'Add brokers' }))
  expect(confirm.mock.calls[0][0]).toMatch(/Add 3 brokers \(1 in each zone\)/)
  expect(api.addBrokers).toHaveBeenCalledWith('1', 3)
  expect(within(controls).getByLabelText('Remove without draining')).toBeDisabled()
  await userEvent.click(within(controls).getByRole('button', { name: 'Remove redpanda-5, redpanda-4, redpanda-3' }))
  expect(api.removeBroker).toHaveBeenCalledWith('1', false)
})

test('a broker can be failed on purpose and restored', async () => {
  mock(threeZone(), { status: SIX })
  api.failBroker.mockResolvedValue({ id: 10 })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  const view = show()
  await screen.findByRole('heading', { name: 'Brokers' })
  const row = (await screen.findByText('redpanda-4')).closest('tr')
  await userEvent.click(within(row).getByRole('button', { name: 'Fail' }))
  expect(confirm.mock.calls[0][0]).toMatch(/Fail redpanda-4\?.*cordoned.*lost in us-central1-b/)
  expect(api.failBroker).toHaveBeenCalledWith('1', 'redpanda-4')

  api.getStatus.mockResolvedValue({ ...SIX, held_down: ['gke-cm-t1-4'], brokers_ready: 5,
    brokers: SIX.brokers.map(b => (b.pod === 'redpanda-4' ? { ...b, ready: false, node: null } : b)) })
  api.restoreBrokers.mockResolvedValue({ id: 11 })
  view.unmount()
  show()
  expect(await screen.findByTestId('held-down')).toHaveTextContent(/gke-cm-t1-4 is cordoned/)
  await userEvent.click(screen.getByRole('button', { name: 'Restore brokers' }))
  expect(api.restoreBrokers).toHaveBeenCalledWith('1')
})
