"""Question-wide budgets apply to every model call and end when the question ends."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "vendor/agent/MODEL_C4_V4"
sys.path.insert(0, str(ENGINE))
import query_runtime
sys.path.remove(str(ENGINE))


class QuestionRuntimeTests(unittest.TestCase):
    def test_remaining_time_is_shared_across_stages_and_resets(self):
        now = [100.]
        seen = []
        with patch.object(query_runtime.config, "QUERY_TIMEOUT_SECONDS", 30), \
                patch.object(query_runtime.time, "monotonic", side_effect=lambda: now[0]):
            with query_runtime.question(seen.append):
                query_runtime.stage("답변 작성")
                now[0] += 20
                self.assertEqual(query_runtime.remaining(180), 10)
                now[0] += 11
                with self.assertRaises(query_runtime.ModelTimeout):
                    with query_runtime.model_call("chat", 180):
                        self.fail("an expired query sent a model request")
            with query_runtime.question(seen.append):
                self.assertEqual(query_runtime.remaining(180), 30)
        self.assertEqual(seen, ["답변 작성"])

    def test_external_deadline_includes_warmup_wait_and_never_extends_our_limit(self):
        now = [100.]
        with patch.object(query_runtime.config, "QUERY_TIMEOUT_SECONDS", 30), \
                patch.object(query_runtime.time, "monotonic", side_effect=lambda: now[0]):
            # Warmup consumed 20s of a 30s budget started at t=80.
            with query_runtime.question(lambda _: None, deadline=110.):
                self.assertEqual(query_runtime.remaining(180), 10)
            with query_runtime.question(lambda _: None, deadline=200.):
                self.assertEqual(query_runtime.remaining(180), 30)
            with self.assertRaises(query_runtime.ModelTimeout):
                with query_runtime.question(lambda _: None, deadline=100.):
                    self.fail("already expired question entered the pipeline")

    def test_model_memory_failure_blocks_all_further_calls_for_this_question(self):
        with query_runtime.question(lambda _: None):
            with self.assertRaises(query_runtime.ModelUnavailable) as raised:
                with query_runtime.model_call("chat", 180):
                    raise OSError("model requires more system memory than is available")
            self.assertEqual(raised.exception.kind, "model_memory")
            for operation in ("chat", "embed", "chat"):
                with self.assertRaises(query_runtime.ModelUnavailable):
                    with query_runtime.model_call(operation, 180):
                        self.fail("repeated the failed transport")
            self.assertEqual(len(query_runtime.profile()["calls"]), 1)
        with query_runtime.question(lambda _: None):
            with query_runtime.model_call("chat", 180):
                pass

    @unittest.skipUnless(hasattr(query_runtime.signal, "setitimer"), "Linux worker timer")
    def test_active_io_cannot_extend_its_deadline(self):
        with query_runtime.question(lambda _: None):
            with self.assertRaises(query_runtime.ModelTimeout):
                with query_runtime.model_call("chat", 0.05):
                    # Simulate a stream that keeps delivering data without EOF.
                    for _ in range(100):
                        time.sleep(0.01)
            self.assertEqual(query_runtime.failure().kind, "llm_timeout")

    def test_cpu_controller_window_keeps_time_for_the_writer_without_breaking_transport(self):
        clock = [100.]
        with patch.dict(os.environ, {"ACCELERATOR":"cpu", "ALGENT_INTERFACE":"web"}), \
                patch.object(query_runtime.config, "QUERY_TIMEOUT_SECONDS", 420), \
                patch.object(query_runtime.config, "LLM_CALL_TIMEOUT_SECONDS", 180), \
                patch.object(query_runtime.time, "monotonic", side_effect=lambda: clock[0]):
            with query_runtime.question(lambda _: None):
                cutoff, reserve = query_runtime.controller_budget()
                self.assertEqual((cutoff, reserve), (268, 252))
                with query_runtime.decision_window(cutoff), self.assertRaises(query_runtime.AnswerTimeReserved):
                    with query_runtime.model_call("chat", 180) as (limit, _):
                        self.assertEqual(limit, 168)
                        clock[0] = cutoff
                        raise TimeoutError("capped decision")
                self.assertIsNone(query_runtime.failure())
                with query_runtime.model_call("chat", 180) as (limit, _):
                    self.assertEqual(limit, 180)
                self.assertEqual(query_runtime.profile()["calls"][0]["error"], "answer_time_reserved")
                for interface, accelerator in (("cli", "cpu"), ("web", "nvidia")):
                    with patch.dict(os.environ, {"ACCELERATOR":accelerator, "ALGENT_INTERFACE":interface}):
                        self.assertIsNone(query_runtime.controller_budget())

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ("torch", "pandas", "jsonschema", "pykalman", "sklearn")) and
                         (ROOT / "resources/DATA").is_dir(), "requires the release's full V4 environment")
    def test_slow_controller_hands_off_cached_tools_and_finishes_without_inventing_a_decision(self):
        snippet = """
