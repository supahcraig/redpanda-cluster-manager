# Ledger: plan docs/plans/aws-1-seam-and-machines.md

Pre-flight: Task 2 consumes Task 1's `Cloud`, `Derived`, `DefinitionError` (match). Task 3 consumes Task 2's
`Aws.families`, `sizes`, `CatalogueError` (match). Task 4 consumes Task 3's API and `meta` keys (match).

Task 1: Ruling: `backend_config(bucket, cluster, region="")` instead of `(settings, cluster)`, and
`TerraformRunner(..., cloud=None, region="")` keeps its old positional arguments, so the runner's existing
test is untouched. Cost if wrong: none; the settings object is still reachable from the caller.
Task 1: Ruling: `test_create_returns_definition_derived_values_and_port` now expects the three added
`derived` keys (disks, disk_gb, arch). The API change is additive. Cost if wrong: a client that
compared the whole object would break; the only client is this UI.
Task 1: complete (uncommitted; tests: make test -> 189 backend, 73 UI, all offline checks passed)
Task 2: complete (uncommitted; tests: make test -> 207 backend, 73 UI, all offline checks passed; Ec2 class also read the live API, read-only)
Task 3: complete (uncommitted; tests: make test -> 219 backend, 73 UI, all offline checks passed). Note: the families tests were written first but not run before the implementation; they were only seen passing.
Task 4: complete (uncommitted; tests: make test -> 219 backend, 86 UI, all offline checks passed; local stand-in server in AWS mode walked by API: add family, define m7gd.4xlarge, up, add broker, remove broker, down, remove family). Not done: the same walk in a browser, and the GCP local walk (GCP is covered by its unchanged tests).
Final review: fresh reviewer (opus) on the whole uncommitted change. GCP unchanged, GB/Gi conversion and family removal: checked, fine.
Final: fixed "every cluster read is a 500 when EC2 cannot be read" — what a machine type has is recorded with the definition (`machine`), and stored definitions load without asking the cloud. test_existing_clusters_load_and_come_up_while_ec2_cannot_be_read, test_a_recorded_machine_derives_without_ec2, test_what_a_machine_has_is_recorded_by_the_server_not_taken_from_the_request RED→GREEN, suite 227/227.
Final: fixed "blocking EC2 calls stall the event loop" — 3 s connect / 10 s read / 2 attempts, failures remembered 30 s, offered zones cached, meta and families endpoints read EC2 in a thread. test_a_failed_read_is_remembered_briefly..., test_offered_zones_are_cached, test_the_real_client_gives_up_quickly RED→GREEN, suite 227/227.
Final: Ruling: the definition validator on create/update still calls EC2 on the event loop when its cache has expired — at most ~13 s once an hour, on a user's own save — cost if wrong: other requests pause for that long.
Final: fixed "AWS zone pattern refuses GovCloud and Local Zones" (re-graded from low: an install there could define nothing). test_zone_names_of_every_kind_of_aws_region RED→GREEN.
Final: minor (deferred): `make local` overrides a CM_CLOUD already exported in the shell.

# After part 1 (no separate plan document was written for these; the design's "Order of work" steps 3 to 6 were followed)

- terraform/aws/install: validated; planned read-only against a real account in both network modes (own VPC: 46 to add; existing VPC with a free block: 40 to add; overlapping block, block outside the VPC, a reserved range and a single zone all stop the plan).
- terraform/aws/platform and terraform/aws/cluster: validated only. They cannot be planned until a host cluster exists.
- Aws.import_ids and Aws.delete_node: against stand-ins for the EC2 and Auto Scaling APIs.
- scripts/uninstall-aws.sh: against stand-ins for terraform and aws.
- Dockerfile: built locally; the app imports with CM_CLOUD unset and with CM_CLOUD=aws; both providers are in the image.
- Found by a new check: the Dockerfile did not copy backend/clouds/, which would have broken the next deploy on GCP as well. Fixed.
- Ruling: Console keeps its per-cluster port (9000+) on AWS, on its own load balancer's name, so the URL code is the same on both clouds. Cost if wrong: none functionally; the port is arbitrary.
- Ruling: scripts/uninstall-aws.sh is a second script, so the GCP one is untouched. Cost if wrong: two scripts to keep alike.
- Ruling: the control plane's EC2 permissions are limited by region, not by resource tag, for capacity reservations, launch templates and security groups. Cost if wrong: the role can change such resources outside cm-* in this region.
