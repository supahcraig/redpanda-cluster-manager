// What to tell the person watching: where an operation is, and what they can do when it stops.

const HINTS = {
  'Reserve capacity and create nodes': 'Asks each zone for the machines, then creates the nodes. A zone with no capacity answers within seconds; creating nodes takes a few minutes.',
  'Wait for nodes': 'Waiting for every node to join the host cluster. Usually a minute or two.',
  'Create namespace': 'Takes a few seconds.',
  'Apply Redpanda resource': 'Hands the cluster to the Redpanda Operator. Takes a few seconds.',
  'Wait for brokers': 'The operator starts the brokers and their volumes. Usually a few minutes.',
  'Start Console': 'Starts Redpanda Console for this cluster. Takes a few seconds; its address follows a minute or two later.',
  'Delete Redpanda resource': 'The operator stops the brokers.',
  'Delete volume claims': 'Removes the broker volumes. All data is lost here.',
  'Destroy nodes and reservation': 'Deletes the nodes, the reservation and the firewall rule. Takes a few minutes; billing stops when it finishes.',
  'Delete namespace': 'Takes up to a minute.',
  'Delete Terraform state': 'Takes a few seconds.',
}

const KINDS = { 'bring up': 'Bringing up', 'bring down': 'Bringing down', delete: 'Deleting' }
export const kindLabel = (kind) => KINDS[kind] || kind
export const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1)

export function lastLine(output) {
  const lines = (output || '').split('\n').map(l => l.trim()).filter(Boolean)
  const line = lines.length ? lines[lines.length - 1] : ''
  return line.length > 200 ? line.slice(0, 200) + '…' : line
}

// The step in hand (or the one that failed): its place among the steps, its latest line and what to expect of it.
export function progress(op) {
  if (!op || !op.steps?.length) return null
  const steps = op.steps
  let at = steps.findIndex(s => s.status === 'failed')
  if (at < 0) at = steps.findIndex(s => s.status === 'running')
  if (at < 0) at = steps.findIndex(s => s.status === 'pending')
  if (at < 0) at = steps.length - 1
  const step = steps[at]
  return { index: at + 1, total: steps.length, step: step.name, line: lastLine(step.output), hint: HINTS[step.name] || '', steps }
}

// Plain next steps for a failed operation. `held` is what the cluster still reserves, or null.
export function advice(error, held) {
  const text = error || ''
  const lines = []
  if (/no capacity|had capacity|enough resources/i.test(text)) {
    lines.push('This is a shortage of machines at Google in the zones tried, not a fault in the cluster.')
    if (!held) lines.push('Nothing was created, so nothing is billing.')
    lines.push('Press Retry to ask again. Capacity often changes within minutes.')
    lines.push('To ask for something else (fewer disks, another machine size or zone): Bring down, then Edit.')
  } else if (/\b403\b|permission/i.test(text)) {
    lines.push('The control plane was refused a permission in the project.')
    lines.push('Grant it in terraform/install (iam.tf), apply that step again, wait a minute, then press Retry.')
  } else if (/control plane restarted/i.test(text)) {
    lines.push('The control plane restarted while this was running.')
    lines.push('Press Retry: it continues from the step that did not finish.')
  } else if (/internal error/i.test(text)) {
    lines.push('This is a fault in the control plane, not in the cluster.')
    lines.push('Press Retry. If it fails the same way, the control plane pod\'s log has the detail.')
  } else {
    lines.push('Press Retry to continue from the step that failed. The step\'s output is under Operations, below.')
  }
  if (held) {
    lines.push(`${held.machines} machine${held.machines === 1 ? ' is' : 's are'} reserved and billing. Bring down releases ${held.machines === 1 ? 'it' : 'them'}.`)
  } else if (!/no capacity|had capacity|enough resources/i.test(text)) {
    lines.push('Bring down removes whatever was created and keeps the definition.')
  }
  return lines
}

// Said when a running operation has reported nothing for a while.
export function quietNote(minutes) {
  if (minutes < 5) return null
  return `No new output for ${minutes} min. Some steps are quiet while they wait, but if this goes on, the operation may be stuck: restarting the control plane pod marks it failed so it can be retried.`
}
