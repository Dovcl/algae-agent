import json
import unittest
from unittest.mock import patch
from copy import deepcopy
from llm_client import chat,structured_once,IncompleteOutput
from grounded_response import SCHEMA,REVIEW_SCHEMA,validate_published
from answer_availability import recover_paragraphs,available_publication
from test_grounded_response import fixture_context,candidate
import test_grounded_response as existing


class AvailabilityTests(unittest.TestCase):
    def test_duplicate_citations_are_repaired_without_fact_change(self):
        v=candidate();v['paragraphs'][0]['citations']=['O1','O1']
        with patch('llm_client.chat',return_value={'message':{'content':json.dumps(v)}}):
            result,meta=structured_once('s','q',SCHEMA)
        self.assertEqual(result,candidate());self.assertTrue(meta['format_repairs'])

    def test_stream_retains_prefix_and_is_bounded(self):
        prefix=json.dumps(candidate(),ensure_ascii=False)[:-2]
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def readline(self):
                if hasattr(self,'sent'):raise TimeoutError('slow')
                self.sent=True
                return json.dumps({'message':{'content':prefix},'done':False}).encode()+b'\n'
        with patch('llm_client.urllib.request.urlopen',return_value=Response()) as call:
            result=chat([{'role':'user','content':'q'}],SCHEMA,timeout=1)
        self.assertTrue(result['incomplete']);self.assertEqual(result['message']['content'],prefix)
        self.assertTrue(json.loads(call.call_args.args[0].data)['stream'])
        self.assertEqual(recover_paragraphs(prefix),candidate())

    def test_complete_stream_keeps_text_and_usage(self):
        raw=json.dumps(candidate());events=iter([
            {'message':{'content':raw[:10]},'done':False},
            {'message':{'content':raw[10:]},'done':True,'eval_count':12}])
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def readline(self):return json.dumps(next(events)).encode()+b'\n'
        with patch('llm_client.urllib.request.urlopen',return_value=Response()):result=chat([],SCHEMA)
        self.assertEqual(result['message']['content'],raw);self.assertEqual(result['eval_count'],12)

    def test_partial_text_never_completes_an_unfinished_sentence(self):
        raw='{"paragraphs":[{"text":"모니터링을 강화합니다. 그리고 추가로 검'
        self.assertEqual(recover_paragraphs(raw)['paragraphs'][0]['text'],'모니터링을 강화합니다.')

    def test_good_earlier_draft_survives_bad_repair(self):
        good=candidate();bad=deepcopy(good);bad['paragraphs'][0]['text']='9999 cells/mL입니다.'
        p=available_publication(fixture_context(),[{'candidate':good,'errors':['SEMANTIC_REVIEW']},{'candidate':bad,'errors':['UNSUPPORTED_NUMBER']}])
        self.assertEqual(p['selected_attempt'],1);self.assertEqual(p['status'],'unverified')
        self.assertIn('미검증 초안',p['text']);self.assertNotIn('9999',p['text'])


class AvailabilityPipelineTests(unittest.TestCase):
    setUp=existing.GroundedPipelineTests.setUp
    tearDown=existing.GroundedPipelineTests.tearDown
    writer=existing.GroundedPipelineTests.writer
    ask=existing.GroundedPipelineTests.ask
    def test_timeout_after_complete_paragraph_publishes_partial(self):
        def interrupted(system,text,schema,tokens):
            value,_=self.writer(system,text,schema,tokens)
            raise IncompleteOutput('timed out',json.dumps(value,ensure_ascii=False)[:-2],{})
        a=self.ask(interrupted);r=a.data['record']
        self.assertEqual(r['answer_generation']['status'],'partial_response')
        self.assertIn('부분 응답',a.screen_text);self.assertIn('33,499',a.screen_text)
        self.assertFalse(r['final_validation']['grounded_generation']['passed'])
        self.assertTrue(validate_published(r)['passed'])
        r['final_validation']['grounded_generation']['passed']=True
        self.assertIn('UNVERIFIED_ANSWER_MARKED_PASSED',validate_published(r)['issues'])

    def test_review_transport_failure_keeps_draft(self):
        def writer(system,text,schema,tokens):
            if schema==REVIEW_SCHEMA:raise TimeoutError('review slow')
            return self.writer(system,text,schema,tokens)
        a=self.ask(writer)
        self.assertEqual(a.data['record']['answer_generation']['status'],'unverified')
        self.assertIn('미검증 초안',a.screen_text)
        self.assertIn('등록 관측자료',a.screen_text)
