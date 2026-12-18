import os

from lib import Svg

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

s = Svg(1280, 420, "Who connects to what",
        "Kafka clients reach each broker on its node's IP at the cluster's NodePort; Prometheus scrapes the brokers' "
        "admin port. You reach the control plane through a load balancer that admits only your address, or a "
        "port-forward; another tool can be let in through a private load balancer. The control plane uses the "
        "brokers' admin API and rpk.")

s.text(32, 46, "Who connects to what, once a cluster is up", "t h", 21)
s.text(32, 70, "Everything that reaches the brokers must be in the cluster's client ranges: they are what its firewall rule or security group admits.", "m", 13)

s.comment("Clients")
s.rect(32, 108, 270, 96, "client", 10)
s.text(48, 134, "Kafka clients", "t h", 14)
s.lines(48, 158, ["OMB workers, or anything", "in the client ranges"], "m", 12.5, 18)
s.rect(32, 232, 270, 96, "client", 10)
s.text(48, 258, "Prometheus", "t h", 14)
s.lines(48, 282, ["this install's, or OMB's", "(targets are on the cluster page)"], "m", 12.5, 18)

s.comment("Cluster")
s.rect(440, 96, 380, 290, "rp", 12)
s.text(458, 122, "Redpanda cluster", "t h", 14)
s.text(580, 122, "alpha", "a h", 14)
for i, y in enumerate((140, 196, 252)):
    s.rect(458, y, 344, 44, "node", 8)
    s.rect(470, y + 10, 92, 24, "pod", 12)
    s.text(516, y + 26, f"redpanda-{i}", "w h", 11.5, "middle")
    s.text(574, y + 27, f"node 10.3.1.{11 + i} · rack = its zone", "m", 11.5)
s.rect(458, 310, 344, 60, "chip", 8)
s.text(472, 334, "Console", "t h", 13.5)
s.text(472, 354, "GCP: a port of the UI address · AWS: own load balancer", "m", 11.5)

s.path("M304,156 L438,156", "lna", "arra")
s.text(316, 146, "node IP : NodePort", "a h", 12)
s.text(316, 176, "one port per cluster", "m", 11.5)
s.path("M304,280 L438,280", "ln", "arr")
s.text(316, 270, "pod IP : 9644", "t h", 12)
s.text(316, 300, "metrics", "m", 11.5)

s.comment("Control plane and its callers")
s.rect(958, 232, 290, 96, "cp", 10)
s.text(974, 258, "Control plane", "a h", 14)
s.lines(974, 282, ["UI and API, in the host cluster's", "system nodes"], "m", 12.5, 18)
s.path("M956,262 L822,262", "ln", "arr")
s.text(838, 252, "admin API · rpk", "t h", 12)
s.path("M956,300 L822,330", "ln", "arr")
s.text(846, 336, "starts Console", "m", 11.5)

s.rect(958, 96, 138, 112, "client", 10)
s.text(972, 120, "You", "t h", 14)
s.lines(972, 142, ["public load", "balancer, your", "address only;", "or port-forward"], "m", 11.5, 16)
s.rect(1110, 96, 138, 112, "client", 10)
s.text(1124, 120, "Another tool", "t h", 14)
s.lines(1124, 142, ["private load", "balancer, only as", "an API caller"], "m", 11.5, 16)
s.path("M1027,210 L1027,230", "ln", "arr")
s.path("M1179,210 L1179,230", "ln", "arr")

open(os.path.join(OUT, "connections.svg"), "w").write(s.render())
