"""Regression tests for the Ansible boot-recovery role."""


def test_boot_recovery_defaults_and_explicit_disable(repo_root):
    defaults = (repo_root / "ansible/roles/boot-recovery/defaults/main.yml").read_text(
        encoding="utf-8"
    )
    group_vars = (repo_root / "ansible/group_vars/all.yml").read_text(encoding="utf-8")

    assert "arca_boot_recovery_enabled: true" in defaults
    assert "arca_boot_recovery_enabled: true" in group_vars
    assert "Set to false to disable explicitly" in defaults


def test_boot_recovery_only_runs_for_fresh_manual_two_node_pairs(repo_root):
    tasks = (repo_root / "ansible/roles/boot-recovery/tasks/main.yml").read_text(
        encoding="utf-8"
    )
    site = (repo_root / "ansible/site.yml").read_text(encoding="utf-8")
    drbd = (repo_root / "ansible/roles/drbd/tasks/main.yml").read_text(encoding="utf-8")

    assert "and not (pacemaker_bootstrap_enabled | default(true) | bool)" in tasks
    assert "and (ansible_play_hosts_all | length == 2)" in tasks
    assert "and not (drbd_preexisting_metadata | default(true) | bool)" in tasks
    assert "and not arca_boot_recovery_config.stat.exists" in tasks
    assert "drbd_preexisting_metadata" in drbd
    assert "role: boot-recovery" in site
    assert "tags: [boot_recovery]" in site
    assert "when: pacemaker_bootstrap_enabled | default(true) | bool" in site


def test_boot_recovery_registers_preferred_node_and_filesystem_uuids(repo_root):
    tasks = (repo_root / "ansible/roles/boot-recovery/tasks/main.yml").read_text(
        encoding="utf-8"
    )
    template = (
        repo_root / "ansible/roles/boot-recovery/templates/boot-recovery.json.j2"
    ).read_text(encoding="utf-8")

    assert "inventory_hostname == arca_boot_recovery_preferred_node" in tasks
    assert "inventory_hostname == arca_boot_recovery_standby_node" in tasks
    assert "blkid" in tasks
    assert "- UUID" in tasks
    assert "findmnt" in tasks
    assert "--mountpoint" in tasks
    assert "arca_boot_recovery_state_uuid" in tasks
    assert "arca_boot_recovery_root_uuid" in tasks
    assert "arca_boot_recovery_data_uuids" in tasks
    assert '"preferred": "{{ arca_boot_recovery_preferred_node }}"' in template
    assert '"standby": "{{ arca_boot_recovery_standby_node }}"' in template
    assert '"mounts": [' in template


def test_boot_recovery_enables_service_without_starting_it(repo_root):
    tasks = (repo_root / "ansible/roles/boot-recovery/tasks/main.yml").read_text(
        encoding="utf-8"
    )

    assert "name: Enable boot recovery service" in tasks
    assert "enabled: true" in tasks
    assert "daemon_reload: true" in tasks
    assert "state: started" not in tasks
    assert "state: restarted" not in tasks
    assert "name: Disable boot recovery service when explicitly configured off" in tasks
    assert "enabled: false" in tasks


def test_boot_recovery_script_packages_and_unit_match(repo_root):
    rules = (repo_root / "packaging/debian/debian/rules").read_text(encoding="utf-8")
    spec = (repo_root / "packaging/rpm/arca-storage.spec").read_text(encoding="utf-8")
    unit = (
        repo_root
        / "arca_storage/arca_storage/resources/systemd/arca-boot-recovery.service"
    ).read_text(encoding="utf-8")

    assert "contrib/boot_recovery/arca_boot.py" in rules
    assert "usr/libexec/arca-storage/arca_boot.py" in rules
    assert "arca-boot-recovery.service" in rules
    assert "contrib/boot_recovery/arca_boot.py" in spec
    assert "%{_prefix}/libexec/arca-storage/arca_boot.py" in spec
    assert "%{_unitdir}/arca-boot-recovery.service" in spec
    assert (
        "ExecStart=/usr/bin/python3 -I /usr/libexec/arca-storage/arca_boot.py" in unit
    )
    assert "ConditionPathExists=/etc/arca-storage/boot-recovery.json" in unit
    assert "ConditionPathExists=!/etc/arca-storage/boot-recovery.hold" in unit


def test_boot_recovery_is_disabled_when_fencing_is_enabled(repo_root):
    tasks = (repo_root / "ansible/roles/boot-recovery/tasks/main.yml").read_text(
        encoding="utf-8"
    )

    assert "and (pacemaker_fencing_mode | default('none')) == 'none'" in tasks
    assert "Disable boot recovery service when fencing is enabled" in tasks
