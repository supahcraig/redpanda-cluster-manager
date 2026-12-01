# Redpanda cluster manager

A web UI and control plane for self-managed Redpanda test clusters on GCP. Define a cluster freely (machine size, broker count, local NVMe disks per broker, zone, Redpanda version), bring it up next to others, see where it is and how it is configured, and bring it down again.

It complements the OMB rig (`omb-k8s`): this builds clusters, that benchmarks them. The two know nothing about each other; the cluster page gives the addresses to paste into OMB.

The design is in `docs/design.md`. This is plan 1 of 2 (`docs/plans/foundations.md`). Adding and removing brokers and changing a running cluster's configuration are in plan 2 and are not built yet.

## How it works

- **One host GKE cluster per install**, in one region of one project. The control plane runs in it.
- **Each Redpanda cluster is a node pool and a namespace of that host cluster.** Its nodes are labelled and tainted for it alone, and it has its own Kafka NodePort.
- **Machines come from Terraform, Redpanda from the operator.** For each cluster the control plane runs a small Terraform module (a capacity reservation, the node pool, a firewall rule), then writes a Redpanda resource that the Redpanda Operator carries out.
- **Capacity is reserved first.** If a zone cannot supply the machines, the bring-up fails within seconds and nothing else is created. "Any zone" tries each zone in turn.
- **A failure never gives capacity back by itself.** The cluster's page says what is held and for how long; a reservation bills from the moment it is created.

- **A run that is cut off is repaired on the next one.** On shutdown the control plane lets Terraform finish the resource in hand. If the pod is killed outright, the next operation on that cluster releases the stale state lock and adopts any `cm-<name>` resource that was created but not recorded.

What every cluster shares: the Kubernetes version, the operator version, the storage driver and the monitoring stack. Everything else is per cluster.

## Limits of this version

- GCP only; `n2d-standard` machines only; local NVMe only (375 GB disks, striped into one XFS volume per broker).
- One zone per cluster. Brokers of one cluster cannot be spread over zones yet.
- Plaintext Kafka with no authentication, and no login on the UI.
- A running cluster cannot be changed. Bring it down, edit the definition, bring it up.

## Try it without a cloud

```sh
python3.11 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt
(cd frontend && npm ci)
make local        # http://127.0.0.1:8650, or: make local PORT=9001
```

This runs the real UI and backend against stand-ins for Terraform and Kubernetes. Bring-ups take a few seconds and always succeed. Nothing in any cloud or cluster is touched.

## Install

You need: `gcloud` logged in to the project, Terraform 1.7 or later, Helm, Docker, and a registry the project's nodes can pull from (Artifact Registry in the same project works).

### 1. Build and push the image

```sh
make image IMAGE=<registry>/cluster-manager:0.1.0
docker push <registry>/cluster-manager:0.1.0
```

### 2. Create the host cluster

Write `terraform/install/terraform.tfvars`:

```hcl
project_id = "<project>"
region     = "us-central1"
zone       = "us-central1-a"                                  # host control plane and system nodes
zones      = ["us-central1-c", "us-central1-a", "us-central1-b", "us-central1-f"]   # where clusters may go; "any zone" tries them in this order

# Either an existing VPC (for example the OMB rig's, so its workers can reach the brokers)...
vpc_id         = "projects/<project>/global/networks/<vpc>"
reserved_cidrs = ["10.1.0.0/16", "10.68.0.0/14"]              # ranges already used in that VPC
default_client_cidrs = ["10.1.0.0/16", "10.68.0.0/14"]        # who will connect: pre-fills each new cluster's client ranges
# ...or a VPC of its own:
# create_vpc = true
```

The defaults take `10.3.0.0/16` (nodes), `10.76.0.0/16` (pods) and `10.77.0.0/20` (services). The plan stops if they overlap each other or anything in `reserved_cidrs`.

```sh
terraform -chdir=terraform/install init
terraform -chdir=terraform/install apply
```

This creates a subnet, router and NAT, the host cluster with a two-node system pool, a state bucket and two service accounts. In an existing VPC it changes nothing that is already there.

### 3. Install the platform and the control plane

```sh
terraform -chdir=terraform/platform init
terraform -chdir=terraform/platform apply -var image=<registry>/cluster-manager:0.1.0
```

This installs kube-prometheus-stack, cert-manager, `csi-driver-lvm` with the striped XFS storage class, the Redpanda Operator (cluster scope) and the control plane.

