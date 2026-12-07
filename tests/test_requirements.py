"""Bash resource guidance without Docker, installation, or hardware changes."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash")
HELPER = ROOT / "scripts/requirements.sh"


@unittest.skipUnless(BASH, "Bash is required")
class RequirementsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="algae requirements 한글 ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = {**os.environ, "TEST_ROOT": str(self.root), "TEST_HELPER": str(HELPER)}

    def run_shell(self, script, **environment):
        result = subprocess.run(
            [BASH, "-c", 'set -euo pipefail\nROOT="$TEST_ROOT"\n'
             'DOCKER=(fake_docker)\nCOMPOSE=(--project-directory "$ROOT")\n'
             'source "$TEST_HELPER"\n' + script],
            env={**self.env, **environment}, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def classify(self, text, oom="false"):
        output = self.run_shell('requirements_classify "$TEXT" "$OOM"\nprintf "%s\\n" "$DIAG_KIND"', TEXT=text, OOM=oom)
        return output.strip()

    def test_explicit_memory_failures(self):
        for text in ("Out of memory", "Cannot allocate memory", "MemoryError", "std::bad_alloc",
                     "DefaultCPUAllocator: can't allocate memory", "model requires more system memory"):
            with self.subTest(text=text):
                self.assertEqual(self.classify(text), "memory")

    def test_gpu_memory_precedes_generic_memory(self):
        for text in ("CUDA out of memory", "CUDA error: out of memory", "CUDA_ERROR_OUT_OF_MEMORY",
                     "CUBLAS_STATUS_ALLOC_FAILED", "not enough VRAM",
                     "ggml_backend_cuda_buffer_type_alloc_buffer: cudaMalloc failed: out of memory",
                     "unable to allocate CUDA0 buffer"):
            with self.subTest(text=text):
                self.assertEqual(self.classify(text, "true"), "gpu_memory")

    def test_disk_and_inode_errors(self):
        for text in ("No space left on device", "ENOSPC", "Disk quota exceeded", "no free inodes"):
            with self.subTest(text=text):
                self.assertEqual(self.classify(text), "disk")

    def test_gpu_driver_and_selected_device(self):
        for text in ('could not select device driver "nvidia" with capabilities: [[gpu]]',
                     "NVIDIA driver not found", "invalid device ordinal", "no CUDA-capable device"):
            with self.subTest(text=text):
                self.assertEqual(self.classify(text), "gpu_missing")

    def test_positive_gpu_virtualization_and_tls_messages_are_not_errors(self):
        for text in ("NVIDIA driver loaded", "nvidia-container-cli --version 1.17",
                     "Virtualization enabled", "hardware virtualization is enabled",
                     "Virtual Machine Platform enabled", "TLS handshake completed"):
            with self.subTest(text=text):
                self.assertEqual(self.classify(text), "unknown")

    def test_inotify_enospc_is_resource_limit_not_disk(self):
        for text in ("ENOSPC: System limit for number of file watchers reached",
                     "inotify: No space left on device"):
            with self.subTest(text=text):
                self.assertEqual(self.classify(text), "resource_limit")

    def test_virtualization_and_cpu_instruction(self):
        self.assertEqual(self.classify("HCS_E_HYPERV_NOT_INSTALLED"), "virtualization")
        self.assertEqual(self.classify("0x80370102"), "virtualization")
        self.assertEqual(self.classify("Illegal instruction (core dumped)"), "cpu_instruction")

    def test_tls_and_network_are_not_memory(self):
        self.assertEqual(self.classify("CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain; No matching distribution"), "tls")
        self.assertEqual(self.classify("SSL: certificate verify failed"), "tls")
        self.assertEqual(self.classify("Could not resolve host: example.invalid"), "network")

    def test_timeout_and_exit_137_are_inconclusive(self):
        for text in ("exit code 137", "Timed out waiting for readiness", "timeout", "Killed", "DefaultCPUAllocator.cpp"):
            with self.subTest(text=text):
                self.assertEqual(self.classify(text), "unknown")

    def test_verified_oom_fact_classifies_without_log_message(self):
        self.assertEqual(self.classify("exit code 137", "true"), "memory")

    def test_linux_host_fixture_and_cpu_mode_does_not_probe_gpu(self):
        output = self.run_shell(r'''
uname() { printf 'Linux\n'; }
requirements_meminfo() { printf 'MemTotal: 33554432 kB\nMemAvailable: 8388608 kB\n'; }
getconf() { printf '8\n'; }
df() { printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/fake 100000000 20000000 80000000 20%% /\n'; }
nvidia-smi() { touch "$ROOT/gpu-called"; return 1; }
ACCELERATOR=cpu
requirements_intro
printf 'REPORT=%s\n' "$REQUIREMENTS_REPORT_PATH"
''')
        self.assertIn("전체 32.0 GiB", output)
        self.assertIn("사용 가능 추정 8.0 GiB", output)
        self.assertIn("논리 CPU 8개", output)
        self.assertFalse((self.root / "gpu-called").exists())
        report = next((self.root / ".runtime").glob("requirements-report-*.txt")).read_text()
        self.assertIn("host_ram_total_bytes=34359738368", report)
        self.assertIn("host_cpu_logical=8", report)

    def test_mac_host_memory_is_labeled_estimate(self):
        output = self.run_shell(r'''
uname() { printf 'Darwin\n'; }
sysctl() { case "$2" in hw.memsize) printf '34359738368\n';; hw.logicalcpu) printf '10\n';; esac; }
vm_stat() { printf 'Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free: 100.\nPages inactive: 200.\nPages speculative: 12.\n'; }
df() { return 1; }
requirements_intro
printf 'AVAILABLE=%s\n' "$HOST_RAM_AVAILABLE"
''')
        self.assertIn("AVAILABLE=5111808", output)
        self.assertIn("사용 가능 추정", output)
        self.assertIn("[배포 위치] 여유 확인 불가", output)

    def test_unknown_host_values_are_not_zero_or_fatal(self):
        output = self.run_shell(r'''
uname() { printf 'Linux\n'; }
requirements_meminfo() { return 1; }
getconf() { return 1; }
df() { return 1; }
requirements_intro
''')
        self.assertIn("전체 확인 불가", output)
        self.assertNotIn("전체 0.0 GiB", output)
        self.assertNotIn("PC RAM이 계획용 권장값보다 작습니다", output)

    def test_selected_gpu_is_queried_and_measured(self):
        output = self.run_shell(r'''
requirements_host() { HOST_RAM_TOTAL='' HOST_RAM_AVAILABLE='' HOST_CPU_LOGICAL='' HOST_DISK_AVAILABLE=''; }
nvidia-smi() { printf '%s\n' "$@" > "$ROOT/gpu-args"; printf '16380\n'; }
ACCELERATOR=nvidia NVIDIA_DEVICE_ID=2
requirements_intro
''')
        self.assertIn("NVIDIA 장치 2 / VRAM 16.0 GiB", output)
        self.assertEqual((self.root / "gpu-args").read_text().splitlines()[:2], ["-i", "2"])

    def test_low_metrics_warn_but_return_success(self):
        output = self.run_shell(r'''
requirements_host() { HOST_RAM_TOTAL=8589934592 HOST_RAM_AVAILABLE=1073741824 HOST_CPU_LOGICAL=2 HOST_DISK_AVAILABLE=1000000000; }
requirements_intro
printf 'CONTINUED\n'
''')
        self.assertIn("[주의] PC RAM", output)
        self.assertIn("CONTINUED", output)

    def test_docker_memory_is_separate_and_path_not_reported(self):
        output = self.run_shell(r'''
requirements_host() { HOST_RAM_TOTAL='' HOST_RAM_AVAILABLE='' HOST_CPU_LOGICAL='' HOST_DISK_AVAILABLE=''; }
requirements_intro
fake_docker() { printf '8589934592|4|linux|/private/secret-docker-path\n'; }
requirements_docker
''')
        self.assertIn("[Docker/WSL VM] 메모리 8.0 GiB", output)
        self.assertIn("PC 전체 RAM과 별도", output)
        self.assertNotIn("secret-docker-path", output)
        report = next((self.root / ".runtime").glob("requirements-report-*.txt")).read_text()
        self.assertIn("docker_memory_bytes=8589934592", report)
        self.assertNotIn("secret-docker-path", report)

    def test_build_only_uses_current_build_log_and_report_excludes_secrets(self):
        (self.root / "build.log").write_text("ERROR: CERTIFICATE_VERIFY_FAILED secret-token-123\n")
        (self.root / "start.log").write_text("CUDA out of memory old-run-secret\n")
        output = self.run_shell(r'''
requirements_host() { HOST_RAM_TOTAL='' HOST_RAM_AVAILABLE='' HOST_CPU_LOGICAL='' HOST_DISK_AVAILABLE=''; }
requirements_intro
CURRENT_BUILD_LOG="$ROOT/build.log" CURRENT_START_LOG="$ROOT/start.log"
fake_docker() { touch "$ROOT/docker-called"; return 1; }
requirements_failure 43 build 'private-password-456'
printf 'KIND=%s\n' "$DIAG_KIND"
''')
        self.assertIn("KIND=tls", output)
        self.assertFalse((self.root / "docker-called").exists())
        report = next((self.root / ".runtime").glob("requirements-report-*.txt")).read_text()
        self.assertIn("kind=tls", report)
        for secret in ("secret-token-123", "old-run-secret", "private-password-456"):
            self.assertNotIn(secret, output + report)

    def oom_script(self):
        return r'''
ATTEMPT_STARTED_AT=2026-12-04T12:00:00Z
fake_docker() {
  printf '%s\n' "$*" >> "$ROOT/docker-calls"
  case " $* " in
    *' logs '*) printf '%s\n' "${FAKE_LOG:-}";;
    *' ps '*) printf 'aaaaaaaaaaaa\n';;
    *' inspect '*) printf 'true|%s|%s\n' "$FINISHED" "${RUNNING:-false}";;
  esac
}
requirements_failure 137 ready 'Timed out waiting for readiness'
printf 'KIND=%s\n' "$DIAG_KIND"
'''

    def test_current_attempt_oom_is_used(self):
        output = self.run_shell(self.oom_script(), FINISHED="2026-12-04T12:00:03.123456789Z")
        self.assertIn("KIND=memory", output)
        calls = (self.root / "docker-calls").read_text()
        self.assertIn("--since 2026-12-04T12:00:00Z --tail 80 app ollama", calls)
        self.assertNotIn(" stop ", calls)

    def test_old_container_oom_is_ignored(self):
        output = self.run_shell(self.oom_script(), FINISHED="2026-12-03T12:00:03.123456789Z")
        self.assertIn("KIND=unknown", output)

    def test_running_container_stale_oom_flag_is_ignored(self):
        output = self.run_shell(self.oom_script(), FINISHED="2026-12-04T12:00:03Z", RUNNING="true")
        self.assertIn("KIND=unknown", output)

    def test_invalid_container_finish_timestamp_is_not_oom_evidence(self):
        output = self.run_shell(self.oom_script(), FINISHED="malformed-secret")
        self.assertIn("KIND=unknown", output)

    def test_fresh_container_logs_classify_gpu_oom_before_old_oom(self):
        output = self.run_shell(self.oom_script(), FINISHED="2026-12-03T12:00:03Z", FAKE_LOG="CUDA out of memory")
        self.assertIn("KIND=gpu_memory", output)

    def test_current_start_log_ignores_stale_build(self):
        (self.root / "build.log").write_text("CUDA out of memory\n")
        (self.root / "start.log").write_text("No space left on device\n")
        output = self.run_shell(r'''
CURRENT_BUILD_LOG="$ROOT/build.log" CURRENT_START_LOG="$ROOT/start.log"
fake_docker() { return 1; }
requirements_failure 1 models 'failed'
printf 'KIND=%s\n' "$DIAG_KIND"
''')
        self.assertIn("KIND=disk", output)

    def test_failed_command_tls_wins_over_earlier_attempt_memory_error(self):
        (self.root / "start.log").write_text("CUDA out of memory in earlier optional check\n")
        (self.root / "failed.log").write_text("CERTIFICATE_VERIFY_FAILED\n")
        output = self.run_shell(r'''
CURRENT_FAILURE_LOG="$ROOT/failed.log" CURRENT_START_LOG="$ROOT/start.log"
ATTEMPT_STARTED_AT=2026-12-04T12:00:00Z
fake_docker() { case " $* " in *' logs '*) printf 'CUDA out of memory earlier transient error\n';; esac; }
requirements_failure 1 models 'failed'
printf 'KIND=%s\n' "$DIAG_KIND"
''')
        self.assertIn("KIND=tls", output)

    def test_empty_current_failure_log_skips_prior_attempt_log(self):
        (self.root / "start.log").write_text("CUDA out of memory in earlier optional check\n")
        output = self.run_shell(r'''
CURRENT_FAILURE_LOG='' CURRENT_START_LOG="$ROOT/start.log"
fake_docker() { return 1; }
requirements_failure 1 ready 'Timed out waiting for readiness'
printf 'KIND=%s\n' "$DIAG_KIND"
''')
        self.assertIn("KIND=unknown", output)

    def test_failure_handler_succeeds_even_if_report_and_docker_unavailable(self):
        output = self.run_shell(r'''
REQUIREMENTS_REPORT_PATH="$ROOT/nonexistent/report.txt"
ATTEMPT_STARTED_AT=2026-12-04T12:00:00Z
fake_docker() { return 1; }
requirements_failure 43 ready 'exit code 137'
printf 'CONTINUED\n'
''')
        self.assertIn("CONTINUED", output)


if __name__ == "__main__":
    unittest.main()
