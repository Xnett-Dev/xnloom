---
name: kubernetes-troubleshooting
description: "Find out why a Kubernetes workload does not start, restarts or cannot be reached, and review manifests."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Kubernetes
  permissions: "read, run"
  triggers: ["kubernetes", "kubectl", "helm", "pod", "crashloopbackoff", "imagepullbackoff", "ingress", "manifest"]
---
# Kubernetes

Say which context and namespace you work in (`kubectl config current-context`) before anything else. Read first; every change needs the user's yes.

1. `kubectl get pods -o wide`, then `kubectl describe pod NAME`: the events at the bottom usually name the cause.
2. By state:
   - **Pending:** no node fits (requests, taints, affinity) or a volume claim is not bound.
   - **ImagePullBackOff:** name, tag, or the pull secret.
   - **CrashLoopBackOff:** `kubectl logs NAME --previous`. Exit code 137 is usually memory (check `OOMKilled`), 1 is the program, 127 the command.
   - **Running, not ready:** the readiness probe: right port, path and time?
3. Not reachable: does the Service select any pod (`kubectl get endpointslices`)? Is `targetPort` the port the program listens on, on 0.0.0.0?
   Then the Ingress or Gateway, then network policies.
4. Change the source (chart, Git), not the live object: a hand edit is lost at the next rollout. `kubectl diff -f` first, then
   `kubectl rollout status`; `kubectl rollout undo` is the way back.

Manifests should have requests, a memory limit, probes, a fixed image version, and `runAsNonRoot` with no extra capabilities.
