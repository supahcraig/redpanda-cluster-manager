import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { vi } from 'vitest'
import * as api from '../api.js'
import { MetaProvider } from '../context/MetaContext.jsx'
import ClusterFormPage from './ClusterFormPage.jsx'

vi.mock('../api.js')

const size = (type, vcpus, memory_gib, arch, disks, disk_gb) => ({ type, vcpus, memory_gib, arch, disks, disk_gb })
const META = {
  cloud: 'aws', region: 'us-east-2', zones: ['us-east-2a', 'us-east-2b'], redpanda_versions: ['v26.3.1'],
  default_client_cidrs: ['10.0.0.0/16'],
  families: [
    { name: 'm7gd', sizes: [size('m7gd.large', 2, 8, 'arm64', 1, 118), size('m7gd.4xlarge', 16, 64, 'arm64', 1, 950),
      size('m7gd.16xlarge', 64, 256, 'arm64', 2, 1900)] },
    { name: 'i4i', sizes: [size('i4i.large', 2, 16, 'x86_64', 1, 468), size('i4i.4xlarge', 16, 128, 'x86_64', 1, 3750)] },
  ],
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

test('on AWS the machine is a family and a size, and each size says what it has', async () => {
  show()
  await screen.findByLabelText('Family')
  expect(options('Family')).toEqual(['m7gd', 'i4i'])
  expect(options('Size')).toContain('m7gd.16xlarge: 64 vCPUs, 256 GiB, 2 × 1,900 GB NVMe, arm64')
  expect(screen.getByLabelText('Size')).toHaveValue('m7gd.4xlarge')      // the 16 vCPU size, as the GCP form starts on
  await userEvent.selectOptions(screen.getByLabelText('Family'), 'i4i')
  expect(options('Size')).toEqual([
    'i4i.large: 2 vCPUs, 16 GiB, 1 × 468 GB NVMe, x86_64', 'i4i.4xlarge: 16 vCPUs, 128 GiB, 1 × 3,750 GB NVMe, x86_64'])
  expect(screen.getByLabelText('Size')).toHaveValue('i4i.4xlarge')
})

test('on AWS there is no disk count to choose', async () => {
  show()
  await screen.findByLabelText('Family')
  expect(screen.queryByLabelText('Local NVMe disks per broker')).toBeNull()
  expect(screen.getByText(/The instance type decides the disks/)).toBeInTheDocument()
})

test('on AWS what each broker gets follows the size', async () => {
  show()
  await screen.findByLabelText('Family')
  await userEvent.selectOptions(screen.getByLabelText('Family'), 'i4i')
  const derived = screen.getByTestId('derived')
  expect(derived).toHaveTextContent('14 cores')
  expect(derived).toHaveTextContent('96 Gi')          // 75% of 128 GiB
  expect(derived).toHaveTextContent('3,750 GB')
  expect(derived).toHaveTextContent('3,422 Gi')       // GB are 10^9 bytes, Gi are 2^30; less 2%
})

test('on AWS submit posts the instance type and leaves the disk count to the type', async () => {
  api.createCluster.mockResolvedValue({ id: 7 })
  show()
  await screen.findByLabelText('Family')
  await userEvent.type(screen.getByLabelText('Name'), 'kafka-a')
  await userEvent.selectOptions(screen.getByLabelText('Size'), 'm7gd.16xlarge')
  await userEvent.click(screen.getByRole('button', { name: /Create|Save/ }))
  await waitFor(() => expect(api.createCluster).toHaveBeenCalled())
  const sent = api.createCluster.mock.calls[0][0]
  expect(sent.machine_type).toBe('m7gd.16xlarge')
  expect(sent).not.toHaveProperty('disks')
  expect(sent.zones).toEqual(['any'])
})

test('on AWS editing a cluster whose family has been removed still shows its type', async () => {
  api.getCluster.mockResolvedValue({ id: 3, derived: { vcpus: 8, cores: 6, memory_gi: 48, raw_gb: 2500, pvc_gi: 2281, disks: 1, disk_gb: 2500, arch: 'x86_64' },
    definition: { name: 'old', machine_type: 'i3en.2xlarge', brokers: 3, disks: 1, zones: ['us-east-2a'], redpanda_version: 'v26.3.1',
      client_cidrs: [], cluster_properties: {}, overrides: {} } })
  show('/clusters/3/edit')
  await screen.findByLabelText('Family')
  expect(screen.getByLabelText('Size')).toHaveValue('i3en.2xlarge')
  expect(screen.getByText(/i3en is no longer in the list of machine families/)).toBeInTheDocument()
})

test('an EC2 catalogue that cannot be read is said, and nothing can be saved', async () => {
  api.getMeta.mockResolvedValue({ ...META, families: [], catalogue_error: 'AccessDenied: ec2:DescribeInstanceTypes' })
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('AccessDenied')
  expect(screen.getByRole('button', { name: /Create|Save/ })).toBeDisabled()
})
