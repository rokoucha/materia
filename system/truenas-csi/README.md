# TrueNAS CSI と PV 移行

`values.yaml` は公式 TrueNAS CSI Helm チャート 1.4.0 用。
管理 API は `kalium.dns.ggrel.net`、データ用の接続先は `172.16.2.11`。
`truenas-nvmeof` と `truenas-nfs` は作成済みの `ssd/materia-pv` 配下を使う。
`truenas-nfs-sophie` は Sophie の RWX 用で、`nfs.rootSquash: "false"` によりクライアントの UID をそのまま通し、
Pod の `fsGroup`（`OnRootMismatch`）で共有ルートの所有グループを決める。
API 証明書は管理ホスト名と一致させる。プライベート CA を使う場合は
`truenas.caBundle` に信頼する CA を設定する。
API キーは `truenas-csi-api` Secret の `api-key` を参照し、1Password
Connect から供給する。

## 導入順

1. TrueNAS で対象プールの空き容量と API 証明書を確認する。Materia の全ノードから
   NFSv4.1 (2049/TCP) と NVMe/TCP (4420/TCP) に、CSI Controller から API に到達できるようにする。
2. `pod-security` と `1password-connect` の設定を同期する。続けて
   `truenas-csi` を手動同期し、`truenas-csi-api` Secret の生成と
   CSI Controller・Node の Ready を確認する。既存ストレージと並行する
   初回導入は手動同期とし、両 StorageClass の動作確認後に自動同期を有効化する。
3. 使い捨て PVC で NVMe/TCP の作成・書き込み・別ノードへの付け替え、NFS の
   ノード間同時読み書きと UID/GID・モードを検証する。NAS 再起動後は新規マウントと
   既存マウントの再接続の両方を確認する。
4. アプリごとにバックアップと復元を確認し、新 PVC にデータを移す。ファイルコピーの
   最終同期は書き込みを止めて実施し、所有者・権限・チェックサムを確認する。
   CNPG など Operator が PVC を管理するアプリは、Operator の復元やインスタンス
   入れ替えを使い、整合性を確認する。切替後にアプリから読み書きと整合性を確認する。
5. 新ボリュームへの書き込み開始前は旧 PV に切り戻せるよう保持する。書き込み開始後は
   新規書き込みの回収・反映を確認してから切り戻す。旧 PV の削除は独立した作業とする。

## 移行元の棚卸し

2026-12-02 のクラスタ確認では、全22本が Filesystem、reclaim policy は Retain。

| 移行元 StorageClass | 本数 | 移行時に確認する項目 |
| --- | ---: | --- |
| `beryllium-iscsi` | 8 | 既存は Btrfs。TrueNAS の ext4 へファイルまたはアプリのバックアップ単位で移す。 |
| `beryllium-nfs` | 10 | Sophie の `canonical-blobs` と `ml-models` は RWX。 |
| `beryllium-nfs-group` | 2 | Actions Runner の実行 UID/GID と共有時の書き込み権限。 |
| `beryllium-nfs-sync` | 2 | Miniflux PostgreSQL と Mastodon Elasticsearch。DB の復元、または同期書き込みの保証を確認する。 |

最初の実データ移行には Miniflux MCP の `data` を候補とする。
既存の default StorageClass は移行前の検証中も `beryllium-nfs` を使う。
