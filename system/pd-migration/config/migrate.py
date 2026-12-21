#!/usr/bin/env python3
"""Advance one PDB-respecting eviction per reconciliation; all state is in the API."""
import ipaddress
import hashlib
import json
import os
import socket
import ssl
import time
import urllib.parse
import urllib.error
import urllib.request
from unittest.mock import patch

PREFIX = "pd.materia.rokoucha.com/"
V4 = "ipam.cilium.io/ipv4-pool"
V6 = "ipam.cilium.io/ipv6-pool"
ROOT = "/var/run/secrets/kubernetes.io/serviceaccount"


class API:
    def __init__(self):
        self.server = os.environ.get("API_SERVER") or "https://" + os.environ["KUBERNETES_SERVICE_HOST"] + ":443"
        if ipaddress.ip_address(urllib.parse.urlparse(self.server).hostname).version != 4:
            raise ValueError("control API must use IPv4")
        self.context = ssl.create_default_context(cafile=ROOT + "/ca.crt")

    def request(self, path, body=None, method=None):
        with open(ROOT + "/token") as f:
            headers = {"Authorization": "Bearer " + f.read().strip()}
        if body is not None:
            headers["Content-Type"] = "application/merge-patch+json" if method == "PATCH" else "application/json"
        req = urllib.request.Request(self.server + path, headers=headers,
                                     data=None if body is None else json.dumps(body).encode(), method=method)
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, context=self.context, timeout=30) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                # Only retry reads: an eviction's 429 is a PDB decision.
                if req.get_method() != "GET" or error.code != 429 or attempt == 3:
                    raise
                retry_after = error.headers.get("Retry-After", "")
                delay = int(retry_after) if retry_after.isdigit() else 2 ** attempt
                if delay > 5:
                    raise  # Leave long waits to the next scheduled Job.
                error.close()
                print(f"GET {path}: HTTP 429; retrying in {delay}s", flush=True)
                time.sleep(delay)


def ready(pod):
    return any(c["type"] == "Ready" and c["status"] == "True"
               for c in pod.get("status", {}).get("conditions", []))


def active(pod):
    return not pod["spec"].get("hostNetwork") and pod.get("status", {}).get("phase") not in ("Succeeded", "Failed")


def in_pool(pod, cidr):
    return any(ipaddress.ip_address(p["ip"]) in cidr
               for p in pod.get("status", {}).get("podIPs", []))


def recreate_allowed(pod, namespaces, initial, approved=()):
    if pod["metadata"].get("labels", {}).get("app.kubernetes.io/name") == "pd-migration":
        return False  # The next scheduled Job uses the new pool; never evict this process.
    owners = [o for o in pod["metadata"].get("ownerReferences", []) if o.get("controller")]
    annotations = pod["metadata"].get("annotations", {})
    if annotations.get("kubernetes.io/config.mirror"):
        return False
    if not owners:
        return False  # Independent pods require a durable replacement manifest, never an eviction.
    kind = owners[0]["kind"]
    if kind in ("ReplicaSet", "DaemonSet"):
        return True
    allowed = annotations.get(PREFIX + "recreate") == "allow"
    allowed |= namespaces[pod["metadata"]["namespace"]].get("metadata", {}).get("annotations", {}).get(PREFIX + "recreate") == "allow"
    identity = {k: owners[0].get(k) for k in ("apiVersion", "kind", "name")}
    identity["namespace"] = pod["metadata"]["namespace"]
    allowed |= identity in approved
    supported = kind in ("StatefulSet", "Job") or (kind == "Cluster" and owners[0].get("apiVersion") == "postgresql.cnpg.io/v1")
    return (initial or allowed) and supported


def verify_egress(cidr):
    lookup = socket.getaddrinfo
    def ipv6(host, port, family=0, *args, **kwargs):
        return lookup(host, port, socket.AF_INET6, *args, **kwargs)
    with patch("socket.getaddrinfo", ipv6):
        with urllib.request.urlopen("https://www.cloudflare.com/cdn-cgi/trace", timeout=20) as response:
            trace = dict(line.split("=", 1) for line in response.read().decode().splitlines() if "=" in line)
    if ipaddress.ip_address(trace["ip"]) not in cidr:
        raise ValueError("IPv6 egress is still masqueraded: " + trace["ip"])


