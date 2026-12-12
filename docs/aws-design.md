# Cluster manager on AWS: design

Date: 2026-12-11. Status: draft for the owner's review. Extends `docs/design.md`, which still
governs everything not said here.

## Intent

The cluster manager works on GCP: install, bring up, benchmark from OMB, Console, Grafana, and
adding and removing brokers. The owner now needs the same on AWS, because the benchmarks that
matter next are on AWS machines. "The same" is the test: someone who has used it on GCP should
find nothing surprising on AWS except the machine list.

Owner's words (2026-12-11): "it should work similar to GCP; it can either build into its own vpc,
or the user can supply an existing VPC (i.e. the one OMB sits in). The machines we will use will
be an evolving list, and users should be able to add new families on the fly. m7gd and i4i are
where we should start." Broker machines come from a self-managed Auto Scaling group (owner's
choice over managed node groups and Karpenter).

## Goals

1. One codebase and one image. The cloud is chosen when the tool is installed; an install manages
   one cloud, one account and one region, as on GCP.
2. On AWS the install builds into its own VPC, or into an existing VPC named by ID.
3. Everything a cluster can do on GCP it can do on AWS: define, bring up, bring down, delete,
   retry, add brokers, remove a broker (drained or not), rpk, Console, Grafana, connection details.
4. A stockout is reported in seconds and nothing the user already has is given up (design goal 6).
5. Machine families are a list the user changes from the UI, with no code change and no release.
   The first two are `m7gd` and `i4i`.
6. The GCP install keeps working unchanged, including the owner's live one and its Terraform state.

## Non-goals

- One install managing two clouds, or two regions or accounts.
- EBS-backed brokers. Local NVMe only, as on GCP.
- Bare-metal sizes (`*.metal`). The family list leaves them out.
- Adding families on GCP. The mechanism is cloud-neutral, but GCP stays N2D standard until asked.
- Spot instances, mixed instance types in one cluster, clusters across several zones.
- Showing prices.

## Anti-goals

