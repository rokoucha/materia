# HCP Terraform agent（撤去中）

HCP Terraform をやめたため agent は動かさない。

1Password Operator が `OnePasswordItem` の finalizer を外すのに、この Namespace と
権限、`system/1password-connect` の許可が要る。`OnePasswordItem` と Secret の
`tfc-agent-token` が両方消えたのを確かめてから、残りと 1Password の
`tfc-agent-token` 項目を消す。
