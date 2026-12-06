---
name: run-workflow
description: Dispatch a GitHub Actions workflow of this infra repo (site, platform, os-patch, k8s-upgrade, health check), supervise it to the end and report the result. Use whenever something has to be executed on the servers.
---

# Run and supervise a workflow

Servers are only changed through the `Run playbook` workflow (`.github/workflows/ansible.yml`).
It runs from `main`, so the change must be merged first.

1. Preconditions: `gh auth status` works; the relevant PR is merged. For `Run playbook`
   (not needed for the read-only `health.yml`, which has no queue): every run in
   `gh run list --workflow ansible.yml --limit 5` is `completed` (nothing in progress, queued
   or waiting for approval), and no scheduled run (`os-patch` Sunday 03:00 UTC,
   `maintenance` on the 1st 04:00 UTC) falls between three hours before your dispatch and
   the time your run would finish, unless that scheduled run already shows as `completed`
   (GitHub often starts scheduled runs late). This is best effort; step 3 catches a run that
   was replaced anyway. All `Run playbook`
   runs share one queue that holds a single waiting run: a newer run silently replaces a
   waiting one, which then shows as `cancelled`. For disruptive playbooks (`os-patch`,
   `k8s-upgrade`) the last `Health check` must be green, unless this run is the fix.
2. Dispatch. Right before it, note the newest `databaseId` in
   `gh run list --workflow <ansible.yml|health.yml> --limit 1 --json databaseId`, and check
   step 1 once more if you had to wait.
   ```bash
   gh workflow run ansible.yml -f playbook=<site|platform|os-patch|k8s-upgrade> [-f limit=<hosts>] [-f check=true]
   gh workflow run health.yml          # read-only
   ```
3. Find the run: `gh workflow run` prints its URL; otherwise take the *oldest* run with a
   `databaseId` above the one noted in step 1 in
   `gh run list --workflow <ansible.yml|health.yml> -e workflow_dispatch -u <your login> --limit 5 --json databaseId,status,url`
   (a newer one may be a run that replaced yours). For `Run playbook`, also check that the
   run before yours in the list did not turn `cancelled` while it was waiting: your dispatch
   replaced it; tell the owner which run was lost (a scheduled one does not notify anybody
   in that case). If your run ends `cancelled`, do not
   dispatch it again on your own. When it has no job (`gh run view <id> --json jobs`), a
   newer run replaced it in the queue: report that to the owner. When it had started
   (somebody stopped it, or the time limit), treat it as a failure (step 5, without the
   re-run) and ask the owner how to go on.
   Give the owner the URL. Runs start immediately unless the owner has added a required
   reviewer to the `production` environment; then say that it is waiting for their approval
   and never approve it yourself.
4. Supervise: `gh run watch <id> --exit-status` (run it in the background for long playbooks).
5. On failure: `gh run view <id> --log-failed`; the full log is the `ansible-log` artifact
   (`gh run download <id> -n ansible-log`). Find the first failed task, explain the cause, and fix
   it with a PR (review and merge as in AGENTS.md rule 1) when the fix stays inside what was
   agreed (rule 4); otherwise report it and leave the next step to the owner. Playbooks are idempotent, re-running after a fix is safe.
6. After a successful change run `health.yml` and read its summary
   (`gh run view <id> --log` or the run page) to confirm the cluster is healthy.
7. Report: what ran, run URL, changed/failed counts from the play recap, health result, and
   anything left to do.
