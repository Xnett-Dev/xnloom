---
name: incident-analysis
description: "Reconstruct an incident after the fact: build the timeline from evidence, follow the chain of events back to the root cause and write the incident report or postmortem."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Operations
  permissions: "read, run"
  triggers: ["incident", "postmortem", "post-mortem", "incident report", "timeline", "root cause analysis", "rca", "what happened"]
---
# Incident analysis

1. **Timeline.** Every signal with its time and source: alerts, metric changes, log lines, deploys, scheduled jobs, configuration changes,
   what people did. One time zone throughout.
2. **Earliest anomaly.** Find the first thing that was different. The loudest symptom (a 502 at the proxy) usually comes late in the chain.
3. **Causal chain.** For each later event, say how the earlier one caused it: disk fills, the database cannot write, queries wait, latency
   rises, the proxy times out, users get 502. A link you cannot explain is a gap; mark it, do not paper over it.
4. **Rule out the alternatives** out loud: deploys, network, load, a security event. Write what you checked and why it is out.
5. **Contributing factors.** Why could it happen, and why was it not caught earlier: no alert on growth, a restart that gave up, a limit
   nobody knew about.
6. **Remediation in order:** confirm the current state (read only), fix the cause, prove recovery with the check that showed the failure.
   Changes need the user's yes.
7. **Prevention:** one action per contributing factor, each with an outcome someone can test.

Report sections: summary (what, impact, duration), root cause, timeline, evidence, what was ruled out, remediation, prevention, open
questions. Keep it blameless: describe systems and decisions, not persons.

## Pitfalls
- Latency that climbs slowly before a failure points to something running out, not to a sudden break.
- Gaps in logs can come from a full disk or a stopped collector; check that before you suspect tampering.
- A deleted file that a process still holds open keeps its space until that process stops.
- Check that every piece of evidence fits the chain. Something that does not fit is either a second problem or a sign the chain is wrong.
