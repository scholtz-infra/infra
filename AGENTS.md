# AGENTS.md

Instructions for AI agents (and humans) operating this repository. This repo is the single source
of truth for a Kubernetes cluster on Hetzner dedicated servers. The agent manages the
infrastructure; the owner agrees to changes in the conversation and oversees them through the
merged pull requests (with the review findings left open, in their comments) and the run history.

## What is managed here

| Layer | How | Where |
|---|---|---|
| Servers (Ubuntu, Hetzner dedicated) | Ansible roles | `roles/base`, `roles/firewall`, `roles/diskhealth` |
| Data volumes on the servers (`/mnt/...`) | Ansible | `roles/storage`, `inventory/production/host_vars/`, `playbooks/storage.yml`, `docs/storage.md` |
| Kubernetes (vanilla, kubeadm, stacked etcd) | Ansible | `roles/containerd`, `roles/apilb`, `roles/kubernetes`, `playbooks/site.yml` |
| In-cluster platform (Cilium incl. ingress, cert-manager, Longhorn, local-path, Headlamp dashboard, monitoring with Prometheus, Alertmanager and Grafana, Vault, later Redis etc.) | Helm, driven by Ansible | `platform/releases.yml`, `platform/values/`, `playbooks/platform.yml` |
| Application secrets (HashiCorp Vault, synced into Kubernetes Secrets) | Helm; initialised, unsealed and configured by Ansible | `playbooks/tasks/vault-*.yml`, `playbooks/vault-import.yml`, `docs/vault.md` |
| Vault snapshots (local, every 6 hours, encrypted by Vault) | systemd timer on the control-plane nodes | `roles/vaultbackup`, `docs/vault.md` |
| Access for application repositories | GitHub OIDC + RBAC | `platform/tenants.yml`, `docs/app-deploy.md` |
| Applications without a pipeline of their own | Manifests and Helm releases in the private `config` repository, applied by Ansible | `playbooks/apps.yml`, `docs/apps.md` |
| Network access between namespaces | Cilium / Kubernetes network policies, deny-first | `platform/network.yml` |
| OS patching, Kubernetes upgrades | Ansible, rolling, one node at a time | `playbooks/os-patch.yml`, `playbooks/k8s-upgrade.yml` |
| etcd snapshots and defragmentation, certificate renewal, housekeeping | systemd timer on the nodes, monthly playbook | `roles/etcd`, `playbooks/maintenance.yml` |
| Health (SMART, RAID, updates, certificates, etcd, nodes, pods, Vault seal state) | Daily workflow, opens an issue | `playbooks/health.yml`, `scripts/` |
| Messages to the owner in Teams, only when the owner is needed | Workflows and the agent | `scripts/notify_teams.py`, `.github/workflows/notify.yml`, `docs/notifications.md` |

