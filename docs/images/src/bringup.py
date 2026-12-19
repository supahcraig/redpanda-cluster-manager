import os

from lib import Svg

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

s = Svg(1280, 470, "What Bring up does",
        "Six steps: reserve capacity, create the machines, wait for the nodes, apply the Redpanda resource, "
        "the brokers start and set their rack to their node's zone, then Console. Every zone's reservation is made "
        "before any machine. A zone without capacity refuses in seconds and whatever was reserved is released; any "
        "zone tries the next one, and a three-zone cluster takes all three zones or none.")

s.text(32, 46, "What Bring up does", "t h", 21)
s.text(32, 70, "Capacity first, in every zone: a zone that has none refuses within seconds, and what was reserved is released.", "m", 13)

steps = [
    ("Reserve capacity", ["one in each zone, before", "any machine; billed from now"], "Terraform", "cloud", "b"),
    ("Create machines", ["node pool or Auto Scaling", "group · client rule"], "Terraform", "cloud", "b"),
    ("Wait for nodes", ["every broker machine", "joins and is Ready"], "Control plane", "cp", "a"),
    ("Apply the resource", ["namespace cm-<name>,", "then the Redpanda resource"], "Control plane", "cp", "a"),
    ("Brokers start", ["one per node; each sets", "its rack to its zone"], "Redpanda Operator", "chip", "t"),
    ("Start Console", ["its own Console;", "the cluster is running"], "Control plane", "cp", "a"),
]
W, G, X0, Y0, H = 184, 22, 32, 104, 172
for i, (title, rows, who, cls, tcls) in enumerate(steps):
    x = X0 + i * (W + G)
    s.comment(f"Step {i + 1}: {title}")
    s.rect(x, Y0, W, H, "panel", 10)
    s.badge(x + 24, Y0 + 26, i + 1)
    s.text(x + 42, Y0 + 31, title, "t h", 14)
    s.lines(x + 16, Y0 + 64, rows, "m", 12, 18)
    s.rect(x + 16, Y0 + H - 50, W - 32, 30, cls, 15)
    s.text(x + W / 2, Y0 + H - 30, who, tcls + " h", 12, "middle")
    if i < len(steps) - 1:
        s.path(f"M{x + W + 2},{Y0 + 30} L{x + W + G - 3},{Y0 + 30}", "ln", "arr")

s.comment("No capacity")
s.rect(32, 316, 410, 122, "warn", 10)
s.text(48, 342, "No capacity in a zone?", "t h", 14)
s.lines(48, 364, ["Refused within seconds; only reservations exist.",
                  "Any zone: the next of the install's zones is tried.",
                  "A named zone: fails and names the zone.",
                  "Three zones: all three released, then it fails."], "m", 12.5, 18)
s.path(f"M{X0 + 60},{Y0 + H} L{X0 + 60},314", "ln", "arr")
s.path(f"M{X0 + 130},314 L{X0 + 130},{Y0 + H + 2}", "ln", "arr", dash=True)
s.text(X0 + 138, Y0 + H + 26, "next zone", "m", 11.5)

s.comment("Recorded steps")
s.rect(464, 316, 784, 122, "panel", 10)
s.text(480, 342, "Every step is recorded and safe to run again", "t h", 14)
s.lines(480, 366, ["Reserving fails: what it made is released and confirmed gone. Later failures keep the machines; the page says what bills.",
                   "Bring down releases everything: the resource and its volumes, then the machines, reservation and client rule.",
                   "If the control plane restarts mid-step, the next run adopts what was made and releases a stale state lock."],
        "m", 12.5, 19)

open(os.path.join(OUT, "bring-up.svg"), "w").write(s.render())
