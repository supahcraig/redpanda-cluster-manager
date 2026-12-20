# Redpanda cluster manager

A web UI and control plane for self-managed Redpanda test clusters on GCP or AWS.

You describe a cluster (machine size, broker count, local NVMe disks per broker, one zone or three, Redpanda version, client ranges, cluster properties), bring it up next to others, see where it runs and how it is configured, and bring it down again. There are no predefined shapes.

Brokers can be added to a running cluster and removed from it. Changing a running cluster's configuration is not built yet. The design is in `docs/design.md`.

**What has run for real.** On GCP (2026-12-09 and 10): the install into an OMB VPC, bringing clusters up, an OMB benchmark against one with its metrics scraped, and Console. On AWS (2026-12-12 to 18): the install into an OMB VPC, the platform and UI, and a cluster brought up and down. Everything else has only run against stand-ins for Terraform and Kubernetes, adding and removing brokers included, and so has everything since 0.1.9 (zones as a list, rack awareness, three-zone clusters, failing a broker on purpose). See [Not yet verified](#not-yet-verified-on-a-real-cluster).

## Contents

- [What it does](#what-it-does)
- [How it fits together](#how-it-fits-together)
- [Using it with OMB](#using-it-with-omb)
- [Try it without a cloud](#try-it-without-a-cloud)
- [Bring it up](#bring-it-up)
- [Use it](#use-it)
- [Tear it down](#tear-it-down)
- [On AWS](#on-aws)
- [Upgrade notes](#upgrade-notes)
- [Limits of this version](#limits-of-this-version)
- [Not yet verified on a real cluster](#not-yet-verified-on-a-real-cluster)
- [End-to-end checklist](#end-to-end-checklist)
- [Development](#development)

## What it does

- **One host Kubernetes cluster per install** (GKE on GCP, EKS on AWS), in one region of one project or account. The control plane runs in it. Another region, project, account or cloud is another install.
- **Each Redpanda cluster is a group of broker machines and a namespace of that host cluster.** The machines are a node pool on GCP and an Auto Scaling group per zone on AWS. They are labelled and tainted for that cluster alone, its namespace is `cm-<name>`, and it has its own Kafka NodePort. No cluster gets a Kubernetes cluster of its own, so a bring-up takes minutes, not the half hour a new GKE or EKS cluster takes.
- **Machines come from Terraform, Redpanda from the operator.** For each cluster the control plane runs a small Terraform module (a capacity reservation per zone, the broker machines, a client firewall rule or security group), then writes a Redpanda resource that the Redpanda Operator carries out.
- **A cluster is in exactly one zone, or exactly three.** Never two. Across three zones the brokers are always spread evenly: the broker count is a multiple of 3, at creation and after every change. The three are any three of the install's zones, ticked on the form; there is no "any three zones". An install lists every zone of its region, so a cluster can be put next to (or deliberately away from) whatever will load it.
- **Each broker's rack is its machine's zone.** Rack awareness is always on and set from the node's `topology.kubernetes.io/zone` label, with nothing to configure. In a one-zone cluster every broker has the same rack; in a three-zone cluster Redpanda places each partition's replicas in different zones. The broker table shows it as "Zone (rack)".
- **Capacity is reserved first, in every zone, before any machine.** If a zone cannot supply the machines, the bring-up fails within seconds. "Any zone" tries each configured zone in turn. A three-zone cluster takes all three zones or none: it never falls back to other zones or fewer.
- **A failed bring-up leaves nothing behind and nothing billing.** If reserving or creating the machines fails for any reason, everything that attempt made is released and the release is confirmed before the operation fails. If the release itself fails, the error says exactly what may still exist and be billing; Retry finishes the release (then tries again), and Bring down removes it too. A failure after the machines exist (nodes or brokers not becoming ready) keeps them: the page says what is held, a reservation bills from the moment it is created, Retry continues from the failed step, and Bring down releases everything.
- **A run that is cut off is repaired on the next one.** On shutdown the control plane lets Terraform finish the resource in hand. If the pod is killed outright, the next operation on that cluster releases the stale state lock and adopts any `cm-<name>` resource that was created but not recorded.

What every cluster shares: the Kubernetes version, the operator version, the storage driver and the monitoring stack. Everything else is per cluster.

### What bills

| When | What exists |
|---|---|
| After the install | The host cluster's control plane, two system nodes (`n2-standard-4` on GCP, `m7i.xlarge` on AWS), a NAT, a small state bucket. On AWS also a load balancer each for the UI and Grafana if they are exposed |
| While a cluster is up or failed part-way | Its reservation and broker machines (with their local NVMe disks). On AWS also its Console's load balancer, if exposed |
| After Bring down | Nothing for that cluster; only its definition is kept |

## How it fits together

What an install is, and what each Redpanda cluster adds to it. The laptop runs two Terraform steps once; after that, the control plane runs one small Terraform module per cluster from inside the host cluster.

<p align="center"><img src="docs/images/architecture.svg" alt="An install: the laptop runs the install and platform steps once; the host cluster runs the control plane, the Redpanda Operator and shared services; each Redpanda cluster adds its own broker machines, namespace, a capacity reservation per zone and a state object." width="100%"></p>

What **Bring up** does, step by step. Capacity is asked for first, in every zone of the cluster before any machine, so a zone that has none refuses within seconds and whatever was reserved is released.

<p align="center"><img src="docs/images/bring-up.svg" alt="Bring up in six steps: reserve capacity, create machines, wait for nodes, apply the Redpanda resource, brokers start and set their rack to their zone, start Console. A zone with no capacity refuses in seconds and what was reserved is released; any zone tries the next, and a three-zone cluster takes all three zones or none." width="100%"></p>

Who connects to what, once a cluster is up:

<p align="center"><img src="docs/images/connections.svg" alt="Kafka clients reach brokers at node IP and the cluster NodePort; Prometheus scrapes pod IP port 9644; you reach the control plane through a load balancer or port-forward; another tool through a private load balancer; the control plane uses the admin API and rpk." width="100%"></p>

## Using it with OMB

The cluster manager builds clusters; an OMB rig (`omb-k8s`) can benchmark them. OMB is optional, and its own README explains how a benchmark is run. What matters on this side:

- **Same VPC: OMB first.** To share OMB's VPC, the VPC must exist before this is installed: set `vpc_id` on GCP, or `VPC=` on AWS. Put OMB's node and pod ranges in `reserved_cidrs` and `default_client_cidrs` (on AWS the setup does the equivalent). Moving an install to another VPC means reinstalling.
- **Client ranges decide who connects.** Each cluster's client ranges are pre-filled from `default_client_cidrs`, and they are what its firewall rule or security group admits. Sharing a VPC is not enough on its own.
- **What OMB needs is on the cluster's page**, under Connection: the seed brokers (plaintext, no SASL) and the metrics scrape targets (broker pod IPs, which change at each bring-up). Or let OMB read them itself, as an API caller (below).
- **Read `zones`, not `zone`.** Each cluster in `GET /api/clusters`, and `GET /api/clusters/{id}/connection`, has `zones`: the zones the cluster's machines are in, empty while it holds none. `zone` is kept for callers that read it: the zone of a one-zone cluster, and `null` for a three-zone one.
- **Remove this install before OMB.** OMB cannot delete its VPC while this install's subnets and NAT are in it.

### Letting another tool call the API

The API is normally reachable only through the UI's public load balancer, which admits your own address. A tool running inside the network, such as OMB, cannot use that. To let it in, open **Settings** and go to **API callers**:

1. **Check both tools are on the same network.** "This install's network" shows the cloud, region and VPC ID (and the project, on GCP), each with a copy button. Compare them with what the other tool shows.
2. **Add a caller: one per tool, with every range it calls from.** "Who is calling" is a label for you, such as "OMB benchmark tool"; it does not affect access. Under "Ranges", type each range and press Enter, a comma or a space, or paste a list: each becomes a chip, and a range that cannot be used is refused there with the reason. OMB on AWS, for example, calls from two private subnets: give both to one caller. The install's default client ranges are offered as suggestions that add a chip. On AWS those are the whole VPC range, which is usually wider than a caller needs, so prefer the caller's own subnet ranges.

   To add a range to a caller later, type its name in "Who is calling": the button becomes "Add to" that caller. Each range in the list has a × that removes just it; removing a caller's last range removes the caller. Remove takes out the caller and all its ranges, after listing every range that will lose access. A range belongs to one caller only.
3. **Copy the private address** once it appears (a minute or two after the first caller is added) and paste it into the other tool. **It can take a few more minutes to start working.** On AWS the address is a name, and it is not found for the first few minutes, so the other tool's test fails at first even though everything is right. Wait two or three minutes and test again.

What this does: while there is at least one caller, the app keeps one internal load balancer in front of its own API, admitting exactly the callers' ranges. With no callers it does not exist. The public address, its allowlist and each cluster's Console are not changed.

- **A caller gets the whole API.** The API has no login, so a caller can do everything the UI can: read every cluster, bring clusters up and down, delete them, add and remove brokers, and run rpk. A caller range should be only as wide as it needs to be. A `/0` is refused.
- **The range must be able to route here**: the same VPC, or a peered one. On GCP the address is regional, so a caller in another region of the same VPC cannot reach it.
- **"Not applied yet"** means the list and the load balancer disagree, because Kubernetes refused a change. The page shows which ranges the address still admits. This matters most after a remove: until it is applied, the removed range can still call the API. It is tried again with the next change, and when the control plane restarts.
- **Uninstall removes it.** `make uninstall` deletes this load balancer before it removes the platform, and stops there if it cannot.
- The callers and the address are also at `GET /api/callers`: each caller as its name and its list of ranges.

## Try it without a cloud

```sh
python3.11 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt
(cd frontend && npm ci)
make local        # http://127.0.0.1:8650, or: make local PORT=9001
```

You need Python 3.11 and Node.js with npm. This runs the real UI and backend against stand-ins for Terraform and Kubernetes. Bring-ups take a few seconds and always succeed. Nothing in any cloud or cluster is touched. `make local CLOUD=aws` shows the AWS forms.

## Bring it up

This section is the GCP install; [On AWS](#on-aws) has the AWS one, which works out its own settings. You need: `gcloud` logged in to the project, Terraform 1.7 or later, Helm, and `kubectl` (for the port-forward and for checking on things). Docker is not needed.

### 1. The image

There is nothing to do. The control plane runs as a container in the host cluster, and its image is the one GitHub builds and publishes for this repository: `ghcr.io/supahcraig/redpanda-cluster-manager`, at the version in the `VERSION` file at the top of the repo. It is public, so the cluster's nodes pull it with no login, on either cloud. `make deploy` checks that the version is published before it changes anything.

Create the platform's settings file; it can stay as it is:

```sh
cp terraform/platform/terraform.tfvars.example terraform/platform/terraform.tfvars
```

To run an image you built yourself instead, see [Deploy a change](#deploy-a-change).

Steps 2 and 3 are two separate Terraform runs: the first builds the host cluster in Google Cloud, the second installs software into it. Once both `terraform.tfvars` files are written, `make install` runs steps 2 and 3 in order, asking before each apply.

### 2. Create the host cluster

Copy the example and fill it in. `terraform.tfvars` is ignored by git, so your project ID stays out of the repo.

```sh
cp terraform/install/terraform.tfvars.example terraform/install/terraform.tfvars
```

| Setting | What to put |
|---|---|
| `project_id`, `region` | The project and the one region this install manages |
| `zone` | Zone of the host cluster's control plane and system nodes |
| `zones` | One to three zones a Redpanda cluster may go in; "any zone" tries them in this order. With three, a cluster can be spread over all three |
| `create_vpc = true` | A VPC of its own. Or remove it and set the three below |
| `vpc_id` | An existing VPC, for example the OMB rig's |
| `reserved_cidrs` | Ranges already used in that VPC, which the new ranges must avoid |
| `default_client_cidrs` | Who will connect (for OMB, its node and pod ranges); pre-fills each new cluster's client ranges |
| `subnet_cidr`, `pods_cidr`, `services_cidr` | Optional. The ranges the install builds into; set them to place it in specific ranges |

Left unset, the ranges are `10.3.0.0/16` (nodes), `10.76.0.0/16` (pods) and `10.77.0.0/20` (services). The plan stops if they overlap each other or anything in `reserved_cidrs`.

```sh
terraform -chdir=terraform/install init
terraform -chdir=terraform/install apply
```

This creates a subnet, router and NAT, the host cluster (`cm-host`) with a two-node system pool, a state bucket and two service accounts. In an existing VPC it changes nothing that is already there.

### 3. Install the platform and the control plane

```sh
make deploy
```

This checks that the image for the version in `VERSION` is published, and applies the platform step with it. The apply shows its plan and asks before changing anything. It installs kube-prometheus-stack, cert-manager, `csi-driver-lvm` with the striped XFS storage class, the Redpanda Operator (cluster scope) and the control plane.

### Deploy a change

A release is a new number in `VERSION`, merged to `main`. GitHub then builds that version and publishes it (Actions: "Build and publish the control plane image", a few minutes). After that:

```sh
make deploy
```

It checks the version is published and applies the platform step with it. A version that is already published is never replaced, so merging without changing `VERSION` publishes nothing new to install.

**Which version is running** is at the foot of the UI's left-hand menu, and in `GET /api/meta` under `build`. Hover over it for the full commit and when it was built. It reads:

- `v0.1.10 · 689fbf7`: the release 0.1.10, built from commit `689fbf7`.
- `v0.1.10+689fbf7`: commit `689fbf7`, pushed to `main` after 0.1.10 was released. Only an image tagged with that commit ID has it.
- `v0.1.10+689fbf7.local` (`.dirty` with uncommitted changes): an image you built yourself with `make image` or `make deploy`.
- `dev build`: anything else, such as `make local` or a plain `docker build`.

**To try a change before merging it**, build it yourself. Set `image_repository` in the platform's `terraform.tfvars` to a registry the cluster's nodes can pull from (Artifact Registry in the same project, or ECR in the same account), and `make deploy` builds the image with Docker, pushes it there and applies. `make image` and `make push` do the build and the push alone. Remove the setting to go back to the published image.

### 4. Open the UI

There are two ways. Neither adds a login: the UI has none.

**A URL you can hand to someone.** The UI and Grafana each get a load balancer with a reserved address, reachable only from the addresses you allow. In `terraform/platform/terraform.tfvars`, set:

```hcl
ui_allow_my_ip   = true                # the address you run the apply from
ui_allowed_cidrs = ["203.0.113.7/32"]  # anyone else who should reach it
```

Apply the platform step again (`terraform -chdir=terraform/platform apply`, or `make deploy`). It prints `ui_url` and `grafana_url`; `terraform -chdir=terraform/platform output` shows them again.

- Whoever can reach the URL can create and delete machines. Allow single addresses (`/32`), not office or VPN ranges you do not control. A `/0` is refused.
- If your own address changes you are locked out until you apply again from the new one.
- The traffic is plain HTTP.
- Grafana has no login either: whoever can reach its URL is an admin in it.

**A port-forward, with nothing exposed.** This is the default. The first number is the port on your machine, and any free one will do.

```sh
$(terraform -chdir=terraform/install output -raw kubeconfig_command)
kubectl --context "$(terraform -chdir=terraform/install output -raw kube_context)" \
  -n cluster-manager port-forward svc/cluster-manager 8650:80
```

Then open http://localhost:8650. Grafana is reached the same way: `-n monitoring port-forward svc/kube-prometheus-stack-grafana 3000:80`. The tunnel lasts while the command runs and has to be restarted after the laptop sleeps or the control plane is updated.

## Use it

| Action | What it does |
|---|---|
| **New cluster** | Saves a definition. Nothing is created and nothing bills. |
| **Bring up** | Reserves the machines in every zone of the cluster, creates them and the client firewall rule (on AWS, security group), creates the namespace, applies the Redpanda resource and waits for the brokers. If reserving or creating the machines fails, what it made is released. |
| **Retry** | After a failure, continues from the step that failed. |
| **Bring down** | Deletes the Redpanda resource and its volumes, then the machines, reservation and client rule. All data is lost. The definition is kept, so it can be brought up again. |
| **Delete** | Brings the cluster down if it was ever built, then removes its namespace and definition. |
| **Add brokers** | On a running cluster: reserves and adds the machines, then raises the broker count. Three at a time on a three-zone cluster, one in each zone. |
| **Remove a broker** | On a running cluster: removes the highest-numbered broker and deletes its machine. Three at a time on a three-zone cluster, one from each zone. |
| **Fail** (on a broker's row) | Stops that broker and keeps it down, for failure testing. Nothing is released. **Restore brokers** brings it back with its data. |

### Adding and removing brokers

Both are in the **Brokers** card of a running cluster's page. The cluster stays up throughout. If either fails, the cluster is left running, the page says what happened, and **Retry** continues from the step that failed.

**Add brokers.** Type how many and press **Add brokers**. The extra machines are reserved in the cluster's own zones and bill from the moment they are secured. If a zone has none, the operation fails within seconds and nothing is changed: on a three-zone cluster, the zones that did grow their reservations are put back to the size they had. Redpanda then spreads existing data onto the new brokers by itself.

**Remove a broker.** One at a time, and always the highest-numbered (`redpanda-2` before `redpanda-1`): that is the one Kubernetes removes, and it cannot be chosen. The steps:

1. **Drain.** Redpanda moves the broker's data to the others. This works at replication factor 1 too, as long as the others have room. The page shows how many partition replicas are left.
2. **Stop.** The broker count is lowered by one. The operator stops that broker and restarts the others in turn.
3. **Clean up.** Its volume and its one machine are deleted, and the reservation shrinks by one, which is when its billing stops.

A drain that moves nothing for 15 minutes is reported as stuck. Nothing has been removed at that point and the broker is still running. The usual causes are no room on the other brokers, or a topic whose replication factor is higher than the number of brokers that would be left.

**Remove without draining** is a checkbox beside the button, off by default. With it ticked the drain is skipped: the broker is stopped at once, and partitions that existed only on it (any topic at replication factor 1) are recreated empty. Use it when the data does not matter, or to finish a removal whose drain is stuck. It needs three or more brokers: with two, the one left could not complete the removal, so there the drain is required.

The last broker cannot be removed; **Bring down** does that.

**On a three-zone cluster** brokers are added three at a time, one in each zone, and removed three at a time, one from each, so the spread stays even. Removal takes the three highest-numbered brokers, drains them together, and deletes each one's machine in its own zone. It is refused, with nothing changed, if those three are not one in each zone: the pods are placed by Kubernetes, and a cluster's first brokers are usually, but not always, numbered round the zones (brokers added later always are). It is always drained: with one replica of each partition in each zone, a partition can have all its replicas on the three that go. One broker per zone is the smallest a three-zone cluster can be.

**Traffic between zones is billed per gigabyte**, and replication multiplies it: each message produced is copied to brokers in the other zones, and consumers may read across zones too. Under load a three-zone cluster costs more than its machines.

### Failing a broker on purpose

To see how clients and the cluster behave when a broker is lost, press **Fail** on that broker's row. Its machine is cordoned and its pod deleted. Kubernetes makes the pod again, but the pod's volume is on that machine's local disks, so it waits, not running, until the machine is uncordoned. Nothing is released and nothing about the cluster's definition changes: the machine, its reservation, the broker's data and the even spread all stay. Several brokers can be failed, one after another (on a three-zone cluster, all of a zone's brokers fail that zone). **Restore brokers** uncordons them and waits until every broker is ready again. Brokers cannot be added or removed while any is failed.

### rpk from the page

A running cluster's page has an **rpk** card: a command line that runs `rpk` inside one of the cluster's brokers, where it is already connected. Nothing needs installing or configuring on your machine. Type what follows `rpk` (for example `topic create orders -p 3`); there are one-click buttons for common commands, and the up arrow recalls earlier ones. Each command is cut off after 30 seconds, so commands that wait for input or run until interrupted cannot finish there.

### Redpanda Console

Every cluster gets its own Redpanda Console at bring-up, and the page links to it (**Console ↗** at the top, and under Connection); it opens in a new tab.

- **With the UI on a load balancer** (`ui_allowed_cidrs` or `ui_allow_my_ip`), each Console is on its own port of the UI's address, starting at 9000 (`http://<ui address>:9000`, `:9001`, …), open to the same allowed addresses. The link appears a minute or two after bring-up, once the load balancer has its address.
- **Without**, Console stays inside the cluster and the page shows the port-forward command for it.
- Console has no login of its own.

The cluster's page shows its region and zones, each broker's zone (which is also its rack), the storage layout, the connection values, the Redpanda resource in use, and the log of every operation.

To change anything else about a cluster (machine size, disks, version, properties): bring it down, edit the definition, bring it up.

## Tear it down

This is the GCP teardown; [Remove it](#remove-it) under On AWS has the AWS one. Delete every cluster in the UI and wait for each delete to finish. Then:

```sh
make uninstall
```

This checks that no Redpanda cluster still has a node pool or a reservation and stops if one does, since broker machines are not known to the Terraform on your laptop. It then removes the platform, empties the state bucket and removes the host cluster. Each destroy shows its plan and asks first. If the VPC was OMB's, OMB can be torn down afterwards, not before.

The same thing by hand, in order:

1. **Delete every cluster in the UI**, and wait for each delete to finish.
2. **Confirm nothing of theirs is left.** Each of these should show nothing starting with `cm-` except the host's own (`cm-host...`):

   ```sh
   gcloud compute reservations list
   gcloud container node-pools list --cluster cm-host --zone <host zone>
   gcloud compute firewall-rules list
   ```

3. **Remove the platform and control plane:**

   ```sh
   terraform -chdir=terraform/platform destroy
   ```

4. **Empty the state bucket.** Each deleted cluster leaves an empty state object behind and the bucket keeps old versions, so the next step is expected to refuse to delete it until it is emptied. Do this only after step 2 is clean: these objects are the only record of what each cluster created.

   ```sh
   gcloud storage rm --recursive --all-versions "gs://$(terraform -chdir=terraform/install output -raw state_bucket)/**"
   ```

5. **Remove the host cluster and network pieces:**

   ```sh
   terraform -chdir=terraform/install destroy
   ```

   A VPC that this install created is deleted here. An existing VPC is left as it was found.

6. If the VPC was OMB's, OMB can now be torn down.

If you built an image of your own into a registry, it and its repository stay; delete them there if you no longer want them.

## On AWS

The same tool, installed into an AWS account instead of a GCP project. Everything above applies except where this section says otherwise. Every command takes `CLOUD=aws`; without it, `make` works on the GCP install.

**What has run on a real account** (2026-12-12 to 18): the install into an OMB VPC, the platform and the UI, the storage driver's disk matching on `m7gd.2xlarge` nodes, and a cluster brought up and down. Adding and removing brokers, `i4i`, and machines with more than one disk have not. [docs/aws-design.md](docs/aws-design.md) lists what a real account still has to settle.

### What is different

| | GCP | AWS |
|---|---|---|
| Host cluster | GKE `cm-host` | EKS `cm-host`, Kubernetes 1.35 |
| A cluster's machines | One node pool over the cluster's zones, and a reservation in each zone (all of one name) | In each zone: a capacity reservation, a launch template naming it, and an Auto Scaling group that can only launch into it (`cm-<name>-<zone>`) |
| Machine types | `n2d-standard-N`, with a disk count you choose | Any size of the families on the **Machine families** page; the type decides the disks |
| Who can connect | A firewall rule | A security group rule |
| UI, Grafana, Console addresses | Reserved IPs; Console is a port on the UI's address | Each has its own load balancer and DNS name |
| State | A GCS bucket | An S3 bucket |

### Machine families

The cluster form offers the EC2 families on the **Machine families** page, which starts with `m7gd` and `i4i`. Add a family by its name (the part of an instance type before the dot). Sizes, memory, disks and architecture are read from EC2, so nothing else is typed in. Only sizes with local NVMe disks are offered, and bare-metal sizes are left out. Removing a family does not affect clusters already defined with it.

Redpanda is given the machine's vCPUs less 2, and 75% of its memory; both can be overridden per cluster. `m7gd` is arm64 and `i4i` is x86_64; the right node image is chosen for you.

### Install

You need: the `aws` CLI logged in to the account, Terraform 1.7 or later, and Helm. Then one command, with nothing to fill in first:

```sh
make install CLOUD=aws                              # in a VPC of its own
make install CLOUD=aws VPC=vpc-0123456789abcdef0    # inside an existing VPC, for example an OMB rig's
```

Before anything is built it works out the install's settings, prints them, and writes them to `terraform/aws/install/terraform.tfvars` and `terraform/aws/platform/terraform.tfvars` (which git ignores):

| Setting | How it is chosen |
|---|---|
| Region | The region the VPC is in. With no VPC, the AWS CLI's default, or `REGION=<region>` on the command line |
| Zones | Every zone of the region (Local and Wavelength Zones aside); the zones an existing VPC already uses come first, which is the order "any zone" tries them in |
| Host zones | Two of those, for the host's own EKS control plane and system nodes: the first two that offer its node type (`m7i.xlarge`), preferring zones the VPC already uses |
| Address block | In an existing VPC, the first free /18 (or /19) that overlaps none of its subnets. In its own VPC, `10.3.0.0/16` |
| Client ranges | An existing VPC's own range, so machines in it (an OMB rig's) can reach each new cluster |
| Image | The one GitHub publishes for this repository; nothing is built or pushed |
| Who can open the UI | Only the public address the install is run from. The UI has no login |

Then two applies, each showing its plan and asking first: the network, the EKS cluster, the state bucket and the roles; then the platform and the control plane. It ends by printing `ui_url` and `grafana_url`. A load balancer's name can take a minute to appear; if the output says so, run `make deploy CLOUD=aws` again.

In an existing VPC the install adds its own subnets (a private and a small public one per zone), route tables and one NAT gateway, and uses the VPC's internet gateway. It changes nothing that is already there.

**Zones can be changed later without a rebuild.** Each zone's subnets sit at a place in the address block fixed by the zone's letter (`a` first, up to `g`), not by its position in `zones`, so adding a zone, removing one no cluster uses, or reordering them never moves another zone's subnets. The EKS control plane, the system nodes and the NAT gateway use only `host_zones`, so they are untouched too. `host_zones` is the one zone setting to leave alone once installed: changing it can replace the host cluster. Subnets cost nothing; the one NAT gateway is shared by every zone.

**To change a setting**, edit the file it was written to and run `make install CLOUD=aws` again: settings that exist are never overwritten. Delete a file to have it worked out afresh. `terraform.tfvars.example` beside each one lists every setting. `make setup CLOUD=aws` does only this first step, if you want to read the settings before anything is built.

For kubectl: `$(terraform -chdir=terraform/aws/install output -raw kubeconfig_command)`.

A later release is `make deploy CLOUD=aws`, as on GCP.

### Remove it

Delete every cluster in the UI and wait for each to finish. Then, before tearing down an OMB rig whose VPC this is in:

```sh
make uninstall CLOUD=aws
```

It refuses while any cluster still has an Auto Scaling group or a capacity reservation, removes the API callers' private load balancer if there is one, removes the platform, stops if a load balancer of the cluster is still being deleted (run it again a minute later), empties the state bucket and removes the host cluster and the network pieces it added. Between removing the host's nodes and removing its subnets it also deletes any network interface the EKS network plugin left behind for those nodes, which would otherwise keep a subnet from being deleted. If the VPC was OMB's, OMB can be torn down afterwards, not before.

The same thing by hand, in order. `REGION` is the install's region (`terraform -chdir=terraform/aws/install output -raw region`).

1. **Delete every cluster in the UI**, and wait for each delete to finish.
2. **Confirm nothing of theirs is left.** Each of these should print nothing. A cluster's group is `cm-<name>-<zone>`; its reservation is tagged `cm-<name>-<zone>-brokers`.

   ```sh
   aws autoscaling describe-auto-scaling-groups --region "$REGION" --output text \
     --query "AutoScalingGroups[?starts_with(AutoScalingGroupName, 'cm-')].AutoScalingGroupName"
   aws ec2 describe-capacity-reservations --region "$REGION" --output text \
     --filters Name=state,Values=active,pending 'Name=tag:Name,Values=cm-*-brokers' \
     --query 'CapacityReservations[].CapacityReservationId'
   ```

   A reservation bills until it is cancelled. One left by a cluster whose delete failed can be cancelled with `aws ec2 cancel-capacity-reservation --capacity-reservation-id <id>` once its group is gone.
3. **Remove the API callers' private load balancer**, if any callers were added: delete them on the Settings page first, and wait until it shows no address.
4. **Remove the platform and control plane:** `terraform -chdir=terraform/aws/platform destroy`.
5. **Wait for the load balancers to go.** Kubernetes made the UI's, Grafana's and each Console's; they take a minute or two after the platform. Until they have, the subnets cannot be deleted:

   ```sh
   aws resourcegroupstaggingapi get-resources --region "$REGION" --resource-type-filters elasticloadbalancing \
     --tag-filters Key=kubernetes.io/cluster/cm-host --query 'ResourceTagMappingList[].ResourceARN' --output text
   ```

6. **Empty the state bucket**, old versions included. The bucket is versioned, so `aws s3 rm` alone leaves it undeletable; `scripts/uninstall-aws.sh` shows the loop over `list-object-versions` and `delete-objects`, or empty it in the S3 console. Do this only after step 2 is clean.
7. **Remove the host cluster and network pieces:** `terraform -chdir=terraform/aws/install destroy`. It cleans up the network interfaces EKS leaves behind. A VPC this install created is deleted; an existing VPC keeps everything it had.
8. If the VPC was OMB's, OMB can now be torn down.

## Upgrade notes

- **Past 0.1.10: delete every cluster before upgrading.** A cluster now records the list of zones it holds in place of one zone, and nothing is carried over: a cluster made by 0.1.10 would lose the zone its machines are in.
- **0.1.15: a caller has a list of ranges.** Nothing to do: each caller made before it becomes a caller with its one range, and the load balancer admits the same ranges as before. To tidy up, add the ranges of callers that are the same tool to one of them, then remove the others.
- **0.1.12: an install lists every zone, and a three-zone cluster uses any three of them.** The zone cap of 0.1.11 is gone.
  - **AWS: rebuild the install once.** Its subnets are now placed by zone letter, not list position, which moves some of an existing install's subnets. (`make uninstall` works with the old settings file as it is: unset, `host_zones` is the first two zones.) Delete every cluster, `make uninstall CLOUD=aws`, delete `terraform/aws/install/terraform.tfvars` so every zone and the host zones are worked out afresh, then `make install CLOUD=aws VPC=<the same VPC>`. Do not apply the new install over the old one: a zone's new subnet can need the block another zone's old subnet still holds.
  - **GCP: add zones to `zones` at will** and apply; nothing is rebuilt.
- **The control plane may now cordon nodes and delete pods**, for failing a broker on purpose. Applying the platform step (`make deploy`) grants it; it cordons only a cluster's own machines, checked by label first.
- **0.1.10 and later show their own version** at the foot of the UI's menu. 0.1.9 and earlier show none.
- **Past 0.1.9: delete every cluster before upgrading**, on either cloud. A cluster's Terraform now takes a list of zones, with a reservation (and on AWS a launch template and Auto Scaling group) per zone, so a cluster made by 0.1.9 or earlier cannot be carried over.

## Limits of this version

- GCP or AWS, one per install. On GCP `n2d-standard` machines only; on AWS the families on the Machine families page. Local NVMe only, striped into one XFS volume per broker.
- One zone or three per cluster, never two; with three, an equal number of brokers in each.
- On AWS, zones whose names end in `a` to `g` (seven places in the address block); no Local or Wavelength Zones.
- Plaintext Kafka with no authentication, and no login on the UI.
- Apart from its broker count, a running cluster cannot be changed.
- A broker to remove cannot be chosen: it is always the highest-numbered (on a three-zone cluster, the three highest, and only if they are one per zone).
- One install per project (or account) and region; every cluster uses the install's credentials.

## Not yet verified on a real cluster

The first real install is where these are settled; correct this list as they are.

- **The API callers' private address.** Tested only against stand-ins for Kubernetes. Not yet seen on a real cluster: that GKE (`networking.gke.io/load-balancer-type: "Internal"`) and EKS (`service.beta.kubernetes.io/aws-load-balancer-internal: "true"`, with no AWS Load Balancer Controller installed) each give the Service a private address; that on AWS the load balancer lands in the install's private subnets (they carry the `kubernetes.io/role/internal-elb` tag it looks for); that the source ranges are enforced; that changing the ranges updates the load balancer in place; and that uninstall's removal of it, which calls the Kubernetes API directly with `curl`, is accepted on both clouds (on GCP through the cluster's DNS endpoint with a `gcloud` access token).

- **The control plane's IAM roles.** `terraform/install/iam.tf` grants `roles/container.clusterAdmin`, `roles/compute.instanceAdmin.v1` and `roles/compute.securityAdmin`, a custom role holding the reservation permissions, the use of the node service account, and object access to the state bucket. The first real bring-up (2026-12-08) was refused `compute.reservations.create`, which is why the custom role exists. Whether the rest is enough, and whether any is broader than needed, is still unconfirmed. A missing permission shows as a failed "Reserve capacity and create nodes" step with the API's 403 message; after granting it, apply `terraform/install` again and press Retry.
- **The control plane's database under load.** On the first real install a bring-up crashed with SQLite's "database is locked" and was left showing as running. The database now uses write-ahead logging and the engine waits out a busy database; this is tested against a stand-in, not yet re-run on a real install. An operation that is ever left running for no reason is cleared by restarting the control plane pod, which marks it failed so it can be retried.
- **Recovery after a hard kill**: releasing a stale state lock and adopting a half-created node pool are tested only against a stand-in for Terraform.
- **Terraform inside the pod**: authentication through Workload Identity, the provider copy in the image, and state in the bucket.
- **One operator managing several namespaces**, as Redpanda's documentation describes for cluster scope.
- **A single local SSD** (disk count 1) with the striped storage class. `redpanda-gke` only ran 2 and 4.
- **Clusters of 1 or 2 brokers.** No `default_topic_replications` is set unless you add it as a cluster property.
- **How long a node pool takes** to create when capacity is there.
- **Console.** The Console resource's fields were checked against the installed operator's schema, but none has been created yet. Putting each Console on a port of the UI's address relies on GKE letting load balancer Services share a reserved address when their ports differ, which Google's documentation describes and this has not tried. If a Console's link never appears, `kubectl -n cm-<name> describe svc console-public` says why.
- **rpk from the page.** Run for real against a running cluster from a laptop (exit codes, the 30-second cut-off); not yet run from inside the control plane pod, where it also needs the `pods/exec` permission the chart now grants.
- **The load balancers for the UI and Grafana.** Built from the OMB rig's pattern and checked only by rendering; not yet applied to a real install.
- **Adding and removing brokers.** Nothing here has run on a real cluster. What was checked without one: that the pinned Google provider resizes a reservation and a node pool in place (a plan against a made-up state, in `terraform/cluster/tests/validation.sh`); the admin API paths and the `rpk cluster partitions unsafe-recover` flags, against Redpanda's reference for 26.3; and `gcloud`'s description of deleting a named instance from an instance group. What is not: that the control plane pod can reach a broker's admin port (9644) on its pod address; that draining completes at replication factor 1; that a stopped broker is removed by decommission plus `unsafe-recover`; that the leftover volume claim is named `<something>-redpanda-<n>`; that `roles/compute.instanceAdmin.v1` allows `instanceGroupManagers.deleteInstances`; and that the node pool and Terraform agree afterwards. A failure in any of these shows as a failed step with the API's message, and the cluster keeps running.
- **The teardown above**, in particular that the state bucket needs emptying and that the command given empties it.
- **Zones as a list (since 0.1.9).** Every cluster module now makes its reservation, and on AWS its launch template and Auto Scaling group, once per zone. Checked by offline plans and a mocked AWS provider; not yet applied. On the first bring-up: on GCP, that the one-zone pool consumes its reservation (its in-use count reaches the broker count); on AWS, that the reservation and group are named `cm-<name>-<zone>-brokers` and `cm-<name>-<zone>` and instances land in the reservation.
- **Three-zone clusters (0.1.11).** Tested only against stand-ins for Terraform and Kubernetes, plus an offline check that every machine resource waits in Terraform's graph for the reservations of every zone. Not yet seen: a real refusal in one of three zones (that Terraform finishes the other reservations, makes nothing else, and names the zone in the error's address), the release and its confirmation, putting reservations back after a refused add, three brokers decommissioned at once, and the brokers' zones as Kubernetes actually places them.
- **Every zone in an AWS install (0.1.12).** Checked by offline plans against a mocked AWS provider (each zone's subnets where its letter puts them, whatever the order) and the setup script against a stand-in for the `aws` CLI. Not yet seen: an install built with every zone of `us-east-1`; that EKS accepts the two host zones the setup picks (EKS does not run its control plane in every zone, and the install cannot tell which ahead of time: if the apply refuses a zone, set `host_zones` to two others); that adding a zone to `zones` later plans only that zone's two subnets and their route table links; and a three-zone cluster in zones the host does not use.
- **Failing a broker on purpose.** Tested only against stand-ins. Not yet seen: that the deleted pod waits Pending on its cordoned machine rather than being placed elsewhere; that the operator does nothing about it (the chart's broker decommissioner and volume unbinder are off by default, and nothing here turns them on); and that uncordoning brings the broker back with its data.
- **Rack awareness.** Checked only by rendering the 26.3.1 chart. Not yet seen: that each broker reports its node's zone as its rack (`rpk redpanda admin brokers list`, or `rpk cluster info`), and that deleting a cluster also removes the ClusterRole and binding the chart makes for it, `redpanda-cm-<name>-rack-awareness` (`kubectl get clusterrole,clusterrolebinding | grep cm-<name>`). They are the only things a cluster has outside its namespace.

## End-to-end checklist

For the owner; nothing here is run by the tests.

1. Bring up a 3-broker `n2d-standard-8` cluster with 2 disks in a named zone. Confirm: brokers ready; the page shows the zone on the cluster and on each broker; a broker's volume is striped across 2 disks (`lvs -o lv_size,stripes,devices` in that node's `csi-driver-lvm-plugin` pod).
2. From a VM in the client ranges, connect to the seed brokers.
3. Bring up a second cluster with 1 disk and "Any zone". Confirm the two do not share nodes, each has its own port, and the second shows the zone it secured.
4. Define a cluster the zone cannot supply (for example 24 disks on many large machines in a named zone). Confirm it fails within seconds, names the zone, and leaves no `cm-<name>` node pool, reservation or firewall rule.
5. Start a bring-up and delete the control plane pod mid-build. Confirm the cluster shows as failed with "control plane restarted", and that Retry finishes it.
6. Bring both down, then delete them. Confirm the three `gcloud` lists in [Tear it down](#tear-it-down) show nothing of theirs.
7. Bring up a 3-broker cluster in three zones. Confirm: three racks reported, one per zone (`rpk cluster info`, or the broker table's "Zone (rack)"); one broker in each zone; a reservation in each zone, each with an in-use count of 1 (GCP) or one instance in each zone's reservation and group (AWS).
8. Add three brokers. Confirm two brokers in each zone, then remove three and confirm one in each again, with three machines deleted, one per zone.
9. Fail a broker and restore it. Confirm the broker table shows it not ready while its machine is cordoned, that clients carry on, and that it returns with its data.
10. Force a refusal in one of three zones (for example a machine size that zone lacks, or a quota set too low there). Confirm the bring-up fails within seconds naming that zone, and that no reservation, node pool, Auto Scaling group or firewall rule of the cluster is left in any zone.
11. On AWS, bring up a three-zone cluster in three zones that include neither host zone, and a one-zone cluster in the zone an OMB rig's workers are in. Then add a zone to `zones`, apply, and confirm the plan adds only that zone's subnets.

## Development

```sh
make test         # backend tests, chart-render check, Terraform checks, UI tests, install checks
```

`make test` needs everything [Try it without a cloud](#try-it-without-a-cloud) needs, plus Terraform 1.7 and Helm with the `redpanda` chart repository added. It touches no cloud.

- `backend/`: FastAPI. `engine.py` runs operations as recorded, repeatable steps; `operations.py` says what bring up, bring down, delete, adding and removing brokers, and failing and restoring them do; `terraform_runner.py` and `kube.py` are the only code that touches Terraform and Kubernetes, and `fakes.py` stands in for both. `render.py` builds each cluster's Redpanda resource from `templates/redpanda.yaml` and owns the fields an override cannot change.
- `backend/clouds/`: everything that differs by cloud (`gcp.py`, `aws.py`, behind `base.py`): machine types, the cluster module's variables, state backend, stockout words, adopting what a cut-off run left, deleting one machine. Nothing else in the backend names a cloud.
- `frontend/`: React (Vite). The stylesheet and layout are copied from the OMB UI.
- `terraform/cluster/` and `terraform/aws/cluster/`: the per-cluster module the control plane runs, per cloud. Their offline checks are `tests/validation.sh` in each; the AWS one runs `terraform test` against a mocked provider.
- `terraform/install/`, `terraform/platform/` and their `terraform/aws/` twins: the one-time install. The GCP trees stay at the top level so a live install's local state is not moved.
- `charts/cluster-manager/`: the control plane's Helm chart. `scripts/`: install, uninstall and their tests.
- The local SSD table is in `backend/shapes.py` and `terraform/cluster/main.tf`; change both together.
