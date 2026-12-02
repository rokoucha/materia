# Storage

2026-12-02 に全 PV を TrueNAS CSI へ移行し、`beryllium-*` を使う PVC はない
（`system/truenas-csi/README.md`）。`beryllium-nfs-sync` の静的 NFS 共有
（`172.16.2.17:/volume1/k8s-miniflux-postgresql-sync`、`k8s-mastodon-elasticsearch-sync`）と
各 CSI ボリュームは、切り戻し用に Released の PV とともに残している。default StorageClass は
`truenas-nvmeof` に移した。

動的プロビジョニング・自動拡張・CSI snapshot は利用できない。
増量は NAS の共有 quota、PV capacity、PVC request を揃えて変更する。
ノードの InternalIP が変わる場合は NAS の export 許可も更新する。
削除は `Retain` のため、PVC/PV と NAS の共有を個別に確認して整理する。
