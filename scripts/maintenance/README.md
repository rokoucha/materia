# Talos maintenance

`../talos-upgrade.py` first generates and validates one plan using the existing
TOPF tooling, then checks every live SecureBoot schematic. It pre-pulls each
node's exact installer into the `system` containerd namespace concurrently.
`--prefetch-only` stops there. `--execute` saves a private etcd snapshot, upgrades
one node at a time (waiting for the GitHub runner to be idle before each drain) and stops on any failed command or readiness gate. Nodes
already running the target version and schematic are skipped. For an intentional
schematic change, pass `--allow-schematic-change`. Use `--drain-timeout` to extend
the wait when workloads have long termination grace periods. Set it within
the Talos upgrade wait timeout.

```sh
./scripts/talos-upgrade.py --prefetch-only
./scripts/talos-upgrade.py --execute hydrogen phosphorus lithium
```

Choose the order after checking the VIP holder and workload placement. Keep
three-node etcd quorum; do not run multiple executors. Logs and the plan are in
`output/talos-upgrade-<UTC time>/`; the snapshot contains secrets. Supply a new
`--output-dir` for each run. Keep that directory private and retain it until the
upgrade has been accepted. `phases.log` records timestamps; capture terminal
output separately if full installer logs are needed. The gate timeout is ten
minutes (`--health-timeout`), independent of Talos's own upgrade/drain timeout.
A failed run requires investigation; do not bypass drain or health checks.

Between nodes, require all nodes Ready/schedulable, Talos health (including etcd),
target CSI registration/Pod readiness, CNPG instances, and Deployments/StatefulSets/DaemonSets
ready. Low-priority Actions runners can be preempted during maintenance and are
excluded only from intermediate workload gates. The final gate requires them and
all active Pods; historical completed/failed Job Pods do not block it. API Secret
reads verify decryption without printing values. Installer prefetch is parallel;
installation and reboot are never parallel. This procedure requires Python 3,
`kubectl`, `talosctl`, GitHub CLI (`gh`, runner read permission), and the TOPF generation dependencies documented in README.

CNPG single-instance Clusters use `smartShutdownTimeout: 30`: active connections
have thirty seconds to finish before fast shutdown rolls back open transactions.
The default 1800-second `stopDelay` remains for clean shutdown and WAL work.
This does not make a single-instance database highly available. Sophie's Cluster
is managed in the Sophie repository.

# Actions runner CSI storage

The runner uses runner-state-group and pnpm-store-group on truenas-nvmeof
(NVMe/TCP, ext4). With fsGroup 123 and OnRootMismatch, roots remain 0:123 / 2770
without repeating the recursive ownership repair. On 2026-12-02 both volumes
were copied from beryllium-nfs-group and verified (contents, modes, owners);
the old Synology PVs have since been reclaimed.

The 2026-11-14 migration verified copied file contents, modes and symbolic links.
Two concurrent remount checks started in 5 and 10 seconds, with unchanged stable
file ctime/inode and CSI chmod skipped. The production runner became Ready in
5 seconds and resumed queued CI. These are Pod remount measurements; total time
for a subsequent Talos version upgrade still needs measurement.

The obsolete claim definitions and one-time copy Job have been removed after
acceptance. Backend reclamation is a separate operational step: confirm each
PV and NAS share is gone rather than assuming a Git merge reclaimed storage.
A future storage migration needs a new plan; the removed claims are not a
rollback target. The default StorageClass and other applications are unchanged.

Keep PV protection finalizers intact. For retiring unused storage, remove Git
references first, confirm no consumers or VolumeAttachments, then use normal
CSI reclamation and verify both PV and NAS share removal. A Retain PV alone does
not reclaim its backing data. Process one volume at a time and stop on failure;
changing a still-present, non-deleting PV back to Retain can stop later retries,
but cannot undo a DeleteVolume request already in progress.

## Kubernetes updates with tuppr

Argo CD manages tuppr in the `system-upgrade` namespace. The foundation can
sync without an upgrade resource. Apply only the API-access document on each
control plane once. Preview the patch with `--dry-run` before applying it
without that flag.

```sh
talosctl -e <node-ip> -n <node-ip> patch machineconfig \
  --patch @talpatches/all/95-tuppr.yaml --mode=no-reboot --dry-run
```

Before merging the first Kubernetes upgrade, confirm that tuppr is Ready,
the Talos ServiceAccount has produced `tuppr-talosconfig`, and a
server-side dry run of the upgrade resource passes its admission webhook.
Verify Talos API access from the upgrade namespace and keep a fresh etcd
snapshot outside the cluster. Merge the version PR during maintenance.
Argo CD syncs it automatically. Watch `kubectl get kubernetesupgrade -w`
and confirm all control planes and nodes report the target version, etcd
is healthy, and CoreDNS, Cilium, CSI and the main workloads are ready.

If an upgrade stalls, inspect its status, Jobs and the actual versions
before retrying. Suspend the resource to prevent further reconciliation.
An accepted Talos operation may still be running. Use the LAN recovery path
if Kubernetes is unavailable.

## Talos OS updates with tuppr

The same Application syncs the `TalosUpgrade` resource. Renovate updates its
target together with `topf.yaml`. Merging the PR starts the rollout. Check the
live schematic and Secure Boot installer for each selected node and keep a
fresh etcd snapshot outside the cluster before merging.

Wait for the Talos installer workflow's `prebuild` job before merging a Talos
version PR. It requests the Secure Boot installer index for each distinct
schematic in `topf.yaml` so Image Factory can build it before tuppr starts.
It checks for linux/amd64 but does not download layers or test node connectivity.
Keep tuppr's pre-pull enabled to check those before draining any node.

Before the first real update, reconcile any stale installer image stored in
the machine config with the running schematic. Read the running schematic
from Talos extension status and compare it with `topf schematic-ids`. Change
only the stored image to
`factory.talos.dev/metal-installer-secureboot/<schematic>:<running-version>`.
Preview the patch with `talosctl patch machineconfig --mode=no-reboot --dry-run`
before applying it. For the current configs, hydrogen uses
`UnattendedInstallConfig.installer.image`; lithium and phosphorus use
`machine.install.image`. tuppr refuses to update if a stored installer
schematic differs from the running one.

The first rollout targets phosphorus. After it passes the node, etcd, CSI,
CNPG and workload checks described above, remove the node selector in a
separate PR to roll out to the other nodes. Keep one node per batch with the
etcd check and volume-detach wait enabled. Watch `kubectl get talosupgrade -w`.
Use the LAN procedure above if Kubernetes is unavailable.
