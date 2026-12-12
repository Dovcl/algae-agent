import io
import os
from pathlib import Path
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import bootstrap
import model_loading as loading


class ModelLoadingTests(unittest.TestCase):
    def test_limited_cpu_uses_container_cores_for_loading_and_the_worker(self):
        cpu = {"logical_count": 64, "effective_cores": 6}
        replies = [{"done": True}, {"models": [{"name": "exaone3.5:7.8b"}]}]
        with patch.dict(os.environ, {"ACCELERATOR": "cpu", "ALGENT_CPU_THREADS": "auto"}), \
                patch.object(loading, "collect_resources", return_value={"cpu": cpu}), \
                patch.object(loading, "ollama_json", side_effect=replies) as http:
            loading.configure_cpu_threads()
            self.assertEqual(os.environ["ALGENT_CPU_THREADS"], "6")
            loading.load_model()
            self.assertEqual(http.call_args_list[0].kwargs["payload"]["options"]["num_thread"], 6)

    def test_question_waits_for_the_single_preload_and_matching_context_is_reused(self):
        started, release = threading.Event(), threading.Event()
        model = {"size": 20, "size_vram": 0, "context_length": 16384}

        def lookup():
            started.set()
            self.assertTrue(release.wait(3))
            return model

        state = loading.ModelWarmup()
        progress = Mock()
        with patch.dict(os.environ, {"ALGENT_WARMUP": "1", "ALGENT_NUM_CTX": "16384"}), \
                patch.object(loading, "loaded_model", side_effect=lookup), \
                patch.object(loading, "load_model") as load, ThreadPoolExecutor(2) as pool:
            state.start(pool)
            self.assertTrue(started.wait(2))
            waiter = pool.submit(state.wait_for_first_question, progress)
            self.assertEqual(state.info["status"], "loading")
            release.set()
            waiter.result(timeout=3)
            self.assertEqual(state.info["processor"], "cpu")
            load.assert_not_called()

    def test_insufficient_spare_ram_defers_loading_without_blocking_questions(self):
        state = loading.ModelWarmup()
        with patch.dict(os.environ, {"ALGENT_WARMUP": "auto", "ACCELERATOR": "cpu"}), \
                patch.object(loading, "collect_resources", return_value={"memory": {"effective_available_bytes": 8*loading.GIB}}):
            pool = Mock()
            state.start(pool)
            self.assertEqual(state.info["status"], "disabled")
            state.wait_for_first_question(Mock())
            pool.submit.assert_not_called()

    def test_failed_preload_releases_first_question_and_does_not_claim_readiness(self):
        state = loading.ModelWarmup()
        with patch.dict(os.environ, {"ALGENT_WARMUP": "1"}), patch.object(loading, "loaded_model", side_effect=TimeoutError), ThreadPoolExecutor(1) as pool:
            state.start(pool)
            self.assertTrue(state.finished.wait(2))
            self.assertEqual(state.info["status"], "failed")
            state.wait_for_first_question(Mock())

    def test_gpu_probe_distinguishes_cpu_offload_and_unknown_telemetry(self):
        for vram, expected in ((20, "gpu"), (10, "mixed"), (0, None)):
            with self.subTest(vram=vram), patch.object(loading, "load_model", return_value={"size": 20, "size_vram": vram}):
                if expected:
                    self.assertEqual(loading.verify_gpu(), expected)
                else:
                    self.assertEqual(bootstrap.main(["verify-accelerator"]), 42)
        with patch.object(loading, "load_model", return_value={"size": 20}):
            self.assertEqual(bootstrap.main(["verify-accelerator"]), 1)

    def test_gpu_failure_exit_code_applies_only_to_resource_failures(self):
        for detail, expected in ((b"CUDA out of memory", 42), (b"model not found", 1)):
            with patch.object(loading, "load_model", side_effect=HTTPError("http://ollama", 500, "runner", {}, io.BytesIO(detail))):
                self.assertEqual(bootstrap.main(["verify-accelerator"]), expected)

    def test_gpu_test_performs_generation_and_reads_actual_offload(self):
        cpu_gpu = {"name": "exaone3.5:7.8b", "size": 12, "size_vram": 8}
        with patch.dict(os.environ, {"ALGENT_NUM_CTX": "16384"}), patch.object(loading, "ollama_json",
                side_effect=[{"done": True, "eval_count": 1}, {"models": [cpu_gpu]}]) as http:
            self.assertEqual(loading.verify_gpu(), "mixed")
            self.assertEqual(http.call_args_list[0].kwargs["payload"]["options"], {"num_ctx": 16384, "num_predict": 1})
            self.assertEqual(http.call_args_list[1].args, ("/api/ps",))

    def test_immediate_unload_is_restored_after_real_gpu_verification(self):
        model = {"name": "exaone3.5:7.8b", "size": 24, "size_vram": 24}
        replies = [{"done": True, "eval_count": 1}, {"models": [model]}, {"done": True}]
        with patch.dict(os.environ, {"OLLAMA_KEEP_ALIVE": "0s"}), patch.object(loading, "ollama_json", side_effect=replies) as http:
            self.assertEqual(loading.verify_gpu(), "gpu")
            self.assertEqual(http.call_args_list[0].kwargs["payload"]["keep_alive"], "10s")
            self.assertEqual(http.call_args_list[-1].kwargs["payload"]["keep_alive"], 0)
            pool = Mock()
            loading.ModelWarmup().start(pool)
            pool.submit.assert_not_called()
