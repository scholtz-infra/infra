# Applications from the configuration repository

Applications that have no deployment pipeline of their own are described in a second, **private**
repository (`config`, same GitHub owner as this one) and deployed by the `apps` playbook of this
repository.

| | This repository (`infra`) | `config` repository |
|---|---|---|
| Visibility | public | private |
| Holds | how the cluster is built and operated; all workflows | which applications run: namespaces, manifests, hostnames, settings; the knowledge base for adding one |
| Workflows | all of them | none, on purpose |
| Secrets | infrastructure secrets, as repository secrets | none. Manifests name a Vault path, the value is in Vault ([vault.md](vault.md)) |

Anything that describes the owner's applications belongs in `config`, not here. A secret belongs
in neither.

## Layout of the configuration repository

```text
namespaces.yml            the namespaces, who may reach them, the directories they need on a server
apps/<namespace>/*.yaml   Kubernetes manifests of that namespace
helm.yml                  Helm releases, and the directories they need on a server (optional)
docs/                     how to add an application, how its secrets are handled
```

`namespaces.yml`:

```yaml
namespaces:
  - name: my-app
    web: true                 # pods may receive traffic from the internet through the ingress
    allow_from:               # other namespaces that may connect (optional)
      - namespace: monitoring
        ports: [9090]
  - name: my-jobs             # no web traffic, reachable from nowhere else
  - name: my-node
    public_ports: [4160]      # TCP ports of its pods that accept connections from the internet
  - name: my-store
    host_dirs:                # directories its manifests need on a server's data volume
      - host: s-01-de         # (same format as in helm.yml, see "Data on a server's own disk")
        path: /mnt/14TB/my-store
        owner: 1000
```

### A port open to the internet (`public_ports`)

For the rare application that speaks its own protocol with the outside world (a peer-to-peer
node, for example). Websites use `web: true` and the ingress instead. Two things are needed,
and either one alone opens nothing:

1. `public_ports` in `namespaces.yml`: the ports **the pods listen on**. The playbook adds a
   policy that lets the internet reach these ports of the pods of this namespace.
2. a Service of type `NodePort` in that namespace, with a fixed `nodePort` between 30000 and
   32767: the port number seen **from outside**, on the public address of the servers. Set
   `externalTrafficPolicy: Local` on it: the pod then sees the address of the caller, and only
   the server that runs the pod answers on the port.

The traffic does not pass the load balancer and not the host firewall's list of open ports:
Cilium takes connections to a node port off the network card and hands them to the pod, and
the network policy decides. Such a port is public for everybody, there is no TLS and no
login in front of it: only for protocols that are meant to be public.

## What the `apps` playbook does

For every namespace in `namespaces.yml`:

1. creates the namespace with the `baseline` pod security standard;
2. creates the service account `vault-secrets` and the `VaultAuth` object `vault`, which let the
   Vault Secrets Operator read `kv/<namespace>/` for this namespace and nothing else;
3. applies the network policies: traffic inside the namespace is allowed, from the ingress only
   with `web: true`, from the internet only on `public_ports`, from another namespace only
   when listed in `allow_from`. Policies that are
   no longer listed are removed;
4. runs `kubectl apply -n <namespace>` on everything in `apps/<namespace>/`. A manifest that
   names a different namespace is refused.

