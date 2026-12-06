"""Run with: python3 -m unittest discover tests"""
import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import health_report  # noqa: E402  pylint: disable=wrong-import-position
import node_health  # noqa: E402  pylint: disable=wrong-import-position

MDSTAT_HEALTHY = """Personalities : [raid1]
md1 : active raid1 nvme1n1p2[1] nvme0n1p2[0]
      1046528 blocks super 1.2 [2/2] [UU]

md2 : active raid1 nvme1n1p3[1] nvme0n1p3[0]
      498923840 blocks super 1.2 [2/2] [UU]
      bitmap: 2/4 pages [8KB], 65536KB chunk

unused devices: <none>
"""

MDSTAT_DEGRADED = """Personalities : [raid1]
md1 : active raid1 nvme0n1p2[0]
      1046528 blocks super 1.2 [2/1] [U_]

md2 : active raid1 nvme1n1p3[2] nvme0n1p3[0]
      498923840 blocks super 1.2 [2/1] [U_]
      [=>...................]  recovery =  8.5% (42450560/498923840) finish=37.9min speed=200320K/sec

md3 : active raid1 sdb1[1](F) sda1[0]
      1046528 blocks super 1.2 [2/1] [U_]

unused devices: <none>
"""


class MdstatTest(unittest.TestCase):
    def test_healthy(self):
        arrays = node_health.parse_mdstat(MDSTAT_HEALTHY)
        self.assertEqual([a["name"] for a in arrays], ["md1", "md2"])
        self.assertFalse(any(a["degraded"] for a in arrays))
        self.assertEqual(arrays[1]["state"], "UU")

    def test_degraded(self):
        arrays = node_health.parse_mdstat(MDSTAT_DEGRADED)
        self.assertTrue(all(a["degraded"] for a in arrays))
        self.assertEqual(arrays[1]["resync"], "recovery 8.5%")


class SmartTest(unittest.TestCase):
    def test_healthy_nvme(self):
        result = node_health.evaluate_smart({
            "device": {"name": "/dev/nvme0n1"},
            "smart_status": {"passed": True},
            "nvme_smart_health_information_log": {
                "critical_warning": 0, "media_errors": 0, "percentage_used": 3,
                "available_spare": 100, "available_spare_threshold": 10,
            },
        })
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["wear_percent"], 3)

    def test_failing_nvme(self):
        result = node_health.evaluate_smart({
            "smart_status": {"passed": False},
            "nvme_smart_health_information_log": {"critical_warning": 4, "media_errors": 12, "percentage_used": 97},
        })
        self.assertEqual(len(result["problems"]), 4)

    def test_ata_reallocated(self):
        result = node_health.evaluate_smart({
            "smart_status": {"passed": True},
            "ata_smart_attributes": {"table": [
                {"id": 5, "raw": {"value": 8}},
                {"id": 9, "raw": {"value": 30000}},
                {"id": 197, "raw": {"value": 0}},
            ]},
        })
        self.assertEqual(result["problems"], ["8 reallocated sectors (attribute 5)"])


class EtcdTest(unittest.TestCase):
    @staticmethod
    def member(endpoint, member_id, leader, size):
        return {"Endpoint": endpoint, "Status": {
            "header": {"member_id": member_id}, "leader": leader, "version": "3.6.0",
            "dbSize": size, "dbSizeInUse": size // 2,
        }}

    def test_healthy(self):
        status = [self.member("a", 1, 1, 50 * 1024**2), self.member("b", 2, 1, 50 * 1024**2),
                  self.member("c", 3, 1, 50 * 1024**2)]
        health = [{"endpoint": e, "health": True} for e in "abc"]
        result = node_health.evaluate_etcd(status, health, "", 2.0)
        self.assertEqual(result["problems"], [])
        self.assertEqual([m["leader"] for m in result["members"]], [True, False, False])

    def test_problems(self):
        status = [self.member("a", 1, 1, 1900 * 1024**2), self.member("b", 2, 1, 10 * 1024**2)]
        health = [{"endpoint": "a", "health": True}, {"endpoint": "b", "health": False}]
        result = node_health.evaluate_etcd(status, health, "memberID:1 alarm:NOSPACE\n", 80)
        self.assertEqual(len(result["problems"]), 5)

    def test_unreadable(self):
        result = node_health.evaluate_etcd(None, None, "", None)
        self.assertEqual(len(result["problems"]), 2)


class ClusterTest(unittest.TestCase):
    def test_missing_cluster_data_is_a_problem_once_a_cluster_exists(self):
        self.assertEqual(len(health_report.api_problems(None, True)), 1)
        self.assertEqual(health_report.api_problems(None, False), [])
        self.assertEqual(health_report.api_problems({"items": []}, True), [])

    def test_pods(self):
        pods = "\n".join([
            "kube-system cilium-abc Running true",
            "kube-system job-xyz Succeeded false",
            "default crash Running true,false",
            "default pending Pending <none>",
        ])
        problems = health_report.cluster_problems({"items": []}, pods)
        self.assertEqual(len(problems), 2)

    def test_starting_pods_are_not_problems(self):
        now = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
        pods = "\n".join([
            "logs job-new Pending <none> 2026-12-06T11:59:30Z",
            "logs job-warming Running false 2026-12-06T11:59:00Z",
            "logs job-stuck Pending <none> 2026-12-06T11:50:00Z",
            "logs job-failed Failed false 2026-12-06T11:59:50Z",
            "logs job-skew Pending <none> 2026-12-06T12:00:10Z",
            "logs job-future Pending <none> 2026-12-06T12:10:00Z",
            "logs job-no-time Pending <none> <none>",
        ])
        problems = health_report.cluster_problems({"items": []}, pods, now)
        self.assertEqual(
            sorted(p.split()[1] for p in problems),
            ["logs/job-failed", "logs/job-future", "logs/job-no-time", "logs/job-stuck"],
        )


class VaultSnapshotTest(unittest.TestCase):
    def test_fresh(self):
        self.assertEqual(node_health.evaluate_vault_snapshot(5.5), [])

    def test_stale(self):
        self.assertIn("20 hours old", node_health.evaluate_vault_snapshot(20.2)[0])

    def test_none(self):
        self.assertEqual(len(node_health.evaluate_vault_snapshot(None)), 1)


class VaultTest(unittest.TestCase):
    PODS = "vault vault-0 Running true\nkube-system coredns-1 Running true\n"

    def test_not_installed(self):
        self.assertEqual(health_report.vault_problems(None, "kube-system coredns-1 Running true\n"), [])

    def test_unsealed(self):
        self.assertEqual(health_report.vault_problems({"initialized": True, "sealed": False}, self.PODS), [])

    def test_sealed(self):
        problems = health_report.vault_problems({"initialized": True, "sealed": True}, self.PODS)
        self.assertEqual(len(problems), 1)
        self.assertIn("sealed", problems[0])

    def test_not_initialised(self):
        problems = health_report.vault_problems({"initialized": False, "sealed": True}, self.PODS)
        self.assertIn("not initialised", problems[0])

    def test_no_answer(self):
        self.assertEqual(len(health_report.vault_problems(None, self.PODS)), 1)


if __name__ == "__main__":
    unittest.main()