import json
from unittest.mock import patch
from assistant import Assistant
from agent_controller import AgentExecutor, fallback_notice
from execution import Executor
from query_router import build_plan
import query_runtime

bot = Assistant(classifier=None, selector=None)
observations = '칠서 2023-06-12 유해남조류 세포수'
analysis = '칠서 2023-06-12 기준 최근 2주 유해남조류 세포수 증감량'
for text, has_pending in [(observations, False), (analysis, True)]:
    request = bot.parse(text)
    plan = build_plan(request)
    expected = Executor().run(plan, request)
    backend = Executor()
    selections = []
    clock = [100.]
    def choose(system, user, schema, tokens):
        selections.append(json.loads(user)['required_remaining'])
        clock[0] += 90
        return {'tool':'observe', 'arguments':{}, 'purpose':'요청한 관측값 조회'}, {}
    with patch.object(query_runtime.time, 'monotonic', side_effect=lambda: clock[0]), query_runtime.question(lambda _: None):
        with patch.object(backend, 'call', wraps=backend.call) as tools:
            result = AgentExecutor(choose, backend=backend).run(plan, request)
        assert query_runtime.failure() is None
        assert query_runtime.remaining(420) == 330
    control = result['agent_control']
    assert result['packet']['evidence'] == expected['packet']['evidence']
    assert control['executed_tool_sequence'] == ['observe']
    assert len(selections) == 1 and control['steps'][0]['selection_seconds'] == 90
    assert control['termination'] == 'answer_time_reserved'
    assert bool(control['handoff']['required_remaining']) == has_pending
    assert control['status'] == ('workflow_fallback' if has_pending else 'completed')
    assert '답변 작성과 검증' in fallback_notice(control)
    for operation in ('observation_query', 'observation_read'):
        assert sum(x.args[0] == operation for x in tools.call_args_list) <= 1
"""
        with tempfile.TemporaryDirectory() as logs:
            env = {**os.environ, "PYTHONPATH":str(ENGINE), "ALGENT_INTERFACE":"web", "ACCELERATOR":"cpu",
                   "ALGENT_QUERY_TIMEOUT_SECONDS":"420", "ALGENT_LLM_CALL_TIMEOUT_SECONDS":"180",
                   "AGENT_LOG_DIR":logs, "ALGAE_RESOURCE_ROOT":str(ROOT / "resources")}
            subprocess.run([sys.executable, "-c", snippet], env=env, check=True)

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ("torch", "pandas", "jsonschema", "pykalman", "sklearn")) and
                         (ROOT / "resources/DATA").is_dir(), "requires the release's full V4 environment")
    def test_mixed_answer_supplements_are_source_exact_scoped_and_rechecked(self):
        code = """
