---
name: ansible-roles
description: "Write an Ansible role the standard way: folder layout, defaults, handlers, templates with validate, idempotence (a second run changes nothing) and check mode, tested with ansible-lint, --syntax-check and --check in a container."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Automation
  permissions: "read, edit, run"
  requires: ["ansible-automation"]
  triggers: ["ansible role", "ansible roles", "roles/", "tasks/main.yml", "defaults/main.yml", "handlers/main.yml", "meta/main.yml", "ansible-galaxy", "ansible-lint", "molecule", "idempotent", "idempotence", "check mode", "--syntax-check"]
  references: "Own text, informed by the Ansible documentation (roles, check mode, ansible-lint rules). Nothing copied."
---
# Ansible roles

Templates (read_skill, file=...): `templates/role-layout.md` (every file of a small role that installs and configures a service) and
`templates/site.yml`. General Ansible rules are in ansible-automation.

## Layout (only the folders you use)
```
roles/NAME/
  defaults/main.yml    every variable the user may change, prefixed NAME_, with a safe default
  vars/main.yml        values that are not meant to be changed (per OS: vars/RedHat.yml, vars/Debian.yml)
  tasks/main.yml       short; include_tasks for install.yml / configure.yml / service.yml when it grows
  handlers/main.yml    restart or reload, named "Restart NAME"
  templates/*.j2       with a "managed by Ansible" comment at the top
  meta/main.yml        galaxy_info (author, description, license, min_ansible_version, platforms) and dependencies
  README.md            what it does, its variables, an example playbook
```

## Rules that make a role safe to run again
1. Modules with full names (`ansible.builtin.package`, `.template`, `.service`, `.lineinfile`); every task has a `name`.
2. Desired state, not actions: `state: present`, `enabled: true`. `command`/`shell` only with `creates:`, `removes:` or `changed_when:`
   (and `check_mode: false` + `changed_when: false` for read-only commands whose output later tasks need).
3. Config files through `template` with `validate:` (`nginx -t -c %s`, `visudo -cf %s`, `sshd -t -f %s`) and `notify:` a handler,
   so the service restarts only when the file changed, once, at the end.
4. Modes as strings (`mode: "0644"`), owner and group set. Secrets from Vault, with `no_log: true`.
5. OS differences via `ansible_facts['os_family']` and `include_vars`, not copied tasks.
6. `become: true` only where it is needed (often the whole play).

## Common mistakes
- A `shell` task that reports `changed` on every run; `lineinfile` used for a whole file (use a template).
- Handlers that never run because the play failed later (use `--force-handlers` or `meta: flush_handlers` where order matters).
- Variables named `port` or `user` without prefix that collide with other roles.
- Unquoted `{{ var }}` at the start of a YAML value.

## Verify before you say it is done
Run each check that is installed. When a check program is missing and `podman` does not work here either, do not install
packages or hunt for a way around it: finish the work, give the user the exact command to run, and say it was not run.
1. `ansible-playbook -i localhost, -c local site.yml --syntax-check` and `ansible-lint` (no errors; explain any rule you skip).
2. `ansible-playbook ... --check --diff` against a throw-away target first: a container, e.g.
   `podman run -d --name role-test docker.io/library/almalinux:10 sleep infinity` and `-i role-test, -c podman` (podman connection
   from the `containers.podman` collection), or `molecule test` when the role has a molecule scenario.
3. Run it for real on that target **twice**: the second run must say `changed=0`. Then remove the test container.
Report the recap lines of both runs.
