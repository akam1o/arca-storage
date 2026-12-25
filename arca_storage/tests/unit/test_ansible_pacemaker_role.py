"""Regression tests for the Ansible Pacemaker role."""


def test_pacemaker_role_validates_cluster_identifiers(repo_root):
    tasks = repo_root / "ansible/roles/pacemaker/tasks/main.yml"
    content = tasks.read_text(encoding="utf-8")

    assert "Validate Pacemaker cluster identifiers" in content
    assert "pacemaker_cluster_name is string" in content
    assert (
        "(pacemaker_cluster_name | string) is match('^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')"
        in content
    )
    assert "(pacemaker_nodes | length) >= 2" in content
    assert "reject('match', '^.{254,}$')" not in content
    assert "select('match', '^.{254,}$')" in content
    assert "must contain at least two unique DNS hostnames" in content


def test_pacemaker_role_uses_argv_for_bootstrap_pcs_commands(repo_root):
    tasks = repo_root / "ansible/roles/pacemaker/tasks/main.yml"
    content = tasks.read_text(encoding="utf-8")

    assert "pcs host auth {{ pacemaker_nodes" not in content
    assert "pcs cluster setup --name {{ pacemaker_cluster_name }}" not in content
    assert "pcs property set stonith-enabled={{" not in content
    assert content.count("argv:") >= 6
    assert "['pcs', 'host', 'auth']" in content
    assert "['pcs', 'cluster', 'setup', '--name', pacemaker_cluster_name]" in content
    assert '"stonith-enabled={{ pacemaker_enable_stonith' in content


def test_pacemaker_resources_use_argv_for_pcs_commands(repo_root):
    resources = repo_root / "ansible/roles/pacemaker/tasks/resources.yml"
    content = resources.read_text(encoding="utf-8")

    assert "ansible.builtin.command: >" not in content
    assert "ansible.builtin.command: pcs" not in content
    assert content.count("argv:") == 27
    assert "drbd_resource={{ drbd_resource_name }}" in content
    assert "device={{ pacemaker_fs_device | default" in content
    assert "ocf:local:NetnsVlan" not in content
    assert "ocf:{{ pacemaker_ra_vendor }}:NetnsVlan" in content
    assert "systemd:nfs-ganesha@{{ pacemaker_ganesha_instance" in content
    assert "- notify" in content
    assert "ms_drbd_r0" in content and "notify=true" in content
    assert "ocf:heartbeat:LVM-activate" in content
    assert "vg_access_mode=tagging" in content
    assert "fs_state" in content
    assert "api_tenant_a" in content
    assert "pacemaker_extra_filesystems" in content


def test_lvm_role_initializes_volume_list_filter(repo_root):
    tasks = (repo_root / "ansible/roles/lvm/tasks/main.yml").read_text(encoding="utf-8")
    group_vars = (repo_root / "ansible/group_vars/all.yml").read_text(encoding="utf-8")

    assert "Configure LVM volume_list filter for Pacemaker LVM-activate" in tasks
    assert "volume_list = [ ]" in tasks
    assert "pacemaker_manage_state_filesystem: true" in group_vars
    assert "pacemaker_manage_api_resource: true" in group_vars


def test_pacemaker_resources_validate_variable_inputs(repo_root):
    resources = repo_root / "ansible/roles/pacemaker/tasks/resources.yml"
    content = resources.read_text(encoding="utf-8")

    assert "Validate Pacemaker resource inputs" in content
    assert "pacemaker_fs_device | default" in content
    assert "^/dev/" in content
    assert "pacemaker_fs_directory | default('/exports/tenant_a')" in content
    assert "pacemaker_netnsvlan_vlan_id | default(100)" in content
    assert "pacemaker_netnsvlan_ip | default('192.168.10.5')" in content
    assert "pacemaker_netnsvlan_mtu | default(9000)" in content
    assert "pacemaker_ganesha_instance | default('tenant_a')" in content
    assert "safe systemd instance names" in content


def test_pacemaker_fencing_profiles_and_watchdog_preflight(repo_root):
    tasks = (repo_root / "ansible/roles/pacemaker/tasks/main.yml").read_text(
        encoding="utf-8"
    )
    fencing = (repo_root / "ansible/roles/pacemaker/tasks/fencing.yml").read_text(
        encoding="utf-8"
    )
    group_vars = (repo_root / "ansible/group_vars/all.yml").read_text(encoding="utf-8")

    assert "include_tasks: fencing.yml" in tasks
    assert "include_tasks: qdevice.yml" in tasks
    assert "stonith-watchdog-timeout" in tasks
    assert "fence_watchdog" in tasks
    assert "pacemaker_fencing_mode: none" in group_vars
    assert "pacemaker_fencing_mode" in group_vars
    assert "pacemaker_watchdog_timeout_seconds: 35" in group_vars
    assert "pacemaker_stonith_watchdog_timeout: 80" in group_vars
    assert "pacemaker_sbd_watchdog_timeout: 35" in group_vars
    assert 'pacemaker_watchdog_module: ""' in group_vars
    assert "pacemaker_sbd_packages" in group_vars
    assert 'pacemaker_qdevice_host: ""' in group_vars
    assert "in ['none', 'watchdog_qdevice']" in fencing
    assert "'watchdog'" not in fencing
    assert "Check watchdog device exists" in fencing
    assert "softdog" in fencing
    assert "sbd" in fencing
    assert "pacemaker_watchdog_module" in fencing
    assert "pacemaker_fencing_devices" not in fencing


