#!/usr/bin/env python3
"""Sends one message to the owner's Microsoft Teams (docs/notifications.md).

The address is the TEAMS_WEBHOOK_URL repository secret (a Teams workflow that posts the card it
receives). Without the secret nothing is sent. A failed delivery never fails the calling job,
and the address is never printed.

Usage:
  notify_teams.py send --title T --text X [--step S]... [--link "Label=https://..."]...
                       [--require-delivery]   (exit 1 when the message did not get through)
  notify_teams.py health <report.md> --issue-url URL --run-url URL [--last-marker M] [--today D]

`health` decides by itself whether the owner hears about a failed health check: only when the
problems differ from the ones last announced, or once a week while they stay the same. It prints
`notified=<true|false>` and, when a message was sent, `marker=<text>`; the caller stores the
marker in the alert issue and passes the latest one back as --last-marker on the next run.
"""
import argparse
import datetime
import hashlib
import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.request

REMIND_AFTER_DAYS = 7
MAX_PROBLEMS_SHOWN = 8
MARKER = re.compile(r"<!-- health-notify fp=([0-9a-f]+) at=(\d{4}-\d{2}-\d{2}) -->")


def card(title, text, steps, links):
    """The message as an Adaptive Card: what happened, then what to do, numbered."""
    body = [
        {"type": "TextBlock", "text": title, "weight": "Bolder", "size": "Medium", "wrap": True},
        {"type": "TextBlock", "text": text, "wrap": True},
    ]
    if steps:
        numbered = "\n".join(f"{number}. {step}" for number, step in enumerate(steps, 1))
        body.append({"type": "TextBlock", "text": "What to do", "weight": "Bolder", "wrap": True})
        body.append({"type": "TextBlock", "text": numbered, "wrap": True})
    content = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "msteams": {"width": "Full"},
        "body": body,
        "actions": [{"type": "Action.OpenUrl", "title": label, "url": url} for label, url in links],
    }
    attachment = {"contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None, "content": content}
    return {"type": "message", "attachments": [attachment]}


def post(payload):
    """True when the message was accepted. Never raises and never prints the address."""
    url = os.environ.get("TEAMS_WEBHOOK_URL", "").strip()
    if not url:
        print("::notice::TEAMS_WEBHOOK_URL is not set: no Teams message sent")
        return False
    if not url.startswith("https://"):
        print("::warning::TEAMS_WEBHOOK_URL is not an https address: no Teams message sent")
        return False
    try:
        request = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST"
        )
        with urllib.request.urlopen(request, timeout=30) as response:  # nosec B310: https address from a secret
            print(f"Teams message sent (HTTP {response.status})")
            return True
    except urllib.error.HTTPError as error:
        print(f"::warning::Teams message was not accepted (HTTP {error.code})")
    # only the kind of error: its text can hold the address
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as error:
        print(f"::warning::Teams message could not be sent ({type(error).__name__})")
    return False


def problems_of(report):
    """The '- ...' lines under PROBLEMS FOUND of a health report."""
    lines = report.split("**PROBLEMS FOUND**", 1)[1].splitlines() if "**PROBLEMS FOUND**" in report else []
    problems = []
    for line in lines:
        if line.startswith("- "):
            problems.append(line[2:].strip())
        elif problems and line.strip():
            break
    return problems


def normalise(problem):
    """Drops what changes from run to run without the problem changing: the generated part of a
    pod name (the pod is recreated) and measured values. Names of servers, disks and pods keep
    their numbers."""
    # Kubernetes builds these suffixes from an alphabet without vowels, so that a real word at
    # the end of a name (etcd-node1, pg-redis) is not taken for one.
    generated = "bcdfghjklmnpqrstvwxz2456789"
    problem = re.sub(rf"^(pod \S+?)(-[{generated}]{{6,10}})?-[{generated}]{{5}}(?= )", r"\1", problem)
    # a number with a unit behind it: 61°C, 91% full, 14 updates, 20 days, 72 MB
    problem = re.sub(r"\d+(\.\d+)?(?= ?(°C|%|[kMGT]i?B\b|(days?|hours?|minutes?|updates?|packages?)\b))", "N", problem)
    # counters of scripts/node_health.py: "12 reallocated sectors (attribute 5)", "NVMe media errors: 12"
    problem = re.sub(r"^\d+(?= .* \(attribute \d+\)$)", "N", problem)
    return re.sub(r"(?<=: )\d+$", "N", problem)


