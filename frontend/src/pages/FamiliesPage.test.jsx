import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { vi } from 'vitest'
import * as api from '../api.js'
import Layout from '../components/Layout.jsx'
import { MetaProvider } from '../context/MetaContext.jsx'
import FamiliesPage from './FamiliesPage.jsx'

vi.mock('../api.js')

const I4I = { name: 'i4i', sizes: [{ type: 'i4i.large', vcpus: 2, memory_gib: 16, arch: 'x86_64', disks: 1, disk_gb: 468 },
  { type: 'i4i.4xlarge', vcpus: 16, memory_gib: 128, arch: 'x86_64', disks: 1, disk_gb: 3750 }] }
const I3EN = { name: 'i3en', sizes: [{ type: 'i3en.large', vcpus: 2, memory_gib: 16, arch: 'x86_64', disks: 1, disk_gb: 1250 }] }

function show(meta = { cloud: 'aws', region: 'us-east-2' }) {
  api.getMeta.mockResolvedValue(meta)
  return render(<MemoryRouter><MetaProvider><Layout><FamiliesPage /></Layout></MetaProvider></MemoryRouter>)
}

beforeEach(() => {
  vi.resetAllMocks()
  api.listFamilies.mockResolvedValue([I4I])
})

test('each family is listed with its sizes', async () => {
  show()
  const card = (await screen.findByRole('heading', { name: 'i4i' })).closest('.card')
  expect(within(card).getByText('i4i.4xlarge')).toBeInTheDocument()
  expect(card).toHaveTextContent('16 vCPUs')
  expect(card).toHaveTextContent('128 GiB')
  expect(card).toHaveTextContent('1 × 3,750 GB')
  expect(card).toHaveTextContent('x86_64')
})

test('adding a family posts its name and shows what EC2 has for it', async () => {
  api.addFamily.mockResolvedValue(I3EN)
  show()
  await screen.findByRole('heading', { name: 'i4i' })
  await userEvent.type(screen.getByLabelText('Family to add'), ' i3en ')
  await userEvent.click(screen.getByRole('button', { name: 'Add family' }))
  expect(api.addFamily).toHaveBeenCalledWith('i3en')
  expect(await screen.findByRole('heading', { name: 'i3en' })).toBeInTheDocument()
  expect(screen.getByLabelText('Family to add')).toHaveValue('')
  expect(api.getMeta).toHaveBeenCalledTimes(2)        // the cluster form's choices are refreshed
})

test('a family EC2 does not have is said in the API\'s words', async () => {
  api.addFamily.mockRejectedValue(new Error('EC2 has no instance types named i9x.* in this region'))
  show()
  await screen.findByRole('heading', { name: 'i4i' })
  await userEvent.type(screen.getByLabelText('Family to add'), 'i9x')
  await userEvent.click(screen.getByRole('button', { name: 'Add family' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('EC2 has no instance types named i9x.*')
})

test('removing a family asks first and says existing clusters keep working', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  api.removeFamily.mockResolvedValue(null)
  show()
  await screen.findByRole('heading', { name: 'i4i' })
  await userEvent.click(screen.getByRole('button', { name: 'Remove i4i' }))
  expect(confirm.mock.calls[0][0]).toMatch(/Clusters already defined with i4i are not affected/)
  expect(api.removeFamily).not.toHaveBeenCalled()
  confirm.mockReturnValue(true)
  await userEvent.click(screen.getByRole('button', { name: 'Remove i4i' }))
  await waitFor(() => expect(api.removeFamily).toHaveBeenCalledWith('i4i'))
  await waitFor(() => expect(screen.queryByRole('heading', { name: 'i4i' })).toBeNull())
})

test('a list that cannot be read says why', async () => {
  api.listFamilies.mockRejectedValue(new Error('the EC2 catalogue could not be read: AccessDenied'))
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('AccessDenied')
})

test('the menu offers machine families on AWS only', async () => {
  show()
  expect(await screen.findByRole('link', { name: 'Machine families' })).toHaveAttribute('href', '/families')
})

test('the menu has no machine families on GCP', async () => {
  show({ cloud: 'gcp', region: 'us-central1' })
  await screen.findByText('us-central1')
  expect(screen.queryByRole('link', { name: 'Machine families' })).toBeNull()
})