def test_pacemaker_corosync_template_handles_two_node_and_qdevice(repo_root):
    template = (
        repo_root / "ansible/roles/pacemaker/templates/corosync.conf.j2"
    ).read_text(encoding="utf-8")

    assert (
        "(pacemaker_fencing_mode | default('none')) == 'watchdog_qdevice'" in template
    )
    assert "two_node: 1" in template
    assert "(pacemaker_nodes | length) + 1" in template


def test_pacemaker_qdevice_role_tasks_are_idempotent(repo_root):
    tasks = (repo_root / "ansible/roles/pacemaker/tasks/qdevice.yml").read_text(
        encoding="utf-8"
    )

    assert "pcs" in tasks
    assert "quorum" in tasks
    assert "device" in tasks
    assert "host={{ pacemaker_qdevice_host" in tasks
    assert "Remove corosync quorum device when not selected" in tasks
    assert "Add corosync quorum device" in tasks


def test_qnetd_role_and_playbook_cover_lightweight_tiebreaker(repo_root):
    playbook = (repo_root / "ansible/qnetd.yml").read_text(encoding="utf-8")
    defaults = (repo_root / "ansible/roles/qnetd/defaults/main.yml").read_text(
        encoding="utf-8"
    )
    tasks = (repo_root / "ansible/roles/qnetd/tasks/main.yml").read_text(
        encoding="utf-8"
    )
    inventory = (repo_root / "ansible/inventory.ini").read_text(encoding="utf-8")

    assert "hosts: qnetd" in playbook
    assert "corosync-qnetd" in defaults
    assert "qnetd_port: 5403" in defaults
    assert "1 vCPU, 256 MB RAM, 1 GB disk" in defaults
    assert "pcs" in tasks
    assert "qdevice" in tasks
    assert "timedatectl" in tasks
    assert "setup" in tasks
    assert "firewall-cmd" in tasks
    assert "# [qnetd]" in inventory


def test_qnetd_role_supports_active_passive_ha_with_keepalived_vip(repo_root):
    defaults = (repo_root / "ansible/roles/qnetd/defaults/main.yml").read_text(
        encoding="utf-8"
    )
    tasks = (repo_root / "ansible/roles/qnetd/tasks/main.yml").read_text(
        encoding="utf-8"
    )
    template = (
        repo_root / "ansible/roles/qnetd/templates/keepalived.conf.j2"
    ).read_text(encoding="utf-8")
    handler = (repo_root / "ansible/roles/qnetd/handlers/main.yml").read_text(
        encoding="utf-8"
    )
    readme = (repo_root / "ansible/README.md").read_text(encoding="utf-8")
    readme_ja = (repo_root / "ansible/README.ja.md").read_text(encoding="utf-8")

    assert "qnetd_ha_enabled: false" in defaults
    assert 'qnetd_vip: ""' in defaults
    assert "qnetd_vrrp_password" in defaults
    assert "qnetd_ha_primary" in defaults
    assert "qnetd_ha_secondary" in defaults
    assert "keepalived" in tasks
    assert "ansible.builtin.fetch" in tasks
    assert "qnetd_ha_primary" in tasks
    assert "qnetd_ha_secondary" in tasks
    assert "add-protocol=vrrp" in tasks
    assert "qnetd_notify_script_path" in tasks
    assert "qnetd_keepalived_dropin_path" in tasks
    assert "ExecStopPost" in tasks
    assert "enable_script_security" in template
    assert "script_user root" in template
    assert "notify_master" in template
    assert "notify_backup" in template
    assert "virtual_ipaddress" in template
    assert "qnetd_vip" in template
    assert "Reload keepalived" in handler
    assert "active/passive qnetd HA pair" in readme
    assert "アクティブ／パッシブ HA 構成" in readme_ja


def test_site_validates_fencing_profiles_and_boot_recovery_conflict(repo_root):
    playbook = (repo_root / "ansible/site.yml").read_text(encoding="utf-8")

    assert "Fail fast on invalid fencing configuration" in playbook
    assert (
        "Warn when watchdog fencing has no quorum device on two nodes" not in playbook
    )
    assert "Fail fast when fencing and boot recovery are both enabled" in playbook
    assert "pacemaker_fencing_mode" in playbook
    assert "pacemaker_stonith_effective_enabled" in playbook
