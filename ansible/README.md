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

### Pacemaker-managed resources

When `pacemaker_create_resources: true`, the role creates a group containing `lvm_vg` (`LVM-activate` with `vg_access_mode=tagging`), the DRBD clone with `notify=true` and a notify operation, the state filesystem (`fs_state`), the tenant filesystem, optional extra filesystems, the network namespace VLAN, the API systemd resource (`api_tenant_a`), and NFS-Ganesha. The `lvm` role initializes `activation/volume_list = [ ]` in `/etc/lvm/lvm.conf`, which `LVM-activate` requires for exclusive activation without clvmd.

Add runtime data volume mounts with `pacemaker_extra_filesystems`:

```yaml
pacemaker_extra_filesystems:
  - name: fs_data_tenant_a
    device: /dev/vg_pool_01/vol-victoriametrics-data-4ba7e850b27cd320
    directory: /exports/victoriametrics/data
    fstype: xfs
```

Set `pacemaker_manage_state_filesystem: false` or `pacemaker_manage_api_resource: false` to skip those resources.

## STONITH Configuration
By default, `pacemaker_enable_stonith: false` and `pacemaker_fencing_mode: none` are set, and `site.yml` fails fast unless STONITH is enabled or `pacemaker_allow_stonith_disabled_for_lab: true` is explicitly set for an isolated lab.

### Fencing profiles

Select `pacemaker_fencing_mode` in `group_vars/all.yml`:

| Profile | Use |
|---|---|
| `none` | Lab only (requires explicit lab opt-out). |
| `watchdog_qdevice` | **Recommended two-node profile**: watchdog-only fencing plus a lightweight corosync-qnetd tie-breaker to prevent split brain on network partitions. |

For `watchdog_qdevice`, each VM needs a watchdog device (for example QEMU `i6300esb` or virtio-watchdog). The role checks `/dev/watchdog` and rejects `softdog` unless `pacemaker_allow_softdog_watchdog_for_lab=true`. On Proxmox/KVM VMs, set `pacemaker_watchdog_module: i6300esb` so the role loads the module and installs a boot-time loader (Ubuntu kernels blacklist `i6300esb` for automatic loading). The role also installs SBD, sets `SBD_WATCHDOG_TIMEOUT` to `pacemaker_sbd_watchdog_timeout` (default 35s, above qdevice's 30s sync timeout), enables SBD, and sets `stonith-watchdog-timeout` to `pacemaker_stonith_watchdog_timeout` (default 80s, above the SBD timeout). After changing these values on an existing cluster, restart Pacemaker so SBD starts and Pacemaker picks up the watchdog device.

### QDevice / qnetd tie-breaker

`watchdog_qdevice` adds a corosync quorum device. qnetd is lightweight and only returns a vote: **1 vCPU, 256 MB RAM, 1 GB disk**, with TCP 5403 reachable from both cluster nodes, time synchronization enabled, and a failure domain separate from both storage nodes.

Configure qnetd on a third host (not either storage node):

```bash
ansible-playbook -i inventory.ini qnetd.yml
```

The `qnetd` group in `inventory.ini` is commented out by default. On the next playbook run the Pacemaker role installs `corosync-qdevice`, renders the Corosync quorum settings, and runs `pcs quorum device add` from the bootstrap node.

One qnetd host can serve **multiple two-node storage clusters**. The `qnetd` role is idempotent and only sets up the provider once; each cluster then adds the same qnetd host with `pcs quorum device add` (the Pacemaker role does this automatically). Requirements when sharing:

- Every cluster must have a unique `pacemaker_cluster_name` (qnetd identifies clusters by name).
- Every cluster node must be able to reach TCP 5403 on the qnetd host.
- qnetd remains a shared failure domain: if it is down, all clusters lose their extra vote and degrade the same way (healthy pairs stay quorate; a partition while qnetd is down self-fences both sides). Keep it in a failure domain separate from all storage nodes and monitor it.

If qnetd fails while both nodes are healthy, quorum is still maintained (2 of 3 votes). If the network partitions while qnetd is down, both nodes lose quorum and self-fence, preventing split brain at the cost of availability.

### Optional: active/passive qnetd HA pair

For multiple clusters sharing one qnetd, qnetd itself can be made active/passive with two hosts, keepalived VRRP, and a floating VIP. Set `qnetd_ha_enabled: true` and define exactly two hosts in the `[qnetd]` group:

```yaml
qnetd_ha_enabled: true
qnetd_vip: 192.0.2.20
qnetd_vip_prefix: 24
qnetd_vip_interface: eth0
qnetd_vrrp_router_id: 51
qnetd_vrrp_password: "{{ vault_qnetd_vrrp_password }}"  # max 8 chars for VRRP auth
```

The role sets up the qdevice provider on the primary, syncs `/etc/corosync/qnetd` to the secondary, and uses keepalived notify scripts so only the VIP holder runs `corosync-qnetd`. Point `pacemaker_qdevice_host` at `qnetd_vip` (not either host) from every storage cluster.

State sync notes:

- Re-run `ansible-playbook -i inventory.ini qnetd.yml` after adding a new cluster to qnetd so certificates/state are copied to the passive node.
- Failover is active/passive; do not run two independent qnetd instances behind a load balancer.

### CLI

The `arca bootstrap pacemaker-cluster` command accepts the same profiles:

```bash
arca bootstrap pacemaker-cluster --cluster-name ha_cluster --nodes "node1 node2" \
  --fencing-mode watchdog_qdevice --qdevice-host qnetd.example.local
arca bootstrap qnetd   # run on the qnetd host
```

### Boot recovery interaction

Do not arm `arca-boot-recovery` together with a fencing profile. `site.yml` fails fast when both are enabled for a manually managed DRBD pair, and the boot-recovery role disables the service when `pacemaker_fencing_mode != none`.

For detailed design and validation scenarios, see `docs/watchdog-fencing-qdevice.ja.md`.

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