Applications are deployed in one of two ways: by GitHub Actions in their own repository into the
namespace granted in `platform/tenants.yml`, or from the private `config` repository
(`~/config` on the owner's machine) by the `apps` playbook of this repository.

**This repository is public, the `config` repository is private.** Anything that describes the
owner's applications (names, hostnames, settings, manifests) belongs in `config`; keep it out of
this repository, its pull requests, issues and workflow logs. The `config` repository has no
workflows: every pipeline is here. A secret belongs in neither repository.

## Architecture decisions (do not change without asking the owner)

- **Vanilla Kubernetes with kubeadm**, etcd stacked on the control-plane nodes (static pods).
- **Control-plane nodes also run workloads** (taint removed). `control_plane` must contain 1, 3 or
  5 hosts. The cluster starts with **one** server: it is *not* highly available until there are
  three control-plane nodes. Go from 1 straight to 3, never to 2 (etcd quorum).
- **API high availability without a floating IP**: every node runs HAProxy on
  `127.0.0.1:7443` balancing over all API servers. `controlPlaneEndpoint` is
  `api.k8s.internal:7443`, which resolves to 127.0.0.1 on every node.
- **Network**: servers only have public IPs. The host firewall (nftables table `inet hostfw`)
  allows everything between cluster nodes; from the internet only the SSH port; the API and
  ingress ports only from the load balancer. The one other way in: a namespace of the `config`
  repository may open single pod ports to the internet (`public_ports`, reached through a
  NodePort service on a high port, `docs/apps.md`). Each such port is agreed with the owner.
- **Non-standard ports, kept secret**: API servers listen on `kube_api_port` (not 6443), which
  exists only in the `K8S_API_PORT` secret; the public API address is
  `https://k8s.biatec.io:<K8S_API_PORT>` through the load balancer. sshd listens on a high port
  that exists only in the `SSH_PORT` secret (the owner sets it when preparing a server). Never
  write either number into the repository, a PR, an issue or a log.
  Cilium is the CNI, replaces kube-proxy, and encrypts pod traffic between nodes with WireGuard.
- **Deny-first networking**: every pod only accepts traffic from its own namespace and from the
  nodes; DNS is open. Traffic between namespaces, and from the internet, exists only if it is
  listed in `platform/network.yml` (or, for the namespaces of the `config` repository, in its
  `namespaces.yml`). Never widen the baseline policies in
  `playbooks/templates/network-policies.yaml.j2` without asking the owner. Outgoing traffic is
  not restricted. Tenant namespaces enforce the `baseline` pod security standard.
- **Web traffic**: a Hetzner Cloud Load Balancer (167.235.110.199 / 2a01:4f8:1c1f:690b::1,
  configured by the owner in the Hetzner console) forwards TCP 443 (PROXY protocol on or off, matching `ingress_proxy_protocol`) to
  `ingress_https_port` on every node, or to 443, which the host firewall redirects there for
  the load balancer only (and the API port without PROXY protocol to the API servers), where Cilium's built-in ingress controller (IngressClass `cilium`, classic Ingress
  API) terminates TLS. Port 80 of the load balancer goes the same way to `ingress_http_port`
  and only redirects to HTTPS and answers Let's Encrypt HTTP-01 challenges: nothing is served
  over plain HTTP, so every Ingress needs a `tls` section. DNS records
  point at the load balancer and are managed by the owner in Cloudflare. cert-manager issues Let's Encrypt
  certificates with the Cloudflare DNS-01 challenge (ClusterIssuers `letsencrypt` and
  `letsencrypt-staging`; the default, for zones the Cloudflare token covers) or with the HTTP-01
  challenge (`letsencrypt-http` and `letsencrypt-http-staging`; for any other hostname that
  already points at the load balancer). A namespace only receives web traffic if it is in `network_web`.
- **Storage**: `longhorn` (default StorageClass, replicated across nodes once there are several)
  and `local-path` (node-local disk, fastest, pod is pinned to its node). The data volumes of
  a server (`/mnt/...`, `docs/storage.md`) have no StorageClass: an application of the `config`
  repository gets a directory there through a `hostPath` PersistentVolume with a node affinity
  for that server (`docs/apps.md`). Never pin such a pod with `spec.nodeName`.
- **Server access**: Ansible logs in as the unprivileged user `infra` (key only, no password)
  and becomes root with passwordless sudo. Root login over SSH, with a key or with the
  root password, stays possible as the owner's last resort (`PermitRootLogin yes`,
  `PasswordAuthentication yes`): never switch it off, never use it. The owner
  prepares every new server by hand with `scripts/bootstrap-server.sh` (`docs/server-setup.md`).
- **Server addresses** exist only in the `NODE_IPS` secret (`<inventory name> <IPv4>` per line);
  the inventory holds names and groups only. Like the SSH port, never write a server address
  into the repository, a PR, an issue or a log. Files that leave the runner (log artifact,
  health report) pass through `scripts/redact.py`.
- **Infrastructure secrets** are GitHub repository secrets of this repo, by the owner's choice not split per
  environment (`SSH_PRIVATE_KEY`, `SSH_KNOWN_HOSTS`, `SSH_PORT`, `NODE_IPS`,
  `K8S_API_PORT`, `CLOUDFLARE_API_TOKEN`, `VAULT_UNSEAL_KEY`, `VAULT_ROOT_TOKEN`,
  `VAULT_ADMIN_PASSWORD`, `TEAMS_WEBHOOK_URL`; list and formats in `docs/secrets.md`). Never commit a secret, never print one in a workflow log (`no_log: true`
  in Ansible).