def sync_proxy_trust(api, cidr):
    networks = {str(cidr)}
    for pool in api.request("/apis/cilium.io/v2alpha1/ciliumpodippools")["items"]:
        if pool["metadata"].get("labels", {}).get(PREFIX + "managed") != "true":
            continue
        for value in pool["spec"].get("ipv6", {}).get("cidrs", []):
            network = ipaddress.ip_network(value)
            if network.version != 6 or network.prefixlen != 108 or not network.is_global:
                raise ValueError("invalid managed proxy network: " + value)
            networks.add(str(network))
    trusted = ",".join(["fd00::/108", "::ffff:10.244.0.0/112", "10.244.0.0/16"] + sorted(networks))
    path = "/api/v1/namespaces/mastodon/configmaps/proxy-trust"
    if api.request(path).get("data", {}).get("TRUSTED_PROXY_IP") != trusted:
        api.request(path, {"data": {"TRUSTED_PROXY_IP": trusted}}, "PATCH")
    digest = hashlib.sha256(trusted.encode()).hexdigest()
    annotation = PREFIX + "proxy-trust"
    # Roll one deployment at a time; never select a new pool until both have
    # loaded the new and retained generations. The annotation survives restarts.
    for name in ("mastodon-web", "mastodon-streaming"):
        path = "/apis/apps/v1/namespaces/mastodon/deployments/" + name
        deployment = api.request(path)
        template = deployment["spec"]["template"]
        env = template["spec"]["containers"][0].get("env", [])
        if not any(e.get("name") == "TRUSTED_PROXY_IP" and e.get("valueFrom", {}).get("configMapKeyRef") ==
                   {"name": "proxy-trust", "key": "TRUSTED_PROXY_IP"} for e in env):
            raise ValueError("Mastodon dynamic proxy trust is not configured: " + name)
        if template["metadata"].get("annotations", {}).get(annotation) != digest:
            api.request(path, {"spec": {"template": {"metadata": {"annotations": {annotation: digest}}}}}, "PATCH")
            return False
        replicas = deployment["spec"].get("replicas", 1)
        status = deployment.get("status", {})
        if (status.get("observedGeneration", 0) < deployment["metadata"]["generation"]
                or any(status.get(k, 0) != replicas for k in ("replicas", "updatedReplicas", "availableReplicas"))):
            return False
    return True


def retired_replicaset(api, previous, pods, old, before):
    # A controller change (e.g. Deployment -> DaemonSet) cannot produce
    # a replacement owned by the old UID. Only close a completed migration.
    if previous.get("pendingKind") != "ReplicaSet" or old or not pods:
        return False
    if any(not ready(p) or p["metadata"].get("deletionTimestamp")
           or any(o.get("uid") == previous["pendingOwner"] for o in p["metadata"].get("ownerReferences", []))
           for p in pods):
        return False
    # Accept only a same-namespace DaemonSet replacing deployment-<hash>.
    name, _, suffix = previous["pendingOwnerName"].rpartition("-")
    ns = previous["pendingNamespace"]
    successors = [o["uid"] for p in pods
                  if p["metadata"]["namespace"] == ns and p["metadata"]["uid"] not in before
                  for o in p["metadata"].get("ownerReferences", [])
                  if o.get("controller") and o["kind"] == "DaemonSet" and o["name"] == name]
    if not suffix or not successors:
        return False
    base = "/apis/apps/v1/namespaces/" + ns
    try:
        api.request(base + "/replicasets/" + previous["pendingOwnerName"])
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        error.close()
    else:
        return False
    ds = api.request(base + "/daemonsets/" + name)
    status = ds["status"]
    desired = status["desiredNumberScheduled"]
    meta = ds["metadata"]
    return (meta.get("annotations", {}).get(PREFIX + "replaces-replicaset") == previous["pendingOwnerName"]
            and not meta.get("deletionTimestamp") and desired > 0 and successors.count(meta["uid"]) == desired
            and status["observedGeneration"] == ds["metadata"]["generation"]
            and status["updatedNumberScheduled"] == status["numberAvailable"] == desired)


