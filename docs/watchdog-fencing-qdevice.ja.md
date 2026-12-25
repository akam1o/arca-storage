# Watchdog Fencing と QDevice による 2 ノード HA のフェンシング設計

## 背景

Arca Storage の 2 ノード DRBD + Pacemaker 構成では、現状 STONITH デバイスが未設定のまま `stonith-enabled=true` になることがあり、その場合 Pacemaker はリソース管理を全面停止する。

実際に発生した障害では、次の連鎖で standby への切り替えが行われなかった。

1. active 側の物理ホストがダウンし、VM が消失
2. Pacemaker は相手ノードを `UNCLEAN (offline)` と判定
3. STONITH デバイスが無いため fencing できず、昇格を拒否
4. DRBD は `Secondary/Unknown` のまま、VIP・NFS・API が停止

VM 環境では次の理由から、物理 BMC による fencing は過剰になりやすい。

- 1 つの VM のために物理ホスト全体を落とすことになる
- ホストの BMC 認証情報と到達性が別途必要になる
- クラウドや仮想化管理基盤の API に依存すると、基盤側の障害や認証情報の管理が発生する

一方で、SSH やハイパーバイザ API 経由の fencing は、今回のように**ホストごと落ちている場合に到達できず失敗する**。

そこで、VM 内向けの軽量な fencing として **Pacemaker watchdog-only fencing** を第一候補とし、2 ノードのネットワーク分断時に勝者を確定するための **corosync-qdevice / qnetd** を組み合わせられるようにする。

## 目的

- STONITH デバイスなしでも、VM 環境で安全に自動フェイルオーバーできる手段を提供する
- 相手ホストがダウンしている場合に、生存側がタイムアウト後に昇格できるようにする
- ネットワーク分断時にスプリットブレインを防ぐため、3 台目の票（qnetd）を低コストで導入できるようにする
- Ansible と `arca` CLI の両方から一貫した設定・検証を行えるようにする

## 非目的

- 共有ストレージ（SBD 用 LUN）の必須化
- ハイパーバイザ固有 API（Proxmox / libvirt / クラウド）への依存
- 3 ノード以上のクラスタ対応
- qnetd の高可用化（qnetd 障害時の可用性低下は許容し、スプリットブレイン防止を優先する）

## 現状の実装ギャップ

| 対象 | 現状 |
|---|---|
| `ansible/roles/pacemaker/tasks/main.yml` | `stonith-enabled` の設定のみ。STONITH デバイス作成、watchdog、QDevice は未対応 |
| `ansible/roles/pacemaker/templates/corosync.conf.j2` | `expected_votes` のみ。`two_node` や QDevice を考慮していない |
| `ansible/group_vars/all.yml` | `pacemaker_enable_stonith` とラボ向け opt-out のみ |
| `ansible/site.yml` | STONITH 無効時に fail-fast するが、watchdog/QDevice の検証はない |
| `arca_storage/cli/commands/bootstrap.py` | `stonith-enabled` を設定するオプションのみ |
| `contrib/boot_recovery` | fencing なし前提の手動復旧。watchdog/QDevice との整合ルールが未定義 |
| `docs/` | IPMI の例のみで、VM 向け fencing の設計・手順がない |

## 用語

- **watchdog-only fencing**: 各ノードがローカル watchdog を持ち、quorum を失うと自分自身をリセットする方式。Pacemaker は `stonith-watchdog-timeout` 経過後に相手の自己 fence を前提に昇格する
- **QDevice**: corosync の quorum に 3 票目を追加する仕組み。`corosync-qnetd` を別ホストで動かし、各ノードの `corosync-qdevice` が接続する
- **qnetd**: QDevice の裁定サーバ。データパスを持たず、票を返すだけの軽量デーモン

## 設計

### Fencing プロファイル

設定で方式を選択できるようにする。デフォルトは安全側で、明示が無ければ有効化しない。

| プロファイル | 内容 | 用途 |
|---|---|---|
| `none` | fencing なし | ラボ専用。`pacemaker_allow_stonith_disabled_for_lab=true` が必須 |
| `watchdog_qdevice` | watchdog + QDevice | 2 ノード本番の推奨構成（watchdog 単独プロファイルは持たない） |

`watchdog_qdevice` は Pacemaker の STONITH デバイスを必須としない。`stonith-enabled=true` のまま `stonith-watchdog-timeout` を設定する。

