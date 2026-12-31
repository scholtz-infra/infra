# Deploying an application from its own repository

Application repositories do not need a kubeconfig or any stored cluster credential. A workflow
proves its identity to the Kubernetes API with its GitHub Actions OIDC token and becomes the
user `github:<owner>/<repo>`, which is allowed to manage exactly one namespace.

## 1. Grant access (in this repository)

Add the repository to `platform/tenants.yml` and run the `platform` playbook:

```yaml
tenants:
  - namespace: my-app
    repository: scholtz-infra/my-app
    hosts: [my-app.example.com]   # only for a website, see "Exposing a website"
    domains: [my-app.example.com] # instead of or besides hosts: this name and all names below it
```

With `domains` the repository adds and changes hostnames by itself: a new name below the domain
needs no change here, only a DNS record (a wildcard record `*.my-app.example.com` covers them all).

The owner of the repository (here `scholtz-infra`) must be listed in
`github_oidc_allowed_owners`. A new owner there needs a `site` run instead: the API servers
read the list from a file that only `site` writes (it runs `platform` afterwards). Until then
every login of that owner's repositories is refused with 401.

Every workflow of the repository gets this right, on any branch: whoever can push a workflow
to the repository is an admin of the namespace. Protection rules of a GitHub environment or
of `main` do not limit it.

Inside the namespace an admission policy (`tenant-limits-<namespace>`) keeps what would reach
beyond it: an Ingress or Certificate may only name the `hosts` of the entry and names at or below
its `domains`, an Ingress may
carry no annotation of Cilium (`ingress.cilium.io/...`, `io.cilium...`) except
`ingress.cilium.io/force-https`, and a Service must
be of type ClusterIP without `externalIPs`. Narrowing `hosts` or `domains` does not touch objects that
exist (they can still be labelled and deleted, but their spec can no longer be changed): delete the Ingress and the Certificate of a removed host. Removing an entry from
`platform/tenants.yml` takes no access away either: the RoleBinding `github-deploy`, the
namespace and the policy stay until they are deleted, which is agreed with the owner.

## 2. Workflow in the application repository

Set the repository **secret** `K8S_SERVER` to `https://k8s.biatec.io:<api-port>` (the port is
the value of the `K8S_API_PORT` secret of the infra repository; it is kept out of repositories
and logs) and the repository variable
`K8S_CA` (the cluster CA certificate, base64 encoded: the `certificate-authority-data` value of
the cluster kubeconfig; it is not a secret).

```yaml
permissions:
  id-token: write
  contents: read

jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - name: Log in to the cluster
        run: |
          token=$(curl -sSf -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" \
            "$ACTIONS_ID_TOKEN_REQUEST_URL&audience=k8s-prod" | jq -r .value)
          echo "::add-mask::$token"
          echo "${{ vars.K8S_CA }}" | base64 -d > "$RUNNER_TEMP/ca.crt"
          kubectl config set-cluster prod --server="${{ secrets.K8S_SERVER }}" --certificate-authority="$RUNNER_TEMP/ca.crt"
          kubectl config set-credentials github --token="$token"
          kubectl config set-context prod --cluster=prod --user=github --namespace=my-app
          kubectl config use-context prod
      - run: kubectl apply -f k8s/
```

### The same login as a kubeconfig

A repository whose pipelines expect a kubeconfig in a secret (and use it with `kubectl` and
`helm` alike) can keep that interface. The kubeconfig then holds no credential: its user is an
`exec` section that fetches the OIDC token of the running job. The job still needs
`permissions: id-token: write`; without it the two `ACTIONS_ID_TOKEN_REQUEST_*` variables do
not exist and the login fails.

```yaml
apiVersion: v1
kind: Config
current-context: prod
clusters:
  - name: prod
    cluster:
      server: https://k8s.biatec.io:<api-port>
      certificate-authority-data: <cluster CA, base64>
contexts:
  - name: prod
    context: {cluster: prod, user: github, namespace: my-app}
users:
  - name: github
    user:
      exec:
        apiVersion: client.authentication.k8s.io/v1
        interactiveMode: Never
        command: bash
        args:
          - -c
          - |
            set -euo pipefail
            token=$(curl -sSf -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" \
              "$ACTIONS_ID_TOKEN_REQUEST_URL&audience=k8s-prod" | jq -r .value)
            jq -n --arg token "$token" '{apiVersion: "client.authentication.k8s.io/v1", kind: "ExecCredential",
              status: {token: $token, expirationTimestamp: (now + 180 | floor | todate)}}'
```

