# Redpanda test-cluster manager: design

Date: 2026-11-27. Status: draft for the owner's review. Working name: "cluster manager".

## Intent

Over three days of sizing work on `redpanda-gke`, every change of cluster shape was a sequence of
make targets run in the right order, a capacity gamble, and a round of copying addresses into the
OMB rig. Skipping one step cost 28 minutes once and left a half-finished swap once.

The cluster manager is a web UI and control plane that lets a Redpanda engineer bring up several
self-managed Redpanda test clusters side by side, change them, and take them down, without
running Terraform or kubectl by hand. It complements the OMB rig (`omb-k8s`): one builds clusters,
the other benchmarks them. The two know nothing about each other.

Users: Redpanda engineers and SEs, each in their own cloud project. (Owner did not contradict
this assumption; it was not stated by them.)

## Goals

1. Several Redpanda clusters exist at the same time, each created, changed and removed independently.
2. A cluster is defined freely: machine type, broker count, local disks per broker, zone, Redpanda
   version. There are no preset shapes.
3. Bring a cluster down (stop paying for its nodes, keep its definition) and up again in one action.
4. Add brokers to a running cluster without rebuilding it. Remove brokers one at a time.
5. Change cluster configuration from the UI, and be told the effect (live, rolling restart, or
   rebuild) before applying.
6. A stockout is reported in seconds, before anything the user already has is given up.
7. Each cluster's page shows its definition, including storage (storage class, volume size, how the
   disks are striped), the operator and Helm configuration in use (operator and chart versions,
   and the full Redpanda resource as applied, readable and copyable), its live status, and
   connection details ready to paste elsewhere: seed brokers, metrics scrape targets, Grafana.
8. Every cluster has its own configuration. Changing one cluster's settings, Redpanda version or
   raw overrides never affects another. What clusters share is listed under the host cluster.
