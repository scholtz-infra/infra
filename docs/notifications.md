# Messages to the owner (Microsoft Teams)

The owner is told in Teams when something needs them, and only then. Every message says what
happened and, numbered, what to do. The address is the repository secret `TEAMS_WEBHOOK_URL`
([secrets.md](secrets.md)); the messages are built by `scripts/notify_teams.py`.

## When a message is sent

| What happened | Sent by | How often |
|---|---|---|
| The **scheduled** health check found problems | `Health check` workflow | once when they appear, again when a problem appears that was not announced yet, and one reminder a week while any stay open |
| A **scheduled** `os-patch` or `maintenance` run failed or ran into its time limit | `Run playbook` workflow | once per failed run |
| The scheduled health check could not do its work or could not report | `Health check` workflow | once a day while the run dies before its report; once, then a reminder a week, when the report script itself fails |
| The agent cannot go on without the owner (a decision, an approval, something only the owner can do) | the agent, with the `Notify owner` workflow | once per task, at the point where it stops |

## When no message is sent

- A health check that fails with the same problems as before, or with fewer. "The same"
  ignores what changes by itself: the generated part of a pod name, the phase of a pod, the
  members of a degraded array during its rebuild, temperatures, percentages, counts.
- Known gaps: a scheduled run that GitHub cancelled while it was still waiting in the queue,
  or that failed before the repository was checked out, cannot send anything. A scheduled run
  that somebody cancels by hand does send its "failed" message.
- A problem that goes away and comes back after the issue was closed is announced again, as
  a new alert.
- A healthy check, a successful run, a merged pull request, progress of any kind.
- A run or a health check that somebody started by hand, or a re-run: whoever started it is
  watching it. A health check started by hand still writes to the issue.
- Anything the agent can solve itself within what was agreed.

A message is a request for the owner's time. When in doubt, do not send one; put it in the
report at the end of the task instead.

## The health alert

The first failing run opens the issue labelled `health-alert`; every further failing run adds
its report as a comment. A comment that ends with `<!-- health-notify items=... at=... -->`
marks a run that sent a Teams message and lists the problems that were open then: the next run
compares its problems with that marker. Only
markers in comments of the workflow itself count (the issue is public). The first healthy run
closes the issue; a run that cannot reach the Kubernetes API of an existing cluster is not
healthy. A problem that comes back later opens a new issue and is
announced again.

## Sending a message as the agent

```bash
gh workflow run notify.yml \
  -f title="Decision needed: <what>" \
  -f text="<what happened, and why it needs the owner, in two or three sentences>" \
  -f steps="<first thing to do>|<second>|<what happens if nothing is done>" \
  -f link="https://github.com/<owner>/<repo>/pull/<n>"
```

Rules for the text:

- The title says what is needed, not what was done.
- Steps are things the owner does, in order, each one sentence. The last step may say what
  happens if nothing is done.
- One link, to the pull request, issue or run that holds the details.
- The inputs appear in the public run log: nothing about the owner's applications, no server
  address, port or secret. Details belong where the link points.
- One message per task. If the owner is in the conversation, ask there and send nothing.

## Changing the address

Create a new Teams workflow ("Post to a chat or channel when a webhook request is received"),
copy its address and store it: `gh secret set TEAMS_WEBHOOK_URL`. The workflow must accept an
Adaptive Card in the `attachments` of the request. To test, send one message with
`Notify owner`: its run is green only when Teams accepted the message.
