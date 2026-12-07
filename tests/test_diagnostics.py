"""Resource inspection using synthetic proc/cgroup files, never Docker."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("algae_diagnostics", SOURCE / "runtime/diagnostics.py")
diagnostics = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(diagnostics)
GIB = diagnostics.GIB


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="algae resources ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.proc = self.root / "proc"
        self.cg = self.root / "cgroup 한글"
        (self.proc / "self").mkdir(parents=True)
        self.cg.mkdir()
        self.write(self.proc / "meminfo", f"MemTotal: {64 * GIB // 1024} kB\nMemAvailable: {24 * GIB // 1024} kB\n")
        self.stats = SimpleNamespace(f_blocks=1000, f_bavail=100, f_bfree=200,
                                     f_frsize=4096, f_flag=0)
        for target, options in (("os.cpu_count", {"return_value": 16}),
                                ("os.sched_getaffinity", {"return_value": set(range(8)), "create": True}),
                                ("os.statvfs", {"return_value": self.stats, "create": True}),
                                ("os.access", {"return_value": True})):
            mocker = patch.object(diagnostics.os, target.split(".")[1], **options)
            mocker.start()
            self.addCleanup(mocker.stop)

    @staticmethod
    def write(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(value), encoding="utf-8")

    @staticmethod
    def mount_escape(path):
        return str(path).replace("\\", "\\134").replace(" ", "\\040")

    def v2(self, membership="/team/app", mounted_root="/"):
        self.write(self.proc / "self/cgroup", "0::" + membership)
        self.write(self.proc / "self/mountinfo",
                   f"31 24 0:30 {mounted_root} {self.mount_escape(self.cg)} rw - cgroup2 cgroup rw")
        if membership == "/":
            relative = ""
        elif mounted_root != "/":
            relative = membership.removeprefix(mounted_root).lstrip("/")
        else:
            relative = membership.lstrip("/")
        leaf = self.cg / relative
        self.write(self.cg / "memory.max", "max")
        self.write(self.cg / "memory.current", str(8 * GIB))
        self.write(leaf / "memory.max", str(32 * GIB))
        self.write(leaf / "memory.current", str(4 * GIB))
        return leaf

    def v1(self, limit=8 * GIB, current=3 * GIB):
        self.write(self.proc / "self/cgroup", "2:memory:/docker/app\n3:cpu,cpuacct:/docker/app")
        self.write(self.proc / "self/mountinfo", "\n".join(
            f"31 24 0:30 / {self.mount_escape(self.cg / controller)} rw - cgroup cgroup rw,{controller}"
            for controller in ("memory", "cpu")))
        memory = self.cg / "memory/docker/app"
        cpu = self.cg / "cpu/docker/app"
        self.write(memory / "memory.limit_in_bytes", limit)
        self.write(memory / "memory.usage_in_bytes", current)
        return memory, cpu

    def collect(self):
        return diagnostics.collect_resources(proc_root=self.proc, cgroup_root=self.cg)

    def test_v2_honors_parent_capacity_and_parent_usage_headroom(self):
        self.v2()
        self.write(self.cg / "team/memory.max", 16 * GIB)
        self.write(self.cg / "team/memory.current", 10 * GIB)
        memory = self.collect()["memory"]
        self.assertEqual(memory["proc_total_bytes"], 64 * GIB)
        self.assertEqual(memory["proc_available_bytes"], 24 * GIB)
        self.assertEqual(memory["effective_capacity_bytes"], 16 * GIB)
        self.assertEqual(memory["effective_available_bytes"], 6 * GIB)
        self.assertEqual(memory["cgroup_versions"], [2])
        self.assertFalse(memory["available_is_upper_bound"])

    def test_linux_available_memory_can_be_more_restrictive_than_cgroup(self):
        self.v2()
        self.write(self.proc / "meminfo", f"MemTotal: {16 * GIB // 1024} kB\nMemAvailable: {2 * GIB // 1024} kB")
        memory = self.collect()["memory"]
        self.assertEqual(memory["effective_capacity_bytes"], 16 * GIB)
        self.assertEqual(memory["effective_available_bytes"], 2 * GIB)

    def test_current_usage_above_limit_reports_zero_not_negative(self):
        leaf = self.v2()
        self.write(leaf / "memory.max", 2 * GIB)
        self.write(leaf / "memory.current", 3 * GIB)
        self.assertEqual(self.collect()["memory"]["effective_available_bytes"], 0)

    def test_unlimited_v2_uses_proc_capacity_and_available(self):
        leaf = self.v2()
        self.write(leaf / "memory.max", "max")
        memory = self.collect()["memory"]
        self.assertIsNone(memory["cgroup_limit_bytes"])
        self.assertEqual(memory["effective_capacity_bytes"], 64 * GIB)
        self.assertEqual(memory["effective_available_bytes"], 24 * GIB)

    def test_v1_huge_unlimited_sentinel_does_not_become_real_capacity(self):
        self.v1(limit=9223372036854771712)
        memory = self.collect()["memory"]
        self.assertEqual(memory["cgroup_versions"], [1])
        self.assertIsNone(memory["cgroup_limit_bytes"])
        self.assertEqual(memory["effective_capacity_bytes"], 64 * GIB)
        self.assertTrue(memory["cgroup_levels"][0]["unlimited"])

    def test_v1_memory_and_fractional_cpu_quota(self):
        _, cpu = self.v1(limit=6 * GIB, current=5 * GIB)
        self.write(cpu / "cpu.cfs_quota_us", 150000)
        self.write(cpu / "cpu.cfs_period_us", 100000)
        report = self.collect()
        self.assertEqual(report["memory"]["effective_available_bytes"], GIB)
        self.assertEqual(report["cpu"]["quota_cores"], 1.5)
        self.assertEqual(report["cpu"]["effective_cores"], 1.5)

    def test_v2_cpu_parent_quota_and_affinity_apply(self):
        leaf = self.v2()
        self.write(leaf / "cpu.max", "1200000 100000")
        self.write(self.cg / "team/cpu.max", "250000 100000")
        cpu = self.collect()["cpu"]
        self.assertEqual(cpu["logical_count"], 16)
        self.assertEqual(cpu["affinity_count"], 8)
        self.assertEqual(cpu["effective_cores"], 2.5)

    def test_namespaced_mount_root_maps_slash_membership_to_visible_root(self):
        self.v2(membership="/", mounted_root="/docker/hidden-id")
        memory = self.collect()["memory"]
        self.assertEqual(memory["cgroup_limit_bytes"], 32 * GIB)
        self.assertEqual(len(memory["cgroup_levels"]), 1)

    def test_mount_root_prefix_is_removed_from_membership(self):
        self.v2(membership="/docker/hidden-id/app", mounted_root="/docker/hidden-id")
        memory = self.collect()["memory"]
        self.assertEqual(memory["cgroup_levels"][0]["path"], str(self.cg / "app"))
        self.assertEqual(memory["cgroup_limit_bytes"], 32 * GIB)

    def test_missing_mountinfo_falls_back_to_standard_container_location(self):
        self.v2(membership="/")
        (self.proc / "self/mountinfo").unlink()
        self.assertEqual(self.collect()["memory"]["cgroup_limit_bytes"], 32 * GIB)

    def test_unknown_usage_retains_known_limit_and_marks_available_as_upper_bound(self):
        leaf = self.v2()
        (leaf / "memory.current").unlink()
        report = self.collect()
        self.assertEqual(report["memory"]["effective_capacity_bytes"], 32 * GIB)
        self.assertTrue(report["memory"]["available_is_upper_bound"])
        self.assertTrue(any("읽지 못했" in warning for warning in report["warnings"]))

    def test_unreadable_metrics_are_unknown_and_do_not_abort(self):
        with patch.object(diagnostics, "_read", return_value=None), \
                patch.object(diagnostics.os, "statvfs", side_effect=PermissionError), \
                patch.object(diagnostics.os, "sched_getaffinity", side_effect=PermissionError), \
                patch.object(diagnostics.os, "cpu_count", return_value=None):
            report = self.collect()
        self.assertIsNone(report["memory"]["effective_capacity_bytes"])
        self.assertIsNone(report["memory"]["effective_available_bytes"])
        self.assertIsNone(report["cpu"]["effective_cores"])
        self.assertTrue(all(disk["status"] == "unknown" for disk in report["filesystems"]))
        output = io.StringIO()
        diagnostics.print_resources(report, stream=output)
        self.assertIn("확인 불가", output.getvalue())

    def test_filesystems_use_writable_available_blocks_not_reserved_free_blocks(self):
        self.v2()
        report = self.collect()
        self.assertEqual([disk["path"] for disk in report["filesystems"]], ["/opt/resources", "/"])
        self.assertTrue(all(disk["available_bytes"] == 100 * 4096 for disk in report["filesystems"]))
        self.assertTrue(all(disk["writable"] for disk in report["filesystems"]))
        self.assertTrue(any("모델 볼륨" in message for message in report["limitations"]))

    def test_read_only_disk_and_zero_free_space_are_warnings(self):
        self.v2()
        self.stats.f_flag = getattr(os, "ST_RDONLY", 1)
        report = self.collect()
        self.assertTrue(all(disk["writable"] is False for disk in report["filesystems"]))
        self.assertTrue(any("읽기 전용" in warning for warning in report["warnings"]))
        self.stats.f_flag = 0
        self.stats.f_bavail = 0
        self.assertTrue(any("여유 공간이 없습니다" in warning for warning in self.collect()["warnings"]))

    def test_below_recommendation_warns_but_cli_succeeds(self):
        self.v1(limit=4 * GIB, current=GIB)
        report = self.collect()
        self.assertTrue(report["recommendation"]["estimated"])
        self.assertTrue(any("16 GiB" in warning for warning in report["warnings"]))
        output = io.StringIO()
        with patch.object(diagnostics, "collect_resources", return_value=report), contextlib.redirect_stdout(output):
            code = diagnostics.main(["resources"])
        self.assertEqual(code, 0)
        self.assertIn("[WARN]", output.getvalue())
        self.assertIn("계속 진행", output.getvalue())

    def test_nominal_16_gib_vm_reservation_does_not_trigger_low_memory_warning(self):
        self.v1(limit=int(15.6 * GIB), current=GIB)
        report = self.collect()
        self.assertEqual(report["recommendation"]["docker_memory_bytes"], 16 * GIB)
        self.assertFalse(any("16 GiB" in warning for warning in report["warnings"]))

    def test_capacity_below_15_gib_warning_tolerance_still_warns(self):
        self.v1(limit=int(14.9 * GIB), current=GIB)
        self.assertTrue(any("16 GiB" in warning for warning in self.collect()["warnings"]))

    def test_json_reports_exact_bytes_without_environment_secrets(self):
        self.v2()
        report = self.collect()
        output = io.StringIO()
        with patch.dict(os.environ, {"PRIVATE_TOKEN": "must-never-appear"}), \
                patch.object(diagnostics, "collect_resources", return_value=report), contextlib.redirect_stdout(output):
            self.assertEqual(diagnostics.main(["resources", "--json"]), 0)
        self.assertEqual(json.loads(output.getvalue())["memory"]["proc_total_bytes"], 64 * GIB)
        self.assertNotIn("must-never-appear", output.getvalue())
        self.assertNotIn("PRIVATE_TOKEN", output.getvalue())

    def test_reader_handles_actual_permission_and_malformed_values(self):
        with patch.object(Path, "read_text", side_effect=PermissionError):
            self.assertIsNone(diagnostics._read(self.proc / "meminfo"))
        leaf = self.v2()
        self.write(leaf / "memory.max", "invalid")
        self.write(leaf / "memory.current", "-1")
        memory = self.collect()["memory"]
        self.assertIsNone(memory["cgroup_levels"][0]["limit_bytes"])
        self.assertIsNone(memory["cgroup_levels"][0]["current_bytes"])
        self.assertTrue(memory["available_is_upper_bound"])


if __name__ == "__main__":
    unittest.main()
