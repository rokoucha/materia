#!/usr/bin/env python3
"""Render candidate files from chlorine's PD snapshot without touching the checkout."""
import argparse
from ipaddress import IPv6Address, IPv6Network
from itertools import combinations
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def validate(plan):
    site = IPv6Network(plan["delegatedPrefix"])
    node = IPv6Network(plan["nodeCIDR"])
    reserved = IPv6Network(plan["reservedCIDR"])
    blocks = [IPv6Network(plan[k]) for k in ("podCIDR", "serviceCIDR", "defaultCIDR", "lbCIDR")]
    if (site.prefixlen != 56 or not site.is_global or site.is_multicast
            or plan["pool"] != "pd-" + site.network_address.packed.hex()
            or any(n.prefixlen != 64 or n.network_address != site[i << 64]
                   for i, n in ((2, node), (3, reserved)))
            or IPv6Address(plan["routerAddress"]) not in node
            or IPv6Address(plan["routerAddress"]).scope_id is not None
            or any(not b.subnet_of(reserved) for b in blocks)
            or [b.prefixlen for b in blocks] != [108, 108, 108, 112]
            or any(a.overlaps(b) for a, b in combinations(blocks, 2))
            or IPv6Address(plan["clusterDNS"]) != blocks[1][10]):
        raise ValueError("inconsistent PD snapshot")
    return node


def render(plan, output):
    node = validate(plan)
    output.mkdir(exist_ok=False)

    def write(name, text):
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    # The router generates the assignments. Reject inconsistent snapshots before rendering.
    def update(name, fields):
        expression = " | ".join(f"{key} = {json.dumps(value, default=str)}" for key, value in fields.items())
        write(name, subprocess.check_output(["yq", expression, ROOT / name], text=True))

    update("talpatches/all/25-resolver.yaml", {
        ".nameservers": [{"address": IPv6Address(plan["routerAddress"])}, {"address": "172.16.2.1"}],
    })
    update("talpatches/all/26-resolver-route.yaml", {
        ".routes[0].destination": f'{IPv6Address(plan["routerAddress"])}/128',
    })
    update("talpatches/all/20-network.yaml", {
        ".podSubnets[1]": IPv6Network(plan["defaultCIDR"]),
        ".serviceSubnets[1]": IPv6Network(plan["serviceCIDR"]),
    })
    update("system/cilium/values.yaml", {
        ".ipam.operator.autoCreateCiliumPodIPPools.default.ipv6.cidrs[0]": IPv6Network(plan["defaultCIDR"]),
    })
    name = "talpatches/all/40-kubelet-serving-certificate.yaml"
    update(name, {".clusterDNS": [IPv6Address(plan["clusterDNS"]), "10.96.0.10"]})

    # Preserve the three existing interface IDs and the exact /128 trust boundary.
    name = "system/kubelet-csr-approver/values.yaml"
    def rebase(match):
        return str(node[int(IPv6Address(match[0])) & ((1 << 64) - 1)])
    text, count = re.subn(r"(?m)(?<=^  - )[0-9a-fA-F:]+(?=/128$)", rebase, (ROOT / name).read_text())
    if count != 3:
        raise ValueError("check node identities before regenerating CSR prefixes")
    write(name, text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(json.loads(args.snapshot.read_text()), args.output)
