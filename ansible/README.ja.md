# Ansible HA Storage Playbook

## 前提条件
- Ansible 2.13+ (推奨)
- 管理対象は2ノードのLinux (RHEL 8/9, CentOS Stream 8/9, Rocky Linux 8/9など)
- 各ノードにrootまたはsudo権限が必要
- ネットワーク接続（ノード間通信、SSH）
- 必要なパッケージ: `xfsprogs`, `parted`, `iproute2`
- `community.general` コレクションが必要
  - `ansible-galaxy collection install community.general`
- ノード名（`node1`, `node2`）がDNSまたは`/etc/hosts`で解決できること（Pacemakerクラスター構築のため）

## ディレクトリ構成
- `ansible.cfg`: Ansible設定
- `inventory.ini`: 2ノードのサンプルインベントリ
- `group_vars/all.yml`: 共通変数
- `host_vars/node1.yml`, `host_vars/node2.yml`: ノード固有の変数
- `site.yml`: メインプレイブック

## 使い方
1. `inventory.ini` のIPとユーザーを環境に合わせて更新
2. `group_vars/all.yml` のデバイス名やネットワーク設定を更新
3. 実行

```bash
cd ansible
ansible-playbook -i inventory.ini site.yml
```

## 主要な変数
- DRBD: `drbd_resource_name`, `drbd_device`, `drbd_disk`, `drbd_nodes`
- LVM: `lvm_vg_name`, `lvm_pv_devices`, `lvm_thinpool_name`
- Pacemaker: `pacemaker_cluster_name`, `pacemaker_nodes`
- NFS-Ganesha: `nfs_ganesha_export_dir`, `nfs_ganesha_export_clients`
- arca CLI: `arca_cli_install_method`, `arca_cli_download_url`, `arca_cli_download_checksum`

## 注意事項
- DRBD/LVMは既存ディスクを破壊する可能性があるため慎重に設定してください。
- `pacemaker_hacluster_password` は適切な値に変更してください。
- `drbd_shared_secret` は全ノードで同じ値を設定し、本番環境では必ず変更してください（ansible-vault推奨）。
- URL 経由で arca CLI をインストールする場合、デフォルトで `arca_cli_download_checksum` が必須です。検証なしのダウンロードは、信頼済みのローカル開発用アーティファクトに限定してください。
- NFS-Ganeshaのエクスポートは要件に合わせて調整してください。
- このプレイブックは初期ブートストラップ用途を想定しています。SVM/Volume/Export の作成や Pacemaker リソース作成などのランタイム操作は、デフォルトでは `arca` 側で実施してください。

### systemd-networkd によるホスト VIP の削除を防ぐ

systemd-networkd が管理するインターフェイスでは、OS の自動更新などに伴う
再起動で、`IPaddr2` や `ip addr add` が追加した VIP が削除されることがあります。
この場合、ストレージや NFS プロセスが正常でも NFS クライアントが応答待ちになります。

**両ストレージノード**で `networkctl status <VIP のインターフェイス>` を実行し、
`Network File` に表示されるファイルの basename をホスト変数またはグループ変数に指定します。

```yaml
# /run/systemd/network/10-netplan-eth0.network の場合
common_networkd_vip_network_files:
  - 10-netplan-eth0.network
```

common ロールが `/etc/systemd/network/<basename>.d/90-arca-vip.conf` に
`[Network] KeepConfiguration=static` を設定し、変更時に `networkctl reload` を実行します。
Netplan の生成ファイルは編集しません。NetworkManager などが管理する場合は、
デフォルトの空リストのままにしてください。導入済みの systemd が
`KeepConfiguration=static` に対応していることも確認してください。

既存環境にこの設定だけを適用する場合：

```bash
ansible-playbook -i inventory.ini site.yml --tags networkd_vip
```

`networkctl status <VIP のインターフェイス>` に drop-in が表示されることと、
計画的な networkd 再起動後も稼働系の VIP が保持されることを確認します。
この設定は既存 VIP の保持のみを行い、消失した VIP の復元、OS 起動時の割り当て、
自動フェイルオーバーは行いません。消失時は重複所有がないことを確認し、
確認済みの稼働系にだけ VIP を復元してください。両台に VIP を固定設定しないでください。
VIP の所有権は引き続き Pacemaker または手動切り替え手順で管理します。

### 起動リカバリのデフォルト

新規に構築する手動管理の2ノードDRBD構成（`pacemaker_bootstrap_enabled: false`）では、`boot-recovery` ロールが優先ノードとファイルシステムUUIDを含む `/etc/arca-storage/boot-recovery.json` を生成し、両ノードで `arca-boot-recovery.service` を有効化します。明示的に無効化する場合は `arca_boot_recovery_enabled: false` を設定してください。Pacemaker管理のHA、単一ノード、既存環境のアップグレードでは現在の設定を維持します。パッケージインストールだけではユニットを有効化しません。

