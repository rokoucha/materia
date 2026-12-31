# Burrito

各リポジトリの OpenTofu を materia から実行する。`aws`、`cloudflare`、`mackerel`（alicization）、`potash` の
main を plan し、そのまま apply する。途中に承認はない。

- push のほか、24時間ごとの見回りと下の手順でも plan の後に apply する。管理しているものは、画面や手元で変えても main の内容に戻る
- `aws` の role は AWS の管理者。この repository か alicization の main に書ける者は AWS の管理者になれるので、main の保護を外さない
- PR の plan は、マージ前のコードを管理者の権限で動かしてしまうので `values.yaml` の `types` で止めている
- main への push は GitHub の webhook で受けてすぐ plan する。届かなくても5分ごとの確認で拾う
- webhook は `config/webhook.py` が受け、署名を確かめて TerraformRepository に同期の印を付ける。Burrito 標準の webhook は、
  クラスタ全体の Secret を読む権限が要るので使わない
- 外に公開している画面と webhook には、`resources/sync-policy.yaml` で同期の印しか変えさせない
- AWS は ServiceAccount の token で認証する。role は alicization の `aws/burrito.tf`
- 失敗と、直らない差分は Mackerel が知らせる。apply は同じ plan で計4回まで試し、その後は次の push、見回り、下の手順まで止まる
- 止めるには `runner.yaml` の `autoApply` を `false` にして main に入れる
- plan とログは S3 の `rokoucha-burrito` に置く

## 画面

<https://burrito.ggrel.net> に auceritas で入る。入れるユーザーは `system/auceritas/config/burrito.yaml` の `access` で決める。
ログインは期限切れにならないので、ユーザーを外したら `burrito-server` を再起動する。client secret を替えた時も、
`auceritas` と `burrito-system` の Secret `burrito-oidc` が両方変わってから再起動する。

画面の Sync で plan をやり直せる。plan の後に apply もする。画面を使えないときは次を使う。

```sh
kubectl -n burrito-<スタック> annotate terraformlayer <スタック> api.terraform.padok.cloud/sync-now=true --overwrite
```

## 1Password

`materia-system` vault に置く。role ARN は秘密ではないが、account ID を公開しないためここに入れる。

| 項目 | フィールド |
| --- | --- |
| `burrito-datastore` | `AWS_ROLE_ARN` |
| `burrito-oidc` | `BURRITO_SERVER_OIDC_CLIENTSECRET`（auceritas と authentik も同じ項目を読む） |
| `burrito-webhook` | `WEBHOOK_SECRET`（GitHub の webhook と同じ値） |
| `burrito-aws` | `AWS_ROLE_ARN` |
| `burrito-cloudflare` | `AWS_ROLE_ARN`、`CLOUDFLARE_API_TOKEN` |
| `burrito-mackerel` | `AWS_ROLE_ARN`、`MACKEREL_API_KEY`、`TF_VAR_WATCHDOGS_WEBHOOK_URL` |
| `burrito-potash` | `AWS_ROLE_ARN`、`TRUENAS_API_KEY` |
| `burrito-potash-repository` | `provider`（`standard`）、`url`（`stacks/potash/stack.yaml` と同じ）、`sshPrivateKey`（potash の読み取り専用 deploy key） |

## webhook

`alicization` と `potash` の webhook は、どちらも次の設定にする。

- Payload URL: `https://burrito.materia.ggrel.net/api/webhook`
- Content type: `application/json`
- Secret: 1Password の `burrito-webhook` の `WEBHOOK_SECRET`
- Events: push だけ

`resources/sync-policy.yaml` を変えたら、反映後に `python3 tests/burrito-sync-policy.py` で拒否されることを確かめる。

## スタックを足す

1. alicization の `aws/burrito.tf` に role を足す
2. `stacks/` と `kustomization.yaml`、`values.yaml` の `tenants`、`resources/network-policy.yaml` の datastore の許可元に足す。
   provider の接続先は `stacks/<名前>/network-policy.yaml` で許可する。既存のスタックで新しいサービスを使うときも同じ
3. `config/webhook.py` の `REPOSITORIES` に足す。新しいリポジトリなら、`stacks/base/webhook.yaml` の
   `resourceNames` を `stacks/<名前>/kustomization.yaml` で置き換え、GitHub に webhook も作る
4. 1Password の項目を使うなら、先に Namespace、Operator 用の Role、`system/1password-connect` の
   `*-references.yaml` だけを同期する。`system/1password-connect/kustomization.yaml` の `WATCH_NAMESPACE` と
   `resourceNames` に足すのはその後。Role のない Namespace を監視させると Operator が起動できず、
   ほかの Secret の更新も止まる。`tests/onepassword-reference-policy.py` にも Namespace を足す