### ノード側: watchdog

- 各 VM に watchdog デバイスを用意する（QEMU/KVM なら `i6300esb` または virtio-watchdog）
- プリフライトで次を確認する
  - `/dev/watchdog` が存在すること
  - watchdog のタイムアウト値が取得できること
  - `softdog` などテスト用デバイスでないこと（警告または拒否）
- Pacemaker プロパティ
  - `stonith-enabled=true`
  - `stonith-watchdog-timeout=<2 * watchdog timeout 程度>`
- 必要に応じて `fence_watchdog` リソースで対象ノードを限定できるようにする

### 3 台目: qnetd

qnetd は軽量なため、既存の管理系 VM や小さな常設 VM に相乗りさせる。

#### 要求スペック（最低ライン）

| 項目 | 要件 |
|---|---|
| CPU | 1 vCPU |
| メモリ | 256 MB |
| ディスク | 1 GB（ログと証明書のみ。データなし） |
| ネットワーク | クラスタノードから TCP 5403 に到達可能。低レイテンシ |
| 時刻 | chrony/NTP で同期済み |
| 名前解決 | 固定 IP または安定した DNS 名 |
| その他 | セットアップ用の root SSH 経路 |

#### 複数クラスタでの共有

1 台の qnetd を複数の 2 ノードストレージクラスタで共有できる。

- qnetd 側のセットアップは初回のみ（`pcs qdevice setup` は既存プロバイダを検出してスキップ）
- 各クラスタから同じ qnetd ホストへ `pcs quorum device add` を実行する
- クラスタ名（`pacemaker_cluster_name`）はクラスタ間で一意にする（qnetd はクラスタ名で識別する）
- 全クラスタのノードから TCP 5403 に到達できる必要がある
- qnetd は共有障害ドメインになる。qnetd 停止時は全クラスタが追加票を失うが、2 ノード健全なら quorum は維持される。qnetd 停止中の分断は両側 self-fence となり安全側に倒れる
- 容量面では追加クラスタごとの負荷は小さいため、1 vCPU / 256 MB のままで複数クラスタを扱える

#### アクティブ／パッシブ冗長化（任意）

複数クラスタで共有する場合の冗長化として、qnetd を 2 台 + keepalived VRRP + VIP のアクティブ／パッシブ構成にできる。

- `qnetd_ha_enabled: true`、`[qnetd]` グループに 2 台、`qnetd_vip` を指定
- プライマリで qdevice プロバイダをセットアップし、`/etc/corosync/qnetd` をセカンダリへ同期
- keepalived の notify で VIP 保持側だけが `corosync-qnetd` を起動（パッシブ側は停止・無効化）
- 各クラスタの `pacemaker_qdevice_host` は VIP を指定する
- クラスタ追加後は `qnetd.yml` を再実行して証明書・状態を同期する
- 3 台以上の qnetd を並べるのではなく、単一インスタンスのホストをアクティブ／パッシブで冗長化する方針とする

#### 配置要件

- **2 ノードと同じ物理ホストに置かない**（別障害ドメイン）
- 可能ならクラスタノードと同一ネットワークセグメントに近い場所へ
- 共有ストレージ、DRBD、LVM は不要
- qnetd 専用ユーザー・ファイアウォール（TCP 5403）・監視を設定する

#### 障害時の挙動

| 状態 | 結果 |
|---|---|
| qnetd 障害、2 ノード健全・通信可 | 2 票 / 3 中 2 で quorum 維持。運用継続 |
| ネットワーク分断、qnetd 健全 | qnetd に到達できる側が過半数を維持し、届かない側が self-fence |
| ネットワーク分断 + qnetd 障害 | どちらも過半数を取れず両側 self-fence。スプリットブレインは防ぐが可用性は低下 |

### 2 ノード + QDevice の quorum 設定

- `corosync.conf.j2` を拡張し、`quorum.two_node` と QDevice の有無をテンプレート変数で切り替える
- QDevice 利用時は `expected_votes` を固定値でハードコードしない（qdevice の票を含めて Corosync が計算する）
- ノードは 2 台のまま、`pcs quorum device add model net host=<qnetd> algorithm=ffsplit` を実行する

### Ansible の変更案

#### 新規変数（`ansible/group_vars/all.yml`）

