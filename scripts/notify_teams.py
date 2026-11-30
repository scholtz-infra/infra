#!/usr/bin/env python3
"""Sends one message to the owner's Microsoft Teams (docs/notifications.md).

The address is the TEAMS_WEBHOOK_URL repository secret (a Teams workflow that posts the card it
receives). Without the secret nothing is sent. A failed delivery never fails the calling job,
and the address is never printed.

Usage:
  notify_teams.py send --title T --text X [--step S]... [--link "Label=https://..."]...
  notify_teams.py health <report.md> --issue-url URL --run-url URL [--last-marker M] [--today D]

`health` decides by itself whether the owner hears about a failed health check: only when the
problems differ from the ones last announced, or once a week while they stay the same. It prints
`notified=<true|false>` and, when a message was sent, `marker=<text>`; the caller stores the
marker in the alert issue and passes the latest one back as --last-marker on the next run.
"""
import argparse
import datetime
import hashlib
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
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # nosec B310: https address from a secret
            print(f"Teams message sent (HTTP {response.status})")
            return True
    except urllib.error.HTTPError as error:
        print(f"::warning::Teams message was not accepted (HTTP {error.code})")
    except (urllib.error.URLError, OSError, ValueError) as error:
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
    pod name (the pod is recreated) and measured values (a number with a unit). Names of
    servers, disks and pods keep their numbers."""
    problem = re.sub(r"(pod \S+?)(-[a-z0-9]{6,10})?-[a-z0-9]{5}(?= )", r"\1", problem)
    return re.sub(r"\d+(\.\d+)?(?= ?(°C|%|[kMGT]i?B\b|(days?|hours?|minutes?|updates?|packages?|sectors?|errors?)\b))", "N", problem)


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
    age = (today - datetime.date.fromisoformat(match.group(2))).days
    if age >= REMIND_AFTER_DAYS:
        return True, "reminder"
    return False, "unchanged"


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
    health = commands.add_parser("health")
    health.add_argument("report")
    health.add_argument("--issue-url", required=True)
    health.add_argument("--run-url", required=True)
    health.add_argument("--last-marker", default="")
    health.add_argument("--today", default="")
    args = parser.parse_args()

    if args.command == "send":
        steps = [step.strip() for step in args.step if step.strip()]
        post(card(args.title.strip(), args.text.strip(), steps, parse_links(args.link)))
        return 0

    with open(args.report, encoding="utf-8") as handle:
        problems = problems_of(handle.read())
    if not problems:
        print("notified=false")
        return 0
    today = datetime.date.fromisoformat(args.today) if args.today else datetime.datetime.now(datetime.timezone.utc).date()
    current = fingerprint(problems)
    send_it, reason = should_notify(current, args.last_marker, today)
    print(f"decision={reason}")
    if send_it and post(health_message(problems, reason, args.issue_url, args.run_url)):
        print("notified=true")
        print(f"marker=<!-- health-notify fp={current} at={today.isoformat()} -->")
    else:
        print("notified=false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