def fingerprint(problems):
    joined = "\n".join(sorted({normalise(problem) for problem in problems}))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:12]


def should_notify(current, last_marker, today):
    """(send?, reason). last_marker: the marker text stored at the last notification, or ''."""
    match = MARKER.search(last_marker or "")
    if not match:
        return True, "new"
    if match.group(1) != current:
        return True, "changed"
    try:
        age = (today - datetime.date.fromisoformat(match.group(2))).days
    except ValueError:
        return True, "new"
    # a date in the future is not ours either
    if age >= REMIND_AFTER_DAYS or age < 0:
        return True, "reminder"
    return False, "unchanged"


def broken_message(issue_url, run_url):
    """The health check failed without naming a problem: it could not do its work."""
    steps = [
        "Open the run: the failed step shows why no report was written.",
        'To have it handled: open Claude Code in the infra repository and say "the health check itself fails, fix it".',
        "Until it is fixed nobody watches disks, RAID, certificates and the cluster. "
        "Nothing else is sent while it stays like this, except one reminder a week.",
    ]
    text = "The daily health check failed without a report, so the state of the servers and the cluster is unknown."
    return card("Infrastructure health check is not working", text, steps, [("Open the run", run_url), ("Open the issue", issue_url)])


def health_message(problems, reason, issue_url, run_url):
    count = len(problems)
    title = {
        "new": f"Infrastructure health check: {count} problem{'s' if count != 1 else ''}",
        "changed": f"Infrastructure health check: the problems changed ({count} now)",
        "reminder": f"Infrastructure health check: still {count} open problem{'s' if count != 1 else ''}",
    }[reason]
    shown = [f"- {problem}" for problem in problems[:MAX_PROBLEMS_SHOWN]]
    if count > MAX_PROBLEMS_SHOWN:
        shown.append(f"- and {count - MAX_PROBLEMS_SHOWN} more, see the issue")
    steps = [
        "Open the issue: it has the full report of every run.",
        "To have it handled: open Claude Code in the infra repository and say "
        '"fix the open health alert". A failing disk or a degraded RAID should not wait.',
        "Nothing else is sent while the problems stay the same, except one reminder a week. "
        "The issue is closed after the first healthy run.",
    ]
    return card(title, "\n".join(shown), steps, [("Open the issue", issue_url), ("Open the run", run_url)])


def parse_links(values):
    links = []
    for value in values:
        label, separator, url = value.partition("=")
        if not separator or not url.startswith("https://"):
            raise SystemExit(f"--link needs 'Label=https://...', got: {label}")
        links.append((label.strip(), url.strip()))
    return links


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    send = commands.add_parser("send")
    send.add_argument("--title", required=True)
    send.add_argument("--text", required=True)
    send.add_argument("--step", action="append", default=[])
    send.add_argument("--link", action="append", default=[])
    send.add_argument("--require-delivery", action="store_true")
    health = commands.add_parser("health")
    health.add_argument("report")
    health.add_argument("--issue-url", required=True)
    health.add_argument("--run-url", required=True)
    health.add_argument("--last-marker", default="")
    health.add_argument("--today", default="")
    args = parser.parse_args()

    if args.command == "send":
        steps = [step.strip() for step in args.step if step.strip()]
        delivered = post(card(args.title.strip(), args.text.strip(), steps, parse_links(args.link)))
        return 1 if args.require_delivery and not delivered else 0

    try:
        with open(args.report, encoding="utf-8") as handle:
            problems = problems_of(handle.read())
    except OSError:
        problems = []
    today = datetime.date.fromisoformat(args.today) if args.today else datetime.datetime.now(datetime.timezone.utc).date()
    # no problem lines although the check failed: the check itself is broken
    current = fingerprint(problems) if problems else "0" * 12
    send_it, reason = should_notify(current, args.last_marker, today)
    print(f"decision={reason}")
    message = health_message(problems, reason, args.issue_url, args.run_url) if problems else broken_message(args.issue_url, args.run_url)
    if send_it and post(message):
        print("notified=true")
        print(f"marker=<!-- health-notify fp={current} at={today.isoformat()} -->")
    else:
        print("notified=false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