from copy import deepcopy
import json, os
from unittest.mock import patch
from assistant import Assistant
from grounded_response import REVIEW_SCHEMA, make_context, missing_tool_paragraphs, mixed_source_facts, validate_published
from presentation import sections
question = '칠서의 2023년 6월 12일 관측 결과를 바탕으로 정수장에서 어떤 조치를 할 수 있는지 관리 매뉴얼 원문 근거를 들어 설명해주세요.'
original = {'text': '정수장의 수질계측기와 조류 관찰 수조를 점검합니다.', 'citations': ['D1']}
for mode in ('accepted', 'invalid_quantity', 'review_rejected'):
    reviews = []
    def writer(system, text, schema, tokens):
        data = json.loads(text)
        if schema == REVIEW_SCHEMA:
            reviews.append(data)
            issues = [{'claim':original['text'], 'reason':'원문 의미 검증 실패'}] if mode == 'review_rejected' else []
            return {'supported':not issues, 'issues':issues}, {}
        allowed = schema['properties']['paragraphs']['items']['properties']['citations']['items']['enum']
        assert {'R1','O1'} <= set(allowed)
        assert any(f['text'].endswith('[O1]') and '33,499 cells/mL' in f['text'] for f in data['facts'])
        paragraphs = [deepcopy(original)]
        if mode == 'invalid_quantity':
            paragraphs.append({'text':'칠서의 관측값은 99,999 cells/mL입니다.', 'citations':['O1']})
        return {'paragraphs':paragraphs}, {}
    with patch('rag_index.embed', side_effect=OSError('offline test')):
        record = Assistant(classifier=None, selector=None, answer_writer=writer).ask(question).data['record']
    generation = record['answer_generation']
    first = generation['attempts'][0]
    if mode == 'invalid_quantity':
        assert not reviews and generation['status'] != 'generated'
        assert 'UNSUPPORTED_NUMBER' in first['errors'] and 'appended_tool_paragraphs' not in first
        continue
    assert reviews and reviews[0]['claims'][0] == {'text':original['text'], 'source_ids':['D1']}
    assert first['raw_candidate'] == {'paragraphs':[original]}
    added = {p['citations'][0]: p['text'] for p in first['appended_tool_paragraphs']}
    assert added['R1'] == record['evidence']['rule']['reason'] + ' [R1]'
    assert added['O1'] == '낙동강 칠서의 2023-06-12 유해남조류 세포수 관측값은 33,499 cells/mL입니다. [O1]'
    assert all(added[key] in reviews[0]['sources'][key] for key in added)
    assert (generation['status'] == 'generated') == (mode == 'accepted')
    if mode == 'accepted':
        assert validate_published(record)['passed']
        with patch.dict(os.environ, {'ACCELERATOR':'nvidia','ALGENT_INTERFACE':'cli'}):
            assert validate_published(record)['passed']
            record['answer_generation'].pop('include_mixed_tool_facts')
            assert validate_published(record)['passed']
        record['evidence']['observations'][0]['value'] += 1
        assert not validate_published(record)['passed']
    else:
        assert any(e.startswith('SEMANTIC_REVIEW') for e in first['errors'])
ctx = generation['context']
assert missing_tool_paragraphs([],ctx,['OUTPUT_SCHEMA: invalid']) == []
for accelerator, interface in [('nvidia','web'), ('cpu','cli')]:
    with patch.dict(os.environ, {'ACCELERATOR':accelerator,'ALGENT_INTERFACE':interface}):
        pristine = dict(record)
        pristine.pop('answer_generation')
        ctx = make_context(pristine, sections(pristine['request'], pristine, use_generated=False))
        assert not any(f.get('verbatim_tool_fact') for f in ctx['facts'])
historical = dict(record, answer_generation={})
ctx = make_context(historical, sections(historical['request'], historical, use_generated=False))
assert not any(f.get('verbatim_tool_fact') for f in ctx['facts'])
absence = deepcopy(record['evidence'])
absence['observations'][0]['status'] = 'empty'
absence['rule']['reason'] = None
assert not mixed_source_facts(record['request'],absence)
"""
        with tempfile.TemporaryDirectory() as logs:
            env = {**os.environ, "PYTHONPATH":str(ENGINE), "ALGENT_INTERFACE":"web", "ACCELERATOR":"cpu",
                   "AGENT_LOG_DIR":logs, "ALGAE_RESOURCE_ROOT":str(ROOT / "resources")}
            subprocess.run([sys.executable, "-c", code], env=env, check=True)

    def test_configurable_slow_cpu_call_and_invalid_context(self):
        env = {**os.environ, "PYTHONPATH": str(ENGINE), "ALGENT_NUM_CTX":"16384",
               "ALGENT_LLM_CALL_TIMEOUT_SECONDS":"300", "ALGENT_QUERY_TIMEOUT_SECONDS":"450"}
        actual = subprocess.check_output([sys.executable, "-c",
            "import config; print(config.LLM_OPTIONS['num_ctx'],config.LLM_CALL_TIMEOUT_SECONDS,config.QUERY_TIMEOUT_SECONDS)"],
            env=env, text=True)
        self.assertEqual(actual.strip(), "16384 300 450")
        invalid = subprocess.run([sys.executable, "-c", "import config"],
            env={**env, "ALGENT_NUM_CTX": "24576"}, capture_output=True, text=True)
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("16384 or 32768", invalid.stderr)

    def test_thread_override_only_applies_to_cpu(self):
        for accelerator, threads, expected in (("cpu", "6", "6"), ("cpu", "auto", "None"), ("nvidia", "6", "None")):
            env = {**os.environ, "PYTHONPATH": str(ENGINE), "ACCELERATOR": accelerator, "ALGENT_CPU_THREADS": threads}
            actual = subprocess.check_output([sys.executable, "-c", "import config; print(config.LLM_OPTIONS.get('num_thread'))"],
                                             env=env, text=True)
            self.assertEqual(actual.strip(), expected)
        invalid = subprocess.run([sys.executable, "-c", "import config"], env={**env, "ACCELERATOR":"cpu", "ALGENT_CPU_THREADS":"1025"},
                                 capture_output=True, text=True)
        self.assertNotEqual(invalid.returncode, 0)

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ("numpy", "pandas")), "requires embedding dependencies")
    def test_embed_honors_cpu_threads_and_preserves_normalization(self):
        code = """
