import os

from lib import Svg

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

s = Svg(1280, 760, "How an install fits together",
        "The laptop runs the install and platform steps once. The host Kubernetes cluster runs the control plane, "
        "the Redpanda Operator and shared services; each Redpanda cluster adds its own broker machines and namespace, "
        "a capacity reservation per zone and a state object.")

s.text(32, 46, "An install, and what each Redpanda cluster adds", "t h", 21)
s.text(32, 70, "The laptop runs two steps once. After that the control plane does everything, one small Terraform module per cluster.", "m", 13)

# --- laptop ---
s.comment("Your laptop")
s.rect(32, 100, 224, 268, "laptop")
s.text(48, 126, "Your laptop · once", "t h", 14)
s.rect(48, 140, 192, 98, "chip", 8); s.badge(66, 160, 1)
s.text(84, 165, "Install", "t h", 14)
s.text(62, 190, "terraform/[aws/]install", "a mono", 12)
s.lines(62, 211, ["network · host cluster", "state bucket · roles"], "m", 12, 16)
s.rect(48, 252, 192, 100, "chip", 8); s.badge(66, 272, 2)
s.text(84, 277, "Platform", "t h", 14)
s.text(62, 302, "make deploy", "a mono", 12)
s.lines(62, 323, ["Helm: operator, storage,", "monitoring, control plane"], "m", 12, 16)

s.comment("You")
s.rect(32, 392, 224, 96, "client")
s.text(48, 420, "You, in a browser", "t h", 14)
s.lines(48, 444, ["UI and API: a load balancer", "for your address, or port-forward"], "m", 12, 17)

s.comment("Legend")
s.text(32, 530, "Lines", "t h", 13)
s.path("M32,553 L76,553", "ln", "arr"); s.text(86, 557, "creates or drives", "m", 12)
s.path("M32,579 L76,579", "lna", "arra"); s.text(86, 583, "Kafka traffic", "m", 12)
s.path("M32,605 L76,605", "lnb", "arrb", dash=True); s.text(86, 609, "consumes a reservation", "m", 12)
s.text(32, 650, "Every cluster: a namespace cm-<name>,", "m", 12)
s.text(32, 667, "its own machines and Kafka NodePort.", "m", 12)
s.text(32, 684, "No two clusters share a machine.", "m", 12)

# --- region ---
s.comment("Region")
s.rect(284, 92, 964, 648, "region", 14)
s.text(302, 116, "One region of one GCP project or AWS account", "m h", 12.5)

s.rect(304, 128, 680, 592, "vpc", 12)
s.text(320, 151, "VPC · its own, or the OMB rig's", "m h", 12.5)

s.rect(324, 164, 640, 456, "host", 12)
s.text(342, 190, "Host cluster", "t h", 15)
s.text(444, 190, "cm-host · GKE or EKS", "m mono", 12.5)

# system nodes
s.comment("System nodes")
s.rect(344, 204, 600, 118, "panel", 10)
s.text(360, 226, "System nodes", "m h", 12.5)
s.rect(360, 236, 176, 74, "cp", 8)
s.text(374, 259, "Control plane", "a h", 14)
s.lines(374, 279, ["UI · API · SQLite", "runs Terraform per cluster"], "m", 11.5, 16)
s.rect(548, 236, 130, 74, "chip", 8)
s.text(562, 259, "Redpanda", "t h", 14)
s.text(562, 278, "Operator", "t h", 14)
s.text(562, 298, "cluster scope", "m", 11.5)
s.rect(690, 236, 238, 74, "chip", 8)
s.lines(704, 258, ["cert-manager", "csi-driver-lvm · striped XFS", "Prometheus + Grafana"], "t", 12.5, 19)