- **Application secrets** live in HashiCorp Vault (`docs/vault.md`), in `kv/<namespace>/<name>`,
  and nowhere else: not in a repository (this one is public), not in a ConfigMap, not in a
  workflow log. The Vault Secrets Operator copies them into Kubernetes Secrets and keeps them
  current; a namespace can only read its own path. Vault is unsealed by the playbooks with the
  `VAULT_UNSEAL_KEY` repository secret; the key is not stored in the cluster. The Vault login
  page is public at `vault_fqdn`.
- **Versions are pinned** in `inventory/production/group_vars/all.yml` and
  `platform/releases.yml`, and move forward only by pull request (Renovate opens them).

## Rules for the agent

1. **Every change is a pull request.** Never push to `main`. (The private `config` repository
   is the exception: it has no workflows and no checks, changes are committed to its `main`
   directly; they reach the cluster only through an `apps` run.) One topic per PR, and the PR
   description says what will change on the servers and which workflow has to run after merge.
   **Review before merge.** Each `/code-review high <PR>` run is one round. Note the head
   commit before it (`gh pr view <PR> --json headRefOid`); the round applies to that commit
   only. Fix every `important` finding, or show that it is wrong and say why in a comment on
   the pull request. A rebutted finding stays closed when a later round repeats it with
   nothing new; when a later round repeats it with a new argument or failure case, or the
   agent is not sure, the owner decides. A real `important` bug is never left open without
   the owner's answer. Smaller findings are
   fixed in the same pull request when they belong to its topic and the fix is small,
   otherwise they go to a pull request or issue of their own or are named in the comment with
   the reason. A new round is needed after every push that fixes an `important` finding; a
   comment alone needs none. The pull request is ready when the last round left no
   `important` finding open. Commits after that round may only fix the smaller findings it
   named, without changing behaviour beyond them; they need a green `Lint`, and anything more
   needs another round. Merge with `gh pr merge <PR> --merge --match-head-commit <sha>` (the
   head the last round read, or the head after those small fixes). After the third round
   that leaves an `important` finding open, stop and ask the owner. Comments in this public
   repository contain nothing about the owner's applications, no server address, port or
   secret; in a private repository the usual care applies. When a fix changes what happens
   on the servers, update the description.

   **Merge and run.** The agent merges when `Lint` is green and the change follows what was
   agreed with the owner in the conversation (rule 4), and runs the workflow the change needs
   right after the merge. Before merging a change that needs a disruptive run or is a version
   bump: dispatch `Health check` and merge only when that run is green (unless the change is
   the fix for what it reports, rule 5), and look at `gh run list --workflow ansible.yml` and
   the schedules (`os-patch` Sunday 03:00 UTC, `maintenance` on the 1st, 04:00 UTC) so that
   no scheduled run starts from the new `main` before the agent's own run.

   **Renovate.** Renovate pull requests follow the `maintenance` skill (release notes, order,
   one at a time) and are merged only when the owner agreed to the update in the
   conversation. Before merging, the agent says in a comment which workflow follows:
   `platform` for anything in `platform/releases.yml` (charts, Helm, local-path-provisioner),
   `k8s-upgrade` for `kubernetes_version` (skill `k8s-upgrade`; one minor version at a time),
   `site` for anything else in `group_vars`, and for Ansible in `requirements.txt` a `site`
   dry run (`check`) right after the merge, before the next scheduled run. After a GitHub
   Actions update (workflows, `.github/actions`) run `Health check` once, and after a major
   update of `actions/checkout` also `apps` (it checks out a second repository; the run is
   safe to repeat): `Lint` does not exercise the workflows that reach the servers, and the
   next one to find a broken action would be a scheduled run. `requirements-dev.txt` only
   feeds `Lint`. Revert the update by pull request, before the next scheduled run, when the
   run after it shows that the tooling broke: the dry run fails because of Ansible itself; a
   step of the workflow fails (checkout, setup, artifact upload; not the last step, which
   only says that problems were found); the collection step warns that the health playbook
   failed; or the report calls every server unreachable. Problems the report finds on the
   servers themselves are a health alert, not a reason to revert.
   When the update needs other changes too, the agent opens its own pull request with the
   version bump and those changes together, and closes Renovate's after its own is merged,
   only when both name the same version; it does not push to Renovate branches.

   **`config` repository.** No pull request: read the diff critically before the push, and
   tell the owner in the conversation what was left open.
