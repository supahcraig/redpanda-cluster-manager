# AWS, part 1: the cloud seam, machines and families: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The backend and UI stop naming GCP outside one module, and with `CM_CLOUD=aws` the whole
flow runs against stand-ins with machines chosen from an editable list of EC2 families.

**Architecture:** One object per cloud (`clouds/gcp.py`, `clouds/aws.py`) behind one interface,
chosen at start-up from `CM_CLOUD`. GCP's object wraps today's `shapes.py` and `cloud.py`
unchanged. AWS's reads instance specifications from the EC2 API (or a recorded fixture when
`CM_FAKE=1`) and keeps the family list in the app's database.

**Tech Stack:** FastAPI, SQLAlchemy (SQLite), pydantic, boto3 (new, pinned), React, vitest, pytest.

**Spec:** `docs/aws-design.md` (extends `docs/design.md`). This plan covers "Order of work" steps
1 and 2. Steps 3 to 6 (install and platform, the cluster module, scaling, README) get their own
plans, because each ends with an apply the owner runs.

## Global Constraints

- No `terraform apply`, `helm install`, `kubectl apply`, or cloud command that creates, changes or
  deletes anything. Read-only describe/list calls and the tests are allowed.
- No secrets, account ID or project ID in tracked files.
- Pin every version. No `latest`.
- Verify, do not recall. RF=1 stays unguarded; nothing assumes multiples of three.
- No invented capacity or pricing numbers: every EC2 figure in a fixture comes from a real
  `DescribeInstanceTypes` call (us-east-2, 2026-12-11).
- GCP behaviour does not change. With `CM_CLOUD` unset, every existing test passes unmodified
  except where a test names a function this plan moves.
- Commit only when the owner asks.

## Review Focus

1. A definition saved on GCP before this change (no `disks`-derived fields, `n2d-standard-N`)
   still loads, validates and shows after it. Test: `test_gcp_definition_round_trips`.
2. An EC2 size listed as GB is not given to Kubernetes as Gi: 3,750 GB is 3,492 GiB, and a claim
   for more than the disk holds never binds. Test: `test_aws_volume_is_in_gib_not_gb`.
3. A family is removed while a cluster defined with it exists: the cluster still loads, shows and
   can be brought up. Test: `test_removed_family_keeps_existing_clusters`.
4. The EC2 API is unreachable or refuses: the form says so; it does not show an empty list as if
   the family had no sizes. Test: `test_catalogue_failure_is_reported`.
5. An AWS zone name (`us-east-2a`) is accepted on AWS and a GCP one (`us-central1-a`) is not, and
   the reverse on GCP. Test: `test_zone_names_follow_the_cloud`.

---

### Task 1: The interface, with GCP behind it

**Files:**
- Create: `backend/clouds/__init__.py`, `backend/clouds/base.py`, `backend/clouds/gcp.py`
- Modify: `backend/config.py`, `backend/schemas.py`, `backend/routers/meta.py`,
  `backend/operations.py`, `backend/terraform_runner.py`, `backend/main.py`, `backend/fakes.py`
- Test: `backend/tests/test_clouds.py` (new); existing tests updated only for moved names

**Interfaces (produced):**

```python
# clouds/base.py
class DefinitionError(ValueError): ...          # shapes.DefinitionError becomes an alias of this

@dataclass(frozen=True)
class Derived:                                   # shapes.Derived becomes an alias of this
    vcpus: int; cores: int; memory_gi: int; raw_gb: int; pvc_gi: int
    disks: int = 0; disk_gb: int = 0; arch: str = "x86_64"
    def as_dict(self) -> dict

class Cloud:                                     # base class; methods raise NotImplementedError
    name: str                                    # "gcp" | "aws"
    zone_re: re.Pattern
    stockout_markers: tuple[str, ...]
    reservation_address: str                     # Terraform address whose refusal is a stockout
    def derive(self, machine_type: str, disks: int | None) -> Derived
    def fixed_disks(self, machine_type: str) -> int | None   # None: the user chooses (GCP)
    def meta(self) -> dict                       # the machine part of GET /api/meta
    def tf_variables(self, settings, definition, zone: str, nodeport: int) -> dict
    def backend_config(self, settings, cluster: str) -> list[str]   # "-backend-config=..." arguments
    def import_ids(self, variables: dict) -> dict[str, str]
    def candidate_zones(self, settings, machine_type: str) -> list[str]
    async def delete_node(self, settings, zone: str, node: str, emit, provider_id: str | None = None) -> None

# clouds/__init__.py
def get_cloud() -> Cloud            # built once from get_settings().cloud
def set_cloud(cloud: Cloud | None)  # tests
```