import io, json
from unittest.mock import patch
from rag_index import embed
with patch('urllib.request.urlopen', return_value=io.BytesIO(b'{"embeddings":[[3,4]]}')) as send:
    vector = embed(['algae'])[0]
print(json.dumps([json.loads(send.call_args.args[0].data), vector.tolist()]))
"""
        env = {**os.environ, "PYTHONPATH": str(ENGINE), "ACCELERATOR":"cpu", "ALGENT_CPU_THREADS":"6"}
        body, vector = json.loads(subprocess.check_output([sys.executable, "-c", code], env=env, text=True))
        self.assertEqual(body, {"model":"bge-m3", "input":["algae"], "options":{"num_thread":6}})
        self.assertAlmostEqual(vector[0], 0.6, places=6)
        self.assertAlmostEqual(vector[1], 0.8, places=6)

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ("torch", "pandas", "jsonschema", "pykalman", "sklearn")) and
                         (ROOT / "resources/DATA").is_dir(), "requires the release's full V4 environment")
    def test_web_question_keeps_evidence_after_one_ollama_timeout(self):
        # A fresh interpreter also checks the actual worker-style import mode.
        snippet = """
import json
from unittest.mock import patch
from assistant import Assistant
steps = []
with patch('urllib.request.urlopen', side_effect=TimeoutError('slow')) as transport:
    bot = Assistant(classifier=None)
    try:
        bot.ask('already expired', deadline=0.)
    except TimeoutError as exc:
        assert exc.kind == 'llm_timeout'
    else:
        raise AssertionError('expired deadline accepted')
    assert bot.turn == 0 and transport.call_count == 0
    response = bot.ask('칠서 2023-06-12 유해남조류 세포수', progress=steps.append)
record = response.data['record']
print(json.dumps([transport.call_count, record['answer_generation']['status'],
    record['answer_generation']['reason'], response.screen_text, bot.evidence_text(), steps], ensure_ascii=False))
"""
        with tempfile.TemporaryDirectory() as logs:
            env = {**os.environ, "PYTHONPATH":str(ENGINE), "ALGENT_INTERFACE":"web",
                   "AGENT_LOG_DIR":logs, "ALGAE_RESOURCE_ROOT":str(ROOT / "resources")}
            result = subprocess.check_output([sys.executable, "-c", snippet], env=env, text=True)
        calls, status, reason, answer, evidence, stages = json.loads(result)
        self.assertEqual((calls, status, reason), (1, "verified_structured", "llm_timeout"))
        self.assertIn("33,499 cells/mL", answer)  # The looked-up value still reaches the person.
        self.assertNotIn("/debug", answer)
        self.assertNotIn("/근거", answer)
        self.assertNotIn("[전체 검증 답변]", evidence)
        self.assertIn("[전체 답변]", evidence)
        self.assertIn("관측 자료를 조회하고 있습니다", stages)
        self.assertIn("요청 작업: observation", stages)

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ("torch", "pandas", "jsonschema", "pykalman", "sklearn")) and
                         (ROOT / "resources/DATA").is_dir(), "requires the release's full V4 environment")
    def test_alert_decision_finds_the_shipped_manual(self):
        # The engine withholds the decision when the manual file is missing or different.
        snippet = """
import json
from unittest.mock import patch
from assistant import Assistant
with patch('urllib.request.urlopen', side_effect=TimeoutError('slow')):
    answer = Assistant(classifier=None).ask('강동대교에 발령 중인 조류경보가 없고 유해남조류 세포수가 2회 연속 '
        '2,600 cells/mL와 3,100 cells/mL로 측정됐다면, 필요한 대응 조치는 무엇인가?')
print(json.dumps(answer.screen_text, ensure_ascii=False))
"""
        with tempfile.TemporaryDirectory() as logs:
            env = {**os.environ, "PYTHONPATH":str(ENGINE), "ALGENT_INTERFACE":"web",
                   "AGENT_LOG_DIR":logs, "ALGAE_RESOURCE_ROOT":str(ROOT / "resources")}
            answer = json.loads(subprocess.check_output([sys.executable, "-c", snippet], env=env, text=True))
        self.assertNotIn("판정을 보류", answer)
        self.assertIn("관심 신규 발령의 수치 요건을 충족합니다", answer)


if __name__ == "__main__":
    unittest.main()