- A GCP regression. Any change to shared code must leave the GCP tests and plan checks passing.
- A cluster that silently runs on unreserved machines.
- AWS replacing a working broker's machine because it judged it unhealthy or to rebalance zones.
  A replaced machine comes back with empty disks. (A machine that is actually gone is relaunched
  empty, as GKE's node pool does today; that is accepted.)
- Tables of instance specifications kept in the repo. They go stale; the EC2 API is the source.

## Constraints (carried over, all still in force)

- Claude runs no `terraform apply`, `helm install`, `kubectl apply`, or any cloud command that
  creates, changes or deletes resources. The owner runs every apply. Read-only describe/list
  calls, `terraform validate`/`plan`, `helm template` and the tests are allowed.
- No secrets in the repo, in tfvars, or in Terraform state. The account ID stays out of tracked
  files, like the GCP project ID.
- Pin every provider, chart, image, add-on and AMI version. No `latest`, no `recommended`.
- Verify, do not recall. RF=1 is a requirement; nothing assumes broker counts in multiples of three.
- No invented capacity or pricing numbers.

## Approaches considered

How broker machines are created:

| | Managed node group | Self-managed Auto Scaling group (chosen) | Karpenter |
|---|---|---|---|
| Reserve first, fail fast | Likely, through a launch template | Yes | No: it chooses machines itself |
| Remove one specific machine | Unclear; EKS owns the group size | Yes: `TerminateInstanceInAutoScalingGroup` | Indirect |
| Terraform to write | Least | More | A different model |

The owner chose the self-managed group: reserving first and deleting an exact machine are the two
behaviours the GCP side depends on, and it controls both directly.

How the machine list is kept (for goal 5):

1. **Family names in the app, specifications from the EC2 API (chosen).** Nothing to maintain; a
   new family works the day AWS offers it.
2. A table of types in the app that the user fills in. Rejected: hand-typed disk sizes and memory.
3. Any instance type typed free-form. Rejected: no list to choose from, and types without local
   NVMe would only fail at bring-up.

## What the facts are (checked 2026-12-11)

From AWS documentation and the provider source unless marked. Items marked **to test** could not
be confirmed from documents and need a real account.

Capacity and machines
- An On-Demand Capacity Reservation that EC2 cannot fill fails with `InsufficientInstanceCapacity`.
  It bills at the On-Demand rate from the moment it exists, used or not. Its count can be changed
  in place; type, platform, zone and tenancy cannot.
- A *targeted* reservation accepts only instances that name it. A launch template that names a
  reservation by ID never falls back to unreserved capacity: if the reservation is full, the
  launch fails.
- `aws_ec2_capacity_reservation.instance_count` updates in place (provider 6.75.0 source).
- `TerminateInstanceInAutoScalingGroup` with `ShouldDecrementDesiredCapacity=true` terminates the
  named instance and shrinks the group by one. It is asynchronous. Scale-in protection does not
  block it.
- When a group is shrunk by lowering its desired capacity, the instance terminated is, for a
  one-zone one-template group, arbitrary. Instance scale-in protection prevents that.
- **To test:** that a reservation is all-or-nothing for its count; what happens when a reservation
  is shrunk below the number of instances running in it (the design never does this: the machine
  is terminated first).

Nodes
- An AL2023 EKS node joins through a `NodeConfig` (`node.eks.aws/v1alpha1`) in MIME multipart user
  data: cluster name, API endpoint, certificate authority and service CIDR are required. Labels go
  in `spec.kubelet.flags` (`--node-labels=`). Taints: `spec.kubelet.config.registerWithTaints`
  (a KubeletConfiguration field; **to test** through nodeadm).
- The node role needs an access entry of type `EC2_LINUX`, the cluster's authentication mode must
  be `API` or `API_AND_CONFIG_MAP`, and the role needs `AmazonEKSWorkerNodePolicy` and
  `AmazonEC2ContainerRegistryPullOnly`.
- A pinned AMI is readable from SSM at
  `/aws/service/eks/optimized-ami/<k8s>/amazon-linux-2023/<x86_64|arm64>/standard/<ami name>/image_id`
  (seen by a read-only call; the documentation only shows the `recommended` path).
- With no `instance.localStorage` setting, nodeadm leaves instance-store disks untouched and
  unformatted. The AMI's own script finds them as `/dev/disk/by-id/*NVMe_Instance_Storage_*`.

Storage driver
- csi-driver-lvm chart 0.6.0: both of its images and all five sidecars are published for arm64.
- Its device pattern is a comma-separated list of Go `filepath.Glob` patterns; every match is
  passed to one `vgcreate`. Symlinks are passed as they are, with no de-duplication.
- **Settled on a real node (m7gd.2xlarge, 2026-12-12):** EC2 creates three links per
  instance-store disk under `/dev/disk/by-id`: `nvme-Amazon_EC2_NVMe_Instance_Storage_AWS<serial>`,
  the same with `-ns-1`, and the same with `_1`. A pattern ending in `*` matched all three and
  `vgcreate` failed ("excluded by a filter"). The default now ends in two hex digits
  (`..._Storage_AWS*[0-9A-F][0-9A-F]`), which keeps only the bare serial.
  **Still to test:** the same on `i4i`, and on a type with more than one disk.
- EC2 states disk sizes in GB. The design takes them as 10^9 bytes and converts to Gi (2^30) for
  the volume claim, so a claim is never larger than the disk: `i4i.4xlarge`, 3,750 GB, gets a
  3,422 Gi volume. **To test:** the size a real disk reports. If EC2's figure is really GiB, the
  volume is about 7% smaller than it could be, and nothing fails.

Access and state
- EKS Pod Identity: the `eks-pod-identity-agent` add-on, an association of namespace + service
  account + role, and a role trusted by `pods.eks.amazonaws.com` for `sts:AssumeRole` and
  `sts:TagSession`. The AWS SDKs pick the credentials up with no configuration.
  **To test:** that Terraform's AWS provider and S3 backend do.
- The S3 backend locks with `use_lockfile = true` from Terraform 1.10 (general availability 1.11).
  The image has Terraform 1.7.4, where the only S3 lock is a DynamoDB table.
- Auto Scaling refuses a terminate-with-decrement that would take the group below its minimum
  size (from memory, not found in the documents read; **to test**). The design keeps the minimum
  at 0 so the question does not arise.

Load balancers
- Without the AWS Load Balancer Controller, a `LoadBalancer` Service creates a Classic Load
  Balancer. `loadBalancerSourceRanges` is applied as security group rules. `loadBalancerIP` is
  refused. The Service gets a DNS name, never a fixed address, and Services cannot share one.
- Public load balancers need subnets tagged `kubernetes.io/role/elb = 1`.

From the owner's account, `us-east-2` (read-only calls)
- EKS standard support: 1.37, 1.36, 1.35. Default add-on versions for 1.35: vpc-cni
  `v1.22.4-eksbuild.14`, kube-proxy `v1.35.3-eksbuild.75`, coredns `v1.13.2-eksbuild.75`,
  eks-pod-identity-agent `v1.4.1-eksbuild.3`, aws-ebs-csi-driver `v1.69.0-eksbuild.1`.
- `m7gd` is arm64, `i4i` is x86_64; both are offered in all three zones. Disks are fixed per type
  (`i4i.4xlarge` 1 × 3,750 GB; `m7gd.16xlarge` 2 × 1,900 GB). `DescribeInstanceTypes` returns
  vCPUs, memory, architecture and instance-store disks for every type.
- The Redpanda image `v26.3.1` is published for amd64 and arm64.
- OMB's AWS VPC is `10.0.0.0/16` by default, with a public and a private `/24` per zone, an
  internet gateway and NAT gateways.

## Design

### Layout of the repo

- `terraform/aws/install`, `terraform/aws/platform`, `terraform/aws/cluster`: new.
- The GCP trees stay where they are (`terraform/install`, `terraform/platform`,
  `terraform/cluster`). Moving them would move the owner's local state files, which git does not
  track, under a live install. Renaming them to `terraform/gcp/...` is left for a time when no
  install is live.
- `CLOUD=aws` selects the AWS trees in the Makefile and scripts: `make install CLOUD=aws`,
  `make deploy CLOUD=aws`, `make uninstall CLOUD=aws`. The default stays `gcp`.
- The image is the same for both clouds and holds both cluster modules and both pinned providers.
  The control plane reads `CM_CLOUD` (`gcp` or `aws`), set by the platform step.

### The seam in the backend

One module per cloud behind one small interface, chosen at start-up by `CM_CLOUD`. Everything else
in the backend stops naming a cloud. The interface is what the engine and API need and no more:

| Need | GCP today | AWS |
|---|---|---|
| Validate a machine type and derive what Redpanda gets | `shapes.py` table | EC2 API (below) |
| Terraform variables for a cluster | `tf_variables` in `operations.py` | its own set |
| State backend arguments for `terraform init` | GCS bucket + prefix | S3 bucket, key, region, `use_lockfile` |
| Words that mean "no capacity", and on which resource | three GCE strings on the reservation | `InsufficientInstanceCapacity` on the capacity reservation |
| IDs to adopt resources left by a cut-off run | `import_ids` | the AWS equivalents |
| Delete one node's machine | instance group `deleteInstances` | `TerminateInstanceInAutoScalingGroup` |
| Zones "any zone" may try | the install's list | the install's list, less zones where the type is not offered |

The stand-ins used by tests and `make local` get an AWS flavour too, so the whole AWS flow runs
offline as the GCP one does. `make local CLOUD=aws` shows the AWS forms.

### Machines and families

- The app keeps a list of family names (for example `m7gd`, `i4i`) in its database. The install
  seeds it from a setting, `machine_families`, default `["m7gd", "i4i"]`.
- A **Machine families** page lists them and has add and remove. Adding one asks the EC2 API for
  `<family>.*`; it is accepted if at least one size has NVMe instance storage, and the page then
  shows the sizes found. Removing a family does not affect clusters already defined with it.
- The cluster form on AWS has a family and a size. Each size shows vCPUs, memory, architecture and
  its disks. There is no disk count to choose: the type decides it. Sizes with no instance storage
  and `*.metal` sizes are not listed.
- Specifications are read from the EC2 API when needed and cached in memory for an hour. Nothing
  about a type is stored except, on the cluster's definition, what was true when it was defined.
- What Redpanda is given on a broker (the user can override both per cluster, as today):
  - cores: vCPUs less 2, never fewer than 1. The GCP rule, unchanged.
  - memory: 75% of the machine's memory, rounded down to a whole Gi. GCP's rule is 3 Gi per vCPU
    on machines with 4 GB per vCPU, which is the same proportion. **This is my call, not the
    owner's.**
  - volume: the disks' total less 2% for LVM metadata. The GCP rule, unchanged.
- arm64 and x86_64 need different AMIs. The cluster module picks by the type's architecture. The
  control plane, operator and monitoring stay on the x86_64 system nodes.

### `terraform/aws/install`

Run once from the laptop, local state, as on GCP. It creates:

- **Network**. Either way the install works inside one block of addresses, `cidr`, and carves
  from it a private and a small public subnet for every zone in `zones`, with its own route
  tables and one NAT gateway. EKS needs subnets in two zones, so `zones` has at least two entries.
  - `create_vpc = true`: a new VPC whose range is `cidr` (default `10.3.0.0/16`), with an
    internet gateway.
  - `vpc_id = "vpc-…"`: `cidr` is a free block inside that VPC (for OMB's default `10.0.0.0/16`,
    for example `10.0.64.0/18`). The install uses the VPC's existing internet gateway, which it
    looks up, and changes nothing that is already there. The plan stops if `cidr` lies outside
    the VPC's ranges, or overlaps an existing subnet of the VPC or anything in `reserved_cidrs`.
  - Public subnets are tagged for load balancers and hold only those and the NAT gateway. Brokers
    and system nodes are in the private subnets.
- **EKS cluster `cm-host`**, Kubernetes 1.35 (the GKE host's minor version, so the operator, chart
  and monitoring versions are the same on both clouds), authentication mode `API`, add-ons at the
  pinned versions above (the EBS CSI driver is there for one thing: the control plane's own small
  data volume, which the chart claims; brokers never use EBS), and a two-node managed node group for system pods on an x86_64 type
  comparable to GCP's `n2-standard-4` (4 vCPUs, 16 GB): `m7i.xlarge`, settable.
- **State bucket** in S3, versioned, private.
- **IAM**: a role for the control plane pod (Pod Identity association for the `cluster-manager`
  service account), limited to what the cluster module and the catalogue need, on resources named
  or tagged `cm-*` where AWS allows that; a node role and instance profile shared by every
  cluster's brokers, with its `EC2_LINUX` access entry.
- **`default_client_cidrs`**, as on GCP: who will connect, pre-filling each new cluster.

Outputs feed the platform step and the README's commands, as on GCP. The image repository is an
ECR repository the user creates once by hand, as the Artifact Registry one is on GCP.

### `terraform/aws/platform`

The same releases at the same pinned versions as GCP: kube-prometheus-stack (no login, the
Redpanda dashboard, the `cluster` label), cert-manager, csi-driver-lvm with the striped XFS
storage class, the Redpanda Operator, and the control plane chart. Differences:

- **Device pattern** for csi-driver-lvm: the instance-store disks by their `/dev/disk/by-id`
  names, so the boot disk is never matched. The exact pattern is the first thing to settle on a
  real node (see "To test").
- **The pod's identity**: no service account annotation; Pod Identity needs none. The chart's
  GCP annotation becomes conditional.
- **Reaching the UI**: with `ui_allowed_cidrs` or `ui_allow_my_ip`, the UI and Grafana each get a
  load balancer limited to those ranges, as on GCP, but each has its own DNS name and there are no
  reserved addresses. `ui_url` and `grafana_url` are read from the Services after they exist.
  With no ranges, both stay inside the cluster and are reached by port-forward.
- **Console**: each cluster's Console gets its own load balancer and DNS name on port 80, limited
  to the same ranges. (On GCP it is a port on the UI's address; AWS cannot share an address.)
  The cluster page already takes Console's address from the backend, so only the backend changes.
- The two platform trees repeat the release definitions. A test compares the pinned versions and
  the Grafana and Prometheus settings across the two so they cannot drift. Folding them into one
  shared module would change resource addresses in the owner's live GCP state; not now.

The legacy load balancer path (Classic Load Balancer, no extra controller) is used because it
needs nothing installed. If it proves unusable on EKS 1.35, the fallback is the AWS Load Balancer
Controller 3.7.1 with an internet-facing NLB.

### `terraform/aws/cluster`

Run by the control plane, one state object per cluster in S3. Terraform in the image stays at
1.7.4: moving to a release with `use_lockfile` would rewrite the live GCP clusters' state in a
format the older image cannot read back, which goal 6 rules out for now. So the S3 state has no
lock. The engine already runs one operation at a time per cluster and there is one control plane
pod, which is what the lock would guard. Upgrading Terraform is a separate, later change. In
order:

1. **Capacity reservation**: `cm-<name>-brokers`, targeted, the type, the zone, `broker_count`
   instances, no end date. A zone without capacity fails here and nothing else is created.
2. **Security group** `cm-<name>` and its rules: Kafka NodePort and 9644 from `client_cidrs`
   (none if the list is empty), everything from the host cluster's own security group, so
   brokers, system pods and the control plane reach each other.
3. **Launch template**: the pinned AL2023 EKS AMI for the type's architecture; the shared instance
   profile; the cluster's and the host's security groups; the reservation by ID; IMDSv2; a
   `NodeConfig` that joins `cm-host` with the label and taint `cluster-manager/cluster=<name>`
   the GCP pools use. The instance-store disks are left raw.
4. **Auto Scaling group** `cm-<name>`: the zone's private subnet, desired = max =
   `broker_count`, minimum 0 (so one instance can be terminated with the decrement), new
   instances protected from scale-in, and the processes that replace unhealthy instances and
   rebalance zones suspended (the equivalent of `auto_repair = false`). Launching stays on, so
   bring-up and add-brokers need no toggling. The exact process names are checked at build time.

Adding brokers raises the reservation and then the group, in place. Removing one follows the GCP
order: drain (or not), lower the replica count, delete the claim and volume, terminate that
node's instance with the decrement, then apply with the smaller count, which shrinks the
reservation and finds the group already at size. The instance ID comes from the node's
`spec.providerID`.

### What changes in the UI

- The form's machine section, per cloud, as above. The region and zone badges are unchanged.
- The **Machine families** page (AWS only for now), linked from the header.
- Wording that names GCP things ("local SSD", "node pool", "reservation") follows the cloud.
- Console's link is whatever the backend returns.

### Makefile and scripts

- `CLOUD=aws` chooses the trees. `make deploy` logs in to ECR when the repository is one.
- `scripts/uninstall.sh` gets an AWS branch with the same rule: refuse while any `cm-*` Auto
  Scaling group or `cm-*-brokers` capacity reservation exists; then destroy the platform, empty
  the bucket including old versions, destroy the install.
- The README gains an AWS column or section for install, kubeconfig and teardown.

## Order of work

Each step ends with something that works and is tested offline; the owner applies and tries the
ones that touch AWS.

1. **The seam**, with GCP behind it and no change in behaviour. All existing tests pass.
2. **Machines and families**: the AWS catalogue against a stand-in EC2, the families page, the
   AWS form, in `make local CLOUD=aws`.
3. **Install and platform on AWS**: validate and plan offline. The owner applies; the UI comes up.
4. **Bring up, bring down, delete** on AWS. The owner tries `i4i` first (x86_64, the smaller
   change), then `m7gd`.
5. **Add and remove brokers** on AWS.
6. **README, uninstall**, and the verification list below worked through with the owner.

## To test on a real account (cannot be settled from documents)

1. The `/dev/disk/by-id` pattern that matches each instance-store disk exactly once. Settled for
   `m7gd.2xlarge` (see "Storage driver"); `i4i` and multi-disk types are still to check. The same
   nodes report the disk as 474,000,000,000 bytes, so EC2's GB are decimal, as the design assumed.
2. A reservation refused for capacity fails in seconds with `InsufficientInstanceCapacity`, and
   leaves nothing behind.
3. A node joins with the label and the taint from `NodeConfig`.
4. Terraform 1.7.4 in the pod gets credentials from Pod Identity, for the provider and the S3
   backend.
5. A Classic Load Balancer from the legacy path honours the allowed ranges on EKS 1.35.
6. Terminating one instance with the decrement leaves the group and Terraform agreeing.
7. Redpanda's tuners and the operator behave on arm64 (`m7gd`).
8. Brokers in a cluster reach each other and the control plane reaches their admin port.

## Left to the builder

- File and function names inside the backend seam, and how the stand-ins are split.
- The exact IAM policy statements, as tight as the provider's needs allow.
- The root volume's size and type for broker nodes.
- How the families page looks, within the existing UI's style.
- How the two platform trees are compared by the test.
