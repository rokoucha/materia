# Burrito

各リポジトリの OpenTofu を materia から実行する。今は `potash` の plan だけ。
apply は手元で行う。

- 自動 apply は使わない（上流が experimental としている）。画面の Sync は plan の再実行
- webhook は使わず、外にも公開しない。push は5分ごとの確認で拾う
- AWS は ServiceAccount の token で認証する。role は alicization の `aws/burrito.tf`
- plan とログは S3 の `rokoucha-burrito` に置く

## 画面

```sh
kubectl -n burrito-system get secret burrito-admin-credentials -o jsonpath='{.data.password}' | base64 -d
kubectl -n burrito-system port-forward svc/burrito-server 8080:80
```

<http://localhost:8080> に `admin` で入る。

## 1Password

`materia-system` vault に置く。role ARN は秘密ではないが、account ID を公開しないためここに入れる。

| 項目 | フィールド |
| --- | --- |
| `burrito-datastore` | `AWS_ROLE_ARN` |
| `burrito-potash` | `AWS_ROLE_ARN`、`TRUENAS_API_KEY` |
| `burrito-potash-repository` | `provider`（`standard`）、`url`（`resources/potash.yaml` と同じ）、`sshPrivateKey`（potash の読み取り専用 deploy key） |

## スタックを足す

1. alicization の `aws/burrito.tf` に role を足す
2. `values.yaml` の `tenants`、`resources/` の Namespace、NetworkPolicy、TerraformRepository、TerraformLayer を足す
3. 1Password の項目を使うなら、先に Namespace、Operator 用の Role、`system/1password-connect` の
   `*-references.yaml` だけを同期する。`WATCH_NAMESPACE` に足すのはその後。Role のない Namespace を
   監視させると Operator が起動できず、ほかの Secret の更新も止まる
