# HCP Terraform agent

HCP Terraform のリモートランナーから届かない LAN 内の機器（TrueNAS `kalium` など）を
扱う workspace の run を実行する。agent pool `materia` と、それを使う workspace は
alicization の `terraform-cloud/workspaces.tf` で定義する。

agent token は state に残さないよう HCP Terraform の UI（Settings → Agents →
`materia`）で発行し、`materia-system` vault の `tfc-agent-token` 項目の `token`
フィールドに入れる。ローテーションは新しい token を同じ項目に入れてから古い token を
UI で失効させる。1Password Operator が Secret を更新したら Deployment を再起動する。

agent は永続ボリュームを持たないので、TrueNAS のストレージが止まっていても動く。
