---
name: prometheus-monitoring
description: "Set up monitoring with Prometheus: node_exporter on each host, scrape configs, alert rules that page only for real problems, blackbox uptime checks and Alertmanager, checked with promtool. For building it; reading graphs and firing alerts is the monitoring skill."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Monitoring
  permissions: "read, edit, run"
  requires: ["monitoring"]
  triggers: ["prometheus.yml", "node_exporter", "node exporter", "promtool", "alert rule", "alert rules", "alerting rule", "recording rule", "alertmanager.yml", "blackbox", "blackbox_exporter", "uptime check", "scrape config", "scrape_configs", "set up monitoring", "overvåking"]
  references: "Own text, informed by the Prometheus, Alertmanager, node_exporter and blackbox_exporter documentation. Nothing copied."
---
# Prometheus monitoring

Templates (read_skill, file=...): `templates/prometheus.yml`, `templates/alerts.yml`, `templates/blackbox.yml`.

## Build it in this order
1. **node_exporter** on every host (package or the official binary as a systemd service, see systemd-services), port 9100, reachable only
   from the Prometheus server (firewall). Containers: cAdvisor; apps: their own `/metrics`.
2. **prometheus.yml:** `global: scrape_interval: 30s`, `evaluation_interval: 30s`; one `job_name` per kind of target (`node`,
   `blackbox`, the app); `static_configs` or file-based discovery (`file_sd_configs`) so hosts are added without a restart;
   a label such as `env` on targets. `rule_files:` points at the alert files; `alerting:` at Alertmanager.
3. **Retention and disk:** `--storage.tsdb.retention.time=30d` (and/or `.size`); about 1-2 bytes per sample. Watch the disk it writes to.
4. **Alert rules** for symptoms people care about, each with `for:` (so a blip does not page), `labels: severity`, and
   `annotations: summary/description` naming the host and value:
   - target down: `up == 0` for 5m;
   - disk will fill: `predict_linear(node_filesystem_avail_bytes{fstype!~"tmpfs|overlay"}[6h], 24*3600) < 0`;
   - disk almost full: available below 10 %; memory: `node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes < 0.05`;
   - a site down: `probe_success == 0` for 2m; certificate soon expired: `probe_ssl_earliest_cert_expiry - time() < 14*86400`.
5. **Uptime checks:** blackbox_exporter with an `http_2xx` module; Prometheus passes the URL as `__param_target` (see template).
6. **Alertmanager:** `route` grouped by `alertname` and `instance`, a receiver (mail, ntfy, chat webhook), `repeat_interval: 4h`,
   inhibit warnings while a critical alert for the same instance fires. A dead man's switch (an always-firing alert to an outside
   service) tells you when monitoring itself is down.
7. **Grafana:** add Prometheus as a data source, import a node_exporter dashboard, keep dashboards in files under version control.

## Common mistakes
- Alerts without `for:`, or on causes (CPU 90 %) instead of symptoms; nobody reads them after a week.
- High-cardinality labels (user ids, full URLs) that blow up memory.
- `rate()` over a range shorter than two scrape intervals; `rate` on a gauge.
- Exporters open to the internet.

## Verify before you say it is done
Run each check that is installed. When a check program is missing and `podman` does not work here either, do not install
packages or hunt for a way around it: finish the work, give the user the exact command to run, and say it was not run.
1. `promtool check config prometheus.yml` (it checks the rule files too) and `promtool check rules alerts.yml`: both `SUCCESS`.
   In a container: `podman run --rm -v "$PWD":/w:ro,Z --entrypoint promtool docker.io/prom/prometheus check config /w/prometheus.yml`.
   `amtool check-config alertmanager.yml` for Alertmanager.
2. After a reload (`curl -X POST localhost:9090/-/reload` with `--web.enable-lifecycle`, or a restart): Status > Targets all `UP`;
   query `up` returns every target.
3. Test an alert: stop node_exporter on a test host and watch it go pending, then firing, then reach the receiver.
Report the promtool output and what the targets page showed.
