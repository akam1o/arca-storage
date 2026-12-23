# Ansible HA Storage Playbook

## Prerequisites
- Ansible 2.13+ (recommended)
- 2-node Linux cluster (RHEL 8/9, CentOS Stream 8/9, Rocky Linux 8/9, etc.)
- Root or sudo privileges on each node
- Network connectivity (inter-node communication, SSH)
- Required packages: `xfsprogs`, `parted`, `iproute2`
- `community.general` collection required
  - `ansible-galaxy collection install community.general`
- Node names (`node1`, `node2`) must be resolvable via DNS or `/etc/hosts` (for Pacemaker cluster setup)

## Directory Structure
- `ansible.cfg`: Ansible configuration
- `inventory.ini`: Sample 2-node inventory
- `group_vars/all.yml`: Common variables
- `host_vars/node1.yml`, `host_vars/node2.yml`: Node-specific variables
- `site.yml`: Main playbook

## Usage
1. Update IP addresses and user in `inventory.ini` according to your environment
2. Update device names and network settings in `group_vars/all.yml`
3. Execute

```bash
cd ansible
ansible-playbook -i inventory.ini site.yml
```

## Key Variables
- DRBD: `drbd_resource_name`, `drbd_device`, `drbd_disk`, `drbd_nodes`
- LVM: `lvm_vg_name`, `lvm_pv_devices`, `lvm_thinpool_name`
- Pacemaker: `pacemaker_cluster_name`, `pacemaker_nodes`
- NFS-Ganesha: `nfs_ganesha_export_dir`, `nfs_ganesha_export_clients`
- arca CLI: `arca_cli_install_method`, `arca_cli_download_url`, `arca_cli_download_checksum`

## Important Notes
- DRBD/LVM may destroy existing disk data - configure carefully.
- Change `pacemaker_hacluster_password` to an appropriate value.
- Set the same `drbd_shared_secret` value on all nodes and change it for production use (ansible-vault recommended).
- URL-based arca CLI installs require `arca_cli_download_checksum` by default; use unverified downloads only for trusted local development artifacts.
- Adjust NFS-Ganesha exports according to your requirements.
- This playbook is intended for initial bootstrap; runtime operations (creating SVMs/volumes/exports and Pacemaker resources) should be handled by `arca` by default.

### Preserve host VIPs with systemd-networkd

On interfaces managed by systemd-networkd, a restart (including one triggered
by an unattended OS update) can remove VIPs added by `IPaddr2` or `ip addr add`.
NFS clients then block even though the storage and NFS processes are healthy.

On **both storage nodes**, run `networkctl status <VIP interface>` and find
the `Network File` entry. Set its basename in the host or group variables:

```yaml
# Example for /run/systemd/network/10-netplan-eth0.network
common_networkd_vip_network_files:
  - 10-netplan-eth0.network
```

The common role writes a persistent drop-in under
`/etc/systemd/network/<basename>.d/90-arca-vip.conf` with
`[Network] KeepConfiguration=static`, then runs `networkctl reload` when it
changes. Netplan-generated files are not modified. Leave the list empty
(the default) for interfaces managed by NetworkManager or another service.
Verify that the installed systemd version supports `KeepConfiguration=static`.

To apply just this setting to an existing deployment:

```bash
ansible-playbook -i inventory.ini site.yml --tags networkd_vip
```

Confirm the drop-in is listed by `networkctl status <VIP interface>` and that
the VIP remains on the active node after a controlled networkd restart.
This preserves an existing VIP; it does not restore a missing VIP, assign it at
boot, or implement failover. Restore a missing VIP only on the verified active
storage node after checking for duplicate ownership. Do not add the VIP as a
permanent address on both nodes. Pacemaker or the manual switchover procedure
continues to control ownership.

### Boot recovery defaults

