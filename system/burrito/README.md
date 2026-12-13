# Burrito

各リポジトリの OpenTofu を materia から実行する。`aws`、`cloudflare`、`mackerel`（alicization）、`potash` の
main を plan し、そのまま apply する。途中に承認はない。

- push のほか、24時間ごとの見回りと下の手順でも plan の後に apply する。管理しているものは、画面や手元で変えても main の内容に戻る
- `aws` の role は AWS の管理者。この repository か alicization の main に書ける者は AWS の管理者になれるので、main の保護を外さない
- PR の plan は、マージ前のコードを管理者の権限で動かしてしまうので `values.yaml` の `types` で止めている
- webhook は使わず、外にも公開しない。push は5分ごとの確認で拾う
- AWS は ServiceAccount の token で認証する。role は alicization の `aws/burrito.tf`
- 失敗と、直らない差分は Mackerel が知らせる。apply は同じ plan で計4回まで試し、その後は次の push、見回り、下の手順まで止まる
- 止めるには `runner.yaml` の `autoApply` を `false` にして main に入れる
- plan とログは S3 の `rokoucha-burrito` に置く

## 画面

```sh
kubectl -n burrito-system get secret burrito-admin-credentials -o jsonpath='{.data.password}' | base64 -d
kubectl -n burrito-system port-forward svc/burrito-server 8080:80
```

<http://localhost:8080> に `admin` で入る。見るだけで、Sync は権限を渡していないので失敗する。plan をやり直すには次を使う。

```sh
kubectl -n burrito-<スタック> annotate terraformlayer <スタック> api.terraform.padok.cloud/sync-now=true --overwrite
```

## 1Password

`materia-system` vault に置く。role ARN は秘密ではないが、account ID を公開しないためここに入れる。

| 項目 | フィールド |
| --- | --- |
| `burrito-datastore` | `AWS_ROLE_ARN` |
| `burrito-aws` | `AWS_ROLE_ARN` |
| `burrito-cloudflare` | `AWS_ROLE_ARN`、`CLOUDFLARE_API_TOKEN` |
| `burrito-mackerel` | `AWS_ROLE_ARN`、`MACKEREL_API_KEY`、`TF_VAR_WATCHDOGS_WEBHOOK_URL` |
| `burrito-potash` | `AWS_ROLE_ARN`、`TRUENAS_API_KEY` |
| `burrito-potash-repository` | `provider`（`standard`）、`url`（`stacks/potash/stack.yaml` と同じ）、`sshPrivateKey`（potash の読み取り専用 deploy key） |

## スタックを足す

1. alicization の `aws/burrito.tf` に role を足す
2. `stacks/` と `kustomization.yaml`、`values.yaml` の `tenants`、`resources/network-policy.yaml` の datastore の許可元に足す。
   provider の接続先は `stacks/<名前>/network-policy.yaml` で許可する。既存のスタックで新しいサービスを使うときも同じ
3. 1Password の項目を使うなら、先に Namespace、Operator 用の Role、`system/1password-connect` の
   `*-references.yaml` だけを同期する。`system/1password-connect/kustomization.yaml` の `WATCH_NAMESPACE` と
   `resourceNames` に足すのはその後。Role のない Namespace を監視させると Operator が起動できず、
   ほかの Secret の更新も止まる。`tests/onepassword-reference-policy.py` にも Namespace を足す
