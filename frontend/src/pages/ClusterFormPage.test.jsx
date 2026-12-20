import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { vi } from 'vitest'
import * as api from '../api.js'
import { MetaProvider } from '../context/MetaContext.jsx'
import ClusterFormPage from './ClusterFormPage.jsx'

vi.mock('../api.js')

const META = {
  default_client_cidrs: ['10.1.0.0/16', '10.68.0.0/14'],
  region: 'us-central1', zones: ['us-central1-a', 'us-central1-c'], disk_gb: 375, redpanda_versions: ['v26.3.1'],
  machine_sizes: [2, 4, 8, 16, 32], allowed_disks: { 2: [1, 2, 4, 8, 16, 24], 4: [1, 2, 4, 8, 16, 24],
    8: [1, 2, 4, 8, 16, 24], 16: [1, 2, 4, 8, 16, 24], 32: [2, 4, 8, 16, 24] },
}

function show(path = '/clusters/new') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <MetaProvider>
        <Routes>
          <Route path="/clusters/new" element={<ClusterFormPage />} />
          <Route path="/clusters/:id/edit" element={<ClusterFormPage />} />
          <Route path="/clusters/:id" element={<div>cluster page</div>} />
        </Routes>
      </MetaProvider>
    </MemoryRouter>,
  )
}

const options = (label) => within(screen.getByLabelText(label)).getAllByRole('option').map(o => o.textContent)

beforeEach(() => {
  vi.resetAllMocks()
  api.getMeta.mockResolvedValue(META)
})

test('the disk choices follow the machine size', async () => {
  show()
  await userEvent.selectOptions(await screen.findByLabelText('Machine type'), 'n2d-standard-16')
  expect(options('Local NVMe disks per broker').map(t => t.split(' ')[0])).toEqual(['1', '2', '4', '8', '16', '24'])
  await userEvent.selectOptions(screen.getByLabelText('Machine type'), 'n2d-standard-32')
  expect(options('Local NVMe disks per broker').map(t => t.split(' ')[0])).toEqual(['2', '4', '8', '16', '24'])
})

test('a disk count the new size does not offer is replaced', async () => {
  show()
  await userEvent.selectOptions(await screen.findByLabelText('Machine type'), 'n2d-standard-16')
  await userEvent.selectOptions(screen.getByLabelText('Local NVMe disks per broker'), '1')
  await userEvent.selectOptions(screen.getByLabelText('Machine type'), 'n2d-standard-32')
  expect(screen.getByLabelText('Local NVMe disks per broker')).toHaveValue('2')
})

test('derived values follow the choices', async () => {
  show()
  await userEvent.selectOptions(await screen.findByLabelText('Machine type'), 'n2d-standard-16')
  await userEvent.selectOptions(screen.getByLabelText('Local NVMe disks per broker'), '4')
  const derived = screen.getByTestId('derived')
  expect(derived).toHaveTextContent('14 cores')
  expect(derived).toHaveTextContent('48 Gi')
  expect(derived).toHaveTextContent('1,500 GB')
  expect(derived).toHaveTextContent('1,470 Gi')
})

const zoneBoxes = () => within(screen.getByRole('group', { name: 'Zones' })).getAllByRole('checkbox')
const box = (name) => screen.getByRole('checkbox', { name: new RegExp(`^${name}`) })

test('zones offer any zone and every zone of the install, and say the region', async () => {
  show()
  await screen.findByRole('group', { name: 'Zones' })
  expect(zoneBoxes().map(b => b.parentElement.textContent.trim())).toEqual(['Any zone in us-central1', 'us-central1-a', 'us-central1-c'])
  expect(box('Any zone')).toBeChecked()
})

test('submit posts the definition and opens the cluster', async () => {
  api.createCluster.mockResolvedValue({ id: 7 })
  show()
  await userEvent.type(await screen.findByLabelText('Name'), 't1')
  await userEvent.selectOptions(screen.getByLabelText('Machine type'), 'n2d-standard-8')
  await userEvent.selectOptions(screen.getByLabelText('Local NVMe disks per broker'), '2')
  await userEvent.clear(screen.getByLabelText('Brokers'))
  await userEvent.type(screen.getByLabelText('Brokers'), '5')
  await userEvent.click(box('us-central1-c'))
  expect(box('Any zone')).not.toBeChecked()
  await userEvent.click(screen.getByRole('button', { name: 'Add cluster property' }))
  await userEvent.type(screen.getByLabelText('cluster property 1 name'), 'default_topic_replications')
  await userEvent.type(screen.getByLabelText('cluster property 1 value'), '1')
  await userEvent.click(screen.getByRole('button', { name: 'Save definition' }))
  await waitFor(() => expect(api.createCluster).toHaveBeenCalled())
  expect(api.createCluster.mock.calls[0][0]).toEqual({
    name: 't1', machine_type: 'n2d-standard-8', brokers: 5, disks: 2, storage_type: 'local-nvme',
    zones: ['us-central1-c'], redpanda_version: 'v26.3.1', client_cidrs: ['10.1.0.0/16', '10.68.0.0/14'],
    cluster_properties: { default_topic_replications: 1 }, overrides: {}, cores: null, memory_gi: null,
  })
  expect(await screen.findByText('cluster page')).toBeInTheDocument()
})