# cluster alpha
s.comment("Redpanda cluster alpha")
s.rect(344, 338, 600, 186, "rp", 10)
s.text(360, 361, "Redpanda cluster", "t h", 14)
s.text(482, 361, "alpha", "a h", 14)
s.rect(360, 374, 196, 136, "chip", 8)
s.text(374, 396, "namespace cm-alpha", "t h mono", 12)
s.lines(374, 420, ["Redpanda resource", "Console", "Kafka NodePort 31100"], "m", 12.5, 20)

s.text(572, 396, "Broker machines · labelled and tainted for alpha", "m", 11.5)
for i, x in enumerate((572, 694, 816)):
    s.rect(x, 406, 112, 104, "node", 8)
    s.text(x + 12, 426, f"node {i + 1}", "m", 11.5)
    s.rect(x + 12, 436, 88, 24, "pod", 12)
    s.text(x + 56, 452, f"redpanda-{i}", "w h", 11.5, "middle")
    s.text(x + 12, 480, "rack =", "m", 11)
    s.text(x + 12, 496, "its zone", "t h", 11.5)

# cluster beta
s.comment("Redpanda cluster beta")
s.rect(344, 540, 330, 64, "rp", 10)
s.text(360, 564, "Redpanda cluster", "t h", 14)
s.text(482, 564, "beta", "a h", 14)
s.text(360, 586, "own machines, namespace cm-beta, NodePort", "m", 11.5)

# OMB
s.comment("OMB")
s.rect(324, 636, 640, 68, "client", 10)
s.text(342, 662, "OMB rig · optional", "t h", 14)
s.text(342, 684, "benchmark workers and their Prometheus, in the cluster's client ranges", "m", 12)

# --- cloud services ---
s.comment("Cloud services")
s.rect(1004, 164, 224, 196, "cloud", 10)
s.text(1020, 190, "Capacity reservations", "t h", 14)
s.lines(1020, 212, ["one per cluster, per zone", "made before any machine;", "a stockout fails in seconds"], "m", 12, 17)
s.rect(1020, 270, 192, 34, "chip", 6)
s.text(1032, 292, "alpha · us-east-2a · 3", "b mono", 11.5)
s.rect(1020, 312, 192, 34, "chip", 6)
s.text(1032, 334, "beta · us-east-2b · 1", "b mono", 11.5)

s.rect(1004, 380, 224, 108, "cloud", 10)
s.text(1020, 406, "State bucket", "t h", 14)
s.lines(1020, 428, ["GCS or S3", "one Terraform state", "object per cluster"], "m", 12, 17)

s.rect(1004, 508, 224, 112, "cloud", 10)
s.text(1020, 534, "Load balancers", "t h", 14)
s.lines(1020, 556, ["UI, Grafana, Console: only", "the allowed addresses", "API callers: private, optional"], "m", 12, 17)

# --- arrows ---
s.comment("Arrows")
s.path("M240,189 L322,189", "ln", "arr")                       # install -> host
s.path("M240,302 L292,302 L292,278 L342,278", "ln", "arr")     # platform -> system nodes
s.path("M256,440 L272,440 L272,330 L420,330 L420,312", "ln", "arr")   # you -> control plane
s.path("M448,310 L448,372", "ln", "arr")                       # control plane -> namespace
s.path("M613,310 L613,404", "ln", "arr")                       # operator -> brokers
s.text(621, 334, "brokers", "m", 11.5)
s.path("M944,250 L1002,250", "ln", "arr")                      # system -> reservations
s.text(950, 242, "apply", "m", 11)
s.path("M944,292 L974,292 L974,434 L1002,434", "ln", "arr")    # system -> bucket
s.text(978, 452, "state", "m", 11)
s.path("M1020,287 L954,287 L954,458 L930,458", "lnb", "arrb", dash=True)   # reservation consumed by brokers
s.path("M800,634 L800,512", "lna", "arra")                     # OMB -> brokers
s.text(808, 580, "Kafka: node IP : NodePort", "a", 12)

open(os.path.join(OUT, "architecture.svg"), "w").write(s.render())