2. **Servers are changed only by GitHub Actions** (`Run playbook` workflow). Reading state is
   done with the `Health check` workflow first. When that is not enough, the agent may log in
   directly from the owner's machine **for debugging only**: `ssh <inventory name>` (the owner
   keeps address, port, user `infra` and key in `~/.ssh/config`). On that connection only look:
   read files, logs and command output (`lsblk`, `df`, `journalctl`, `systemctl status`,
   `kubectl get`/`describe`, ...). Never change anything through it: no edits, installs,
   restarts, `kubectl apply`/`delete`. A fix found this way goes through a pull request and a
   workflow like any other change. Say in the conversation when the connection was used and
   for what. Never copy the address or the port from that configuration anywhere.
3. **Supervise what you start.** After dispatching a workflow, watch it to the end, read the log
   on failure, and report the outcome truthfully, including partial failures. Use the
   `run-workflow` skill.
4. **The owner approves in the conversation, not per run, and expects the whole task.** The
   owner does not want to review every pull request or run. What was agreed in the
   conversation is carried to the end by the agent without asking again: pull request, review
   until clean (rule 1), merge, workflow run, verification (`Health check`, rule 2), report. Do not
   stop in the middle to ask for a merge or a run. What still needs the owner's answer first:
   anything not discussed, anything that changes an architecture decision above, everything
   in rule 6, and every step a skill or document leaves to the owner (for example the switch
   over of a moved workload in `deploy-app`). What still stops a task:
   - rules 5 and 7 as they are written;
   - a review that does not become clean (rule 1);
   - a failed run or a failed verification: report it truthfully. Fix forward only when the
     fix stays inside what was agreed; otherwise the next step is the owner's;
   - a protection someone set up: a required check or reviewer, a branch protection, a
     required reviewer on the `production` environment, a denied tool permission. Wait for
     it or say once what is needed, finish everything that does not depend on it, and never
     reach the same action by another route or self-approve.

   The same holds in the other repositories a task touches (application charts and values;
   not the `config` repository, which rule 1 covers):
   their own agent instructions come first, the review of rule 1 applies there too, and
   their own checks and protections decide when a merge is possible, not `Lint` of this
   repository. A repository without checks is merged after a clean review only.
5. **One node at a time.** Anything disruptive (reboot, upgrade, drain) is rolling with
   `serial: 1`. Never run a disruptive action while the health check reports a degraded cluster,
   unless that action is the fix.
6. **Ask before destructive or irreversible actions**: removing a node, `kubeadm reset`, deleting
   volumes or namespaces, anything touching etcd data, restoring a Vault snapshot, wiping a disk.
7. **Latest versions, deliberately.** Keep Ubuntu packages, Kubernetes and platform charts
   current, but Kubernetes moves one minor version at a time, and a version bump is only done
   when the health check is green.
8. **Tell the owner in Teams when the owner is needed, and only then** (`docs/notifications.md`).
   The workflows do it for new or changed health problems and for failed scheduled runs. The
   agent does it with `gh workflow run notify.yml` at the point where a task stops for the
   owner (a decision, an approval, a blocked step from rule 4) and the owner is not in the
   conversation: one message per task, saying what happened and, as numbered steps, what the
   owner has to do, with one link. Never for progress, success, or something the agent can
   solve itself. The text is public in the run log: nothing about the owner's applications,
   no server address, port or secret.
9. Before pushing: `yamllint .`, `ansible-lint`, `ansible-playbook --syntax-check`, and
   `python3 -m unittest discover tests` must pass (the `Lint` workflow runs the same).

## Workflows

