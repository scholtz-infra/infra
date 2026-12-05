# AI assisted infrastructure

Kubernetes on Hetzner dedicated servers, managed by an AI agent and overseen by a human.

- Vanilla Kubernetes (kubeadm, stacked etcd) deployed with Ansible, control plane and workloads on
  the same servers, built to grow from one server to a highly available cluster.
- Cilium networking (WireGuard encrypted), Longhorn and local-path storage.
- Rolling Ubuntu patching and Kubernetes upgrades, daily SMART/RAID/cluster health check.
- Everything is changed by pull request and executed by GitHub Actions, with a full log of every run.

| Read | For |
|---|---|
| [docs/setup.md](docs/setup.md) | First-time setup: what you have to do by hand |
| [docs/server-setup.md](docs/server-setup.md) | Preparing a new server: user, SSH port, secrets |
| [docs/secrets.md](docs/secrets.md) | Which GitHub secrets exist and what they look like |
| [AGENTS.md](AGENTS.md) | How the repo works, rules for the agent, workflows, roadmap |
| [docs/dashboard.md](docs/dashboard.md) | The web dashboard and how to log in |
| [docs/monitoring.md](docs/monitoring.md) | Grafana, metrics and alerts |
| [docs/logging.md](docs/logging.md) | Logs of the cluster and the servers: Elasticsearch and Kibana |
| [docs/storage.md](docs/storage.md) | Data volumes on the servers |
| [docs/app-deploy.md](docs/app-deploy.md) | Deploying an application from its own repository |

Where to look to follow what is happening: merged pull requests (what changed), the
[Actions](../../actions) tab (what ran on the servers, with logs), and issues labelled
`health-alert` (what is broken).
