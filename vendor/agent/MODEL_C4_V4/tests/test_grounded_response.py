import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import config
from assistant import Assistant
from grounded_response import (SCHEMA, REVIEW_SCHEMA, check_and_render, make_context,
                               validate_published, filter_unsupported_extras, FAILURE_NOTICE, make_review_input)


def fixture_context():
    return {'question':'관측값과 조치를 알려줘','tasks':['observation','management'],
            'facts':[{'id':'F001','text':'칠서의 2023-06-12 관측값은 33,499 cells/mL입니다. [O1]', 'source_ids':['O1']}],
            'documents':[{'id':'D1','text':'상수원 구간에서 연속 2회 기준 초과 시 적용한다. 취수장에서는 모니터링을 강화한다.'}],
            'criteria':[],'limitations':[],'task_status':{'observation':'complete'}}


def candidate():
    return {'paragraphs':[{'text':'칠서에서 2023년 6월 12일 관측된 값은 33,499 cells/mL입니다.','citations':['O1']}]}


class GroundedValidationTests(unittest.TestCase):
    def test_numbered_actions_keep_line_boundaries_and_reject_invented_values(self):
        context=fixture_context();context['required_results']=[]
        value={'paragraphs':[{'text':'대응 조치:\n1. 모니터링을 강화합니다.\n2. 적용 조건을 확인합니다.\n3. 담당자에게 알립니다.\n4. 자료를 기록합니다.\n5. 후속 확인을 합니다.','citations':['D1']}]}
        filtered,_=filter_unsupported_extras(value,context)
        self.assertEqual(filtered,value)
        self.assertFalse(check_and_render(filtered,context)[1])
        value['paragraphs'][0]['text']+='\n6. 농도는 987 cells/mL입니다.'
        filtered,_=filter_unsupported_extras(value,context)
        details=[];errors=check_and_render(filtered,context,details)[1]
        self.assertIn('UNSUPPORTED_NUMBER',errors)
        self.assertTrue(any('987' in d.get('unsupported_literals',[]) for d in details))
        self.assertTrue(all(d['paragraph']==1 and d['citations']==['D1'] for d in details))

    def test_forecast_horizon_is_bound_to_its_own_tool_result(self):
        context=fixture_context();context['tasks']=['forecast'];context['facts']=[{'text':'예측값은 42 cells/mL입니다. [F1]','source_ids':['F1']}]
        context['tool_results']={'forecasts':[{'source_id':'F1','horizon_days':7,'asof':'2024-05-06','target_date':'2024-05-13'}]}
        value={'paragraphs':[{'text':'2024년 5월 6일 기준 7일 후 예측값은 42 cells/mL입니다.','citations':['F1']}]}
        self.assertFalse(check_and_render(value,context)[1])
        value['paragraphs'][0]['text']=value['paragraphs'][0]['text'].replace('7일 후','8일 후')
        details=[];self.assertIn('UNSUPPORTED_NUMBER',check_and_render(value,context,details)[1])
        self.assertIn('8',next(d for d in details if d['code']=='UNSUPPORTED_NUMBER')['unsupported_literals'])

    def test_verified_rule_reference_reaches_both_checks_without_cross_source_leak(self):
        context=fixture_context();context['required_results']=[]
        context['facts']=[{'text':'조건부 판단입니다. [R1]','source_ids':['R1']}]
        context['tool_results']={'management_rule':{'id':'R1','reference':{'text':'농도 456 cells/mL 이상에서 적용한다.'}}}
        value={'paragraphs':[{'text':'농도 456 cells/mL 이상 조건입니다.','citations':['R1']}]}
        self.assertFalse(check_and_render(value,context)[1])
        self.assertIn('456 cells/mL',make_review_input(context,value)['sources']['R1'])
        value['paragraphs'][0]['citations']=['D1']
        self.assertIn('UNSUPPORTED_NUMBER',check_and_render(value,context)[1])
        value['paragraphs'][0]['citations']=['R1'];value['paragraphs'][0]['text']='농도 457 cells/mL 이상 조건입니다.'
        self.assertIn('UNSUPPORTED_NUMBER',check_and_render(value,context)[1])

    def test_final_answer_client_does_not_repeat_json_failures(self):
        from llm_client import structured_once,structured
        invalid={'message':{'content':'not JSON'}}
        valid={'message':{'content':'{"supported":true,"issues":[]}'}}
        with patch('llm_client.chat',side_effect=[invalid,valid]) as call:
            with self.assertRaises(ValueError):structured_once('system','question',REVIEW_SCHEMA)
            self.assertEqual(call.call_count,1)
        with patch('llm_client.chat',side_effect=[invalid,valid]) as call:
            value,_=structured('system','question',REVIEW_SCHEMA)
            self.assertTrue(value['supported']);self.assertEqual(call.call_count,2)

    def test_supported_natural_prose_and_date_format(self):
        text,errors,_=check_and_render(candidate(),fixture_context())
        self.assertFalse(errors);self.assertIn('33,499 cells/mL',text);self.assertEqual(text.count('[O1]'),1)

    def test_changed_value_date_and_unit_are_rejected(self):
        for before,after in [('33,499','9999'),('2023년','2024년'),('cells/mL','cells/L')]:
            value=candidate();value['paragraphs'][0]['text']=value['paragraphs'][0]['text'].replace(before,after)
            self.assertTrue(check_and_render(value,fixture_context())[1])

    def test_unknown_citation_is_rejected(self):
        value=candidate();value['paragraphs'][0]['citations']=['D99']
        self.assertIn('UNKNOWN_CITATION',check_and_render(value,fixture_context())[1])

    def test_result_must_be_present_and_cited(self):
        value={'paragraphs':[{'text':'관측값을 확인했습니다.','citations':['O1']}]}
        self.assertTrue(any(e.startswith('REQUIRED_RESULT_MISSING') for e in check_and_render(value,fixture_context())[1]))

    def test_document_number_requires_its_own_citation(self):
        value=candidate();value['paragraphs'].append({'text':'상수원 구간에서 연속 2회 기준을 초과해야 적용합니다.','citations':['D1']})
        self.assertFalse(check_and_render(value,fixture_context())[1])
        value['paragraphs'][-1]['citations']=['O1']
        self.assertIn('UNSUPPORTED_NUMBER',check_and_render(value,fixture_context())[1])

    def test_placeholder_or_incomplete_output_is_rejected(self):
        for prose in ['칠서의 값은','칠서의 값은 〇〇 cells/mL입니다.']:
            value=candidate();value['paragraphs'].append({'text':prose,'citations':['O1']})
            self.assertTrue(check_and_render(value,fixture_context())[1])

    def test_forecast_internal_terminology_is_not_published(self):
        value=candidate();value['paragraphs'][0]['text']+=' 중앙값입니다.'
        self.assertIn('INTERNAL_FORECAST_TERMINOLOGY',check_and_render(value,fixture_context())[1])

    def test_collection_method_cannot_be_invented(self):
        value=candidate();value['paragraphs'][0]['text']+=' 실시간 모니터링 결과입니다.'
        self.assertIn('UNSUPPORTED_COLLECTION_METHOD',check_and_render(value,fixture_context())[1])

    def test_correct_numbers_with_reversed_change_direction_are_rejected(self):
        context=fixture_context()
        context['facts']=[{'text':'예측값 차이는 7 cells/mL (5.8%)입니다. [C1]','source_ids':['C1']}]
        context['tool_results']={'comparisons':[{'source_id':'C1','delta':'7','percent':'5.8','direction':'increase'}]}
        for direction,passes in [('증가',True),('감소',False)]:
            value={'paragraphs':[{'text':f'예측값은 7 cells/mL {direction}하며, 5.8%의 {direction}입니다.','citations':['C1']}]}
            errors=check_and_render(value,context)[1]
            self.assertEqual(not errors,passes)

    def test_extra_assumption_can_be_removed_without_rewriting_result(self):
        context=fixture_context();context['tasks']=['forecast']
        value=candidate();original=value['paragraphs'][0]['text']
        value['paragraphs'][0]['text']+=' 환경이 변하지 않는다는 가정입니다.'
        filtered,edits=filter_unsupported_extras(value,context)
        self.assertEqual(filtered['paragraphs'][0]['text'],original)
        self.assertEqual(len(edits),1)
        self.assertFalse(check_and_render(filtered,context)[1])

    def test_filter_cannot_hide_a_missing_primary_result(self):
        context=fixture_context();context['tasks']=['forecast']
        value=candidate();value['paragraphs'][0]['text']=value['paragraphs'][0]['text'].rstrip('.')+' 환경이 변하지 않는다는 가정입니다.'
        filtered,_=filter_unsupported_extras(value,context)
        self.assertTrue(check_and_render(filtered,context)[1])


class GroundedPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.log_patch=patch.object(config,'LOG_DIR',Path(self.temp.name));self.log_patch.start()
        self.calls=[]

    def tearDown(self):
        self.log_patch.stop();self.temp.cleanup()

    def writer(self,system,text,schema,tokens):
        data=json.loads(text);self.calls.append((schema,data))
        if schema==REVIEW_SCHEMA:
            return {'supported':True,'issues':[]},{'tokens':{'prompt':1,'output':1}}
        return {'paragraphs':[{'text':'등록 관측자료에서 확인한 결과입니다. '+f['text'],
                               'citations':f['source_ids']} for f in data['facts']]},{'tokens':{'prompt':1,'output':1}}

    def ask(self,writer=None):
        return Assistant(classifier=None,selector=None,answer_writer=writer or self.writer).ask('칠서 2023-06-12 조류 농도')

    def test_generated_answer_is_the_actual_screen_and_api_answer(self):
        a=self.ask();rec=a.data['record']
        self.assertEqual(rec['answer_method'],'exaone_grounded_generation')
        for text in (a.text,a.screen_text):
            self.assertIn('등록 관측자료에서 확인한 결과입니다.',text)
            self.assertIn('33,499',text)
            self.assertNotIn('{{F',text)
        self.assertIn('조류경보지점',a.screen_text)
        self.assertEqual(len(self.calls),2)
        self.assertTrue(validate_published(rec)['passed'])

    def test_generation_does_not_change_request_plan_or_evidence(self):
        generated=self.ask().data['record']
        offline=Assistant(classifier=None,selector=None).ask('칠서 2023-06-12 조류 농도').data['record']
        self.assertEqual(generated['evidence'],offline['evidence'])
        self.assertEqual(generated['plan']['route_key'],offline['plan']['route_key'])
        self.assertEqual([n['operation'] for n in generated['plan']['nodes']],
                         [n['operation'] for n in offline['plan']['nodes']])

    def test_bad_numeric_draft_shows_verified_evidence_instead(self):
        def bad(*args):
            return {'paragraphs':[{'text':'9999 cells/mL입니다.','citations':['O1']}]},{}
        a=self.ask(bad);rec=a.data['record']
        self.assertEqual(rec['answer_method'],'evidence_direct_display')
        self.assertEqual(rec['status'],'partial')
        self.assertIn('33,499',a.screen_text)
        self.assertIn('확보한 근거 직접 표시',a.screen_text)
        self.assertNotIn('9999',a.screen_text)
        self.assertFalse(rec['final_validation']['grounded_generation']['passed'])
        self.assertTrue(validate_published(rec)['passed'])
        from excel_log import row_values
        self.assertIn('미검증',row_values('조회',a,'strict')['자동 검사'])

    def test_semantic_failure_publishes_labeled_draft(self):
        def ungrounded(system,text,schema,tokens):
            if schema==REVIEW_SCHEMA:return {'supported':False,'issues':[{'claim':'등록 관측자료에서 확인한 결과입니다.','reason':'시험용: 근거 불충분'}]},{}
            return self.writer(system,text,schema,tokens)
        a=self.ask(ungrounded)
        self.assertEqual(a.data['record']['answer_generation']['status'],'unverified')

    def test_invalid_reviewer_claim_does_not_rewrite_a_correct_answer(self):
        writes=[];reviews=[]
        def invalid_review(system,text,schema,tokens):
            if schema==REVIEW_SCHEMA:
                reviews.append(text)
                return {'supported':False,'issues':[{'claim':'답변에 없는 문장을 만들어 지적합니다.','reason':'검토 오류'}]},{}
            writes.append(text)
            return self.writer(system,text,schema,tokens)
        a=self.ask(invalid_review)
        self.assertEqual(len(writes),1)
        self.assertEqual(len(reviews),1)
        self.assertEqual(a.data['record']['answer_generation']['status'],'unverified')
        self.assertTrue(any(x.startswith('INVALID_SEMANTIC_REVIEW') for x in a.data['record']['answer_generation']['attempts'][0]['errors']))

    def test_shared_sources_preserve_claim_scope_without_duplicate_text(self):
        context=fixture_context();context['tool_results']={'forecasts':[]}
        context['source_parents']={'C1':['O1']}
        context['facts'].append({'text':'증감 결과 [C1]','source_ids':['C1']})
        context['documents'].append({'id':'D2','text':'인용하지 않은 별도 문서'})
        value={'paragraphs':[{'text':'문서 조치 안내','citations':['D1','C1']},
                             {'text':'같은 문서의 다른 조치','citations':['D1']}]}
        payload=make_review_input(context,value)
        self.assertEqual(set(payload['sources']),{'D1','C1','O1'})
        self.assertEqual(payload['source_parents'],{'C1':['O1']})
        self.assertEqual(payload['claims'][1]['source_ids'],['D1'])
        encoded=json.dumps(payload,ensure_ascii=False)
        self.assertEqual(encoded.count(context['documents'][0]['text']),1)
        self.assertNotIn('인용하지 않은 별도 문서',encoded)
        self.assertNotIn('33,499',payload['sources']['C1'])
        self.assertIn('33,499',payload['sources']['O1'])

    def test_rejected_answer_is_rewritten_after_confirmed_review(self):
        writes=[];reviews=[]
        def repair(system,text,schema,tokens):
            if schema==REVIEW_SCHEMA:
                reviews.append(text)
                if len(writes)==1:
                    return {'supported':False,'issues':[{'claim':'등록 관측자료에서 확인한 결과입니다.','reason':'시험용 근거 위반'}]},{}
                return {'supported':True,'issues':[]},{}
            writes.append(json.loads(text))
            return self.writer(system,text,schema,tokens)
        a=self.ask(repair)
        self.assertEqual(len(writes),2)
        self.assertEqual(len(reviews),2)
        self.assertIn('시험용 근거 위반',writes[1]['validation_feedback'])
        self.assertEqual(a.data['record']['answer_generation']['status'],'generated')

    def test_numeric_failure_is_repaired_before_review(self):
        writes=[]
        def repair(system,text,schema,tokens):
            if schema!=REVIEW_SCHEMA:
                writes.append(text)
                if len(writes)==1:return {'paragraphs':[{'text':'9999 cells/mL입니다.','citations':['O1']}]},{}
            return self.writer(system,text,schema,tokens)
        a=self.ask(repair)
        self.assertEqual(len(writes),2)
        self.assertNotIn('9999',a.screen_text)
        self.assertIn('33,499',a.screen_text)
        self.assertEqual(a.data['record']['answer_generation']['status'],'generated')

    def test_evidence_display_is_labeled_and_tampering_is_detected(self):
        def bad(*args):raise TimeoutError('offline')
        a=self.ask(bad);rec=a.data['record']
        self.assertTrue(validate_published(rec)['passed'])
        self.assertIn('확보한 근거 직접 표시',a.screen_text)
        rec['display_text']=rec['template_answer']['display_text']
        self.assertIn('PUBLISHED_TEXT_MISMATCH',validate_published(rec)['issues'])
        from presentation import build
        with self.assertRaises(ValueError):build(a)

    def test_transport_failure_is_bounded(self):
        with patch('builtins.open', wraps=open):
            def unavailable(*args):raise TimeoutError('offline')
            a=self.ask(unavailable)
        self.assertEqual(len(a.data['record']['answer_generation']['attempts']),1)
        self.assertIn('확보한 근거 직접 표시',a.screen_text)

    def test_tampered_generated_text_is_detected_before_screen_display(self):
        a=self.ask();rec=a.data['record'];rec['grounded_answer']+=' 안전합니다.'
        self.assertIn('GENERATED_TEXT_CHANGED',validate_published(rec)['issues'])
        from presentation import build
        with self.assertRaises(ValueError):build(a)

    def test_evaluation_ground_truth_never_enters_generation_context(self):
        a=self.ask();rec=a.data['record'];rec['ground_truth']={'cells_per_mL':987654321}
        from presentation import sections
        context=make_context(rec,sections(rec['request'],rec,use_generated=False))
        self.assertNotIn('987654321',json.dumps(context))
        self.assertNotIn('ground_truth',json.dumps(context))

    def test_clarification_and_unavailable_requests_do_not_generate(self):
        bot=Assistant(classifier=None,selector=None,answer_writer=self.writer)
        bot.ask('칠서 다음주 예측')
        self.assertEqual(self.calls,[])
        bot.reset();a=bot.ask('칠서 2099-06-12 조류 농도')
        self.assertEqual(self.calls,[])

    def test_context_limit_returns_failure_without_template(self):
        with patch.object(config,'ANSWER_CONTEXT_MAX_CHARS',1):a=self.ask()
        self.assertEqual(a.data['record']['answer_generation']['reason'],'CONTEXT_LIMIT')
        self.assertEqual(self.calls,[])


if __name__=='__main__':unittest.main()