For a fresh manually managed two-node DRBD deployment (`pacemaker_bootstrap_enabled: false`), the `boot-recovery` role generates `/etc/arca-storage/boot-recovery.json` with the preferred node and filesystem UUIDs, then enables `arca-boot-recovery.service` on both nodes. Set `arca_boot_recovery_enabled: false` to disable it explicitly. Pacemaker-managed HA, single-node inventories, and existing deployments keep their current setting; package installation does not enable the unit.

- SVM/interface inputs: `arca_boot_recovery_svm`, `arca_boot_recovery_interface`, `arca_boot_recovery_vip`
- Preferred/standby nodes: `arca_boot_recovery_preferred_node`, `arca_boot_recovery_standby_node`
- State filesystem: `arca_boot_recovery_state_lv`, `arca_boot_recovery_state_mount`

The state LV and the SVM root filesystem must be mounted on the primary before recovery configuration is generated.

### Bootstrap-only Defaults

To avoid runtime drift, these are disabled by default in `group_vars/all.yml`:

- `pacemaker_bootstrap_enabled: true` (set false only for manually managed DRBD without Pacemaker)
- `pacemaker_create_resources: false`
- `nfs_ganesha_render_tenant_configs: false`
- `lvm_create_tenant_volume: false`
- `lvm_format_tenant_filesystem: false`

### Optional: Runtime provisioning via `arca`

If you still want Ansible to perform runtime provisioning, prefer calling `arca` (instead of direct `pcs`/template writes).

- Enable: `arca_runtime_enabled: true`
- Inputs: `arca_runtime_svms`, `arca_runtime_volumes`, `arca_runtime_exports`
- Tag: `arca_runtime`

Example:

```bash
ansible-playbook -i inventory.ini site.yml --tags arca_cli,arca_runtime \
  -e arca_runtime_enabled=true
```

## STONITH Configuration
By default, `pacemaker_enable_stonith: false` is set, but `site.yml` fails fast unless STONITH is enabled or `pacemaker_allow_stonith_disabled_for_lab: true` is explicitly set for an isolated lab. For production environments, enable STONITH:

1. Change `pacemaker_enable_stonith: true` in `group_vars/all.yml`
2. Manually create STONITH devices appropriate for your environment
   ```bash
   # Example: Using IPMI
   pcs stonith create fence_node1 fence_ipmilan \
     pcmk_host_list="node1" ipaddr="10.0.0.11" login="admin" passwd="password" \
     lanplus=1 cipher=1 op monitor interval=60s

   pcs stonith create fence_node2 fence_ipmilan \
     pcmk_host_list="node2" ipaddr="10.0.0.12" login="admin" passwd="password" \
     lanplus=1 cipher=1 op monitor interval=60s
   ```
3. Verify STONITH devices are working correctly
   ```bash
   pcs stonith show
   pcs stonith status
   ```

For detailed configuration procedures, refer to the documentation in `docs/` according to your fencing device environment.

## Testing

### Lint and Syntax Check

The playbooks include lint configurations for code quality:

```bash
# Install dependencies
pip install ansible-core>=2.13 ansible-lint yamllint

# Install Ansible collections
ansible-galaxy collection install -r requirements.yml

# Run yamllint
yamllint .

# Run ansible-lint
ansible-lint site.yml

# Run syntax check
ansible-playbook -i inventory.ini site.yml --syntax-check
```

### Molecule Integration Tests

Molecule tests are available for integration testing with Docker/Podman:

```bash
# Install Molecule
pip install molecule molecule-plugins[docker]

# Run all tests
molecule test

# Run specific test steps
molecule converge  # Apply playbook
molecule verify    # Run verification tests
molecule destroy   # Clean up
```

### Test Mode

For testing without making destructive changes, use `test_mode`:

```yaml
# In group_vars or inventory
test_mode: true
drbd_bootstrap_enabled: false
lvm_create_enabled: false
pacemaker_bootstrap_enabled: false
pacemaker_create_resources: false
```

### CI/CD

GitHub Actions automatically runs lint checks on every push and pull request. See `.github/workflows/ansible-lint.yml` for details.
