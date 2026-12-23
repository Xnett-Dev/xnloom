---
name: monitoring
description: "Use Prometheus metrics, Alertmanager alerts and Loki logs to find out what happened, when it began and whether it is still going on. For a firing alert, a graph that changed or a gap in the data."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Monitoring
  permissions: "read, run, network"
  triggers: ["prometheus", "promql", "alertmanager", "loki", "logql", "grafana", "alert", "metric", "firing", "scrape"]
---
# Monitoring

Monitoring answers three questions: what changed, when did it start, and is it still happening. This is reading only. Silencing an
alert or changing a rule needs the user's yes.

1. **Start from the alert:** its labels (job, instance, service), when it started firing, the rule's expression and its `for` time.
   Alertmanager lists active and silenced alerts (`amtool alert query`, or its `/api/v2/alerts` endpoint).
2. **Query the rule's own expression** over a window that begins well before the alert, for example two hours with a one-minute step
   (`/api/v1/query_range`). A sudden step and a slow climb have different causes.
3. **Find the first moment something was different.** Look at cause metrics (saturation of CPU, memory, disk, connections; restarts;
   deploy times) before symptom metrics (latency, error rate). An alert on a symptom rarely names its cause.
4. **Read the logs of the same service in the same minutes.** In Loki, for example `{job="api"} |= "error"` over the window from step 3.
   Quote the line that matches the change, with its time.
5. **Gaps are not zeros.** `up == 0` or no data means the scrape failed. Check whether the target, the network to it or the monitoring
   itself was down before you read anything into the missing values (see outage-triage).
6. **Answer:** what happened, from when to when (with the time zone), the evidence (query and value, log line), whether it still fires,
   and what would make it resolve.

## PromQL notes
- `rate()` and `increase()` only on counters, over a window at least four times the scrape interval.
- "Full within a day": `predict_linear(node_filesystem_avail_bytes[6h], 86400) < 0`. A rate that is speeding up makes this too hopeful.
- "Is this normal for this hour?": compare with the same expression and `offset 1d` or `offset 7d`.
- Many series with few samples each usually mean a label with too many values (a user ID, a full URL); say so rather than query them all.
