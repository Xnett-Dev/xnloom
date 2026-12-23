---
name: ansible-automation
description: "Write and correct Ansible playbooks and roles that can run twice and can be checked before they change anything."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Ansible
  permissions: "read, edit, run"
  triggers: ["ansible", "playbook", "inventory", "role", "jinja"]
---
# Ansible

- Use modules with their full name (`ansible.builtin.template`). `command` and `shell` are the last resort and then need `creates`, `removes` or
  `changed_when`, otherwise every run reports a change.
- A second run must report `changed=0`. Prove it.
- Defaults in `defaults/main.yml`, with the role's name as prefix. Secrets in Vault or a lookup, and `no_log: true` on tasks that handle them.
- Restart services through handlers. Use the `validate` option of `template` and `copy` for files a service cannot start without.
- Quote values YAML would change: `"yes"`, `"0644"`, versions such as `"1.10"`. A value that starts with `{{` must be quoted whole.
- Many hosts: `serial`, and a health check before the next batch. `run_once` and `delegate_to` for work that belongs in one place.

Order of checking: `ansible-playbook --syntax-check`, `ansible-lint`, `--check --diff --limit ONE_HOST`, then one host for real, then the rest.
`--check` skips `command` and `shell`, so later tasks that need their result may fail there without being wrong. Ask before a run that
restarts services or reboots, and name the hosts.
