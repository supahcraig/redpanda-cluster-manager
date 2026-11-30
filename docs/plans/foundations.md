# Cluster Manager, Plan 1 of 2: Foundations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A new repository whose install gives a web UI that defines several Redpanda clusters freely, brings each up in its own node pool of one host GKE cluster, shows its definition, applied configuration, status and connection details, and brings it down or deletes it.

**Architecture:** One FastAPI + React control-plane pod in a host GKE cluster. Per Redpanda cluster, the backend runs a Terraform workspace (reservation, node pool, firewall rule) and writes a namespace and a Redpanda resource through the Kubernetes API; the Redpanda Operator does the rest. Every operation is a recorded list of repeatable steps. Terraform and Kubernetes sit behind two small adapters so all logic is tested with fakes.

**Tech Stack:** Python 3.11, FastAPI 0.115.0, SQLAlchemy 2.0.36 + aiosqlite 0.20.0, kubernetes 31.0.0, pyyaml 6.0.2, pytest; React 18.3.1, react-router-dom 6.24.0, Vite 5, vitest 3; Terraform (same pinned core and provider versions as `redpanda-gke/terraform/infra/versions.tf`); Helm charts pinned as in `redpanda-gke/terraform/platform`.

**Spec:** `docs/superpowers/specs/2026-11-27-cluster-manager-design.md` (in `redpanda-gke`; Task 1 copies it into the new repository).

**Scope:** design goals 1, 2, 3, 6, 7, 8, 9, 10. Plan 2 covers goals 4 and 5 (add and remove brokers, configuration changes on a running cluster, rebuilds that hold the new reservation before releasing the old, cancel) and starts with the design's "to verify" items 1 to 4 on a real cluster.

## Global Constraints

- New repository at `/Users/cnelson/sandbox/redpanda-cluster-manager`, its own git repo. Nothing in `redpanda-gke` or `omb-k8s` is modified; files are copied from them.
- The implementer never runs `terraform apply` or `destroy`, `helm install`, `kubectl apply`, or a `gcloud` command that creates, changes or deletes resources. Allowed: `terraform fmt`, `validate`, `plan`, `helm template`, `helm lint`, read-only `gcloud`, and the tests. The owner runs the install and Task 12's end-to-end checklist.
- Pin every provider, chart and image version. No `latest`.
- No secrets in the repository, in tfvars or in Terraform state.
- Machine types are `n2d-standard-<N>` only. Local disks are 375 GB each; only the counts GCP allows for the machine size are accepted.
- RF=1 and any broker count of 1 or more are normal: no warnings, no guards, nothing assumes multiples of three.
- Capacity and pricing numbers are never invented.
- The tool never touches a resource it did not create. Every cloud resource it creates is named `cm-<cluster name>-...` and every Kubernetes namespace `cm-<cluster name>`.
- A failure never releases a reservation by itself.
- TLS off, SASL off, no UI login, `storage_type` is `local-nvme` only.
- One zone per cluster. The definition's `zones` is a list with exactly one entry (a zone name or `any`); the form shows it as a single choice. `Cluster.zone` holds the zone actually secured.
- Test first: every behaviour below has a failing test before its code.

## Review Focus

1. **The control plane restarts while an operation is running.** Expected: on start-up the operation is marked failed with "control plane restarted", the cluster is `failed`, and retry resumes from the first incomplete step. Test in Task 7.
2. **No zone has capacity.** Expected: the cluster is `failed` with the cloud's message for each zone tried, and no node pool, reservation or firewall rule is left. Tests in Tasks 5 and 8.
3. **Bring down or delete on a half-built cluster** (no namespace yet, no Terraform state yet, Redpanda resource missing). Expected: every step succeeds as a no-op and the cluster reaches `defined` or is removed. Test in Task 8.
4. **Raw overrides that set fields the tool manages** (replicas, node selector, tolerations, the Kafka NodePort, storage class, TLS, SASL). Expected: the managed value wins and the response names the ignored keys. Test in Task 3.
5. **Two clusters, or a cluster and anything else, colliding on a name or a port.** Expected: duplicate names are refused; names that would break GCP's 40-character node-pool limit are refused at definition time; NodePorts are never reused while a cluster exists. Tests in Task 2.

---

## File Structure

