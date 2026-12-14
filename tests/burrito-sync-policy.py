"""burrito-webhook と burrito-server が同期の印しか変えられないことを、今の context のクラスタで確かめる（dry-run）"""

import json
import subprocess

WEBHOOK = "system:serviceaccount:burrito-system:burrito-webhook"
SERVER = "system:serviceaccount:burrito-system:burrito-server"
KEY = "webhook.terraform.padok.cloud/sync-main"
SYNC_NOW = "api.terraform.padok.cloud/sync-now"
NOW = "Mon Dec 14 01:02:03 UTC 2026"


def patch(namespace, name, body, *flags, resource="terraformrepositories", user=WEBHOOK):
    # RBAC に関係なく policy だけを確かめる。kubectl patch は get もするので、webhook の権限では使えない
    return subprocess.run(
        ["kubectl", "-n", namespace, "patch", resource, name, "--type=merge", "--dry-run=server",
         f"--as={user}", "--as-group=system:masters", *flags, "-p", json.dumps(body)],
        text=True, capture_output=True,
    )


def can_i(namespace, verb, resource, *flags, user=WEBHOOK):
    result = subprocess.run(["kubectl", "-n", namespace, "auth", "can-i", verb, resource, *flags, f"--as={user}"],
                            text=True, capture_output=True)
    return result.stdout.strip()


def sync(value=NOW, **annotations):
    return {"metadata": {"annotations": {KEY: value, **annotations}}}


repositories = [("burrito-aws", "alicization"), ("burrito-cloudflare", "alicization"),
                ("burrito-mackerel", "alicization"), ("burrito-potash", "potash")]
for namespace, name in repositories:
    for value in (NOW, "Tue Dec  1 23:59:59 UTC 2026", "Sun Feb 28 00:00:00 UTC 2027", "Wed Jun 30 00:00:00 UTC 2027"):
        result = patch(namespace, name, sync(value))
        assert result.returncode == 0, (namespace, value, result.stderr)
    print("allow", namespace)

denied = {
    "repository URL": {**sync(), "spec": {"repository": {"url": "https://github.com/example/example"}}},
    "spec only": {"spec": {"repository": {"url": "https://github.com/example/example"}}},
    "other annotation": sync(other="x"),
    "other branch": {"metadata": {"annotations": {KEY: NOW, "webhook.terraform.padok.cloud/sync-x": NOW}}},
    "annotation removal": sync(**{"argocd.argoproj.io/tracking-id": None}),
    "label": {"metadata": {**sync()["metadata"], "labels": {"x": "x"}}},
    "finalizer": {"metadata": {**sync()["metadata"], "finalizers": ["example.com/x"]}},
    "owner": {"metadata": {**sync()["metadata"], "ownerReferences": [
        {"apiVersion": "v1", "kind": "ConfigMap", "name": "x", "uid": "x"}]}},
    "empty time": sync(""),
    "broken time": sync("now"),
    "impossible day": sync("Sat Feb 31 00:00:00 UTC 2026"),
    "impossible day of a short month": sync("Thu Jun 31 00:00:00 UTC 2027"),
    "other time zone": sync("Mon Dec 14 01:02:03 JST 2026"),
    "trailing line": sync(NOW + "\n"),
    "missing time": {"metadata": {"annotations": {KEY: None}}},
}
for label, body in denied.items():
    result = patch("burrito-aws", "alicization", body)
    assert result.returncode != 0 and "ValidatingAdmissionPolicy 'burrito-sync'" in result.stderr, (label, result)
    print("deny", label)

for label, resource, name, body, flags in [
    ("layer", "terraformlayers", "aws", sync(), []),
    ("status", "terraformrepositories", "alicization", {"status": {"state": "x"}}, ["--subresource=status"]),
]:
    result = patch("burrito-aws", name, body, *flags, resource=resource)
    assert result.returncode != 0 and "ValidatingAdmissionPolicy 'burrito-sync'" in result.stderr, (label, result)
    print("deny", label)

for namespace, name in repositories:
    assert can_i(namespace, "patch", f"terraformrepositories/{name}") == "yes", namespace
    for verb, resource in [("patch", "terraformrepositories"), ("get", "terraformrepositories"),
                           ("patch", "terraformlayers"), ("create", "terraformruns"), ("create", "pods"),
                           ("get", "secrets"), ("list", "secrets")]:
        assert can_i(namespace, verb, resource) == "no", (namespace, verb, resource)
assert can_i("burrito-system", "list", "secrets") == "no"

now = {"metadata": {"annotations": {SYNC_NOW: "true"}}}
layers = [("burrito-aws", "aws"), ("burrito-cloudflare", "cloudflare"),
          ("burrito-mackerel", "mackerel"), ("burrito-potash", "potash")]
for namespace, name in layers:
    result = patch(namespace, name, now, resource="terraformlayers", user=SERVER)
    assert result.returncode == 0, (namespace, result.stderr)
    for verb, resource in [("create", "terraformlayers"), ("delete", "terraformlayers"), ("patch", "terraformrepositories"),
                           ("create", "terraformruns"), ("create", "pods"),
                           ("get", "secrets"), ("list", "secrets")]:
        assert can_i(namespace, verb, resource, user=SERVER) == "no", (namespace, verb, resource)
    assert can_i(namespace, "patch", "terraformlayers", "--subresource=status", user=SERVER) == "no", namespace
    print("allow sync", namespace)
for verb in ("get", "list", "create"):
    assert can_i("burrito-system", verb, "secrets", user=SERVER) == "no", verb

for label, resource, name, body, flags in [
    ("runner spec", "terraformlayers", "aws", {**now, "spec": {"overrideRunnerSpec": {"image": "example.com/x"}}}, []),
    ("layer branch", "terraformlayers", "aws", {**now, "spec": {"branch": "x"}}, []),
    ("layer annotation", "terraformlayers", "aws", {"metadata": {"annotations": {SYNC_NOW: "true", "other": "x"}}}, []),
    ("layer sync value", "terraformlayers", "aws", {"metadata": {"annotations": {SYNC_NOW: "x"}}}, []),
    ("layer status", "terraformlayers", "aws", {"status": {"state": "x"}}, ["--subresource=status"]),
    ("repository by server", "terraformrepositories", "alicization", sync(), []),
]:
    result = patch("burrito-aws", name, body, *flags, resource=resource, user=SERVER)
    assert result.returncode != 0 and "ValidatingAdmissionPolicy 'burrito-sync'" in result.stderr, (label, result)
    print("deny", label)
print("PASS; nothing was changed")