Before any of that it creates the directories on the servers that are listed as `host_dirs`,
of a namespace or of a release in `helm.yml`; after it, it installs or upgrades every release
of `helm.yml` ([Helm releases](#helm-releases)).

Namespaces that belong to the platform or to a tenant repository (`platform/tenants.yml`) are
rejected. Never give an application a hostname at or below one of the `domains` listed there: that
repository can serve the same name, and nothing checks it.

To let an application reach a platform service (for example a shared Redis), add the pair to
`network_allow` in `platform/network.yml` of this repository, as for any other namespace.

## Helm releases

An application that is published as a Helm chart is listed in `helm.yml` instead of being
written out as manifests:

```yaml
releases:
  - name: my-node               # release name, unique in the file
    namespace: my-node          # must be listed in namespaces.yml
    repo: https://example.github.io/charts/
    chart: my-node
    version: "1.2.3"            # pinned; a new version = change it here and run `apps`
    values_urls:                # values read from an https address at the time of the run
      - https://raw.githubusercontent.com/example/charts/main/deploy/s-01-de.yaml
    values_files:               # values kept in the configuration repository
      - helm/my-node/values.yaml
    host_dirs:                  # directories the release needs on a server's data volume
      - host: s-01-de
        path: /mnt/nvme1/my-node
        owner: 1000             # numeric user and group id of the directory; default 1000
        mode: "0750"            # default 0750
```

- **`repo`** is the address of a chart repository (`https://`), or, for a chart in an OCI
  registry, the address without the chart's name: `repo: oci://ghcr.io/example/charts` with
  `chart: my-node`. The registry must allow anonymous downloads.
- **Values** are applied in this order: the addresses, then the files, so a file overrides an
  address. Use an address when another repository owns the settings of the deployment, a file
  for anything that must stay private. An address is fetched when the playbook runs: what is
  deployed is whatever is published there at that moment (GitHub serves a changed raw file up
  to five minutes late). Never put a secret in either; a chart reads secrets from a Kubernetes
  Secret that a `VaultStaticSecret` in `apps/<namespace>/` creates.
- **The namespace** is created by the steps above, with its pod security standard and network
  policies. A release cannot add a namespace of its own.
- **A chart is trusted like a manifest**: both are applied with full cluster rights and can
  create cluster-wide objects (a PersistentVolume, for example), and a chart comes from
  somewhere else. Only list charts you trust.
- The playbook does not wait for the pods of a release to become ready (some applications need
  hours for that) and it never uninstalls a release.

### Data on a server's own disk

The data volumes of a server ([storage.md](storage.md)) have no StorageClass. An application
gets a directory on one of them like this:

1. `host_dirs` creates the directory, owned by the user the container runs as. It is only
   created below a volume that is listed for that server in `host_vars` and that is mounted
   at that moment. `host_dirs` is written at the release in `helm.yml`, or, for an
   application made of plain manifests, at its namespace in `namespaces.yml`. One directory
   (server and path) is listed once, in one of the two files. A directory of a platform release
   (`host_dirs` in `platform/releases.yml` of the infra repository, for example the data of
   Elasticsearch) is refused, and so is one around or inside it.
2. The chart, or a manifest in `apps/<namespace>/`, creates a PersistentVolume of type
   `hostPath` for that directory, with a node affinity for the server, and a
   PersistentVolumeClaim bound to exactly that volume (`volumeName`, `storageClassName: ""`;
   the volume names the claim in `claimRef`).
   The pod mounts the claim. A pod cannot name a host path itself: the pod security standard
   `baseline` forbids it.

A PersistentVolume belongs to no namespace and its name is unique in the cluster: start it with
the name of the namespace. In a manifest it looks like this:

```yaml
apiVersion: v1
kind: PersistentVolume
metadata:
  name: my-store-data
spec:
  capacity:
    storage: 100Gi            # a label only: a host path is not limited in size
  accessModes: [ReadWriteOnce]
  storageClassName: ""
  persistentVolumeReclaimPolicy: Retain
  claimRef:                   # only this claim may bind the volume
    namespace: my-store
    name: data
  hostPath:
    path: /mnt/14TB/my-store
    type: Directory
  nodeAffinity:
    required:
      nodeSelectorTerms:
        - matchExpressions:
            - key: kubernetes.io/hostname
              operator: In
              values: [s-01-de]
```

When the data volume is not mounted, its server does not answer or the directory cannot be
created, the application is left out of the run as a whole: the manifests of its namespace
and every release in that namespace. Everything else is applied, and the run ends as failed
and names what was left out. A wrong
entry (unknown server, path outside a data volume) stops the run before anything is applied.

The path and the server of a PersistentVolume cannot be changed once it exists: an edited
manifest is refused and the run stops there. Moving the data to another directory needs a
PersistentVolume and a claim with new names, or the deletion of the old ones, which the
owner decides.

`claimRef` reserves the volume for the claim of its namespace; without it any claim in the
cluster that asks for an empty storage class could take it.

What keeps this safe when the cluster has several servers:

- **The pod follows the volume.** The scheduler only places it on the server named in the
  volume's node affinity. Do not pin with `spec.nodeName`: that bypasses the scheduler, and a
  drained server gets the pod straight back during patching. A node selector on
  `kubernetes.io/hostname` (or the volume alone) is correct.
- **`hostPath.type: Directory`** makes the pod wait when the directory is missing, for example
  because the data volume failed to mount (`nofail`). Without it the directory would be
  created on the system disk and the application would fill it.
- **No failover.** The data is on one disk of one server, without redundancy on the NVMe
  volumes. While that server is drained or down the pod is `Pending`; it does not start
  elsewhere. Only for data that can be fetched again or that the application replicates.
- The volume is `Retain`: uninstalling the release leaves the directory and its content.

## Deploying a change

1. Commit and push the change to `main` of the `config` repository.
2. Run `Run playbook` with `apps` (skill `run-workflow`). The run log lists the objects that
   were created or changed, by name. Manifest contents are never printed: the log is public.

`apps` is safe to repeat and only touches the namespaces listed in `namespaces.yml`, plus what
the charts in `helm.yml` create, the cluster-wide objects found in the manifests (a
PersistentVolume, see above) and the directories listed in the two files.

## What it does not do

- **It never deletes.** Removing a manifest, a release or a namespace from the repository leaves
  the object, the release and the directory on the server where they are. Deleting is a decision for the owner (rule 6 in `AGENTS.md`).
- **It does not write secrets.** Values go into Vault through the web UI or the `vault-import`
  playbook ([vault.md](vault.md)).
- **It does not build images.** Manifests name an image tag; a new version is deployed by
  changing the tag in `config` and running `apps`.

## How the workflow reaches the private repository

The repository secret `CONFIG_REPO_DEPLOY_KEY` is the private half of a read-only deploy key of
the `config` repository ([secrets.md](secrets.md)). The workflow checks the repository out into
`./config` only for the `apps` playbook. A different repository name can be set with the
repository variable `CONFIG_REPOSITORY` (`owner/name`).

The `config` repository is trusted like this one: its manifests are applied with full cluster
rights. Only give write access to people (and agents) you trust with the cluster.
