"""Run with: python3 -m unittest discover tests"""
import datetime
import os
import sys
import unittest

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

    def test_fingerprint_ignores_recreated_pods_and_changing_numbers(self):
        first = notify_teams.fingerprint(notify_teams.problems_of(REPORT))
        again = REPORT.replace("7d9bbfb96d-28z7x", "5c47ddc598-8ffpd").replace("61°C", "63°C")
        self.assertEqual(first, notify_teams.fingerprint(notify_teams.problems_of(again)))
        other = REPORT.replace("shop/web-deployment", "shop/api-deployment")
        self.assertNotEqual(first, notify_teams.fingerprint(notify_teams.problems_of(other)))
        fewer = REPORT.replace("- node1: /dev/sda temperature 61°C\n", "")
        self.assertNotEqual(first, notify_teams.fingerprint(notify_teams.problems_of(fewer)))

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
            ("NVMe critical warning flags: 4", "NVMe critical warning flags: 5"),
            ("NVMe wear at 91% of rated life", "NVMe wear at 92% of rated life"),
            ("newest local etcd snapshot is 30 hours old", "newest local etcd snapshot is 54 hours old"),
            ("filesystem / is 91% full", "filesystem / is 93% full"),
            ("certificate /etc/kubernetes/pki/apiserver.crt expires in 20 days", "certificate /etc/kubernetes/pki/apiserver.crt expires in 19 days"),
            ("pod kube-system/cilium-hkmjf is unhealthy (phase Running)", "pod kube-system/cilium-x7k2p is unhealthy (phase Running)"),
        ]
        for first, second in same:
            self.assertEqual(notify_teams.normalise(first), notify_teams.normalise(second), first)
        different = [
            ("12 reallocated sectors (attribute 5)", "12 pending sectors (attribute 197)"),
            ("pod kube-system/etcd-node1 is unhealthy (phase Running)", "pod kube-system/etcd-node2 is unhealthy (phase Running)"),
            ("RAID md1 is DEGRADED [U_] members: sda1", "RAID md2 is DEGRADED [U_] members: sda1"),
            ("node s-01-de is not Ready", "node s-02-de is not Ready"),
        ]
        for first, second in different:
            self.assertNotEqual(notify_teams.normalise(first), notify_teams.normalise(second), first)
        self.assertEqual(notify_teams.normalise("pod db/pg-redis is unhealthy (phase Pending)"), "pod db/pg-redis is unhealthy (phase Pending)")
        self.assertEqual(
            notify_teams.normalise("pod monitoring/node-exporter-abcde is unhealthy (x)"), "pod monitoring/node-exporter-abcde is unhealthy (x)"
        )

    def test_a_marker_that_is_not_ours_counts_as_no_marker(self):
        self.assertEqual(notify_teams.should_notify("abc123abc123", "<!-- health-notify fp=abc123abc123 at=2026-99-99 -->", DAY)[0], True)
        self.assertEqual(notify_teams.should_notify("abc123abc123", "<!-- health-notify fp=abc123abc123 at=2099-01-01 -->", DAY)[0], True)
        self.assertEqual(notify_teams.should_notify("abc123abc123", "<!-- health-notify fp=zz at=x -->", DAY), (True, "new"))

    def test_a_bad_address_is_reported_without_its_text(self):
        saved = os.environ.get("TEAMS_WEBHOOK_URL")
        try:
            for bad in ("ftp://example.org/x?sig=SECRETSIG", "https://exa mple.org/x?sig=SECRETSIG\nmore", "https://[bad/x?sig=SECRETSIG"):
                os.environ["TEAMS_WEBHOOK_URL"] = bad
                self.assertFalse(notify_teams.post({"type": "message"}))
        finally:
            if saved is None:
                os.environ.pop("TEAMS_WEBHOOK_URL", None)
            else:
                os.environ["TEAMS_WEBHOOK_URL"] = saved

    def test_only_new_changed_or_week_old_problems_are_announced(self):
        marker = "<!-- health-notify fp=abc123abc123 at=2026-11-30 -->"
        self.assertEqual(notify_teams.should_notify("abc123abc123", "", DAY), (True, "new"))
        self.assertEqual(notify_teams.should_notify("abc123abc123", marker, DAY), (False, "unchanged"))
        self.assertEqual(
            notify_teams.should_notify("abc123abc123", marker, DAY + datetime.timedelta(days=6)), (False, "unchanged")
        )
        self.assertEqual(
            notify_teams.should_notify("abc123abc123", marker, DAY + datetime.timedelta(days=7)), (True, "reminder")
        )
        self.assertEqual(notify_teams.should_notify("ffffffffffff", marker, DAY), (True, "changed"))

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

    def test_without_the_secret_nothing_is_sent(self):
        saved = os.environ.pop("TEAMS_WEBHOOK_URL", None)
        try:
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