```
redpanda-cluster-manager/
  backend/
    main.py            app, router mounting, static files, start-up recovery
    config.py          settings from environment (project, region, VPC, host cluster, bucket, CM_FAKE)
    database.py        async engine, session, init_db
    models.py          Cluster, Operation, Step
    schemas.py         ClusterDefinition and API response models
    shapes.py          N2D disk table, validation, derived cores/memory/volume
    ports.py           NodePort allocation
    render.py          Redpanda resource from a definition
    terraform_runner.py  run terraform with -json, classify errors
    kube.py            Kubernetes adapter
    engine.py          operations as recorded steps
    operations.py      bring up, bring down, delete
    fakes.py           FakeTerraform, FakeKube (tests and CM_FAKE=1 local runs)
    routers/clusters.py, routers/meta.py
    templates/redpanda.yaml   base Redpanda resource (from redpanda-gke)
    tests/
  frontend/            Vite React app; index.css and Layout copied from omb-k8s
  terraform/cluster/   per-Redpanda-cluster module
  terraform/install/   host cluster, network, state bucket, service account
  terraform/platform/  operator, csi-driver-lvm, kube-prometheus-stack, the chart
  charts/cluster-manager/
  Dockerfile  Makefile  README.md  docs/
```

---

### Task 1: Repository, definition schema and shape validation

**Files:**
- Create: `backend/shapes.py`, `backend/schemas.py`, `backend/tests/test_shapes.py`, `backend/tests/test_schemas.py`, `backend/requirements.txt`, `Makefile`, `.gitignore`, `docs/design.md` (copy of the spec)

**Interfaces:**
- Produces: `shapes.derive(machine_type: str, disks: int) -> Derived` with fields `vcpus, cores, memory_gi, raw_gb, pvc_gi`; raises `shapes.DefinitionError(str)`. `shapes.allowed_disks(vcpus: int) -> tuple[int, ...] | None`. `shapes.machine_sizes() -> list[int]` (every vCPU size in the table).
- Produces: `schemas.ClusterDefinition` (pydantic) with `name, machine_type, brokers, disks, storage_type="local-nvme", zones: list[str], redpanda_version, client_cidrs: list[str], cluster_properties: dict, overrides: dict, cores: int | None, memory_gi: int | None`.

- [ ] **Step 1: `git init` the repository, copy the spec, write the failing tests**

```python
# test_shapes.py
def test_derive_n2d16_4_disks():
    d = derive("n2d-standard-16", 4)
    assert (d.vcpus, d.cores, d.memory_gi, d.raw_gb, d.pvc_gi) == (16, 14, 48, 1500, 1470)
def test_derive_n2d8_2_disks():
    d = derive("n2d-standard-8", 2); assert (d.cores, d.memory_gi, d.pvc_gi) == (6, 24, 735)
def test_single_disk_is_allowed_on_small_sizes(): assert derive("n2d-standard-8", 1).pvc_gi == 367
def test_rejects_other_families():
    for m in ("n2-standard-16", "n2d-highmem-16", "c4a-standard-16"):
        with pytest.raises(DefinitionError, match=m): derive(m, 2)
def test_rejects_disk_count_gcp_does_not_offer():
    with pytest.raises(DefinitionError, match="1, 2, 4, 8, 16, 24"): derive("n2d-standard-16", 6)
def test_rejects_one_disk_on_32_vcpus():
    with pytest.raises(DefinitionError): derive("n2d-standard-32", 1)

# test_schemas.py
def test_name_is_a_short_dns_label():   # ok: "t1", "kafka-etl-a"; rejected: "", "A", "-a", "a_b", 21 chars
def test_one_broker_is_valid():         # brokers=1 accepted, brokers=0 rejected
def test_storage_type_only_local_nvme() # "pd-ssd" rejected, naming the allowed value
def test_zones_is_a_list_of_exactly_one_zone_name_or_any()   # ["us-central1-c"] and ["any"] accepted; [] and two entries rejected, saying multi-zone is not supported yet
def test_client_cidrs_must_parse()      # "10.1.0.0/16" ok, "10.1.0.0/33" rejected
```

- [ ] **Step 2: Run `python -m pytest backend/tests -q`.** Expected: FAIL, modules not found.
- [ ] **Step 3: Implement `shapes.py` and `schemas.py`.** Port `ALLOWED_DISKS` and the cores (vCPUs − 2), memory (3 Gi per vCPU) and volume (98% of raw, floored) rules from `redpanda-gke/sizing/shapes.py`, keyed by disk count instead of 750 GB units. Name limit is 20 characters.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit.**

### Task 2: Persistence, NodePort allocation and the definitions API

