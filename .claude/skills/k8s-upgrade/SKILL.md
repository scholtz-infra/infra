---
name: k8s-upgrade
description: Upgrade Kubernetes (kubeadm, kubelet, control plane) to a newer patch or minor version with a rolling upgrade.
---

# Upgrade Kubernetes

1. Target version: `curl -fsSL https://dl.k8s.io/release/stable.txt` for the newest release.
   Only one minor version per upgrade (1.37 -> 1.38, not 1.39). Read the changelog's
   "Urgent Upgrade Notes" for a minor upgrade and check that the pinned Cilium and Longhorn
   versions support the target; upgrade those first if needed (`platform-app`).
2. Health check must be green (`cluster-health`).
3. PR: change `kubernetes_version` in `inventory/production/group_vars/all.yml` to the target of
   step 1. Renovate is set to open a PR for patch releases and one PR per later minor version
   (read the version a PR names, it may still jump further): use the one that names exactly the
   target version (the patch PR for a patch upgrade, the PR of the next minor for a minor
   upgrade); the PRs for later minors wait until the cluster is there. If none names exactly the
   target version, open a PR of your own, and close a Renovate PR only after yours is merged and
   only when it names the same version. The owner agrees to the target version first (AGENTS.md
   rule 1, "Renovate").
4. Review the pull request and merge it (AGENTS.md rule 1). Right after that run `k8s-upgrade`
   (`run-workflow`). Control-plane nodes are upgraded first, one at a time (`kubeadm upgrade
   apply` on the first, `kubeadm upgrade node` on the others), each node is drained while its
   kubelet is upgraded. On a single-node cluster there is no drain and the
   API is briefly unavailable. Nodes already on the target version are skipped, so a failed run
   can simply be repeated after the fix.
5. Health check: every node reports the new kubelet version and is Ready.
