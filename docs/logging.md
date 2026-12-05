# Logs and Elasticsearch (Elasticsearch, Kibana, Filebeat)

| Part | What it does | Reachable |
|---|---|---|
| Elasticsearch | stores and searches the logs; can hold other data of applications too | inside the cluster only |
| Kibana | web interface: search the logs, manage Elasticsearch | <https://kibana.k8s.biatec.io> |
| Filebeat | runs on every node and sends the logs to Elasticsearch | - |
| ECK operator | runs the three parts above from their descriptions | - |

Everything is the free ("basic") licence of the Elastic Stack.

## What is collected

Filebeat runs on every node of the cluster, including nodes added later (no change needed
for a new node), and sends two streams:

| Data stream | Content |
|---|---|
| `logs-k8s.pods-prod` | output of every container in the cluster, with the names of its namespace, pod, container and node (`kubernetes.*`) |
| `logs-host.journal-prod` | the systemd journal of each Ubuntu server: kernel, sshd, sudo, kubelet, containerd, cron, timers ... (`host.name` is the server) |

A server that is not a node of this cluster does not send anything. A container whose whole output is
shorter than about 25 characters is not sent either: Filebeat recognises a log file by its
first 64 bytes, of which Kubernetes' own prefix (time stamp, stream) takes about 40.

## Where the logs are stored, and for how long

Elasticsearch has two nodes, both on `s-01-de`:

| Tier | Directory | Holds |
|---|---|---|
| hot | `/mnt/nvme1/elasticsearch-hot` (NVMe) | logs of the last day, and every index that is not a log |
| warm | `/mnt/14TB/elasticsearch-warm` (hard-disk mirror) | older logs |

- A log index takes new lines for one day (or until it reaches 10 GB), stays on the NVMe drive
  for one more day and is then moved to the hard disks. A log line is therefore on NVMe for
  between one and two days. This is the lifecycle policy `logs-tiered`.
- **All logs together stay below 100 GB.** Every ten minutes the job `logs-lifecycle` adds up
  the size of all log indices (also those of rejected documents) and deletes the oldest ones
  while the sum is above 95 GB. There is no limit by age: with few logs they are kept for a
  long time (at most 400 daily indices, about 200 days with the two streams above).
- Both rules apply to every data stream named `logs-*-*`, also to one you add yourself. A
  stream that has an index template of its own (OpenTelemetry `logs-*.otel-*`, integrations)
  keeps its own lifecycle and stays on the NVMe tier, but it counts toward the 100 GB and its
  oldest indices are deleted like the others. The rules do not apply to any other index: data
  of applications is not counted and never deleted.
- There are no replicas: each tier has one node. The NVMe directory has no redundancy
  (`docs/storage.md`) and also holds the directory of all indices: losing that drive loses
  this Elasticsearch as a whole, in practice also the older logs on the hard disks. Data that
  matters needs a snapshot repository first; none is set up.

To change the limit, the tiers or the times: `platform/values/elastic.yaml` (`logs_max_gb` and
the script of the `logs-lifecycle` job, which writes the policy on every run; a change made in
Kibana to the policy `logs-tiered` or the index template `logs-tiered` is overwritten).

## Logging in to Kibana

User `elastic`. The password was generated on the first installation and exists only in the
cluster. Read it on a control-plane server, as root:

```bash
kubectl --kubeconfig /etc/kubernetes/admin.conf -n elastic get secret \
  elasticsearch-es-elastic-user -o jsonpath='{.data.elastic}' | base64 -d; echo
```

The login page is reachable from the internet and `elastic` may do everything: do not give
this password to an application. Create further users, and roles that only read certain
indices, in Kibana under *Stack Management > Security*.

Logs are under *Discover*. Create a data view for `logs-*` once (Kibana offers it on the first
visit); useful filters: `kubernetes.namespace`, `kubernetes.pod.name`, `host.name`,
`systemd.unit`.

## Using Elasticsearch from an application

| | |
|---|---|
| Address | `https://elasticsearch-es-http.elastic.svc:9200` |
| Certificate authority | key `ca.crt` of the Secret `elasticsearch-es-http-certs-public` in the namespace `elastic` (the certificate is not from Let's Encrypt) |
| User | one per application, created in Kibana, with a role limited to its indices; the password goes into Vault (`docs/vault.md`) |

Namespaces are closed to each other: ask the agent for access of the application's namespace
to `elastic` on port 9200 (`network_allow` in `platform/network.yml`).

Indices of applications live on the NVMe tier and are not touched by the log rules. Before
moving data here from another Elasticsearch, tell the agent how much it is: the memory of the
hot node (8 GiB) is sized for logs. Moving is done with a reindex from the old cluster or a
snapshot and restore, depending on its version; both need settings in
`platform/values/elastic.yaml`.

## How it is set up

| Part | Where |
|---|---|
| Helm release `eck-operator` (namespace `elastic-system`) | `platform/releases.yml`, `platform/values/eck-operator.yaml` |
| Helm release `elastic` (chart `eck-stack`, namespace `elastic`): Elasticsearch, Kibana, Filebeat, the volumes and the `logs-lifecycle` job | `platform/releases.yml`, `platform/values/elastic.yaml` |
| Version of Elasticsearch, Kibana and Filebeat | `elastic_stack_version` in `platform/releases.yml` |
| Data directories on the server | `host_dirs` of the release in `platform/releases.yml`, created by the `platform` playbook |
| Public name of Kibana | `kibana_fqdn` in `inventory/production/group_vars/all.yml` |
| Web access from the internet, operator access to Elasticsearch | `network_web` and `network_allow` in `platform/network.yml` |
| Certificate of Kibana | Let's Encrypt through cert-manager, secret `kibana-tls` |

Elasticsearch runs only on the server that holds its directories. While that server is
drained or restarted (OS patching), Elasticsearch and Kibana are down; Filebeat keeps its
position and sends what it missed afterwards. That bridges short outages only: Kubernetes keeps
the last 50 MiB of a container's output (5 files of 10 MiB), and a busy container overwrites
older lines within hours.

Filebeat reads the journal with the server's own `journalctl` (a small wrapper starts it with
the server's loader and libraries, mounted read-only) and remembers its position in
`/var/lib/elastic/filebeat/` on each server. Filebeat's own syscall filter is switched off on
purpose: journalctl inherits it and cannot start under it. The container runs under the
container runtime's standard filter (`RuntimeDefault`) instead.

Checks when something is missing:

```bash
kubectl -n elastic get elasticsearch,kibana,beat,pods
kubectl -n elastic logs job/<newest logs-lifecycle job>   # size of the logs, what was deleted
kubectl -n elastic logs daemonset/filebeat-beat-filebeat
```