```yaml
pacemaker_fencing_mode: none  # none | watchdog_qdevice
pacemaker_watchdog_device: /dev/watchdog
pacemaker_watchdog_timeout_seconds: 15
pacemaker_stonith_watchdog_timeout: 30

pacemaker_qdevice_enabled: false
pacemaker_qdevice_host: ""
pacemaker_qdevice_algorithm: ffsplit
pacemaker_qnetd_port: 5403
pacemaker_qnetd_install: false
pacemaker_qnetd_packages:
  - corosync-qnetd
```

#### 新規ロール / タスク

- `ansible/roles/pacemaker/tasks/fencing.yml`
  - `pacemaker_fencing_mode` に応じた分岐
  - watchdog 検証、`stonith-watchdog-timeout` 設定、`fence_watchdog` 作成
- `ansible/roles/pacemaker/tasks/qdevice.yml`
  - `corosync-qdevice` インストール
  - `pcs quorum device add` / `remove`
  - 冪等性のため既存設定を確認してから実行
- `ansible/roles/qnetd/`
  - qnetd ホスト専用の軽量ロール
  - `corosync-qnetd` インストール、サービス有効化、firewalld で 5403 開放
  - chrony 有効性確認
  - 推奨スペックを README に明記
- `ansible/site.yml`
  - `watchdog` / `watchdog_qdevice` なのに `/dev/watchdog` が無ければ fail-fast
  - `qdevice` 有効時に `pacemaker_qdevice_host` が空なら fail-fast

### `arca` CLI の変更案

`arca bootstrap` に fencing 関連オプションを追加する。

- `--fencing-mode`（`none|watchdog_qdevice`）
- `--qdevice-host`
- `--qnetd-install`（qnetd を対象ホストにセットアップする補助）
- `--watchdog-device`

既存の `--stonith-enabled` は互換性のため残し、`--fencing-mode` 指定時は排他または上書きルールを明記する。

### `arca-boot-recovery` との関係

- watchdog_qdevice を有効化したクラスタでは、`arca-boot-recovery` は Pacemaker 管理と競合しうるため、デフォルトで無効化または hold を推奨する
- ブートリカバリを使う場合は fencing プロファイルが `none` またはラボ設定であることをプリフライトで確認する
- ドキュメントに「fencing 有効時は boot recovery をアームしない」ことを明記する

## 検証計画

### 単体テスト

- Ansible テンプレートのレンダリング結果（`corosync.conf.j2` の `two_node` / QDevice 有無、`stonith-watchdog-timeout`）
- `site.yml` の fail-fast 条件（watchdog 不在、qdevice host 未指定、ラボ opt-out なし）
- CLI オプションのバリデーション（fencing mode の排他、ホスト名/IP 検証）

### 結合・手動試験（隔離 2 ノード + qnetd VM）

| シナリオ | 期待結果 |
|---|---|
| active VM のホストを強制停止 | 生存側が `stonith-watchdog-timeout` 後に昇格し、VIP/NFS/API が復旧 |
| 2 ノード間のネットワークを遮断（QDevice あり） | qnetd に到達できる側のみ quorate。他方は watchdog でリセット |
| qnetd を停止（2 ノード健全） | quorum 維持、サービス継続 |
| qnetd 停止 + ネットワーク分断 | 両側 self-fence し、データ破損なし |
| watchdog デバイスなしでデプロイ | プリフライトで失敗 |

### 回帰確認

- `none`（ラボ）が従来通り動作すること
- DRBD の同期・昇格・降格に影響がないこと

## 段階的な導入案

1. Phase 1: Ansible の fencing プロファイルと watchdog 対応、ドキュメント
2. Phase 2: qnetd 軽量ロールと `pcs quorum device add` 自動化
3. Phase 3: CLI オプションとブートリカバリとの排他制御
4. Phase 4: 監視・ヘルスチェック（qdevice 接続状態、watchdog 状態、qnetd プロセス）

## 未決事項

- qnetd を Arca の管理対象 VM に同居させる場合の配置チェックをどこまで自動化するか
- `pcs quorum device add` 実行時の SSH 経路・認証情報の扱い（pcsd 経由か root SSH か）
- watchdog タイムアウトのデフォルト値（VM の watchdog 実装差を考慮）
- `corosync.conf.j2` の `two_node` を QDevice 有無でどう切り替えるか（QDevice ありの場合は `two_node` を無効にするのが自然）
