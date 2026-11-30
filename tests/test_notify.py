"""Run with: python3 -m unittest discover tests"""
import contextlib
import datetime
import io
import os
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import notify_teams  # noqa: E402  pylint: disable=wrong-import-position

REPORT = """## Infrastructure health

**PROBLEMS FOUND**

- pod shop/web-deployment-7d9bbfb96d-28z7x is unhealthy (phase Running, containers ready: false)
- node1: /dev/sda temperature 61°C

| Server | OS |
|---|---|
- not a problem line
"""
DAY = datetime.date(2026, 11, 30)


class NotifyTest(unittest.TestCase):
    def test_problem_lines_are_read_up_to_the_first_other_text(self):
        problems = notify_teams.problems_of(REPORT)
        self.assertEqual(len(problems), 2)
        self.assertTrue(problems[0].startswith("pod shop/web-deployment-"))
        self.assertEqual(notify_teams.problems_of("**All healthy**\n\n- x\n"), [])

    def test_items_ignore_recreated_pods_and_changing_numbers(self):
        first = notify_teams.items_of(notify_teams.problems_of(REPORT))
        self.assertEqual(len(first), 2)
        again = REPORT.replace("7d9bbfb96d-28z7x", "5c47ddc598-8ffpd").replace("61°C", "63°C")
        self.assertEqual(first, notify_teams.items_of(notify_teams.problems_of(again)))
        other = REPORT.replace("shop/web-deployment", "shop/api-deployment")
        self.assertNotEqual(first, notify_teams.items_of(notify_teams.problems_of(other)))

    def test_names_keep_their_numbers_measured_values_do_not(self):
        one = notify_teams.normalise("pod vault/vault-0 is unhealthy (phase Pending)")
        two = notify_teams.normalise("pod vault/vault-1 is unhealthy (phase Pending)")
        self.assertNotEqual(one, two)
        self.assertEqual(
            notify_teams.normalise("s-01-de: / is 91% full, 14 updates pending, certificate expires in 20 days"),
            "s-01-de: / is N% full, N updates pending, certificate expires in N days",
        )
        self.assertNotEqual(
            notify_teams.normalise("s-01-de: /dev/sda failing"), notify_teams.normalise("s-02-de: /dev/sda failing")
        )

    def test_real_problem_texts_of_the_health_scripts(self):
        same = [
            ("12 reallocated sectors (attribute 5)", "14 reallocated sectors (attribute 5)"),
            ("NVMe media errors: 12", "NVMe media errors: 13"),
            ("NVMe wear at 91% of rated life", "NVMe wear at 92% of rated life"),
            ("newest local etcd snapshot is 30 hours old", "newest local etcd snapshot is 54 hours old"),
            ("filesystem / is 91% full", "filesystem / is 93% full"),
            ("certificate /etc/kubernetes/pki/apiserver.crt expires in 20 days", "certificate /etc/kubernetes/pki/apiserver.crt expires in 19 days"),
            ("pod kube-system/cilium-hkmjf is unhealthy (phase Running)", "pod kube-system/cilium-x7k2p is unhealthy (phase Running)"),
            ("pod shop/backup-29384756-x7k2p is unhealthy (phase Failed)", "pod shop/backup-29456789-bcdfg is unhealthy (phase Failed)"),
            (
                "**s-01-de**: disk /dev/sda (S123ABC): 12 reallocated sectors (attribute 5)",
                "**s-01-de**: disk /dev/sda (S123ABC): 14 reallocated sectors (attribute 5)",
            ),
            ("**s-01-de**: disk /dev/nvme0 (X1): NVMe media errors: 12", "**s-01-de**: disk /dev/nvme0 (X1): NVMe media errors: 13"),
            (
                "**s-01-de**: RAID md1 is DEGRADED [U_] members: sda2[0] sdb2[1](F)",
                "**s-01-de**: RAID md1 is DEGRADED [_U] members: sdb2[2] sda2[0]",
            ),
            (
                "pod shop/web-0 is unhealthy (phase Pending, containers ready: n/a)",
                "pod shop/web-0 is unhealthy (phase Running, containers ready: false)",
            ),
        ]
        for first, second in same:
            self.assertEqual(notify_teams.normalise(first), notify_teams.normalise(second), first)
        different = [
            ("NVMe critical warning flags: 1", "NVMe critical warning flags: 4"),  # a bit mask, not a counter
            ("12 reallocated sectors (attribute 5)", "12 pending sectors (attribute 197)"),
            ("pod kube-system/etcd-node1 is unhealthy (phase Running)", "pod kube-system/etcd-node2 is unhealthy (phase Running)"),
            ("RAID md1 is DEGRADED [U_] members: sda1", "RAID md2 is DEGRADED [U_] members: sda1"),
            ("node s-01-de is not Ready", "node s-02-de is not Ready"),
        ]
        for first, second in different:
            self.assertNotEqual(notify_teams.normalise(first), notify_teams.normalise(second), first)
        self.assertEqual(notify_teams.normalise("pod db/pg-redis is unhealthy (phase Pending)"), "pod db/pg-redis is unhealthy")
        self.assertEqual(
            notify_teams.normalise("pod monitoring/node-exporter-abcde is unhealthy (x)"), "pod monitoring/node-exporter-abcde is unhealthy"
        )

    def test_a_marker_that_is_not_ours_counts_as_no_marker(self):
        for marker in ("<!-- health-notify items=aaaaaaaa at=2026-99-99 -->", "<!-- health-notify items=aaaaaaaa at=2099-01-01 -->", "x", ""):
            self.assertEqual(notify_teams.should_notify(["aaaaaaaa"], marker, DAY), (True, "new", ["aaaaaaaa"]), marker)

    def test_a_bad_address_is_reported_without_its_text(self):
        saved = os.environ.get("TEAMS_WEBHOOK_URL")
        printed = io.StringIO()
        try:
            with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
                for bad in ("ftp://example.org/x?sig=SECRETSIG", "https://exa mple.org/x?sig=SECRETSIG\nmore", "https://[bad/x?sig=SECRETSIG"):
                    os.environ["TEAMS_WEBHOOK_URL"] = bad
                    self.assertFalse(notify_teams.post({"type": "message"}))
        finally:
            if saved is None:
                os.environ.pop("TEAMS_WEBHOOK_URL", None)
            else:
                os.environ["TEAMS_WEBHOOK_URL"] = saved
        self.assertNotIn("SECRETSIG", printed.getvalue())
        self.assertEqual(printed.getvalue().count("::warning::"), 3)

    def test_only_new_problems_and_week_old_ones_are_announced(self):
        marker = "<!-- health-notify items=aaaaaaaa,bbbbbbbb at=2026-11-30 -->"
        both = ["aaaaaaaa", "bbbbbbbb"]
        week = DAY + datetime.timedelta(days=7)
        self.assertEqual(notify_teams.should_notify(both, "", DAY), (True, "new", both))
        self.assertEqual(notify_teams.should_notify(both, marker, DAY), (False, "unchanged", both))
        self.assertEqual(notify_teams.should_notify(both, marker, week - datetime.timedelta(days=1))[0], False)
        self.assertEqual(notify_teams.should_notify(both, marker, week), (True, "reminder", both))
        # one problem solved: progress, no message
        self.assertEqual(notify_teams.should_notify(["aaaaaaaa"], marker, DAY), (False, "unchanged", both))
        # the next message stores what is open then, so that b counts as news when it returns
        self.assertEqual(notify_teams.should_notify(["aaaaaaaa"], marker, week), (True, "reminder", ["aaaaaaaa"]))
        after_reminder = "<!-- health-notify items=aaaaaaaa at=2026-12-07 -->"
        self.assertEqual(notify_teams.should_notify(both, after_reminder, week), (True, "changed", both))
        # a problem that was not announced yet
        self.assertEqual(notify_teams.should_notify(["aaaaaaaa", "cccccccc"], marker, DAY), (True, "changed", ["aaaaaaaa", "cccccccc"]))

    def run_health(self, report, marker):
        """Runs the `health` command without an address; returns what it printed."""
        saved = os.environ.pop("TEAMS_WEBHOOK_URL", None)
        printed = io.StringIO()
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as handle:
            handle.write(report)
        argv = ["notify_teams.py", "health", handle.name, "--issue-url", "https://example.org/i", "--run-url", "https://example.org/r"]
        argv += ["--last-marker", marker, "--today", "2026-11-30"]
        try:
            with unittest.mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(printed):
                self.assertEqual(notify_teams.main(), 0)
        finally:
            os.unlink(handle.name)
            if saved is not None:
                os.environ["TEAMS_WEBHOOK_URL"] = saved
        return printed.getvalue()

    def test_health_command_on_every_path(self):
        items = ",".join(notify_teams.items_of(notify_teams.problems_of(REPORT)))
        same = self.run_health(REPORT, f"<!-- health-notify items={items} at=2026-11-29 -->")
        self.assertIn("decision=unchanged", same)
        self.assertIn("notified=false", same)
        new = self.run_health(REPORT, "")
        self.assertIn("decision=new", new)
        self.assertIn("notified=false", new)  # no address in the test
        self.assertNotIn("marker=", new)
        broken = self.run_health("", "")
        self.assertIn("decision=new", broken)
        still_broken = self.run_health("", f"<!-- health-notify items={notify_teams.BROKEN} at=2026-11-29 -->")
        self.assertIn("decision=unchanged", still_broken)

    def test_card_has_title_text_numbered_steps_and_links(self):
        message = notify_teams.card("T", "X", ["first", "second"], [("Open", "https://example.org/1")])
        content = message["attachments"][0]["content"]
        texts = [block["text"] for block in content["body"]]
        self.assertEqual(texts, ["T", "X", "What to do", "1. first\n2. second"])
        self.assertEqual(content["actions"], [{"type": "Action.OpenUrl", "title": "Open", "url": "https://example.org/1"}])
        self.assertEqual(len(notify_teams.card("T", "X", [], [])["attachments"][0]["content"]["body"]), 2)

    def test_health_message_lists_at_most_eight_problems(self):
        problems = [f"problem {number}" for number in range(11)]
        message = notify_teams.health_message(problems, "new", "https://example.org/i", "https://example.org/r")
        body = message["attachments"][0]["content"]["body"]
        self.assertIn("11 problems", body[0]["text"])
        self.assertEqual(len(body[1]["text"].splitlines()), 9)
        self.assertIn("and 3 more", body[1]["text"])

    def test_a_new_problem_is_listed_first_and_marked(self):
        problems = [f"problem {number}" for number in range(10)]
        announced = set(notify_teams.items_of(problems[:9]))
        message = notify_teams.health_message(problems, "changed", "https://example.org/i", "https://example.org/r", announced)
        lines = message["attachments"][0]["content"]["body"][1]["text"].splitlines()
        self.assertEqual(lines[0], "- NEW: problem 9")
        self.assertEqual(lines[1], "- problem 0")

    def test_markdown_characters_of_a_problem_are_shown_as_they_are(self):
        raid = "**s-01-de**: RAID md1 is DEGRADED [U_] members: sda2[0] sdb2[1](F)"
        for reason, announced in (("new", set()), ("changed", set())):
            message = notify_teams.health_message([raid], reason, "https://example.org/i", "https://example.org/r", announced)
            text = message["attachments"][0]["content"]["body"][1]["text"]
            self.assertIn(r"sdb2\[1\]\(F\)", text)
        self.assertTrue(text.startswith("- NEW: "))

    def test_without_the_secret_nothing_is_sent(self):
        saved = os.environ.pop("TEAMS_WEBHOOK_URL", None)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertFalse(notify_teams.post({"type": "message"}))
        finally:
            if saved is not None:
                os.environ["TEAMS_WEBHOOK_URL"] = saved

    def test_links_must_be_https(self):
        self.assertEqual(notify_teams.parse_links(["Run=https://example.org/a=b"]), [("Run", "https://example.org/a=b")])
        with self.assertRaises(SystemExit):
            notify_teams.parse_links(["Run=http://example.org"])


if __name__ == "__main__":
    unittest.main()