test('a new cluster starts with the install\'s default client ranges, and says what an empty field means', async () => {
  show()
  const field = await screen.findByLabelText('Client ranges')
  expect(field).toHaveValue('10.1.0.0/16, 10.68.0.0/14')
  expect(screen.queryByText(/nothing outside the host cluster can connect/i)).toBeNull()
  await userEvent.clear(field)
  expect(screen.getByText(/nothing outside the host cluster can connect/i)).toBeInTheDocument()
})

test('each client range shows its address count and its first and last address, as typed', async () => {
  show()
  const field = await screen.findByLabelText('Client ranges')
  const table = await screen.findByTestId('client-ranges')
  const rows = () => within(screen.getByTestId('client-ranges')).getAllByRole('row').slice(1).map(r => r.textContent)
  expect(table).toBeInTheDocument()
  expect(rows()).toEqual(['10.1.0.0/1665,53610.1.0.010.1.255.255', '10.68.0.0/14262,14410.68.0.010.71.255.255'])
  await userEvent.clear(field)
  expect(screen.queryByTestId('client-ranges')).toBeNull()
  await userEvent.type(field, '10.0.128.0/18, 10.0.0.0/40')
  expect(rows()).toEqual(['10.0.128.0/1816,38410.0.128.010.0.191.255', '10.0.0.0/40not an IPv4 range'])
})

test('raw overrides use dotted paths and typed values', async () => {
  api.createCluster.mockResolvedValue({ id: 7 })
  show()
  await userEvent.type(await screen.findByLabelText('Name'), 't1')
  await userEvent.click(screen.getByRole('button', { name: 'Add raw override' }))
  await userEvent.type(screen.getByLabelText('raw override 1 name'), 'config.node.developer_mode')
  await userEvent.type(screen.getByLabelText('raw override 1 value'), 'true')
  await userEvent.click(screen.getByRole('button', { name: 'Add raw override' }))
  await userEvent.type(screen.getByLabelText('raw override 2 name'), 'logging.logLevel')
  await userEvent.type(screen.getByLabelText('raw override 2 value'), 'debug')
  await userEvent.click(screen.getByRole('button', { name: 'Save definition' }))
  await waitFor(() => expect(api.createCluster).toHaveBeenCalled())
  expect(api.createCluster.mock.calls[0][0].overrides).toEqual(
    { config: { node: { developer_mode: true } }, logging: { logLevel: 'debug' } })
})

test('an error from the API is shown and the form stays', async () => {
  api.createCluster.mockRejectedValue(new Error('a cluster named t1 already exists'))
  show()
  await userEvent.type(await screen.findByLabelText('Name'), 't1')
  await userEvent.click(screen.getByRole('button', { name: 'Save definition' }))
  expect(await screen.findByText(/already exists/)).toBeInTheDocument()
  expect(screen.getByLabelText('Name')).toHaveValue('t1')
})

test('editing loads the definition, locks the name and saves with PUT', async () => {
  api.getCluster.mockResolvedValue({ id: 3, name: 't1', state: 'defined', definition: {
    name: 't1', machine_type: 'n2d-standard-16', brokers: 9, disks: 4, storage_type: 'local-nvme', zones: ['any'],
    redpanda_version: 'v26.3.1', client_cidrs: ['10.1.0.0/16'], cluster_properties: { default_topic_replications: 1 },
    overrides: { logging: { logLevel: 'debug' } }, cores: null, memory_gi: null } })
  api.updateCluster.mockResolvedValue({ id: 3 })
  show('/clusters/3/edit')
  expect(await screen.findByLabelText('Name')).toBeDisabled()
  expect(screen.getByLabelText('Brokers')).toHaveValue(9)
  expect(box('Any zone')).toBeChecked()
  expect(screen.getByLabelText('cluster property 1 name')).toHaveValue('default_topic_replications')
  expect(screen.getByLabelText('raw override 1 name')).toHaveValue('logging.logLevel')
  await userEvent.click(screen.getByRole('button', { name: 'Save definition' }))
  await waitFor(() => expect(api.updateCluster).toHaveBeenCalled())
  expect(api.updateCluster.mock.calls[0][0]).toBe('3')
  expect(api.updateCluster.mock.calls[0][1].overrides).toEqual({ logging: { logLevel: 'debug' } })
})

