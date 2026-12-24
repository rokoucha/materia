"""GitHub の push を受け、Burrito の TerraformRepository に同期の印を付ける"""

import hashlib
import hmac
import json
import os
import socket
import ssl
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# リポジトリと、その TerraformRepository がある Namespace。名前はリポジトリ名と同じ
REPOSITORIES = {
    "rokoucha/alicization": ["burrito-aws", "burrito-cloudflare", "burrito-mackerel"],
    "rokoucha/potash": ["burrito-potash"],
}
# これより大きい push は捨てる。5分ごとの確認が拾う
MAX_BODY = 1024 * 1024
SERVICE_ACCOUNT = "/var/run/secrets/kubernetes.io/serviceaccount"


def request_sync(namespace, name):
    with open(f"{SERVICE_ACCOUNT}/token") as file:
        token = file.read()
    # Go の time.UnixDate
    now = time.strftime("%a %b %e %H:%M:%S UTC %Y", time.gmtime())
    request = urllib.request.Request(
        f"https://{os.environ['KUBERNETES_SERVICE_HOST']}:{os.environ['KUBERNETES_SERVICE_PORT']}"
        f"/apis/config.terraform.padok.cloud/v1alpha1/namespaces/{namespace}/terraformrepositories/{name}",
        method="PATCH",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/merge-patch+json"},
        data=json.dumps({"metadata": {"annotations": {"webhook.terraform.padok.cloud/sync-main": now}}}).encode(),
    )
    context = ssl.create_default_context(cafile=f"{SERVICE_ACCOUNT}/ca.crt")
    with urllib.request.urlopen(request, timeout=3, context=context):
        pass


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def do_POST(self):
        self.close_connection = True
        if self.path != "/api/webhook":
            return self.reply(404, "not found")
        length = self.headers.get("Content-Length", "")
        if not (length.isascii() and length.isdigit()):
            return self.reply(411, "length required")
        if int(length) > MAX_BODY:
            return self.reply(413, "too large")
        body = self.rfile.read(int(length))
        expected = "sha256=" + hmac.new(os.environ["WEBHOOK_SECRET"].encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode(), self.headers.get("X-Hub-Signature-256", "").encode()):
            return self.reply(401, "invalid signature")

        if self.headers.get("X-GitHub-Event") != "push":
            return self.reply(200, "ignored")
        event = json.loads(body)
        repository = event["repository"]["full_name"]
        if event["ref"] != "refs/heads/main" or repository not in REPOSITORIES:
            return self.reply(200, "ignored")

        failed = []
        for namespace in REPOSITORIES[repository]:
            try:
                request_sync(namespace, repository.split("/")[1])
            except OSError as error:
                self.log_error("%s: %s", namespace, error)
                failed.append(namespace)
        if failed:
            return self.reply(502, "failed: " + ", ".join(failed))
        self.reply(200, "synced")

    def reply(self, status, message):
        body = message.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class DualStackServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


if __name__ == "__main__":
    if not os.environ["WEBHOOK_SECRET"]:
        raise SystemExit("WEBHOOK_SECRET is empty")
    DualStackServer(("::", 8080), Handler).serve_forever()