def write_status(api, status):
    data = dict.fromkeys(("pendingOwner", "pendingKind", "pendingOwnerName", "previousUIDs", "pendingUID", "pendingNamespace", "pendingName", "blocked", "evicted", "egressVerified"))
    data.update(status)
    api.request("/api/v1/namespaces/kube-system/configmaps/pd-migration-status", {"data": data}, "PATCH")


def evict(api, meta):
    api.request("/api/v1/namespaces/" + meta["namespace"] + "/pods/" + meta["name"] + "/eviction",
                {"apiVersion": "policy/v1", "kind": "Eviction", "metadata": {"name": meta["name"], "namespace": meta["namespace"]},
                 "deleteOptions": {"preconditions": {"uid": meta["uid"]}}}, "POST")


def reconcile(api, approved=()):
    desired = api.request("/api/v1/namespaces/kube-system/configmaps/pd-desired")["data"]
    pool = desired["pool"]
    cidr = ipaddress.ip_network(desired["podCIDR"])
    if cidr.version != 6 or cidr.prefixlen != 108 or not pool.startswith("pd-"):
        raise ValueError("invalid desired pool")
    actual = api.request("/apis/cilium.io/v2alpha1/ciliumpodippools/" + pool)
    if actual["spec"]["ipv6"] != {"cidrs": [str(cidr)], "maskSize": 120}:
        raise ValueError("desired pool has not been prepared")
    nodes = api.request("/apis/cilium.io/v2/ciliumnodes")["items"]
    if not nodes or any(n["spec"]["ipam"].get("podCIDRs") for n in nodes):
        raise ValueError("cluster-pool migration is not complete")
    # Each agent must report multi-pool before non-default pools can be selected.
    agents = api.request("/api/v1/namespaces/kube-system/pods?labelSelector=k8s-app%3Dcilium")["items"]
    if len(agents) != len(nodes) or not all(ready(p) for p in agents):
        raise ValueError("Cilium agents are not ready")
    if any(p["metadata"].get("annotations", {}).get(PREFIX + "multi-pool") != "true" for p in agents):
        raise ValueError("Cilium agents have not rolled into verified multi-pool configuration")
    if not sync_proxy_trust(api, cidr):
        # Do not erase a pending eviction when trust refresh interrupts migration.
        api.request("/api/v1/namespaces/kube-system/configmaps/pd-migration-status",
                    {"data": {"phase": "proxy-trust", "egressVerified": None,
                              "blocked": "waiting for Mastodon proxy trust rollout"}}, "PATCH")
        return
    namespaces = {n["metadata"]["name"]: n for n in api.request("/api/v1/namespaces")["items"]}
    all_pods = api.request("/api/v1/pods")["items"]
    pods = [p for p in all_pods if active(p)]
    previous = api.request("/api/v1/namespaces/kube-system/configmaps/pd-migration-status").get("data", {})
    # Pod/template annotations override Namespace selection. Stop before evicting
    # anything if a workload would continue to request an obsolete pool.
    for pod in pods:
        annotations = pod["metadata"].get("annotations", {})
        if any(k in annotations for k in ("ipam.cilium.io/ip-pool", V4, V6)):
            raise ValueError("pod pool override needs removal: " + pod["metadata"]["name"])
    for ns in namespaces.values():
        name = ns["metadata"]["name"]
        if ns["metadata"].get("deletionTimestamp"):
            continue
        annotations = ns["metadata"].get("annotations", {})
        if annotations.get(V4) != "default" or annotations.get(V6) != pool:
            api.request("/api/v1/namespaces/" + name,
                        {"metadata": {"annotations": {V4: "default", V6: pool}}}, "PATCH")
    old = [p for p in pods if not in_pool(p, cidr)]
    status = {"generation": pool, "remaining": str(len(old)), "phase": "migrating"}
    if previous.get("pendingOwner"):
        original = next((p for p in pods if p["metadata"]["uid"] == previous["pendingUID"]), None)
        before = set(json.loads(previous["previousUIDs"]))
        replacement = [p for p in pods if p["metadata"]["uid"] not in before
                       and any(o.get("uid") == previous["pendingOwner"] for o in p["metadata"].get("ownerReferences", []))]
        finished = False
        if previous.get("pendingKind") == "Job":
            job = api.request("/apis/batch/v1/namespaces/" + previous["pendingNamespace"] + "/jobs/" + previous["pendingOwnerName"])
            finished = any(c["type"] in ("Complete", "Failed") and c["status"] == "True"
                           for c in job.get("status", {}).get("conditions", []))
        if not finished and not any(ready(p) for p in replacement) and not (
                original is None and retired_replicaset(api, previous, pods, old, before)):
            status.update({k: previous[k] for k in ("pendingOwner", "pendingKind", "pendingOwnerName", "previousUIDs", "pendingUID", "pendingNamespace", "pendingName") if k in previous})
            status["blocked"] = "waiting for evicted workload replacement"
            write_status(api, status)
            if original and not original["metadata"].get("deletionTimestamp"):
                evict(api, original["metadata"])
            print(json.dumps({k: v for k, v in status.items() if k != "previousUIDs"}), flush=True)
            return
    if old:
        # A replacement must become Ready before the next eviction. Re-evaluate
        # from live objects after every restart; an interrupted eviction is safe.
        unavailable = [p for p in pods if p["metadata"].get("deletionTimestamp") or not ready(p)]
        initial = os.environ.get("ALLOW_INITIAL_STATEFUL", "false") == "true"
        candidate = next((p for p in old if recreate_allowed(p, namespaces, initial, approved)), None)
        if unavailable:
            candidate = None
            if len(unavailable) == 1:
                unhealthy = unavailable[0]
                # Replacing the sole unhealthy incumbent adds no disruption.
                # A pending Pod without an IPv6 assignment may already be new.
                if (unhealthy in old and not unhealthy["metadata"].get("deletionTimestamp")
                        and unhealthy.get("status", {}).get("phase") == "Running"
                        and any(ipaddress.ip_address(a["ip"]).version == 6 for a in unhealthy["status"].get("podIPs", []))
                        and recreate_allowed(unhealthy, namespaces, initial, approved)):
                    candidate = unhealthy
            if candidate is None:
                status["blocked"] = ",".join(p["metadata"]["namespace"] + "/" + p["metadata"]["name"] for p in unavailable)
        if candidate:
            meta = candidate["metadata"]
            owner = next(o for o in meta["ownerReferences"] if o.get("controller"))
            status.update(pendingOwner=owner["uid"], pendingKind=owner["kind"], pendingOwnerName=owner["name"])
            status["previousUIDs"] = json.dumps([p["metadata"]["uid"] for p in pods])
            status.update(pendingUID=meta["uid"], pendingNamespace=meta["namespace"], pendingName=meta["name"])
            # Persist the wait before eviction so a process restart cannot
            # cause a second disruption while no replacement exists yet.
            write_status(api, status)
            evict(api, meta)
            status["evicted"] = meta["namespace"] + "/" + meta["name"]
        elif "blocked" not in status:
            status["blocked"] = "recreate approval or independent-pod replacement required"
    else:
        if not all(ready(p) for p in pods):
            status["blocked"] = "waiting for pod readiness"
        else:
            status["phase"] = "pods-ready"
            try:
                verify_egress(cidr)
                status["egressVerified"] = pool
            except (OSError, ValueError) as error:
                status["blocked"] = str(error)
    write_status(api, status)
    print(json.dumps({k: v for k, v in status.items() if k != "previousUIDs"}), flush=True)
    return status


if __name__ == "__main__":
    api = API()
    with open("/app/recreate.json") as f:
        approved = json.load(f)
    loops = int(os.environ.get("RECONCILE_LOOPS", "8"))
    for attempt in range(loops):
        status = reconcile(api, approved)
        if status and status.get("egressVerified"):
            break
        if attempt + 1 < loops:
            time.sleep(5)