| Workflow | Trigger | Environment | Purpose |
|---|---|---|---|
| `Lint` (`lint.yml`) | PR, push to main | none | yamllint, ansible-lint, syntax check, unit tests |
| `Run playbook` (`ansible.yml`) | manual; weekly schedule runs `os-patch`, monthly `maintenance` | `production` | `site`, `platform`, `os-patch`, `k8s-upgrade`, `maintenance`, `storage`, `vault-import`, `apps` |
| `Health check` (`health.yml`) | daily 05:17 UTC, manual | none (no approval) | read-only report; opens/updates the `health-alert` issue, closes it after a healthy run, tells the owner about new or changed problems |
| `Notify owner` (`notify.yml`) | manual (the agent) | none | one Teams message to the owner (rule 8) |

Playbooks:

- `site` - converge all servers: OS baseline, firewall, sshd port, SMART monitoring, containerd, HAProxy,
  kubeadm; creates the cluster on first run, joins servers added to the inventory, then runs
  `platform`. Idempotent. Must not be limited away from control-plane nodes.
- `platform` - Helm releases, local-path-provisioner, tenant namespaces and RBAC, network policies.
- `os-patch` - `apt dist-upgrade` node by node; drain, reboot if required, uncordon.
- `k8s-upgrade` - rolling kubeadm upgrade to `kubernetes_version`.
- `storage` - creates and mounts the data volumes listed per server in `host_vars`
  (`docs/storage.md`); never touches a volume that already exists.
- `maintenance` - etcd snapshot and defragmentation, kubeadm certificate renewal, Vault unseal,
  housekeeping; every step only acts when needed.
- `apps` - applies the namespaces, network policies and manifests of the `config` repository,
  creates the server directories and installs the Helm releases listed in its `helm.yml`
  (`docs/apps.md`); never deletes anything except unlisted network policies.
- `vault-import` - writes the content of the temporary `VAULT_IMPORT` repository secret into
  Vault (`docs/vault.md`); delete that secret after the run.

## How oversight works

- **What changed and why**: merged pull requests.
- **What ran on the servers**: Actions history of `Run playbook`. Each run shows who started it,
  the commit, the play recap in the run summary, and keeps the full log as an artifact for 90 days.
- **Approval**: given by the owner in the conversation with the agent (rule 4). The
  `production` environment has no required reviewer, so runs, including the scheduled ones,
  start without waiting. The owner can add themselves as reviewer there at any time to get a
  click-to-approve step back.
- **Problems**: the daily health check comments on the open `health-alert` issue and closes it
  after a healthy run. The owner gets a Teams message for new or changed problems and for a
  failed scheduled run (`docs/notifications.md`).
- The agent reports in the conversation what it dispatched, the run URL and the result.

## Common tasks (skills in `.claude/skills/`)

| Task | Skill |
|---|---|
| Dispatch and supervise a workflow | `run-workflow` |
| Check the state of servers and cluster | `cluster-health` |
| Add a server / scale the cluster | `add-node` |
| Upgrade Kubernetes | `k8s-upgrade` |
| Add or update an infrastructure app (Redis, ...) | `platform-app` |
| Add, change or move an application of the `config` repository, and its secrets | `deploy-app` |
| Replace a failed disk | `replace-disk` |
| etcd: status, defragmentation, snapshots, member replacement, restore | `etcd` |
| Monthly maintenance routine, "is anything due?" | `maintenance` |

## Known gaps / roadmap

Not built yet, in rough priority order. Tell the owner when one of them becomes relevant.

1. **etcd, Vault and volume backups off the server** (Hetzner Storage Box or S3). etcd snapshots
   (`/var/backups/etcd`) and Vault snapshots (`vault_snapshot_dir`) exist only on the
   control-plane nodes themselves; losing the only server loses the cluster state and every
   secret stored in Vault. The owner chose local Vault snapshots only for now (2026-11-28).
   A Vault restore has not been rehearsed.
2. Alert delivery: Prometheus, Alertmanager and Grafana run (`docs/monitoring.md`), but
   Alertmanager sends notifications nowhere until the owner names a destination. etcd,
   scheduler and controller manager are not scraped.
3. Redis and other infrastructure applications, on request.
4. Node removal playbook; Ubuntu release upgrades (e.g. 24.04 to 26.04) are manual so far.
5. Vault with three replicas once the cluster has three servers (`docs/vault.md`).