`Settings` gains `cloud: str = "gcp"`.

- [ ] **Step 1: Write the failing tests** in `backend/tests/test_clouds.py`:
  - `test_default_cloud_is_gcp`: `get_cloud().name == "gcp"`.
  - `test_gcp_derive_matches_shapes`: `get_cloud().derive("n2d-standard-16", 4)` equals
    `shapes.derive("n2d-standard-16", 4)` and has `disks == 4, disk_gb == 375, arch == "x86_64"`.
  - `test_gcp_tf_variables_unchanged`: the dict equals what `operations.tf_variables` returns today
    for a sample definition (copy the expected dict from the current function's keys).
  - `test_gcp_backend_config`: `["-backend-config=bucket=b", "-backend-config=prefix=clusters/t1"]`.
  - `test_gcp_stockout_markers_and_import_ids`: markers are the three strings in
    `terraform_runner.STOCKOUT_MARKERS` today; `import_ids` equals today's function output.
  - `test_zone_names_follow_the_cloud` (GCP half): `us-central1-a` valid, `us-east-2a` rejected by
    `ClusterDefinition`.
  - `test_gcp_definition_round_trips`: a dict as stored today
    (`machine_type="n2d-standard-8", disks=2, …`) validates and `derived().as_dict()` keeps the five
    existing keys with the same values.
- [ ] **Step 2: Run** `.venv/bin/python -m pytest -q backend/tests/test_clouds.py`. Expected: FAIL, `No module named 'clouds'`.
- [ ] **Step 3: Implement.** `clouds/gcp.py` delegates to `shapes` and `cloud.Cloud`; nothing in
  those two files changes except `Derived`/`DefinitionError` becoming imports from `clouds.base`.
  `schemas.py` validates zones with `get_cloud().zone_re` and shapes with `get_cloud().derive`.
  `meta.py` returns `{"cloud": name, **get_cloud().meta(), …install fields}`; GCP's `meta()` returns
  today's `machine_sizes`, `allowed_disks`, `disk_gb`. `operations.tf_variables`,
  `candidate_zones` and `delete_machine` call the cloud. `TerraformRunner.__init__` takes
  `(module_dir, work_root, cloud, settings, binary="terraform")` and uses `cloud.backend_config`,
  `cloud.stockout_markers`, `cloud.reservation_address`, `cloud.import_ids`. `FakeCloud.delete_node`
  takes the new signature.
- [ ] **Step 4: Run** `make test`. Expected: all pass (180 backend + new, 73 UI, Terraform and install checks).

### Task 2: The AWS catalogue

**Files:**
- Create: `backend/clouds/aws.py`, `backend/clouds/ec2_fixture.json`
- Modify: `backend/requirements.txt` (boto3, exact version from PyPI), `backend/config.py`
- Test: `backend/tests/test_aws_catalogue.py`

**Interfaces:**
- Consumes: `clouds.base.Cloud`, `Derived`, `DefinitionError`.
- Produces:

```python
@dataclass(frozen=True)
class InstanceType:
    name: str; family: str; vcpus: int; memory_mib: int; arch: str   # "x86_64" | "arm64"
    disks: int; disk_gb: int; nvme: bool; metal: bool

class Ec2:                      # the real API, through boto3; region from settings
    def types(self, family: str) -> list[InstanceType]          # filter instance-type=<family>.*
    def offered_zones(self, machine_type: str) -> set[str]
class FixtureEc2:               # same two methods, from ec2_fixture.json; CM_FAKE=1 and tests
class CatalogueError(RuntimeError)   # the EC2 API could not be read

class Aws(Cloud):
    name = "aws"; zone_re = r"^[a-z]+-[a-z]+-[0-9]+[a-z]$"
    stockout_markers = ("InsufficientInstanceCapacity",)
    reservation_address = "aws_ec2_capacity_reservation.brokers"
    def __init__(self, ec2, families: list[str], ttl_s: float = 3600)
    families: list[str]                                   # set by the families API (Task 3)
    def sizes(self, family: str) -> list[InstanceType]    # usable sizes only: nvme, disks >= 1, not metal; sorted by vcpus then memory
    def spec(self, machine_type: str) -> InstanceType     # DefinitionError if not usable
```

`Settings` gains `machine_families: str = "m7gd,i4i"` and, for `tf_variables`, `subnet_ids: str = ""`
(`zone=subnet-id,…`), `node_instance_profile: str = ""`, `host_security_group: str = ""`.

Rules (from the spec): cores = max(1, vcpus − 2); memory_gi = floor(memory_mib / 1024 × 0.75);
raw_gb = disks × disk_gb; pvc_gi = floor(raw_gb × 10⁹ / 2³⁰ × 0.98). `derive(type, disks)` accepts
`disks=None` or the type's own count, and refuses any other count. A type whose family is not in
`families` still derives (Review Focus 3). `meta()` returns
`{"families": [{"name", "sizes": [{"type","vcpus","memory_gib","arch","disks","disk_gb"}]}]}` and,
if the catalogue cannot be read, `{"families": [], "catalogue_error": "<reason>"}`.
`tf_variables` returns `region, zone, vpc_id, subnet_id (the zone's), host_cluster,
node_instance_profile, host_security_group, cluster_name, instance_type, architecture,
broker_count, kafka_nodeport, client_cidrs`. `backend_config`:
`bucket=<state_bucket>`, `key=clusters/<name>/terraform.tfstate`, `region=<region>`.
`candidate_zones` drops zones where the type is not offered. `import_ids` and `delete_node` raise
`NotImplementedError("part 3")` here; the stand-in cloud covers local runs.

- [ ] **Step 1: Build the fixture** from the saved real output (33 types: `m7gd`, `i4i`, `i3en`,
  `im4gn`), plus offered zones `us-east-2a/b/c` for each. Record the call and date in the file.
- [ ] **Step 2: Write the failing tests:**
  - `test_i4i_4xlarge_spec`: 16 vCPUs, 131072 MiB, x86_64, 1 × 3750 GB.
  - `test_m7gd_16xlarge_is_arm64_with_two_disks`: arm64, 2 × 1900 GB.
  - `test_derive_rules`: `i4i.4xlarge` → cores 14, memory_gi 96, raw_gb 3750; `m7gd.large` (2 vCPUs) → cores 1.
  - `test_aws_volume_is_in_gib_not_gb`: `i4i.4xlarge` pvc_gi == 3422 (floor(3750e9/2**30*0.98)).
  - `test_metal_and_diskless_sizes_are_not_listed`: no `.metal` in `sizes("i4i")`/`sizes("m7gd")`.
  - `test_wrong_disk_count_is_refused`: `derive("i4i.4xlarge", 2)` raises, naming the real count.
  - `test_unknown_type_is_refused`: `derive("i4i.99xlarge", None)` raises `DefinitionError`.
  - `test_catalogue_is_cached`: two `sizes("i4i")` calls make one `types` call; after `ttl_s` two.
  - `test_catalogue_failure_is_reported`: an `Ec2` whose `types` raises → `meta()` has
    `catalogue_error`, and `derive` raises `DefinitionError` that says the catalogue could not be read.
  - `test_zone_names_follow_the_cloud` (AWS half), `test_aws_tf_variables`, `test_aws_backend_config`.
- [ ] **Step 3: Run** them. Expected: FAIL, `No module named 'clouds.aws'`.
- [ ] **Step 4: Implement**, and make `get_cloud()` build `Aws(FixtureEc2() if settings.fake else Ec2(region), families)` for `cloud == "aws"`.
- [ ] **Step 5: Run** `make test`. Expected: all pass.

### Task 3: Families in the database and the API

**Files:**
- Modify: `backend/models.py` (`MachineFamily(name primary key, added_at)`), `backend/database.py`
  (table is created by `create_all`), `backend/main.py` (seed and load at start-up),
  `backend/routers/meta.py` or new `backend/routers/families.py`, `backend/schemas.py`
- Test: `backend/tests/test_families_api.py`

**Interfaces (produced):**
- `GET /api/families` → `[{"name","sizes":[…]}]`
- `POST /api/families {"name": "i3en"}` → 201 with the family and its sizes; 422 if the name is not
  `^[a-z][a-z0-9-]*$`; 404 "EC2 has no instance types named i9x.*" if none; 422 "no size of <family>
  has local NVMe storage" if none usable; 409 if already listed; 502 with the reason if the
  catalogue cannot be read; 409 "machine families are fixed on gcp" on GCP.
- `DELETE /api/families/{name}` → 204; 404 if not listed.
- Start-up: if the table is empty, insert `settings.machine_families`; then `cloud.families` = the table.
- `ClusterDefinition` on AWS: `disks` may be omitted and is filled from the type.

- [ ] **Step 1: Write the failing tests** (client fixture with `CM_CLOUD=aws`, `CM_FAKE=1`): the
  seed is `m7gd, i4i`; add `i3en` then it appears in `GET /api/meta` families; each error above;
  `test_removed_family_keeps_existing_clusters` (define with `i4i.2xlarge`, delete family `i4i`,
  `GET /api/clusters/{id}` still 200 with `derived`, and bring up succeeds against the stand-ins);
  `test_aws_definition_fills_disks`; families survive a restart (new app on the same database).
- [ ] **Step 2: Run.** Expected: FAIL, 404 on `/api/families`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `make test`. Expected: all pass.

### Task 4: The UI on AWS

**Files:**
- Modify: `frontend/src/api.js`, `frontend/src/pages/ClusterFormPage.jsx`,
  `frontend/src/pages/ClusterDetailPage.jsx`, `frontend/src/components/Layout.jsx`,
  `frontend/src/App.jsx`, `frontend/src/lib/format.js`, `frontend/src/lib/guidance.js`
- Create: `frontend/src/pages/FamiliesPage.jsx`, `frontend/src/pages/FamiliesPage.test.jsx`
- Modify: `scripts/run-local.sh`, `Makefile` (`make local CLOUD=aws`)

**Interfaces:** consumes `GET /api/meta` (`cloud`, `families`, `catalogue_error`), the families API.

- [ ] **Step 1: Write the failing tests:**
  - Form, `meta.cloud === 'aws'`: a Family select and a Size select; each size option reads like
    `i4i.4xlarge: 16 vCPUs, 128 GiB, 1 × 3,750 GB NVMe, x86_64`; there is no disk-count field;
    submitting sends `machine_type: 'i4i.4xlarge'` and no `disks`; `catalogue_error` is shown in an
    alert and Save is disabled.
  - Form, `meta.cloud === 'gcp'`: every existing form test passes unchanged.
  - Detail page: "Local NVMe per broker" shows `1 × 3,750 GB` from `derived.disks`/`disk_gb`, and
    the architecture is shown on AWS.
  - Families page: lists families with their sizes; Add posts the name and shows the new family;
    a 404/422/502 from the API is shown as its message; Remove asks first, then deletes.
  - The header shows "Machine families" only when `meta.cloud === 'aws'`.
- [ ] **Step 2: Run** `cd frontend && npx vitest run`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** `run-local.sh` reads `CM_CLOUD` and sets AWS-shaped stand-in values
  (`us-east-2`, zones `us-east-2a,us-east-2b,us-east-2c`, a `vpc-local` ID).
- [ ] **Step 4: Run** `make test`, then `make local CLOUD=aws` and walk through: add a family,
  define a cluster on `m7gd`, bring it up, add a broker, remove one, bring down. Expected: each
  works against the stand-ins. Then `make local` (GCP) once, the same walk.