### 4. Open the UI

```sh
$(terraform -chdir=terraform/install output -raw kubeconfig_command)
kubectl --context "$(terraform -chdir=terraform/install output -raw kube_context)" \
  -n cluster-manager port-forward svc/cluster-manager 8650:80
```

Then open http://localhost:8650. The first number is the port on your machine; pick any free one. Grafana is reached the same way: `-n monitoring port-forward svc/kube-prometheus-stack-grafana 3000:80`. Each cluster's metrics carry its namespace (`cm-<name>`), shown on its page.

## Using a cluster from the OMB rig

On the cluster's page, under Connection:

- **Seed brokers** go in the OMB settings and driver file. TLS off, SASL off.
- **Metrics scrape targets** go in the OMB Prometheus settings. They are broker pod IPs and change when a cluster is brought up again.

The OMB workers must be inside the cluster's **client ranges** (set in the definition, pre-filled from `default_client_cidrs`), or no firewall rule lets them in. Sharing a VPC is not enough: GCP blocks traffic between the two clusters' nodes until a rule allows it. Put the OMB workers in the cluster's zone to avoid cross-zone traffic charges; the zone is shown next to the cluster's name.

## Not yet verified on a real cluster

Everything here was built and tested against stand-ins. The first real install is where these are settled; correct this list as they are.

- **The control plane's IAM roles.** `terraform/install/iam.tf` grants `roles/container.clusterAdmin`, `roles/compute.instanceAdmin.v1` and `roles/compute.securityAdmin`, the use of the node service account, and object access to the state bucket. Whether these are enough, and whether any is broader than needed, is unconfirmed. A missing permission shows as a failed "Reserve capacity and create nodes" step with the API's 403 message.
- **Recovery after a hard kill**: releasing a stale state lock and adopting a half-created node pool are tested only against a stand-in for Terraform.
- **Terraform inside the pod**: authentication through Workload Identity, the provider copy in the image, and state in the bucket.
- **One operator managing several namespaces**, as Redpanda's documentation describes for cluster scope.
- **A single local SSD** (disk count 1) with the striped storage class. `redpanda-gke` only ran 2 and 4.
- **Clusters of 1 or 2 brokers.** No `default_topic_replications` is set unless you add it as a cluster property.
- **How long a node pool takes** to create when capacity is there.

## End-to-end checklist (for the owner; nothing here is run by the tests)

1. Bring up a 3-broker `n2d-standard-8` cluster with 2 disks in a named zone. Confirm: brokers ready; the page shows the zone on the cluster and on each broker; a broker's volume is striped across 2 disks (`lvs -o lv_size,stripes,devices` in that node's `csi-driver-lvm-plugin` pod).
2. From a VM in the client ranges, connect to the seed brokers.
3. Bring up a second cluster with 1 disk and "Any zone". Confirm the two do not share nodes, each has its own port, and the second shows the zone it secured.
4. Define a cluster the zone cannot supply (for example 24 disks on many large machines in a named zone). Confirm it fails within seconds, names the zone, and leaves no `cm-<name>` node pool, reservation or firewall rule.
5. Start a bring-up and delete the control plane pod mid-build. Confirm the cluster shows as failed with "control plane restarted", and that Retry finishes it.
6. Bring both down, then delete them. Confirm `gcloud compute reservations list`, `gcloud container node-pools list --cluster cm-host --zone <zone>` and `gcloud compute firewall-rules list` show nothing starting with `cm-` except the host's own.

## Development

```sh
make test         # backend tests, chart-render check, Terraform checks, UI tests, install checks
```

- `backend/`: FastAPI. `engine.py` runs operations as recorded, repeatable steps; `operations.py` says what bring up, bring down and delete do; `terraform_runner.py` and `kube.py` are the only code that touches Terraform and Kubernetes, and `fakes.py` stands in for both.
- `frontend/`: React (Vite). The stylesheet and layout are copied from the OMB UI.
- `terraform/cluster/`: the per-cluster module the control plane runs. `terraform/install/` and `terraform/platform/`: the one-time install.
- The local SSD table is in `backend/shapes.py` and `terraform/cluster/main.tf`; change both together.

To remove an install: delete every cluster in the UI first, then `terraform -chdir=terraform/platform destroy` and `terraform -chdir=terraform/install destroy`.
