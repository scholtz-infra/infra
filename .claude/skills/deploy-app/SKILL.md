---
name: deploy-app
description: Add, change or move an application that is deployed from the private config repository (manifests in ~/config, applied by the apps playbook), including its secrets in Vault. Use for "deploy this app", "copy this namespace from another cluster", "change this setting or secret of an app", "why does the secret not arrive".
---

# Applications from the config repository

Read `docs/apps.md` and `docs/vault.md` first. The step-by-step guide with the real names lives in
the private repository: `~/config/README.md` and `~/config/docs/`. Keep application details
(names of the owner's services, hostnames, settings) out of this public repository, out of its
pull requests and issues.

## Add or change an application

1. In `~/config`: add the namespace to `namespaces.yml` (`web: true` only if it serves a
   website), put the manifests in `apps/<namespace>/`.
2. Secrets: no value in any manifest, ConfigMap or commit. For each secret add a
   `VaultStaticSecret` (example in `docs/vault.md`) and reference the Kubernetes Secret it
   creates from the workload. Whole configuration files that contain a secret go into Vault as
   one key per file.
3. Write the values into Vault: the owner in the web UI, or you with `vault-import`
   (`docs/vault.md`, "Writing secrets from a workflow"). Never echo a value, never put one in a
   command line; pipe files into `gh secret set VAULT_IMPORT` and delete the file and the
   repository secret afterwards.
4. Ingress: `ingressClassName: cilium`, annotation `cert-manager.io/cluster-issuer: letsencrypt`
   (or `letsencrypt-http`, see the issuer table in `docs/app-deploy.md`), always a `tls` section. The hostname must point at the load balancer (the owner does that in Cloudflare),
   must not be at or below a tenant's `domains` in `platform/tenants.yml`,
   and its zone must be covered by the Cloudflare token.
5. Commit and push `~/config` (it has no pull-request rule and no workflows), run `apps`
   (`run-workflow`), then verify.

## An application that comes as a Helm chart, or needs a server's data disk

A chart is listed in `~/config/helm.yml` (`docs/apps.md`, "Helm releases"); the namespace still
goes into `namespaces.yml`. Data on `/mnt/...` of one server: `host_dirs` for the directory (at
the release in `helm.yml`, or at the namespace in `namespaces.yml` when the application is
plain manifests), and a chart or manifest that creates a `hostPath` PersistentVolume with a
node affinity plus a claim bound to it (`hostPath.type: Directory`, never `spec.nodeName`;
example in `docs/apps.md`). Such a workload has no failover and is
`Pending` while its server is drained: say so to the owner. The playbook does not wait for the
pods; check them afterwards.

## A port open to the internet

Not for websites. `public_ports` in `namespaces.yml` plus a NodePort Service with
`externalTrafficPolicy: Local` (`docs/apps.md`). Every such port needs the owner's yes first.

## Verify (read-only, `ssh <control-plane node>`)

```bash
sudo kubectl --kubeconfig /etc/kubernetes/admin.conf -n <namespace> get vaultstaticsecret,secret,pods,ingress,certificate
sudo kubectl --kubeconfig /etc/kubernetes/admin.conf -n <namespace> describe vaultstaticsecret <name>
```

Never print a Secret's data.

| Symptom | Cause |
|---|---|
| VaultStaticSecret event "permission denied" | `path` does not start with the namespace name, or Vault is not configured (`platform`) |
| Event "secret not found" / no Kubernetes Secret | value not written to Vault yet, or wrong path |
| Event mentions "sealed" or connection refused | Vault is sealed: run `maintenance` |
| Pod stuck in ContainerCreating, "secret not found" | the VaultStaticSecret above has not synced |
| Website answers 403 | namespace lacks `web: true` |
| Pod `Pending`, "node(s) didn't match PersistentVolume's node affinity" or "unschedulable" | its server is cordoned or down; the data is only there |
| Pod stuck in ContainerCreating, "hostPath type check failed" | the directory is missing: data volume not mounted (`storage`), or `host_dirs` not applied (`apps`) |
| Certificate not Ready, issuer `letsencrypt` | DNS zone not covered by the Cloudflare token (`kubectl describe challenge`): use `letsencrypt-http` |
| Certificate not Ready, issuer `letsencrypt-http` | hostname does not point at the load balancer; its port 80 service is missing or has another Proxy protocol setting than 443 (connection closes without an answer); or the host's Ingress lacks `ingress.cilium.io/force-https: disabled` (challenge path answers 301). Test on the node: `curl --haproxy-protocol -H "Host: <host>" http://127.0.0.1:<ingress_http_port>/.well-known/acme-challenge/<token>` |

## Moving a workload from another cluster

Copy it stopped first when running it twice is harmful (anything that signs, pays, sends, or
writes to a shared system): `suspend: true` for CronJobs, `replicas: 0` for Deployments. Tell
the owner what is stopped; switching over (start here, stop there, DNS) is the owner's decision.
Secrets found in ConfigMaps of the old cluster move to Vault, not to a ConfigMap.