`kubectl` and `helm` run the `exec` section again when `expirationTimestamp` has passed, so a
deploy may take longer than one token lives (without the timestamp they would keep the first
token and fail with `Unauthorized` after a few minutes).

Store it as a secret all the same: it contains the API port. Outside a job of the granted
repository it opens nothing. Two things to keep in the pipeline:

- Write the file from an environment variable (`env: KUBE_CONFIG: ${{ secrets.KUBE_CONFIG }}`),
  never with `${{ secrets... }}` inside `run:`: the kubeconfig contains shell syntax that the
  shell would expand.
- GitHub hides a secret of several lines only line by line, and `kubectl` and `helm` print the
  server address, or only its host and port, in their error messages. Hide all three forms
  before the first call.

```bash
umask 077
mkdir -p "$HOME/.kube"
printf '%s' "$KUBE_CONFIG" > "$HOME/.kube/config"
server=$(kubectl config view --raw -o jsonpath='{.clusters[0].cluster.server}')
echo "::add-mask::$server"
echo "::add-mask::${server#https://}"
echo "::add-mask::${server##*:}"
```

## Exposing a website (Ingress and certificate)

Ask for your namespace to be added to `network_web` in `platform/network.yml` of the infra
repository and for the hostname to be added to `hosts` (or its domain to `domains`) of your entry in `platform/tenants.yml`
(an Ingress or Certificate that names any other host is refused, as is an Ingress rule without
a host or with a default backend), point the hostname at the load balancer in Cloudflare (`A 167.235.110.199`,
`AAAA 2a01:4f8:1c1f:690b::1`), then add an Ingress. Only HTTPS on port 443 is served; port 80
redirects to HTTPS. The
certificate is requested from Let's Encrypt automatically and renewed before it expires.

Which issuer to name in the annotation:

| Issuer | Use it when | Needs |
|---|---|---|
| `letsencrypt` (`letsencrypt-staging` while testing) | the hostname's DNS zone is covered by the cluster's Cloudflare token (for example `*.k8s.biatec.io`) | nothing else; works before the hostname points at the cluster |
| `letsencrypt-http` (`letsencrypt-http-staging` while testing) | any other hostname | the hostname already points at the load balancer, the namespace is in `network_web`, and the Ingress of that host carries the annotation `ingress.cilium.io/force-https: disabled`. No wildcards |

The extra annotation for `letsencrypt-http`: the ingress redirects port 80 to HTTPS for every
host that has a certificate, including the file Let's Encrypt fetches over plain HTTP, so
without it the first verification and every renewal fail (the challenge answers 301). The
annotation on cert-manager's own temporary Ingress is not enough: the redirect is decided per
host. The price is that such a host is also served over plain HTTP instead of being redirected.
Prefer `letsencrypt` whenever the zone allows it.

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: my-app
  annotations:
    cert-manager.io/cluster-issuer: letsencrypt   # use letsencrypt-staging while testing
spec:
  ingressClassName: cilium
  tls:
    - hosts: [my-app.example.com]
      secretName: my-app-tls
  rules:
    - host: my-app.example.com
      http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service:
                name: my-app
                port:
                  number: 80
```

## Network isolation

Pods in your namespace can talk to each other, to cluster DNS and to the internet. Nothing from
another namespace can reach them, and they cannot reach services in other namespaces (for example
a shared Redis), until the pair is listed in `platform/network.yml` in the infra repository.
Blocked connections time out. Pods must satisfy the `baseline` pod security standard (no host
network, host paths or privileged containers).

The token is valid for a few minutes, so log in at the start of the deploy job (the kubeconfig
variant above fetches a new one when needed). Storage classes
available to applications: `longhorn` (default, replicated) and `local-path` (node-local, fastest).

## The visitor's IP address

The ingress adds the real client address to every request in the `X-Forwarded-For` header
(and `X-Envoy-External-Address`). The TCP connection your pod sees comes from the ingress, so
read the header, or switch on your framework's "trust proxy" / forwarded-headers setting.
