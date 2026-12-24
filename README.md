# materia

Appellatur omnes res quae in res corporeas componi possunt

## 構成

- Talos Linux
- Kubernetes
- Cilium
- Argo CD
- HAProxy Kubernetes Ingress Controller

| ノード | CPU | メモリ | 拡張 |
| --- | --- | --- | --- |
| hydrogen | Intel Core i3-8100T | 16 GiB | btrfs, intel-ucode, i915 |
| lithium | AMD Ryzen 5 PRO 3400GE | 32 GiB | btrfs, amd-ucode, amdgpu |
| phosphorus | Intel Core i3-1115G4 | 16 GiB | btrfs, intel-ucode, i915 |

## 事前準備

`materia-system` vault から基盤 Connect の資格情報を取得する。既存ファイルも再取得する。
JSON は事前に base64 化せず、そのまま保存する。

```sh
umask 077
op read 'op://materia-system/onepassword-system-credentials/1password-credentials.json' > bootstrap/1password-credentials.json
{ printf 'token='; op read 'op://materia-system/onepassword-system-token/token'; } > bootstrap/1password.env
chmod 600 bootstrap/1password-credentials.json bootstrap/1password.env
```

基盤 Operator が同じ vault からアプリ Connect の資格情報を同期する。
旧 `materia` vault や旧 Connect の資格情報は使わない。

## ホスト構築

Talos の既存 secrets bundle は `materia-system` vault の `talos-machine-secrets` に保存する。
`talos-genconfig.sh` はこの項目を読み、秘密情報を Git に保存せず設定を生成する。


```sh
./scripts/talos-genconfig.sh
talosctl apply-config --insecure \
  --talosconfig clusterconfig/talosconfig \
  --nodes XXX.XXX.XXX.XXX \
  --file clusterconfig/materia-cluster-XXX.yaml
talosctl bootstrap \
  --talosconfig clusterconfig/talosconfig \
  --nodes XXX.XXX.XXX.XXX
talosctl config merge clusterconfig/talosconfig.dns
talosctl config context materia-cluster
talosctl kubeconfig
```

## Talos 更新

```sh
./scripts/talos-upgrade-commands.sh
./scripts/talos-upgrade-commands.sh lithium
```

上記はコマンド表示のみ。並行事前取得と健全性確認を挟む逐次更新は次を使う。

```sh
./scripts/talos-upgrade.py --prefetch-only
./scripts/talos-upgrade.py --execute hydrogen phosphorus lithium
```

更新順、確認項目、バックアップとログは [運用手順](scripts/maintenance/README.md) を参照。
CNPG の接続終了待ちは30秒とし、その後の正常停止の猶予は維持する。

## 設定の検証

```sh
./tests/talos-config.sh
```

## クラスター構築

```sh
kubectl kustomize --enable-helm ./bootstrap | kubectl apply -f -
```

Argo CDの準備が出来たら…

```sh
kubectl apply -f ./argocd/root-application.yaml
```

## License

CC0

### materia の委譲プレフィックス変更時

chlorine が DHCPv6-PD から計算した定義を使う。03 の中で 1000 は Pod、2000 は Service 候補、3000 は Cilium default 候補、ffff は公開 LB。2000 と 3000 は予約のみで、ルーターから経路を追加しない。

```sh
work=$(mktemp -d)
ssh chlorine.dns.ggrel.net cat /var/lib/materia-pd/desired.json > "$work/pd.json"
python3 scripts/preview-pd.py "$work/pd.json" "$work/candidate"
diff -ru talpatches/all "$work/candidate/talpatches/all"
```

API が利用できれば `kubectl -n kube-system get cm pd-desired -o jsonpath='{.data}'` と比較する。
ルーターの `verified.json` は直近の Pod と公開 LB の検証を通った世代。保存に失敗しても経路の調整は続くので、使用前に現在の委譲範囲と照合する。

候補は差分確認用。ディレクトリごと適用しない。DNS 上流は現行ルーターへの問い合わせを各ノードから検証し、上流を LAN 内に限定する /128 直結経路を先に確認してから ResolverConfig を IPv4 フォールバック付きで順次反映する。委譲変更時は旧 DNS 宛ての問い合わせを残さない。CSR は実際のノード IP と生成された /128 の一致を確認する。

Service と Cilium の変更には別の保守作業が必要。Kubernetes 1.37 では既存 ClusterIP の直接変更は拒否される。IPv4 を維持する場合も、副アドレス解除と再割り当ての間で IPAddress の解放を確認し、新 IP の parentRef と DNS 疎通を検証する。Talos 管理の kube-dns と kubelet の clusterDNS、既存 Pod の resolv.conf の移行を合わせて計画する。使用中の Cilium プールは上書きしない。

CloudNativePG の標準 `postgresql-rw` も副アドレスの再割り当て対象。対象の 5 Namespace は `system/cloudnative-pg/resources/rw-dual-stack.yaml` に列挙している。Operator の生成する接続 URL と証明書を維持するため、Service の作成時だけ Admission Policy で `PreferDualStack` を補う。評価エラー時は作成を優先するため、再作成後にも以下を確認する。

- 既存 Service は Namespace ごとに `kubectl -n "$ns" patch svc postgresql-rw --type=merge -p '{"spec":{"ipFamilyPolicy":"PreferDualStack"}}'` で更新する。
- 元の IPv4 が先頭で IPv6 が追加されたこと、両方の EndpointSlice が同じ primary を指すこと、アプリからの接続と `pg_stat_activity.client_addr` を確認する。
- 切り戻しは同じ更新で `SingleStack` に戻す。更新にはポリシーが介入しない。再作成時も IPv4 のみに戻す場合は先にポリシーの対象から外す。