**Files:**
- Create: `backend/database.py`, `backend/models.py`, `backend/ports.py`, `backend/config.py`, `backend/routers/clusters.py`, `backend/routers/meta.py`, `backend/main.py`, `backend/tests/test_ports.py`, `backend/tests/test_clusters_api.py`, `backend/tests/conftest.py`

**Interfaces:**
- Consumes: `schemas.ClusterDefinition`, `shapes.derive`.
- Produces: `models.Cluster(id, name, definition: JSON, state, kafka_nodeport, zone, created_at, updated_at)`; states `defined, building, running, changing, stopping, failed, deleting`. `models.Operation(id, cluster_id, kind, status, error, started_at, finished_at)`; `models.Step(id, operation_id, idx, name, status, output)`; statuses `pending, running, done, failed`.
- Produces: `ports.allocate(used: set[int]) -> int` from 31100 to 31999, lowest free; raises `ports.NoPortsLeft`.
- Produces API: `GET/POST /api/clusters`, `GET/PUT/DELETE /api/clusters/{id}`, `GET /api/meta` → `{machine_sizes, allowed_disks: {vcpus: [counts]}, region, zones, redpanda_versions}`. `PUT` is allowed only in state `defined` (409 otherwise; changing a running cluster is Plan 2). `DELETE` in state `defined` removes the row; in other states it is wired in Task 8.

- [ ] **Step 1: Write the failing tests**

```python
def test_allocate_lowest_free(): assert allocate({31100, 31101}) == 31102
def test_allocate_none_left():   # used = every port in range -> NoPortsLeft
async def test_create_returns_definition_derived_values_and_port(client):
    r = await client.post("/api/clusters", json=DEFN)   # n2d-standard-16, 4 disks, 3 brokers
    assert r.status_code == 201
    assert r.json()["state"] == "defined" and r.json()["kafka_nodeport"] == 31100
    assert r.json()["derived"] == {"vcpus": 16, "cores": 14, "memory_gi": 48, "raw_gb": 1500, "pvc_gi": 1470}
async def test_duplicate_name_is_409(client)
async def test_invalid_shape_is_422_with_the_reason(client)   # 6 disks -> message lists allowed counts
async def test_second_cluster_gets_the_next_port(client)      # 31101
async def test_port_is_free_again_after_delete(client)
async def test_put_refused_unless_defined(client)             # state forced to "running" -> 409
async def test_meta_lists_allowed_disks_per_size(client)      # ["16"] == [1, 2, 4, 8, 16, 24]
```

- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement.** Follow `omb-k8s/control-plane/database.py` and `main.py` for engine, session and router mounting. `conftest.py` gives an in-memory SQLite and an httpx `AsyncClient`. `zones` in `/api/meta` comes from `config.zones` (a comma-separated environment value set at install).
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit.**

### Task 3: Rendering the Redpanda resource

**Files:**
- Create: `backend/render.py`, `backend/templates/redpanda.yaml`, `backend/tests/test_render.py`, `scripts/render-check.sh`

**Interfaces:**
- Consumes: `ClusterDefinition`, `shapes.Derived`.
- Produces: `render.redpanda_resource(defn, derived, nodeport: int) -> tuple[dict, list[str]]`: the resource (`cluster.redpanda.com/v1alpha2`, kind `Redpanda`, name `redpanda`, namespace `cm-<name>`) and the list of override keys that were ignored. `render.namespace(name) -> str`. `render.POOL_LABEL = "cluster-manager/cluster"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_matches_definition():
    cr, ignored = redpanda_resource(DEFN, derive("n2d-standard-16", 4), 31100)
    s = cr["spec"]["clusterSpec"]
    assert cr["metadata"] == {"name": "redpanda", "namespace": "cm-t1"}
    assert s["statefulset"]["replicas"] == 3
    assert s["resources"]["cpu"]["cores"] == 14 and s["resources"]["memory"]["container"]["max"] == "48Gi"
    assert s["storage"]["persistentVolume"]["size"] == "1470Gi"
    assert s["storage"]["persistentVolume"]["storageClass"] == "csi-driver-lvm-striped-xfs"
    assert s["listeners"]["kafka"]["external"]["default"]["advertisedPorts"] == [31100]
    assert s["statefulset"]["nodeSelector"] == {"cluster-manager/cluster": "t1"}
    assert s["tls"]["enabled"] is False and s["auth"]["sasl"]["enabled"] is False
    assert s["image"]["tag"] == DEFN.redpanda_version and ignored == []
def test_tolerates_only_its_own_pool()        # toleration key cluster-manager/cluster, value t1
def test_cluster_properties_are_passed_through()   # {"default_topic_replications": 1} lands in config.cluster
def test_cores_and_memory_overrides_replace_derived_values()
def test_overrides_merge_deeply()             # {"config": {"node": {"x": 1}}} keeps config.cluster
def test_managed_fields_win_over_overrides():
    cr, ignored = redpanda_resource(with_overrides({"statefulset": {"replicas": 9}, "tls": {"enabled": True}}), D, 31100)
    assert cr["spec"]["clusterSpec"]["statefulset"]["replicas"] == 3
    assert ignored == ["statefulset.replicas", "tls.enabled"]
def test_no_license_reference_by_default()    # "enterprise" not in clusterSpec
def test_metrics_are_scraped_by_the_host_prometheus()   # monitoring.enabled is True, so the chart renders a ServiceMonitor in cm-t1
```

- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement.** `templates/redpanda.yaml` is `redpanda-gke/k8s/redpanda/redpanda.yaml.tftpl` with the Terraform interpolations replaced by values set in Python. Order: template, then overrides (deep merge), then managed fields, recording each override path a managed field replaces.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Write `scripts/render-check.sh`** (port of `redpanda-gke/k8s/redpanda/render-check.sh`): render two definitions with Python, pass each `clusterSpec` to `helm template redpanda redpanda/redpanda --version 26.3.1`, and assert the chart accepts it, exposes exactly one NodePort (the cluster's), and renders no cert-manager resources. Run it. Expected: `render-check: OK` twice.
- [ ] **Step 6: Commit.**

### Task 4: The per-cluster Terraform module

**Files:**
- Create: `terraform/cluster/{main.tf,variables.tf,outputs.tf,versions.tf,backend.tf}`, `terraform/cluster/tests/validation.sh`

**Interfaces:**
- Produces variables: `project_id, region, zone, vpc_id, subnet_id, host_cluster, cluster_name, machine_type, broker_count, local_ssd_count, kafka_nodeport, client_cidrs`. Backend `gcs` with `bucket` and `prefix` given at `init` (`-backend-config`).
- Produces resources: `google_compute_reservation.brokers` (name `cm-<cluster_name>-brokers`, `specific_reservation_required = true`), `google_container_node_pool.brokers` (name `cm-<cluster_name>`, label and `NO_SCHEDULE` taint `cluster-manager/cluster = <cluster_name>`, network tag `cm-<cluster_name>`, `reservation_affinity` to the reservation, `auto_repair = false`), `google_compute_firewall.clients` (name `cm-<cluster_name>-clients`, tcp `kafka_nodeport` and 9644, `depends_on` the reservation so a stockout creates nothing). Outputs: `node_pool, reservation, zone`.

- [ ] **Step 1: Write `tests/validation.sh`**: for each bad input (`machine_type=n2-standard-16`, `local_ssd_count=6` on 16 vCPUs, `broker_count=0`, `cluster_name` of 21 characters, `kafka_nodeport=30000`) run `terraform plan -input=false -refresh=false` with that `-var` after `terraform init -backend=false` (variable validation fails before any provider call, so no credentials are needed) and assert the error names the value. Also assert `terraform fmt -check` and `terraform validate` pass.
- [ ] **Step 2: Run it.** Expected: FAIL, no module.
- [ ] **Step 3: Implement** from `redpanda-gke/terraform/infra/nodepools.tf`, `network.tf` (firewall rule only) and `variables.tf`, copying its provider pins and its local SSD validation table.
- [ ] **Step 4: Run it.** Expected: every case reports `ok`.
- [ ] **Step 5: Commit.**

### Task 5: The Terraform runner

**Files:**
- Create: `backend/terraform_runner.py`, `backend/fakes.py` (FakeTerraform), `backend/tests/test_terraform_runner.py`, `backend/tests/stubs/terraform` (shell stand-in that prints canned `-json` lines and exits with a canned code)

**Interfaces:**
- Produces: `class TerraformRunner(module_dir, work_root, bucket)` with `async apply(cluster: str, variables: dict, emit: Callable[[str], None]) -> dict` (returns outputs) and `async destroy(cluster, variables, emit) -> None`. Raises `Stockout(message)` when a diagnostic contains `ZONE_RESOURCE_POOL_EXHAUSTED`, `GCE_STOCKOUT` or `does not have enough resources`; `TerraformError(message)` otherwise. `emit` receives one human-readable line per `-json` event (`@message`).
- Produces: `fakes.FakeTerraform(stockout_zones: set[str] = set(), fail: str | None = None)` with the same methods, recording calls in `.calls` and the resources it "holds" in `.held`.

- [ ] **Step 1: Write the failing tests**

```python
async def test_apply_runs_init_then_apply_with_json_and_state_prefix(stub):
    await runner.apply("t1", VARS, lines.append)
    assert stub.calls[0][:1] == ["init"] and "-backend-config=prefix=clusters/t1" in stub.calls[0]
    assert "-json" in stub.calls[1] and "-auto-approve" in stub.calls[1] and "-input=false" in stub.calls[1]
async def test_emits_messages_not_raw_json(stub)       # lines == ["google_compute_reservation.brokers: Creating...", ...]
async def test_stockout_is_classified(stub):           # canned error diagnostic with ZONE_RESOURCE_POOL_EXHAUSTED
    with pytest.raises(Stockout, match="us-central1-c"): await runner.apply("t1", VARS, lines.append)
async def test_other_errors_carry_the_diagnostic_summary_and_detail(stub)
async def test_each_cluster_has_its_own_working_directory(stub)   # t1 and t2 do not share .terraform or tfvars
async def test_variables_are_written_as_json_tfvars_without_secrets(stub)
async def test_destroy_with_no_state_succeeds(stub)    # terraform reports nothing to destroy -> no error
```

- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement** with `asyncio.create_subprocess_exec`, reading stdout line by line. The working directory is a copy of `module_dir` under `work_root/<cluster>`.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit.**

### Task 6: The Kubernetes adapter

**Files:**
- Create: `backend/kube.py`, `backend/fakes.py` (add FakeKube), `backend/tests/test_kube.py`

**Interfaces:**
- Produces: `class Kube` with `async ensure_namespace(ns)`, `async apply_redpanda(ns, body: dict)`, `async get_redpanda(ns) -> dict | None`, `async delete_redpanda(ns)`, `async delete_pvcs(ns)`, `async delete_namespace(ns)`, `async status(ns, cluster: str) -> ClusterStatus`, `async versions() -> dict` (operator image tag and Kubernetes version). Every delete treats "not found" as success.
- Produces: `ClusterStatus(nodes_ready: int, brokers_ready: int, brokers_total: int, pvcs_pending: int, brokers: list[BrokerInfo])`, `BrokerInfo(pod, ready: bool, node, node_ip, pod_ip, zone)`; `zone` is the node's `topology.kubernetes.io/zone` label.
- Produces pure helpers: `seed_brokers(status, nodeport) -> str` (`ip:port,...` of node IPs), `scrape_targets(status) -> str` (`podip:9644,...`), `summarise(pods, pvcs, nodes) -> ClusterStatus`.
- Produces: `fakes.FakeKube` holding namespaces, resources and a settable `ClusterStatus` per namespace.

- [ ] **Step 1: Write the failing tests** for the pure helpers, built from plain dicts shaped like the API objects:

```python
def test_summarise_counts_only_fully_ready_pods()    # 2/2 ready containers counts; 1/2 does not
def test_summarise_counts_pending_claims()
def test_summarise_ignores_other_clusters_nodes()    # nodes without this cluster's label are not counted
def test_seed_brokers_uses_node_ips_and_the_cluster_port():
    assert seed_brokers(STATUS, 31100) == "10.2.0.8:31100,10.2.0.9:31100"
def test_scrape_targets_use_pod_ips_on_9644()
def test_seed_brokers_empty_when_no_broker_is_scheduled()
def test_each_broker_carries_its_nodes_zone()        # from the node label, not from the definition
async def test_fake_delete_of_missing_things_succeeds()
```

- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement.** `Kube` wraps the `kubernetes` client the way `omb-k8s/control-plane/services/k8s_client.py` does (`run_sync` in a thread). Brokers are pods with label `app.kubernetes.io/component=redpanda-statefulset`; a cluster's nodes carry `cluster-manager/cluster=<name>`.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit.**

### Task 7: The operation engine

**Files:**
- Create: `backend/engine.py`, `backend/tests/test_engine.py`

**Interfaces:**
- Consumes: `models.Cluster, Operation, Step`.
- Produces: `StepDef(name: str, run: Callable[[Ctx], Awaitable[None]])`; `Ctx(cluster, emit: Callable[[str], None], kube, terraform, config)`. `class Engine` with `async start(cluster_id, kind, steps: list[StepDef], running_state, done_state) -> Operation` (raises `Busy(kind)` if the cluster has an operation in status `running`), `async retry(cluster_id) -> Operation` (re-runs the last failed operation from its first step that is not `done`), `async recover() -> None` (start-up), `async wait(operation_id)` (tests). Step output is appended to `Step.output` as it is emitted.

- [ ] **Step 1: Write the failing tests**

```python
async def test_steps_run_in_order_and_state_follows():      # building -> running; steps all "done"
async def test_output_is_recorded_per_step_as_it_is_emitted()
async def test_failure_stops_the_operation():               # step 2 raises -> op failed, error set, step 3 pending, cluster "failed"
async def test_second_operation_is_refused_while_one_runs():
    with pytest.raises(Busy, match="bring up"): await engine.start(cid, "bring down", ...)
async def test_retry_resumes_from_the_first_incomplete_step():   # step 1 not run again; counter proves it
async def test_recover_fails_operations_left_running():
    # an Operation row with status "running" exists at start-up
    await engine.recover()
    assert op.status == "failed" and op.error == "control plane restarted" and cluster.state == "failed"
async def test_retry_after_recover_resumes()
```

- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement.** One `asyncio.Task` per operation; each state and step change is committed before the next step starts. `main.py` calls `engine.recover()` in its lifespan.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit.**

### Task 8: Bring up, bring down, delete, and their API

**Files:**
- Create: `backend/operations.py`, `backend/tests/test_operations.py`
- Modify: `backend/routers/clusters.py`, `backend/tests/test_clusters_api.py`

**Interfaces:**
- Consumes: `Engine`, `TerraformRunner`/`FakeTerraform`, `Kube`/`FakeKube`, `render.redpanda_resource`, `kube.seed_brokers`, `kube.scrape_targets`.
- Produces: `operations.bring_up(cluster) -> list[StepDef]`: "Reserve capacity and create nodes", "Wait for nodes", "Create namespace", "Apply Redpanda resource", "Wait for brokers". `bring_down(cluster)`: "Delete Redpanda resource", "Delete volume claims", "Destroy nodes and reservation". `delete(cluster)`: the bring-down steps, then "Delete namespace", "Delete Terraform state", then the row is removed.
- Produces API: `POST /api/clusters/{id}/up`, `/down`, `/retry` (409 with the running operation's kind when busy); `DELETE /api/clusters/{id}` (any state except `building`, `changing`, `stopping`, `deleting`); `GET /api/clusters/{id}/operations`; `GET /api/operations/{id}` → steps with output; `GET /api/clusters/{id}/status` → `ClusterStatus` plus `held: {machines, since}` when nodes exist without a ready cluster; `GET /api/clusters/{id}/connection` → `{seed_brokers, scrape_targets, grafana_path}`; `GET /api/clusters/{id}/resource` → `{applied_yaml, ignored_overrides, operator_version, chart_version, kubernetes_version}`.

Zone handling in the first step: a named zone is tried once. `zones: ["any"]` tries each of `config.zones` in order, emitting `<zone>: no capacity (<message>)` for each `Stockout`, and stores the zone that succeeded in `Cluster.zone`. If all fail, the step raises with every zone's message. "Wait for brokers" polls `kube.status` until `brokers_ready == brokers`, fails at once with the cause if a claim is still Pending after 3 minutes, and times out at 30 minutes.

- [ ] **Step 1: Write the failing tests**

```python
async def test_bring_up_happy_path():      # state running; FakeTerraform.held == {reservation, pool, firewall}; resource applied in cm-t1
async def test_named_zone_stockout_fails_fast_and_holds_nothing():
    tf = FakeTerraform(stockout_zones={"us-central1-c"})
    ... assert cluster.state == "failed" and "us-central1-c" in op.error and tf.held == set()
async def test_any_zone_uses_the_first_with_capacity():      # stockout in a and b -> zone c recorded, output names a and b
async def test_any_zone_all_stocked_out_reports_each_zone_and_holds_nothing()
async def test_failure_after_nodes_exist_keeps_the_reservation():   # brokers never ready -> failed; tf.held still has the reservation
async def test_pending_claim_fails_within_the_grace_period_with_the_cause()
async def test_bring_down_from_running_returns_to_defined_and_keeps_the_definition()
async def test_bring_down_on_a_half_built_cluster_succeeds()        # no namespace, no state
async def test_delete_removes_the_row_and_frees_the_port()
async def test_up_while_busy_is_409_naming_the_operation(client)
async def test_connection_details_for_a_running_cluster(client)     # seed_brokers on node IPs at the cluster's port
async def test_resource_endpoint_returns_applied_yaml_and_versions(client)
async def test_status_reports_held_machines_for_a_failed_cluster(client)
```

- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement.** Timeouts and poll intervals come from `config` so tests set them to zero.
- [ ] **Step 4: Run the whole backend suite.** Expected: PASS.
- [ ] **Step 5: Commit.**

### Task 9: Frontend shell and the cluster list

**Files:**
- Create: `frontend/` (package.json, vite config, `src/main.jsx`, `App.jsx`, `api.js`, `index.css`, `components/Layout.jsx`, `pages/ClustersPage.jsx`, `pages/ClustersPage.test.jsx`, `lib/format.js`, `lib/format.test.js`)

**Interfaces:**
- Consumes: `GET /api/clusters`, `POST .../up`, `.../down`.
- Produces: routes `/` (list), `/clusters/new`, `/clusters/:id`, `/clusters/:id/edit`; `api.js` with one function per endpoint; `format.stateLabel(state)`, `format.capacity(disks)` (`"4 x 375 GB (1,500 GB)"`), `format.zoneLabel(cluster)` (the actual zone once one is secured; `"Any zone (chosen at bring-up)"` for a definition set to `any` before that); `components/ZoneBadge.jsx`.

- [ ] **Step 1: Copy `index.css` and `components/Layout.jsx` from `omb-k8s/control-plane/frontend/src`**, keeping class names; change the title and navigation items (Clusters, Settings) only. Copy the package versions from its `package.json`.
- [ ] **Step 2: Write the failing tests**: the list shows one row per cluster with name, state, machine type, brokers, disks and zone; the page header shows the install's region on every page; each row shows the cluster's zone as a badge next to its name (`us-central1-c`, or "Any zone (chosen at bring-up)" before one is secured); an empty list shows a "New cluster" call to action; a `defined` cluster offers "Bring up" and a `running` one "Bring down"; a cluster in `failed` shows its held-machines line; the list refetches every 5 seconds.
- [ ] **Step 3: Run `npm test`.** Expected: FAIL.
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run `npm test` and `npm run build`.** Expected: PASS, build succeeds.
- [ ] **Step 6: Commit.**

### Task 10: The definition form

**Files:**
- Create: `frontend/src/pages/ClusterFormPage.jsx`, `ClusterFormPage.test.jsx`, `frontend/src/components/KeyValueRows.jsx`

**Interfaces:**
- Consumes: `GET /api/meta`, `POST /api/clusters`, `PUT /api/clusters/{id}`.

- [ ] **Step 1: Write the failing tests**: choosing a machine size limits the disk-count choices to that size's allowed counts (16 vCPUs → 1, 2, 4, 8, 16, 24; 32 vCPUs → no 1); the form shows derived cores, memory, raw capacity and volume size as the choices change (16 vCPUs, 4 disks → 14 cores, 48 Gi, 1,500 GB, 1,470 Gi); zone offers each zone plus "Any zone in the region"; cluster properties and raw overrides are key/value rows (the `{_id, key, value}` row model of OMB's `DriverForm`); a 422 from the API shows its reason beside the form; submit posts the definition and goes to the cluster's page.
- [ ] **Step 2: Run `npm test`.** Expected: FAIL.
- [ ] **Step 3: Implement.** Every button inside the form carries `type="button"` except submit.
- [ ] **Step 4: Run `npm test`.** Expected: PASS.
- [ ] **Step 5: Commit.**

### Task 11: The cluster page

**Files:**
- Create: `frontend/src/pages/ClusterDetailPage.jsx`, `ClusterDetailPage.test.jsx`, `frontend/src/components/OperationLog.jsx`, `CopyField.jsx`

**Interfaces:**
- Consumes: `GET /api/clusters/{id}`, `/status`, `/connection`, `/resource`, `/operations`, `GET /api/operations/{id}`, `POST .../up|down|retry`, `DELETE`.

- [ ] **Step 1: Write the failing tests**: sections Definition (machine, brokers, disks with capacity, zone, version), Storage (storage class, volume size, "N disks striped into one XFS volume"), Configuration in use (operator, chart and Kubernetes versions; the applied resource as YAML with a copy button; ignored overrides listed when there are any), Status (brokers ready of total; per-broker rows, each with its node and that node's zone), the region and zone badge beside the cluster's name at the top of the page (for an "any zone" cluster the zone that was secured, once there is one), Connection (seed brokers, scrape targets, Grafana link, each with a copy button; shown only when running); the operation log shows each step with its status and output and polls every 2 seconds while an operation runs; actions offered depend on state (`defined`: Bring up, Edit, Delete; `running`: Bring down, Delete; `failed`: Retry, Bring down, Delete); "Bring down" and "Delete" ask for confirmation and say local NVMe data is lost; a `failed` cluster shows the failing step's error and the held-machines line.
- [ ] **Step 2: Run `npm test`.** Expected: FAIL.
- [ ] **Step 3: Implement.** Timestamps from the API are naive UTC: append `'Z'` before `new Date()`.
- [ ] **Step 4: Run `npm test` and `npm run build`.** Expected: PASS.
- [ ] **Step 5: Run it locally with fakes** (`CM_FAKE=1 uvicorn main:app` serving the built frontend): create two clusters, bring one up, watch the log, open its page, bring it down, delete the other. Record what was clicked and seen in the task's ledger line. Expected: every state change shows without a reload.
- [ ] **Step 6: Commit.**

### Task 12: Install, image and runbook

**Files:**
- Create: `terraform/install/` (network, GKE host cluster, system pool, state bucket, service account and bindings, variables including `create_vpc` and `vpc_id`), `terraform/platform/` (operator in cluster scope, `csi-driver-lvm` with the striped XFS StorageClass and `lvm_device_pattern = "/dev/nvme0n*"`, kube-prometheus-stack, the chart), `charts/cluster-manager/` (Deployment, Service, PVC, ServiceAccount with the Workload Identity annotation, ClusterRole and binding, ConfigMap of settings), `Dockerfile`, `scripts/tests/test_install.sh`, `README.md`

**Interfaces:**
- Consumes: `terraform/cluster` (copied into the image at `/app/terraform/cluster`), backend settings in `config.py`.
- Produces: `make test` (backend tests, frontend tests, render check, Terraform validation for all three trees, `helm lint` and `helm template` of the chart), `make image`.

- [ ] **Step 1: Write `scripts/tests/test_install.sh`**: `terraform fmt -check` and `validate` for `install` and `platform`; `terraform plan`-free variable checks (`create_vpc=false` without `vpc_id` is an error naming `vpc_id`; a subnet range overlapping a listed reserved range is an error); `helm lint charts/cluster-manager`; `helm template` output contains exactly one Deployment, mounts the PVC at `/data`, sets the service account annotation `iam.gke.io/gcp-service-account`, and grants no wildcard verbs or resources; every image reference and chart version in the three trees is pinned (no `latest`, no missing tag).
- [ ] **Step 2: Run it.** Expected: FAIL.
- [ ] **Step 3: Implement.** `install` is `redpanda-gke/terraform/infra` without the broker pool and reservation, plus `create_vpc`, the bucket and the service account; keep its release-channel, maintenance-exclusion and `remove_default_node_pool` settings, each of which answers an error hit on 2026-11-24. The Dockerfile follows `omb-k8s/control-plane/Dockerfile` and adds a pinned Terraform binary and a provider mirror filled at build time, so the pod needs no registry access at run time. The service account's roles are the design's "to verify" item 5: start from the narrowest predefined roles that cover node pools, reservations, firewall rules and the bucket, and record in the README which were confirmed by the owner's run.
- [ ] **Step 4: Run `make test`.** Expected: `all offline checks passed`.
- [ ] **Step 5: Write the README runbook**: prerequisites, install (existing VPC or new), how to reach the UI (port-forward, as the OMB UI), and the owner's end-to-end checklist: bring up a 3-broker `n2d-standard-8` cluster with 2 disks in a named zone; confirm brokers ready, volumes striped across 2 disks, seed brokers reachable from another VM in the VPC; bring up a second cluster with 1 disk and "any zone"; confirm the two do not share nodes and each has its own port; ask for a shape the zone cannot supply and confirm the failure arrives in seconds with nothing left; restart the control-plane pod mid-build and retry; bring both down; delete both; confirm `gcloud` lists no `cm-` resources.
- [ ] **Step 6: Commit.**
