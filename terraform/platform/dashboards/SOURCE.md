# Where these dashboards come from

`redpanda-ops.json` is `grafana-dashboards/Redpanda-Ops-Dashboard.json` from
redpanda-data/observability at commit a893cc87dc4f0d4e2a0231912542d724c7314d93 (Apache-2.0), unchanged.
It is the dashboard `rpk generate grafana-dashboard --dashboard operations` produces.

To update it, replace the file with a newer copy and change the commit above. Two things outside the
file depend on it, and a test checks both: its `uid` and its `self_managed_cluster` variable are
named in `backend/render.py`, which builds each cluster's link to Grafana.
