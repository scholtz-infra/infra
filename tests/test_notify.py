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