- SVM/インターフェイス: `arca_boot_recovery_svm`, `arca_boot_recovery_interface`, `arca_boot_recovery_vip`
- 優先/待機ノード: `arca_boot_recovery_preferred_node`, `arca_boot_recovery_standby_node`
- 状態ファイルシステム: `arca_boot_recovery_state_lv`, `arca_boot_recovery_state_mount`

リカバリ設定を生成する前に、プライマリ上で状態LVとSVMルートファイルシステムがマウントされている必要があります。

### ブートストラップ向けのデフォルト

ランタイムでのドリフトを避けるため、`group_vars/all.yml` ではデフォルトで以下を無効化しています：

- `pacemaker_bootstrap_enabled: true`（Pacemakerを使わない手動DRBD構成のみfalse）
- `pacemaker_create_resources: false`
- `nfs_ganesha_render_tenant_configs: false`
- `lvm_create_tenant_volume: false`
- `lvm_format_tenant_filesystem: false`

### オプション: `arca` 経由でのランタイム構築

Ansible でランタイム構築も行いたい場合は、`pcs` を直接叩いたりテンプレートを書き込むのではなく、`arca` を実行する方針を推奨します。

- 有効化: `arca_runtime_enabled: true`
- 入力: `arca_runtime_svms`, `arca_runtime_volumes`, `arca_runtime_exports`
- タグ: `arca_runtime`

例:

```bash
ansible-playbook -i inventory.ini site.yml --tags arca_cli,arca_runtime \
  -e arca_runtime_enabled=true
```

### Pacemaker 管理リソース

`pacemaker_create_resources: true` の場合、ロールは `lvm_vg`（`LVM-activate`, `vg_access_mode=tagging`）、`notify=true` と notify 操作を持つ DRBD クローン、状態ファイルシステム（`fs_state`）、テナントファイルシステム、追加ファイルシステム、NetnsVlan、API の systemd リソース（`api_tenant_a`）、NFS-Ganesha をグループとして作成します。`lvm` ロールは `LVM-activate` の排他アクティベーションに必要な `activation/volume_list = [ ]` を `/etc/lvm/lvm.conf` に設定します。

実行時のデータボリュームマウントは `pacemaker_extra_filesystems` で追加できます：

```yaml
pacemaker_extra_filesystems:
  - name: fs_data_tenant_a
    device: /dev/vg_pool_01/vol-victoriametrics-data-4ba7e850b27cd320
    directory: /exports/victoriametrics/data
    fstype: xfs
```

`pacemaker_manage_state_filesystem: false` や `pacemaker_manage_api_resource: false` でそれぞれのリソース作成をスキップできます。

## STONITH設定
デフォルトでは `pacemaker_enable_stonith: false` と `pacemaker_fencing_mode: none` に設定されており、`site.yml` は STONITH が有効か、隔離された検証環境向けに `pacemaker_allow_stonith_disabled_for_lab: true` が明示されていない限り fail-fast します。

### フェンシングプロファイル

`group_vars/all.yml` の `pacemaker_fencing_mode` で方式を選択します：

| プロファイル | 用途 |
|---|---|
| `none` | ラボ専用（明示的な opt-out が必要） |
| `watchdog_qdevice` | **2ノード本番の推奨構成**。watchdog-only fencing に軽量な corosync-qnetd のタイブレーカーを追加し、ネットワーク分断時のスプリットブレインを防ぐ |

`watchdog_qdevice` では各 VM に watchdog デバイス（QEMU の `i6300esb` や virtio-watchdog など）が必要です。ロールは `/dev/watchdog` を検証し、`pacemaker_allow_softdog_watchdog_for_lab=true` でない限り `softdog` を拒否します。Proxmox/KVM VM では `pacemaker_watchdog_module: i6300esb` を設定すると、モジュールのロードと起動時ローダーのインストールを行います（Ubuntu カーネルは `i6300esb` を自動ロード対象から外しています）。またロールは SBD をインストールし、`SBD_WATCHDOG_TIMEOUT` を `pacemaker_sbd_watchdog_timeout`（デフォルト 35 秒、qdevice の 30 秒 sync_timeout より大きい値）、SBD を有効化し、`stonith-watchdog-timeout` を `pacemaker_stonith_watchdog_timeout`（デフォルト 80 秒、SBD タイムアウトより大きい値）に設定します。既存クラスタで値を変更した後は Pacemaker を再起動して SBD を起動し、watchdog デバイスを認識させてください。

### QDevice / qnetd タイブレーカー

`watchdog_qdevice` は corosync の quorum device を追加します。qnetd は票を返すだけの軽量デーモンで、**1 vCPU / 256 MB RAM / 1 GB ディスク**、クラスタノードから TCP 5403 に到達可能、時刻同期有効、両ストレージノードとは別の障害ドメインに置きます。

3台目のホスト（ストレージノード以外）で qnetd を設定します：

