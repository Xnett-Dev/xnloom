# A small role: roles/chrony

Installs chrony, writes its configuration from a template that is checked before it is used, and keeps the service running.
A second run reports `changed=0`.

## roles/chrony/defaults/main.yml
```yaml
---
chrony_servers:
  - 0.pool.ntp.org
  - 1.pool.ntp.org
chrony_allow: []            # networks that may ask this host for time, e.g. ["192.0.2.0/24"]
chrony_makestep: "1.0 3"
```

## roles/chrony/vars/main.yml
```yaml
---
chrony_config_path: "{{ '/etc/chrony.conf' if ansible_facts['os_family'] == 'RedHat' else '/etc/chrony/chrony.conf' }}"
chrony_service: "{{ 'chronyd' if ansible_facts['os_family'] == 'RedHat' else 'chrony' }}"
```

## roles/chrony/tasks/main.yml
```yaml
---
- name: Install chrony
  ansible.builtin.package:
    name: chrony
    state: present

- name: Write the chrony configuration
  ansible.builtin.template:
    src: chrony.conf.j2
    dest: "{{ chrony_config_path }}"
    owner: root
    group: root
    mode: "0644"
    validate: chronyd -p -f %s
  notify: Restart chrony

- name: Keep chrony running and enabled
  ansible.builtin.service:
    name: "{{ chrony_service }}"
    state: started
    enabled: true
```

## roles/chrony/handlers/main.yml
```yaml
---
- name: Restart chrony
  ansible.builtin.service:
    name: "{{ chrony_service }}"
    state: restarted
```

## roles/chrony/templates/chrony.conf.j2
```jinja
# Managed by Ansible (role chrony). Local changes are overwritten.
{% for server in chrony_servers %}
pool {{ server }} iburst
{% endfor %}
driftfile /var/lib/chrony/drift
makestep {{ chrony_makestep }}
rtcsync
{% for network in chrony_allow %}
allow {{ network }}
{% endfor %}
```

## roles/chrony/meta/main.yml
```yaml
---
galaxy_info:
  author: example
  description: Time synchronisation with chrony
  license: Apache-2.0
  min_ansible_version: "2.15"
  platforms:
    - name: EL
      versions: ["9", "10"]
    - name: Debian
      versions: ["bookworm"]
dependencies: []
```
