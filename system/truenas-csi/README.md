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

## 移行結果（2026-12-02）

Synology (beryllium) の PV 22本を移行した。RWO 20本は `truenas-nvmeof`、Sophie の RWX
2本（`canonical-blobs`、`ml-models`）は `truenas-nfs-sophie`。Mastodon の Elasticsearch は
ECK が既存 nodeSet の storageClass 変更を拒否するため、nodeSet `nvme` を追加して ECK に
データを移させた。

手順は 1本ずつ、アプリ停止（Argo は `argocd.argoproj.io/skip-reconcile`、CNPG は
`cnpg.io/hibernation` と `cnpg.io/reconciliationLoop: disabled`）→ 旧 PV を `truenas-csi`
namespace の一時 PVC に付け替え → root の Job で `cp -a` → ファイル一覧（モード・所有者・
サイズ・リンク数・mtime）と全ファイルの sha256 を照合 → 新 PV を元の PVC 名へ束縛、の順。
Synology の `#recycle` と `@eaDir` はコピーしない。CNPG の PVC は Cluster への
ownerReference と `cnpg.io/*` アノテーションを残して作り直す（外すと CNPG が PVC を
見失い Cluster が unrecoverable になる）。

旧 PV は Retain のまま Released で残し、Argo の tracking-id を外して管理外にしてある
（Git から外した静的 PV が prune 待ちの OutOfSync として残らないようにするため）。切り戻しは
アプリを止め、旧 PV の `spec.claimRef` を uid・resourceVersion なしの元 PVC 名で置き換え、
Git の変更を戻して PVC を作り直す。Mastodon の Elasticsearch は nodeSet `nvme` に移したため
旧 nodeSet の PVC は削除済みで、コピーに使った PV `pvc-d292191d-...` も Released で残っている。

`truenas-nfs-sophie` は no_root_squash だが、export 先はノード3台の IP だけで、
クラスタ全体の default-deny egress により NAS へ通信できる Pod は `truenas-csi` に限られる。
root で書けるのはノード（kubelet のマウントと hostNetwork のシステム Pod）からのみ。旧 PV と Synology 側の LUN・共有の削除は
受け入れ確認後の独立した作業とする。default StorageClass は現時点では `beryllium-nfs`。