9. The UI makes it unmistakable where things are deployed (owner's requirement): the install's
   region is always visible, every cluster shows its zone wherever the cluster is named, and
   every broker shows the zone of the node it runs on.
10. Same look and feel as the OMB UI.

## Non-goals (first version)

- Machine families other than N2D standard.
- Clusters spread over more than three zones, or over two. The rule, which is fixed: a cluster is
  in **exactly one zone or exactly three, never two**, and across three zones the brokers are
  **always spread evenly**, so the broker count is a multiple of three. It was delivered in two steps.
  - **Step 1 (done, 2026-12-18): the shape, still one zone.** Both per-cluster modules take
    `zones`, a list, and refuse anything but one or three entries, a broker count that does not
    divide evenly, and a zone outside the region. What is tied to a zone exists once per zone:
    on GCP a reservation in each zone, all of one name, consumed by one node pool whose
    `node_locations` are the zones (GKE consumes a specific reservation in a multi-zone pool only
    when one of exactly that name and machine properties exists in each zone; `node_count` is per
    zone); on AWS a capacity reservation, a launch template naming it and an Auto Scaling group in
    that zone's subnet, per zone. The client firewall rule or security group, the label and the
    taint stay one per cluster and cover every zone. The backend passes the zone list (and on
    AWS a subnet per zone) everywhere, and deletes a removed broker's machine in its own node's
    zone. Rack awareness is on and owned by the tool: each broker's rack is its node's
    `topology.kubernetes.io/zone`, and the broker table shows that zone as "Zone (rack)".
  - **Step 2 (done, 2026-12-18): three zones.** What was built and decided:
    - *Definition.* `zones` is one named zone, `"any"`, or three different named zones; with three
      the broker count is a multiple of 3. There is no "any three zones". (Step 2 made three zones
      the install's three and capped installs at three; step 3 lifted both.) A three-zone cluster is refused before it is saved if the install does not have three
      zones, or on AWS lacks a subnet in one or does not offer the machine type in all three
      (`Cloud.three_zones`; an unreadable EC2 catalogue is not a reason to refuse). `GET /api/meta`
      gives `three_zones: {zones, reason}` for the form.
    - *Recorded zones.* `Cluster.zones` (a JSON list) replaced `Cluster.zone`: recorded before
      Terraform runs, emptied once everything there is released. The column was added and the old
      one dropped in `database._add_missing_columns`; nothing is carried over, so clusters are
      deleted before upgrading past 0.1.10.
    - *Every zone or nothing.* Terraform already orders whole resources, and every machine
      resource depends, directly or through the security group, on the reservation resource: so
      every zone's reservation exists before any machine is asked for. Both modules' tests check
      this in `terraform graph`, and the AWS Auto Scaling group now says it with `depends_on`. A
      stockout's zones are read from the error's resource address. Decided with the owner: **any
      failure of the reserve-and-create apply, on every cluster, releases what it made** (destroy,
      then `TerraformRunner.leftovers`: adopt anything found under the cluster's names, list the
      state), clears the recorded zones and fails naming the cause. The one exception is a
      one-zone stockout, where nothing was made and "any zone" goes on to the next zone. A
      shutdown of the control plane mid-run is not a failure: nothing is released, and a retry
      returns to the same zones. If the release fails, the operation remembers it
      (`params.releasing`), keeps the zones recorded and says what may still bill; a retry
      finishes the release, then tries afresh, and Bring down also removes it. Failures after the
      machines exist (nodes or brokers not ready) still keep what was made.
    - *Adding.* A three-zone cluster adds in threes (the API refuses other counts). If the apply
      fails only on reservations (a stockout, or a quota error on a reservation's address), the
      reservations are put back by applying the old count, which changes no machine. If it failed
      on the machines, nothing is shrunk back, because lowering a pool's size lets the cloud
      choose which machine goes; Retry finishes the add. A failed put-back is remembered
      (`params.restoring`) and finished by Retry.
    - *Removing.* Decided with the owner: three at a time, one from each zone. The StatefulSet
      always removes the highest-numbered pods, and with the chart's `podManagementPolicy:
      Parallel` and soft zone spread the zone of each pod number after a bring-up is likely but not
      certain to go round the zones (pods added later land on the only free machines, one per
      zone, so they always do). So the API and the first step check that the three highest are one
      per zone and refuse otherwise, with nothing changed. The three are decommissioned together;
      skipping the drain is refused (with rack awareness every partition has a replica in each
      zone, and one could have all three on the brokers that go). Each machine is deleted in its
      own node's zone; with no zone label on a three-zone cluster it is not deleted at all.
    - *Failing a broker on purpose*, asked for by the owner for failure testing, in place of
      removing one broker from a three-zone cluster (which would leave it uneven, and GKE cannot
      express 2/2/1 in one pool): cordon the broker's machine (only a node labelled for the
      cluster) and delete its pod. The StatefulSet makes the pod again; its local volume pins it to
      the cordoned machine, so it waits. Restore uncordons every held machine of the cluster. The
      chart grants `nodes: patch` and `pods: delete` for this. Adding and removing are refused
      while a machine is held down.
    - *Placement* needed nothing new: one broker per machine (hard anti-affinity), the same number
      of machines in each zone, and as many brokers as machines, so every machine runs one broker.
  - **Step 3 (done, 2026-12-18): every zone in the install.** Asked for by the owner, so that an
    install-time choice never keeps a benchmark out of a zone (for example the zone an OMB rig's
    workers are in). What was built and decided:
    - *No cap.* An install lists every zone it might need (GCP: any number; AWS: at least two).
      A three-zone cluster is any three of them, ticked on the form; `Cloud.three_zones(settings,
      zones, machine_type)` checks the three chosen (on AWS: a subnet in each, the type offered in
      each). `GET /api/meta` gives `three_zones: {reason}` (why none can be made, if the install has
      fewer than three) and `zone_problems: {zone: reason}` (on AWS, a listed zone with no subnet).
    - *AWS subnets placed by zone letter*, not list position: `a` is the first eighth of the block,
      `g` the seventh, the public subnets thirty-seconds of the last eighth. Adding, removing or
      reordering zones never moves another zone's subnets, so the zone order is only "any zone"'s
      preference. Zones ending past `g`, and Local and Wavelength Zones, are refused.
    - *`host_zones`*, set once: the EKS control plane and system nodes use only these subnets, and
      the NAT gateway sits in the first. Growing `zones` never touches the host cluster.
    - *Setup* lists every standard zone of the region, VPC zones first, and picks the two host zones
      from those that offer the host's node type.
    - *Cost of the change:* an existing AWS install's subnets move, so it is rebuilt once.
- Clouds other than GCP. The tool is installed once per cloud, as the OMB rig is; AWS, Azure and
  possibly OCI are later, separate releases.
- Network disks (Persistent Disk, Hyperdisk). A future requirement: the definition carries a
  storage-type field from the start, with one allowed value.
- More than one region or more than one project per install. Another region or project means
  another install. Clusters do not have their own cloud credentials.
- A new VPC per cluster, VPC peering, or a separate Kubernetes cluster per Redpanda cluster.
- Any integration with the OMB rig beyond copy and paste.
- TLS, SASL, tiered storage. Clusters are plaintext with no authentication, as the sizing rig is.
- Login or multi-user access control on the UI. It is reached the way the OMB UI is.

## Anti-goals

- It must never touch a resource it did not create: other clusters, node pools, subnets or firewall
  rules in the project, and in particular anything belonging to an OMB install.
- An operation must never release capacity the user holds before the replacement is secured.
- No operation may leave a cluster in a state the UI cannot describe or recover from with a retry.
- No secrets in the repository, in tfvars or in Terraform state.

## Constraints

- Pin every provider, chart and image version. No `latest`.
- RF=1 clusters and broker counts that are not multiples of three are normal. No warnings or guards.
- Machine types are `n2d-standard-<N>` only (owner's decision). Any size in that family.
- The number of local NVMe disks per broker is the user's choice, per cluster. Each disk is
  375 GB. The form offers only the counts GCP allows for the chosen machine size (the table in
  `sizing/shapes.py` in this repo: for example 1, 2, 4, 8, 16 or 24 on 2 to 16 vCPUs) and shows
  the resulting raw capacity and volume size. All of a broker's disks are striped into one volume.
- Capacity and pricing numbers are never invented.

## Approaches considered

How the control plane creates and changes cloud resources. With the host-cluster model below, each
Redpanda cluster needs three: a node pool, a capacity reservation and a firewall rule.

1. **Call the GCP APIs directly.** Fast, precise errors and live progress; no state files. All
   provisioning logic is new code, rewritten per cloud.
2. **The control plane runs Terraform** (chosen by the owner). One workspace per Redpanda cluster.
   Reuses what `redpanda-gke` proved. Later clouds become new Terraform modules behind the same
   variables, with the backend unchanged. Costs: Terraform and its providers in the image, a state
   bucket, one operation at a time per cluster.
3. **Cloud resources as Kubernetes objects** (Config Connector, Crossplane). One mechanism, but
   another system to install and debug, with indirect stockout errors.

The two objections to option 2 are answered in the design: stockouts are caught by reserving
capacity first, as `scripts/probe-capacity.sh` and `grab-capacity.sh` do today, and progress comes
from Terraform's machine-readable output (`-json`), not from parsing text.

## Architecture

### The host cluster (installed once, by Terraform and Helm, as the OMB rig is)

- One GKE cluster with a small system node pool. Private nodes. The installer either takes an
  existing VPC as input (for example an OMB rig's, so clients are already in the same network) or
  creates a VPC of its own. This is a choice made once, at install; it is never per cluster. Either
  way it creates its own subnet and NAT as `redpanda-gke`'s `terraform/infra/network.tf` does. It
  must work in a project that has no OMB rig and no `redpanda-gke` rig, and in an existing VPC it
  coexists with whatever else is there, including a live `rp-sizing` cluster. Client ranges have
  no default.
- Shared by every Redpanda cluster, and so not independent: the Kubernetes version, the operator
  version, the storage driver and the monitoring stack.
- Installed on it once and shared by every Redpanda cluster: the Redpanda Operator in cluster
  scope (documented as able to manage Redpanda resources in many namespaces), `csi-driver-lvm`
  with the striped XFS StorageClass, and kube-prometheus-stack with Grafana.
- The control plane: one pod, FastAPI backend plus React (Vite) single-page app, SQLite on a
  persistent volume. Same stack as the OMB control plane.
- The control plane's Kubernetes service account is bound to a GCP service account (Workload
  Identity) with the permissions to manage node pools in this cluster, reservations and firewall
  rules in the project, and its state bucket.
- A storage bucket for Terraform state, one prefix per Redpanda cluster.

### Monitoring (owner's decision: as on the rig today, two Grafanas)

- The host cluster's Prometheus and Grafana cover every Redpanda cluster in it. Each cluster's
  namespace has its own ServiceMonitor, so its metrics carry the cluster's namespace; dashboards
  select a cluster by that label, and a cluster's page links to Grafana with it preselected.
  Nothing here depends on an OMB rig being up.
- An OMB rig keeps its own Prometheus and Grafana, fed by the scrape targets the cluster page
  provides (broker pod IPs at port 9644), for the one cluster it is benchmarking.

### One Redpanda cluster

| Layer | Resource | Made by |
|---|---|---|
| Cloud | Capacity reservation (machine type, disk count, broker count, zone) | Terraform |
| Cloud | Node pool consuming that reservation, labelled and tainted for this cluster only | Terraform |
| Cloud | Firewall rule: client ranges to this cluster's Kafka NodePort and to admin port 9644 | Terraform |
| Kubernetes | Namespace, one per cluster (required by the operator for multiple clusters) | Backend, Kubernetes API |
| Kubernetes | Redpanda resource (operator `v1alpha2`), brokers pinned to this cluster's pool | Backend, Kubernetes API |

The Terraform module is the node-pool, reservation and firewall parts of `redpanda-gke`'s
`terraform/infra`, parameterised by cluster name. The Redpanda resource is `redpanda-gke`'s
template, with a node selector and toleration for the cluster's own pool.

Each cluster gets a unique Kafka NodePort, assigned by the control plane from a fixed range and
recorded in SQLite. NodePorts are cluster-wide in Kubernetes, and Redpanda's documentation
requires unique external ports per cluster. Brokers advertise their node's internal IP at that port.

### Definition and state

A definition is the user's input: name, machine type, broker count, local disks per broker,
storage type (`local-nvme` only), zones (a list with one entry in this version: a named zone, or "any zone in the region"), Redpanda
version, client CIDR ranges, cluster properties, and optional raw overrides for the Redpanda
resource's `clusterSpec`. Derived values (Redpanda cores and memory, volume size) follow the rules
in `sizing/shapes.py` and are shown, with an override.

A cluster is always in one of: `defined` (no cloud resources), `building`, `running`, `changing`,
`stopping`, `failed` (with the failing step and its error), `deleting`. One operation at a time
per cluster; a second request is refused with the name of the running one. Every operation is a
recorded sequence of steps with their output, visible live and afterwards. Retrying a failed
operation re-runs it from the first incomplete step; every step is safe to repeat.

From `failed` the user can retry, bring down or delete. A `building` or `changing` operation can
be cancelled, which moves the cluster to `stopping`. Waiting for brokers to be ready times out
(30 minutes, as in `redpanda-gke`) and the cluster becomes `failed`.

A failure never releases a reservation by itself: the capacity stays held until the user retries,
brings the cluster down or deletes it. While any cluster holds machines that are not running a
ready Redpanda cluster, the cluster list and the cluster's page show how many and for how long.

### Operations

Everything inside Redpanda is done through the Redpanda Kubernetes Operator: the backend writes
or changes a cluster's Redpanda resource and the operator carries it out (deploy, configuration,
version change, scaling, decommission). Terraform is used only for machines and firewall rules.

- **Bring up.** Reserve capacity; create the node pool and firewall rule; create the namespace and
  Redpanda resource; wait for every broker to be ready and every volume bound.
- **Bring down.** Delete the Redpanda resource and its volume claims; delete the node pool and
  reservation. The definition stays. Local NVMe data is lost, and the UI says so.
- **Add brokers.** Grow the reservation and the node pool, then raise the replica count.
- **Remove brokers.** Must work at replication factor 1 (owner's requirement). One broker per
  operation, and always the highest-numbered pod: a StatefulSet removes that one and no other.
  The default drains first: the control plane decommissions the broker through Redpanda's admin
  API while it is still running, waits until Redpanda no longer lists it, and only then lowers
  the replica count. Draining moves RF=1 partitions as well, so nothing is lost when the other
  brokers have room. The operator's own decommission controller is not used: it stops the pod
  first and decommissions afterwards, which at RF=1 loses that broker's data every time.
  A drain that makes no progress for `drain_stall_s` (15 minutes) fails the operation with the
  broker still running; nothing is forced.
  "Remove without draining" is a checkbox in the UI, off by default (owner's decision,
  2026-12-10). It lowers the replica count first, then decommissions the stopped broker and runs
  `rpk cluster partitions unsafe-recover --from-nodes <id> --no-confirm`, which recreates empty
  the partitions that lived only on it. It is refused with two brokers: stopping one of two
  leaves the controller without a majority, so the removal could never complete.
  After either path the pod's volume claim is deleted, the specific node is deleted through its
  instance group (which lowers the group's size with it), and Terraform brings the node count
  and the reservation into line. Shrinking the pool through Terraform alone lets GKE choose the
  node, which could be one with a live broker and its data. This is the one cloud change not
  made by Terraform.
  A failed add or remove leaves the cluster in the running state with the failed operation
  shown; Retry continues it. A change that already altered the broker count must be retried
  before another is started.
- **Change configuration.** See the table below.
- **Delete.** Bring down, then remove the definition, the namespace and the Terraform state.

### Capacity

No step that needs machines runs until a reservation for them exists. For a named zone the
reservation either succeeds or the operation fails within seconds with the cloud's message. For
"any zone", the control plane tries each zone of the region in turn and uses the first that
succeeds. When a change needs a different reservation (machine type or disk count), the new one is
created under a new name and held before the old pool and reservation are released. The UI states
that a held reservation bills from the moment it is created.

### Configuration changes

| Class | Fields | What the UI says and does |
|---|---|---|
| Rebuild | Machine type, disks per broker, storage type, zone | "This destroys the cluster's data." Bring down, then up, new reservation first |
| Rolling restart | Redpanda version, cores and memory, node properties, most raw overrides | "Brokers restart one at a time." |
| Live | Cluster properties, broker count | Applied without a restart |

A raw override the tool cannot classify is treated as a rolling restart.

### UI

Location is shown everywhere a cluster appears. The region is in the page header on every page.
A cluster's zone is a labelled badge next to its name in the list and at the top of its page; for
a definition set to "any zone" it reads "Any zone (chosen at bring-up)" until a zone has been
secured, and the actual zone afterwards. Each broker row shows the zone read from its node, so
the display stays correct if a later version spreads a cluster's brokers over several zones.

Pages: cluster list (name, state, machine type, brokers, zone, running cost drivers: vCPUs and
disks); new or edit definition; cluster detail (definition, storage layout, live broker and node
status, connection details with copy buttons, operation history with live output); settings
(project, region, VPC, default client ranges). Layout, navigation, form style and components are
copied from `omb-k8s/control-plane/frontend`, not imported from it.

## Left to the builder

- Repository name and layout. It is a new repository, not part of `redpanda-gke` or `omb-k8s`.
- The NodePort range and how the Terraform runner is structured inside the backend.
- Whether the storage layout shown on the cluster page is read live from the nodes or derived.
- Backend and frontend test structure. Test-first throughout; Terraform and Kubernetes are faked in
  unit tests; one real end-to-end run on GCP is the owner's to trigger.

## To verify before or during planning (not confirmed in the design conversation)

1. A GCP reservation's machine count can be changed in place, so adding brokers does not need a
   second reservation. *Confirmed at plan level with the pinned provider (2026-12-10): count and
   node_count update in place, nothing is replaced. Not yet applied for real.*
2. Removing a broker completes at replication factor 1. The documentation says a decommission
   completes only when other brokers can host the replicas; it does not address RF=1.
3. The operator's decommission controller needs a start-up flag; the documentation refers to
   `--additional-controllers=decommission`. *Confirmed in the 26.3 documentation, and not used:
   see Remove brokers.*
4. Redpanda's multi-cluster example also gives each cluster a unique internal RPC port. Whether
   that is needed when brokers do not use host networking.
5. The exact IAM roles the control plane's service account needs.
6. How long a node pool takes to create when capacity is available. The design assumes minutes.

## Decisions made by the designer, for the owner to check

- A failed operation keeps its reservation, and the UI shows what is held and billing.
- Removing a broker deletes its specific node outside Terraform.
- The install needs an existing VPC and nothing else; it coexists with other clusters there.

- A cluster's definition persists when it is brought down.
- Metrics targets are broker pod IPs at port 9644; the admin API is not exposed on node ports.
- The Redpanda resource is applied by the backend through the Kubernetes API, not by Terraform, so
  live changes do not need a Terraform run.
- Unclassified raw overrides are treated as rolling restarts.
- No login on the UI, matching the OMB rig.
- Each new cluster runs on Redpanda's built-in 30-day trial license; a license Secret is optional.