test('only the submit button submits', async () => {
  show()
  await screen.findByLabelText('Name')
  for (const b of screen.getAllByRole('button')) {
    expect(b).toHaveAttribute('type', b.textContent === 'Save definition' ? 'submit' : 'button')
  }
})

const ZONES = ['us-central1-a', 'us-central1-b', 'us-central1-c', 'us-central1-f']
const THREE = ['us-central1-a', 'us-central1-b', 'us-central1-c']

test('any three of the install\'s zones can be ticked, and the broker count moves in threes', async () => {
  api.getMeta.mockResolvedValue({ ...META, zones: ZONES, three_zones: { reason: null }, zone_problems: {} })
  api.createCluster.mockResolvedValue({ id: 7 })
  show()
  await userEvent.type(await screen.findByLabelText('Name'), 't1')
  expect(screen.queryByTestId('cross-zone-note')).toBeNull()
  await userEvent.clear(screen.getByLabelText('Brokers'))
  await userEvent.type(screen.getByLabelText('Brokers'), '4')
  await userEvent.click(box('us-central1-f'))
  await userEvent.click(box('us-central1-b'))
  expect(screen.getByRole('alert')).toHaveTextContent(/Two zones cannot be used/)
  expect(screen.getByRole('button', { name: 'Save definition' })).toBeDisabled()
  await userEvent.click(box('us-central1-c'))
  expect(screen.queryByText(/Two zones cannot be used/)).toBeNull()
  expect(box('us-central1-a')).toBeDisabled()                               // three are ticked: no fourth
  expect(screen.getByLabelText('Brokers')).toHaveValue(6)                  // rounded up to a multiple of 3
  expect(screen.getByLabelText('Brokers')).toHaveAttribute('step', '3')
  expect(screen.getByTestId('cross-zone-note')).toHaveTextContent(/billed per gigabyte.*replication multiplies/i)
  await userEvent.click(screen.getByRole('button', { name: 'Save definition' }))
  await waitFor(() => expect(api.createCluster).toHaveBeenCalled())
  // In the install's order, whatever order they were ticked in.
  expect(api.createCluster.mock.calls[0][0]).toMatchObject({ zones: ['us-central1-b', 'us-central1-c', 'us-central1-f'], brokers: 6 })
})

test('unticking every zone goes back to any zone', async () => {
  show()
  await userEvent.click(await screen.findByRole('checkbox', { name: /^us-central1-a/ }))
  await userEvent.click(box('us-central1-a'))
  expect(box('Any zone')).toBeChecked()
})

test('a second zone cannot be ticked, with the reason, where the install cannot make three-zone clusters', async () => {
  api.getMeta.mockResolvedValue({ ...META, three_zones: { reason: 'this install has 2 zones (us-central1-a, us-central1-c); a three-zone cluster needs an install with at least three' } })
  show()
  await userEvent.click(await screen.findByRole('checkbox', { name: /^us-central1-a/ }))
  expect(box('us-central1-c')).toBeDisabled()
  expect(screen.getByText(/Three zones are not possible here: this install has 2 zones/)).toBeInTheDocument()
})

test('a zone no cluster can use is shown disabled, with the reason', async () => {
  api.getMeta.mockResolvedValue({ ...META, zones: ZONES, three_zones: { reason: null },
    zone_problems: { 'us-central1-f': 'this install has no private subnet in it' } })
  show()
  await screen.findByRole('group', { name: 'Zones' })
  expect(box('us-central1-f')).toBeDisabled()
  expect(box('us-central1-f').parentElement).toHaveTextContent('no private subnet')
})

test('editing a three-zone cluster keeps its three zones', async () => {
  api.getMeta.mockResolvedValue({ ...META, zones: ZONES, three_zones: { reason: null } })
  api.getCluster.mockResolvedValue({ id: 3, definition: { name: 't3', machine_type: 'n2d-standard-16', brokers: 6, disks: 4,
    storage_type: 'local-nvme', zones: THREE, redpanda_version: 'v26.3.1', client_cidrs: [], cluster_properties: {}, overrides: {} },
    derived: { vcpus: 16, cores: 14, memory_gi: 48, raw_gb: 1500, pvc_gi: 1470 } })
  show('/clusters/3/edit')
  await screen.findByRole('group', { name: 'Zones' })
  expect(THREE.every(z => box(z).checked)).toBe(true)
  expect(box('us-central1-f')).not.toBeChecked()
  expect(screen.getByTestId('cross-zone-note')).toBeInTheDocument()
})