```bash
ansible-playbook -i inventory.ini qnetd.yml
```

`inventory.ini` の `qnetd` グループはデフォルトでコメントアウトされています。次回のプレイブック実行で Pacemaker ロールが `corosync-qdevice` をインストールし、Corosync の quorum 設定をレンダリングし、ブートストラップノードから `pcs quorum device add` を実行します。

1 台の qnetd ホストは**複数の 2 ノードストレージクラスタで共有できます**。`qnetd` ロールは冪等で、プロバイダのセットアップは初回のみ実行されます。各クラスタは同じ qnetd ホストを `pcs quorum device add` で追加します（Pacemaker ロールが自動で行います）。共有時の条件：

- クラスタ名（`pacemaker_cluster_name`）はクラスタ間で一意にする（qnetd は名前でクラスタを識別する）
- すべてのクラスタノードから qnetd ホストの TCP 5403 に到達できること
- qnetd は共有の障害ドメインになる。qnetd 障害時は全クラスタが追加票を失い同様に劣化する（2 ノード健全なら quorum 維持、qnetd 停止中の分断は両側 self-fence）。全ストレージノードと別の障害ドメインに置き、監視する

qnetd が停止しても2ノードが健全なら quorum は維持されます（3票中2票）。qnetd 停止中にネットワーク分断が起きた場合は両ノードが quorum を失って自己フェンスし、スプリットブレインを防ぎます（可用性は低下）。

### オプション: qnetd のアクティブ／パッシブ HA 構成

複数クラスタで 1 台の qnetd を共有する場合、qnetd 自体を 2 台 + keepalived VRRP + フローティング VIP でアクティブ／パッシブ冗長化できます。`qnetd_ha_enabled: true` とし、`[qnetd]` グループにちょうど 2 台を定義します：

```yaml
qnetd_ha_enabled: true
qnetd_vip: 192.0.2.20
qnetd_vip_prefix: 24
qnetd_vip_interface: eth0
qnetd_vrrp_router_id: 51
qnetd_vrrp_password: "{{ vault_qnetd_vrrp_password }}"  # VRRP 認証は 8 文字以内
```

ロールはプライマリで qdevice プロバイダをセットアップし、`/etc/corosync/qnetd` をセカンダリへ同期し、keepalived の notify スクリプトで VIP 保持側だけが `corosync-qnetd` を動かすようにします。各ストレージクラスタの `pacemaker_qdevice_host` は個別ホストではなく `qnetd_vip` を指定します。

状態同期の注意：

- 新しいクラスタを qnetd に追加した後は、`ansible-playbook -i inventory.ini qnetd.yml` を再実行して証明書・状態をパッシブ側へコピーする
- アクティブ／パッシブのみ対応。2 つの qnetd を LB 配下で同時に動かさない

### CLI

`arca bootstrap pacemaker-cluster` でも同じプロファイルを指定できます：

```bash
arca bootstrap pacemaker-cluster --cluster-name ha_cluster --nodes "node1 node2" \
  --fencing-mode watchdog_qdevice --qdevice-host qnetd.example.local
arca bootstrap qnetd   # qnetd ホスト上で実行
```

### ブートリカバリとの関係

フェンシングプロファイルと `arca-boot-recovery` は同時にアームしないでください。手動管理 DRBD 構成で両方が有効な場合 `site.yml` は fail-fast し、`pacemaker_fencing_mode != none` のとき boot-recovery ロールがサービスを無効化します。

詳細な設計と検証シナリオは `docs/watchdog-fencing-qdevice.ja.md` を参照してください。

## テスト

### LintとSyntaxチェック

プレイブックにはコード品質チェックのためのLint設定が含まれています：

```bash
# 依存関係のインストール
pip install ansible-core>=2.13 ansible-lint yamllint

# Ansibleコレクションのインストール
ansible-galaxy collection install -r requirements.yml

# yamllintの実行
yamllint .

# ansible-lintの実行
ansible-lint site.yml

# Syntax checkの実行
ansible-playbook -i inventory.ini site.yml --syntax-check
```

### Molecule統合テスト

Docker/Podmanを使った統合テストにMoleculeが利用可能です：

```bash
# Moleculeのインストール
pip install molecule molecule-plugins[docker]

# 全テストの実行
molecule test

# 特定のテストステップの実行
molecule converge  # プレイブックの適用
molecule verify    # 検証テストの実行
molecule destroy   # クリーンアップ
```

### テストモード

破壊的な変更を行わずにテストするには、`test_mode`を使用します：

```yaml
# group_varsまたはインベントリ内
test_mode: true
drbd_bootstrap_enabled: false
lvm_create_enabled: false
pacemaker_bootstrap_enabled: false
pacemaker_create_resources: false
```

### CI/CD

GitHub Actionsがプッシュとプルリクエスト毎に自動的にLintチェックを実行します。詳細は `.github/workflows/ansible-lint.yml` を参照してください。
