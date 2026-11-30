---
name: run-workflow
description: Dispatch a GitHub Actions workflow of this infra repo (site, platform, os-patch, k8s-upgrade, health check), supervise it to the end and report the result. Use whenever something has to be executed on the servers.
---

# Run and supervise a workflow

Servers are only changed through the `Run playbook` workflow (`.github/workflows/ansible.yml`).
It runs from `main`, so the change must be merged first.

1. Preconditions: `gh auth status` works; the relevant PR is merged; no other run is in progress
   or waiting: in `gh run list --workflow ansible.yml --limit 5 --json status,displayTitle`
   every run is `completed` (a run waiting for an approval counts as not completed). All runs
   share one queue with room for a single waiting run: a run that queues behind yours, or a
   scheduled one (`os-patch` Sunday 03:00 UTC, `maintenance` on the 1st 04:00 UTC), replaces
   a waiting run. The replaced run stays in the list as `cancelled`, and nobody is told. So
   do not dispatch while something runs, and not shortly before a scheduled run. For
   disruptive playbooks (`os-patch`, `k8s-upgrade`) the last `Health check` must be green,
   unless this run is the fix.
2. Dispatch:
   ```bash
   gh workflow run ansible.yml -f playbook=<site|platform|os-patch|k8s-upgrade> [-f limit=<hosts>] [-f check=true]
   gh workflow run health.yml          # read-only
   ```
3. Find the run: `gh workflow run` prints its URL. If it does not, list the runs and take the
   one whose `databaseId` is higher than the newest one you saw in step 1:
   `gh run list --workflow ansible.yml --limit 5 --json databaseId,status,conclusion,event,displayTitle,createdAt,url`.
   If your run ends `cancelled`: it was replaced in the queue only when it has no job at all
   (`gh run view <id> --json jobs`) and a newer run was created at that moment; then dispatch
   it again when every run is `completed`. In every other case somebody or something stopped
   it (the owner, the time limit): do not repeat it. Treat a run that had started as a
   failure (step 5), check the health, and ask the owner why it was stopped.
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
