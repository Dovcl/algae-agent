import json
from pathlib import Path
from datetime import date
from copy import deepcopy
import tempfile
import unittest
from unittest.mock import patch,Mock
import pandas as pd
import config
from assistant import Assistant
from question_understanding import Understanding,parse_changes
from conversation_state import ConversationState
from request_types import new_request,validate_contract
from query_router import build_plan,validate_plan
from execution import Executor
import data_services as ds
from answer_generation import generate

class RuntimeTests(unittest.TestCase):
    def parse(self,text,state=None):
        return Understanding(clock=lambda:date(2026,10,27)).parse(text,state or ConversationState())

    def test_explicit_date_anchors_following_week_in_any_context(self):
        question='다음주 예측을 할래. 칠서 지점의 2021년 3월 1일에서 그 다음주 예측해줘'
        for prior in [None,'알 수 없는 말','칠서 2023-06-12 다음주 예측']:
            state=ConversationState()
            if prior:
                old=self.parse(prior,state);state.remember(old,{} if old['status']=='ready' else None)
            r=self.parse(question,state)
            self.assertEqual((r['intent'],r['status'],r['site']),('forecast','ready','CS'))
            self.assertEqual((r['time']['asof'],r['time']['requested_target_date']),('2021-03-01','2021-03-08'))
            self.assertNotIn('AMBIGUOUS_TIME',[i['code'] for i in r['issues']])

    def test_date_restatement_keeps_task_after_execution_failure(self):
        s=ConversationState();r=self.parse('칠서 2021-03-01 다음주 예측',s);s.remember(r,{'status':'unavailable'})
        for text in ['2021년 3월 1일 이라니까','2021년 3월 1일이라고','2021-03-01 기준으로']:
            r=self.parse(text,s)
            self.assertEqual((r['intent'],r['status'],r['site'],r['time']['asof']),('forecast','ready','CS','2021-03-01'))

    def test_bare_following_week_still_needs_anchor(self):
        s=ConversationState();s.remember(self.parse('칠서 2023-06-12 다음주 예측'),{})
        r=self.parse('그 다음주는?',s)
        self.assertEqual(r['status'],'clarify')
        self.assertIn('AMBIGUOUS_TIME',[i['code'] for i in r['issues']])
        r=self.parse('칠서 2023-02-30에서 그 다음주 예측',s)
        self.assertIn('INVALID_DATE',[i['code'] for i in r['issues']])
        self.assertNotIn('AMBIGUOUS_TIME',[i['code'] for i in r['issues']])

    def test_training_period_rejection_reports_understood_dates(self):
        r=self.parse('칠서 2021-03-01에서 그 다음주 예측')
        with patch('data_services._model',side_effect=AssertionError('loaded training-period model')):
            with self.assertRaises(ds.ServiceError) as error:ds.forecast_preflight(r)
        self.assertEqual(error.exception.code,'BEFORE_TRAIN_END')
        for value in ['2021-03-01','2021-03-08','2021-12-31','실행 정책','2022-01-03']:
            self.assertIn(value,str(error.exception))

    def test_smalltalk_does_not_replace_pending_request(self):
        bot=Assistant(classifier=None,selector=None)
        bot.ask('칠서 다음주 예측')
        pending=deepcopy(bot.state.pending_request)
        answer=bot.ask('뭐해')
        self.assertEqual(answer.intent,'control');self.assertIn('기다리고',answer.text)
        self.assertEqual(bot.state.pending_request,pending)

    def test_duration_numbers_are_not_change_values(self):
        for phrase in ['TP가 2주동안 10% 증가했으면','TP가 2주 동안 10 % 증가했으면',
                       'TP가 두 주 동안 10퍼센트 증가했으면','2주동안 TP가 10% 증가했으면',
                       'TP가 10% 증가했으면 2주 입력 모두',
                       'TP가 2023-06-12 기준 최근 2주 10% 증가했으면']:
            with self.subTest(phrase=phrase):
                c=parse_changes(phrase)
                self.assertEqual(len(c),1);self.assertEqual(c[0]['value'],1.1)
                self.assertEqual(c[0]['period'],'historical_window')
        for phrase,value,op in [('TN이 2주동안 10% 감소하면',.9,'mul'),
                                ('수온이 2주동안 3℃ 높다면',3,'add'),
                                ('TP가 2주동안 0.1 mg/L 증가했다면',.1,'add'),
                                ('수온이 2주동안 25℃였다면',25,'set'),
                                ('TP가 2주동안 기존의 10%로 감소했다면',.1,'mul')]:
            c=parse_changes(phrase)[0]
            self.assertEqual((c['value'],c['operation']),(value,op),phrase)

    def test_ambiguous_quantity_does_not_silently_pick_one(self):
        r=self.parse('칠서 2023-06-12 TP가 최근 2주 10% 또는 20% 증가하면 다음주 농도')
        self.assertEqual(r['status'],'clarify')
        self.assertIn('CONFLICTING_VALUES',[x['code'] for x in r['issues']])
        r=self.parse('칠서 2023-06-12 TP가 앞으로 2주동안 10% 증가하면 예측은?')
        self.assertNotEqual(r['status'],'ready')

    def test_reported_tp_question_is_ten_percent_for_two_inputs(self):
        s=ConversationState();r=self.parse('칠서 다음주 농도 예측해줘',s);s.remember(r)
        r=self.parse('2023-06-12',s);s.remember(r,{})
        r=self.parse('그럼 이 기간에 tp가 2주동안 10% 증가했으면 예측은 어떻게 돼?',s)
        self.assertEqual((r['intent'],r['status'],r['site'],r['time']['asof']),('scenario','ready','CS','2023-06-12'))
        self.assertEqual(r['scenario_changes'][0]['value'],1.1)
        self.assertEqual(r['scenario_changes'][0]['period'],'historical_window')

    def test_applied_conditions_audit_matches_changed_cells(self):
        X=pd.DataFrame({'TP_CS':[.1,.2,.3],'TN_CS':[1.,2.,3.]},index=pd.date_range('2023-06-05',periods=3,freq='7D'))
        original=X.copy();changes=parse_changes('TP가 2주동안 10% 증가했으면')
        applied=ds.apply_scenario({'X':X},changes)
        audit=applied['applied_changes'][0]
        self.assertEqual(audit['dates'],['2023-06-05','2023-06-12'])
        self.assertEqual(audit['columns'],['TP_CS'])
        for v in audit['values']:
            self.assertAlmostEqual(v['after'],v['before']*1.1)
            self.assertEqual(v['after'],applied['X'].loc[v['date'],v['column']])
        pd.testing.assert_frame_equal(X,original)
        pd.testing.assert_series_equal(applied['X']['TN_CS'],X['TN_CS'])
        self.assertEqual(applied['X'].iloc[2]['TP_CS'],.3)

    def test_review_uses_record_and_never_reexecutes_or_rewrites_it(self):
        r=self.parse('칠서 2023-06-12 최근 2주 TP가 2% 증가하면 다음주 농도')
        forecast={'site':'CS','asof':'2023-06-12','target_date':'2023-06-19','scenario':r['scenario_changes'],
                  'encoder_weeks':[{'date':'2023-06-05'},{'date':'2023-06-12'}]}
        record={'request_id':r['request_id'],'evidence':{'scenario_forecast':forecast}}
        bot=Assistant(classifier=None,selector=None);bot.state.remember(r,record)
        old=deepcopy(bot.state.last_record)
        with patch('assistant.c4.execute',side_effect=AssertionError('condition review executed model')):
            response=bot.ask('TP 10% 증가한게 맞아? 조건을 포함해서 보여줘야지')
            self.assertEqual(response.intent,'control');self.assertIn('아닙니다',response.text)
            self.assertIn('2% 증가',response.text);self.assertNotIn('10% 증가',response.text)
            self.assertIn('2023-06-05',response.text)
            response=bot.ask('TP 2% 증가한 게 맞아?')
            self.assertIn('네,',response.text)
            response=bot.ask('조건을 포함해서 보여줘')
            self.assertIn('2% 증가',response.text)
            response=bot.ask('2주 입력 모두')
            self.assertEqual(response.intent,'control')
        self.assertEqual(bot.state.last_record,old)
        self.assertNotEqual(self.parse('조류경보 발령 조건을 보여줘')['intent'],'control')

    def test_failed_scenario_is_not_described_as_applied(self):
        from scenario_conditions import review_conditions
        text=review_conditions({'evidence':{}},parse_changes('TP 10% 증가 맞아?'))
        self.assertIn('확인할 수 없습니다',text);self.assertNotIn('네,',text)

    def test_scenario_answer_includes_executed_conditions(self):
        r=self.parse('칠서 2023-06-12 최근 2주 TP가 10% 증가하면 다음주 농도')
        f={'id':'F2','site':'CS','asof':'2023-06-12','target_date':'2023-06-19',
           'scenario':r['scenario_changes'],'encoder_weeks':[{'date':'2023-06-05'},{'date':'2023-06-12'}],
           'q_cells':{'q0.2':10,'q0.5':20,'q0.8':30}}
        # Display the executed artifact even when the caller's request differs.
        other=deepcopy(r);other['scenario_changes'][0]['value']=1.02
        execution={'packet':{'evidence':{'scenario_forecast':f},'failures':[]},'task_status':{'scenario':'complete'}}
        text=generate(other,execution)['display_text']
        self.assertIn('10% 증가',text);self.assertNotIn('2% 증가',text)
        self.assertIn('2023-06-05, 2023-06-12',text);self.assertIn('× 1.1',text)

    def test_design_51_understanding_cases(self):
        suite=json.loads((config.MODEL_DIR/'specs/question_understanding_cases.json').read_text())
        for case in suite['cases']:
            with self.subTest(case=case['id']):
                state=ConversationState();fixture=suite['state_fixtures'].get(case.get('state_fixture'),{})
                for key in ('pending_request','last_completed_request'):
                    old=fixture.get(key)
                    if old:
                        r=new_request('이전 사용자 요청');r.update({k:v for k,v in old.items() if k in r})
                        r.update(status='ready',tasks=old.get('tasks',[old['intent']]),target_variable='Cyanocell')
                        r['time'].update(asof=old.get('asof'),horizon_days=old.get('horizon_days'),requested_target_date=old.get('target_date'))
                        if r['supplied_values']:r['management'].update(scope='site_specific',concentration_source='user')
                        setattr(state,key,r)
                if fixture.get('validated_result_refs'):
                    old=state.last_completed_request
                    state.last_record={'request_id':old['request_id'],'site':old['site'],'evidence':{'forecast':{
                        'id':'F1','kind':'forecast','status':'ok','site':old['site'],'variable':'Cyanocell',
                        'asof':old['time']['asof'],'target_date':old['time']['requested_target_date']}}}
                got=self.parse(case['message'],state);expected=case['expected']
                validate_contract(got)
                for key in ('intent','tasks','status'):self.assertEqual(got[key],expected[key])
                for key,value in expected.get('fields',{}).items():
                    actual=got
                    for part in key.replace('_count','').split('.'):
                        actual=actual[int(part)] if isinstance(actual,list) else actual[part]
                    self.assertEqual(len(actual) if key.endswith('_count') else actual,value,key)
                self.assertTrue(set(expected.get('issue_codes',[]))<=set(x['code'] for x in got['issues']))
                validate_plan(build_plan(got))

    def test_all_eight_scenarios_extract_every_change(self):
        suite=json.loads((Path(__file__).resolve().parent/'fixtures/C4_V2_유형별질문_20261028.json').read_text())
        for q in suite['questions']:
            if q['mode']!='structured_scenario':continue
            with self.subTest(id=q['id']):
                r=self.parse(q['question']);self.assertEqual(r['status'],'ready')
                actual=[{'var':c['variable'],'op':c['operation'],'value':c['value']} for c in r['scenario_changes']]
                self.assertEqual(actual,q['changes'])

    def test_explicit_days_and_unsupported_horizon(self):
        self.assertEqual(self.parse('칠서 2023-06-12 7일 후 농도')['intent'],'forecast')
        self.assertEqual(self.parse('칠서 2023-06-12 3주 후 농도')['status'],'unsupported')

    def test_llm_cannot_add_ungrounded_auxiliary_tasks(self):
        fake=lambda *a:({'intent':'observation','tasks':['forecast','scenario'],'evidence':'수온'},{})
        r=Understanding(fake).parse('칠서 2023-06-12 수온은 몇 도인가요?',ConversationState())
        self.assertEqual(r['tasks'],['observation']);self.assertEqual(r['status'],'ready')

    def test_llm_malformed_json_retries_once(self):
        from llm_client import structured
        schema={'type':'object','properties':{'ok':{'type':'boolean'}},'required':['ok']}
        with patch('llm_client.chat',side_effect=[{'message':{'content':'{broken'}},{'message':{'content':'{"ok":true}'}}]) as call:
            value,meta=structured('system','question',schema)
        self.assertTrue(value['ok']);self.assertEqual(call.call_count,2)
        with patch('llm_client.chat',return_value={'message':{'content':'broken'}}) as call:
            with self.assertRaises(ValueError):structured('system','question',schema)
        self.assertEqual(call.call_count,2)

    def test_deadline_preserves_terminal_packet(self):
        r=self.parse('칠서 유해남조류 15000 cells/mL 조치')
        result=Executor(deadline_seconds=-1).run(build_plan(r),r)
        self.assertTrue(result['packet']['failures']);self.assertEqual(result['task_status']['management'],'unavailable')

    def test_conversation_split_site_date(self):
        state=ConversationState();r=self.parse('다음주 칠서 조류 농도',state);state.remember(r)
        self.assertEqual(state.pending_request['site'],'CS')
        r=self.parse('2023-11-1',state)
        self.assertEqual((r['site'],r['time']['asof'],r['intent'],r['status']),('CS','2023-11-01','forecast','ready'))

    def test_pending_unit_completion(self):
        state=ConversationState();state.remember(self.parse('칠서 유해남조류 15000인데 조치는?',state))
        r=self.parse('cells/mL',state)
        self.assertEqual(r['status'],'ready');self.assertEqual(r['supplied_values'][0]['value'],15000)
        self.assertEqual(r['management']['concentration_source'],'user')

    def test_pending_scenario_scope(self):
        state=ConversationState();state.remember(self.parse('칠서 2023-06-12 기준 수온이 2℃ 높다면 다음 주 농도는?',state))
        r=self.parse('최근 2주 전체',state)
        self.assertEqual(r['status'],'ready');self.assertEqual(r['scenario_changes'][0]['period'],'historical_window')

    def test_reported_dialogue_keeps_forecast_context_for_scenario(self):
        state=ConversationState()
        for message in ['지금 칠서 조류 농도','그럼 다음주 조류 농도','2023-06-08','2023-06-05']:
            r=self.parse(message,state);state.remember(r,{} if r['status']=='ready' else None)
        self.assertEqual((r['intent'],r['site'],r['time']['asof']),('forecast','CS','2023-06-05'))
        self.assertIsNone(r['time']['observation_date'])
        r=self.parse('그럼 tn이 10% 감소하면?',state);state.remember(r)
        self.assertEqual((r['intent'],r['site'],r['time']['asof'],r['status']),('scenario','CS','2023-06-05','clarify'))
        self.assertEqual([x['code'] for x in r['issues']],['MISSING_SCENARIO_SCOPE'])
        self.assertEqual(r['target_variable'],'Cyanocell')
        r=self.parse('모두 바꾸자',state)
        self.assertEqual(r['status'],'ready')
        self.assertEqual((r['scenario_changes'][0]['variable'],r['scenario_changes'][0]['value']),('TN',0.9))
        self.assertEqual(r['time']['requested_target_date'],'2023-06-12')
        self.assertEqual(build_plan(r)['decision'],'planned')

    def test_scope_reply_variants_and_date_correction(self):
        for reply in ['모두 바꾸자','2주 입력 모두','최근 두 주 전체','네 모두 적용해줘','전부 바꿔줘']:
            with self.subTest(reply=reply):
                state=ConversationState()
                for message in ['2023-06-08일 기준 tn이 10% 감소하면 다음주 조류 농도는?','칠서',reply]:
                    r=self.parse(message,state);state.remember(r,{} if r['status']=='ready' else None)
                self.assertEqual((r['intent'],r['status'],r['site'],r['time']['asof']),('scenario','ready','CS','2023-06-08'))
                with self.assertRaises(ds.ServiceError) as err:ds.forecast_preflight(r)
                self.assertEqual(err.exception.code,'DATE_ALIGNMENT')
                r=self.parse('2023-06-05',state)
                self.assertEqual(r['scenario_changes'][0]['period'],'historical_window')
                self.assertEqual((r['time']['asof'],r['time']['requested_target_date']),('2023-06-05','2023-06-12'))

    def test_scenario_without_repeated_site_inherits_forecast(self):
        state=ConversationState();state.remember(self.parse('칠서 2023-06-05 다음주 농도'),{})
        r=self.parse('2023-06-08일 기준 tn이 10% 감소하면 다음주 조류 농도는?',state)
        self.assertEqual(r['site'],'CS');self.assertEqual(r['time']['asof'],'2023-06-08')
        self.assertNotIn('MISSING_SITE',[x['code'] for x in r['issues']])

    def test_pending_forecast_repetition_does_not_erase_scenario(self):
        state=ConversationState();state.remember(self.parse('칠서 2023-06-05 TN이 10% 감소하면 다음주 농도'))
        for message in ['다음 주 예측\\','ㄱ다음주 예측','2주 입력 모두']:
            r=self.parse(message,state);state.remember(r)
            self.assertEqual((r['intent'],r['site'],r['time']['asof']),('scenario','CS','2023-06-05'))
        self.assertEqual(r['status'],'ready')

    def test_scope_rejection_or_ambiguity_never_counts_as_consent(self):
        for reply in ['모두 바꾸지 마','아니 마지막 주만','최근 2주 말고 1주만','잘 모르겠어','최근 2주인지 모르겠어']:
            state=ConversationState();state.remember(self.parse('칠서 2023-06-05 TN 10% 감소하면 다음주 농도'))
            r=self.parse(reply,state)
            self.assertEqual(r['status'],'clarify',reply)
            self.assertEqual(r['scenario_changes'][0]['period'],'unknown',reply)
        r=self.parse('2주 입력 모두')
        self.assertEqual(r['intent'],'unknown')

    def test_pending_period_and_columns_are_resolved_separately(self):
        state=ConversationState();state.remember(self.parse('칠서 2023-06-05 방류량 10% 감소하면 다음주 농도'))
        r=self.parse('모두',state);state.remember(r)
        self.assertEqual(r['status'],'clarify')
        r=self.parse('2주 입력 모두',state);state.remember(r)
        self.assertEqual([x['code'] for x in r['issues']],['AMBIGUOUS_COLUMN_SCOPE'])
        r=self.parse('상류와 지점 관련 열 모두',state)
        self.assertEqual(r['status'],'ready');self.assertEqual(r['scenario_changes'][0]['column_scope'],'all_matching')

    def test_pending_scope_semantic_fallback_has_question_context(self):
        state=ConversationState();state.remember(self.parse('칠서 2023-06-05 TN 10% 감소하면 다음주 농도'))
        def semantic(system,text,schema,tokens):
            context=json.loads(text)
            self.assertIn('최근 2주',context['pending_questions'][0])
            self.assertEqual(context['requested_fields'],['period'])
            self.assertEqual(schema['properties']['column_scope']['enum'],['unknown'])
            return {'period':'historical_window','column_scope':'unknown','evidence':'두 번의 입력 시점 전부에 적용해 주세요'},{}
        r=Understanding(semantic).parse('두 번의 입력 시점 전부에 적용해 주세요',state)
        self.assertEqual(r['status'],'ready')
        # Ungrounded output or a failed model cannot fill missing information.
        for semantic in [lambda *a:({'period':'historical_window','column_scope':'unknown','evidence':'없는 문구'},{}),
                         Mock(side_effect=OSError('offline'))]:
            r=Understanding(semantic).parse('잘 모르겠어요',state)
            self.assertEqual(r['status'],'clarify')

    def test_explicit_new_topic_and_plain_forecast_clear_old_changes(self):
        state=ConversationState();state.remember(self.parse('칠서 2023-06-05 TN 10% 감소하면 다음주 농도'))
        r=self.parse('그럼 변경 없이 다음주 예측',state)
        self.assertEqual(r['intent'],'forecast');self.assertEqual(r['scenario_changes'],[])
        r=self.parse('새 질문: TN이 10% 감소하면 다음주 농도는?',state)
        self.assertIsNone(r['site']);self.assertIsNone(r['time']['asof'])
        r=self.parse('칠서 2023-06-12 수온은?',state)
        self.assertEqual((r['intent'],r['target_variable'],r['time']['observation_date']),('observation','WT','2023-06-12'))
        self.assertEqual(r['scenario_changes'],[])

    def test_reset_and_new_question_do_not_inherit(self):
        s=ConversationState();s.remember(self.parse('칠서 다음주 농도'))
        r=self.parse('관심 단계 조치는?',s)
        self.assertEqual(r['management']['scope'],'general');self.assertIsNone(r['site'])
        s.reset();self.assertIsNone(s.pending_request)

    def test_invalid_date_does_not_inherit(self):
        s=ConversationState();r=self.parse('칠서 2023-06-12 다음주 농도');s.remember(r,{})
        r=self.parse('칠서 2023-02-30 다음주 농도',s)
        self.assertEqual(r['status'],'clarify');self.assertIsNone(r['time']['asof'])

    def test_planning_no_io_no_forecast_for_observation_or_user_management(self):
        with patch('data_services.frame',side_effect=AssertionError('planner did IO')):
            for q in ['칠서 2023-06-12 농도','칠서 유해남조류 15000 cells/mL 조치']:
                plan=build_plan(self.parse(q));self.assertFalse(any(n['operation'].startswith('forecast') for n in plan['nodes']))

    def test_forecast_has_no_document_search(self):
        p=build_plan(self.parse('칠서 2023-06-12 다음주 농도'))
        self.assertNotIn('document_search',[n['operation'] for n in p['nodes']])

    def test_blocked_request_zero_calls(self):
        for text in ['칠서 다음주 농도','칠서 2023-06-12 한달 뒤 농도','칠서와 해평 농도']:
            r=self.parse(text);e=Executor();e.call=Mock(side_effect=AssertionError('blocked request executed'))
            e.run(build_plan(r),r);e.call.assert_not_called()

    def test_semantically_invalid_ready_request_has_no_nodes(self):
        r=self.parse('칠서 2023-06-12 다음주 농도');r['site']=None
        p=build_plan(r);self.assertEqual(p['decision'],'invalid');self.assertFalse(p['nodes'])

    def test_dag_rejects_missing_dependency(self):
        p=build_plan(self.parse('칠서 2023-06-12 농도'))
        p['nodes'][0]['depends_on']=['nonexistent']
        with self.assertRaises(ValueError):validate_plan(p)

    def test_actual_observation_does_not_touch_model_or_index(self):
        r=self.parse('칠서 2023-06-12 유해남조류 농도')
        with patch('data_services._model',side_effect=AssertionError('loaded TFT')),patch('rag_index.Index',side_effect=AssertionError('loaded index')):
            out=Executor().run(build_plan(r),r)
        self.assertEqual(out['packet']['evidence']['observations'][0]['value'],33499)
        self.assertEqual(out['task_status'],{'observation':'complete'})

    def test_missing_date_not_nearest_or_zero(self):
        r=self.parse('칠서 2023-06-13 유해남조류 농도');o=ds.observation(r)
        self.assertEqual(o['code'],'DATE_ABSENT');self.assertIsNone(o['value'])

    def test_latest_valid_observation(self):
        o=ds.observation(self.parse('칠서 가장 최근 녹조 관측값'))
        self.assertEqual((o['date'],o['value']),('2023-12-25',96))

    def test_forecast_date_alignment_before_model(self):
        r=self.parse('칠서 2023-11-1 다음주 농도')
        with patch('data_services._model',side_effect=AssertionError('loaded model')):
            with self.assertRaises(ds.ServiceError) as c:ds.forecast_preflight(r)
        self.assertEqual(c.exception.code,'DATE_ALIGNMENT')

    def test_partial_observation_survives_forecast_failure(self):
        r=self.parse('칠서 2023-06-12 현재와 다음 주 농도')
        with patch('data_services.forecast_preflight',side_effect=ds.ServiceError('TEST','예측 불가')):
            result=Executor().run(build_plan(r),r)
        self.assertEqual(result['task_status']['observation'],'complete');self.assertEqual(result['task_status']['forecast'],'unavailable')
        self.assertEqual(result['packet']['evidence']['observations'][0]['value'],33499)

    def test_scenario_single_prepare_and_two_predictions(self):
        r=self.parse('칠서 2023-06-12 최근 2주 수온 모두 2℃ 높았다면 다음 주 농도')
        ex=Executor();calls=[]
        def call(op,*args):calls.append(op);return {'status':'ok'}
        ex.call=call
        ex.run(build_plan(r),r)
        self.assertEqual(calls.count('forecast_prepare'),1);self.assertEqual(calls.count('forecast_base'),1);self.assertEqual(calls.count('forecast_scenario'),1)

    def test_negative_scenario_never_clips_source(self):
        X=pd.DataFrame({'TP_CS':[.1,.2,.3]},index=pd.date_range('2023-06-05',periods=3,freq='7D'));old=X.copy()
        c={'variable':'TP','operation':'add','value':-1,'unit':'mg/L','period':'historical_window','column_scope':'all_matching'}
        with self.assertRaises(ds.ServiceError):ds.apply_scenario({'X':X},[c])
        pd.testing.assert_frame_equal(X,old)

    def test_future_observed_values_masked_before_prepare(self):
        r=self.parse('칠서 2023-06-12 다음주 농도');pre={'site':'CS','asof':'2023-06-12','target_date':'2023-06-19','model_version':'fake'}
        captured=[]
        def prep(df):captured.append(df.copy());return {'X':df}
        with patch('data_services.fs.prepare_features',side_effect=prep),patch('data_services._model',return_value=(None,None)):
            ds.prepare_forecast(r,pre)
        df=captured[0];future=df.loc['2023-06-19']
        self.assertTrue(future[[c for c in df if not c.startswith('Forecast_')]].isna().all())
        self.assertEqual(str(df.index.max().date()),'2023-06-19')

    def test_comparison_zero_and_mismatched_models(self):
        b={'site':'CS','asof':'2023-06-12','target_date':'2023-06-19','model_version':'m','data_version':'d','unit':'cells/mL','q_cells':{'q0.5':0}}
        c=deepcopy(b);c['q_cells']['q0.5']=5
        self.assertIsNone(ds.compare_forecasts(b,c)['relative_percent'])
        c['model_version']='other'
        with self.assertRaises(ds.ServiceError):ds.compare_forecasts(b,c)

    def test_old_policy_does_not_embed_or_relax_filter(self):
        from rag_index import Index
        ix=Index()
        with patch('rag_index.embed',side_effect=AssertionError('embedding on no eligible documents')):
            hits,info=ix.search('조류 조치',asof='2017-04-30',policy='strict')
        self.assertEqual(hits,[]);self.assertEqual(info['searchable'],0)

    def test_bm25_fallback_keeps_filter(self):
        from rag_index import Index
        ix=Index()
        with patch('rag_index.embed',side_effect=OSError('offline')):
            hits,info=ix.search('관심 단계',asof='2025-10-01',policy='strict')
        self.assertTrue(info['degraded_retrieval']);self.assertTrue(all(h['published']<='2025-10-01' for h in hits))

    def test_hallucinated_quote_is_never_displayed(self):
        r=self.parse('관심 단계 조치');doc={'id':'D1','title':'문서','page':1,'text':'관심 단계에서는 관측을 확인한다.'}
        e={'packet':{'evidence':{'documents':[doc]},'failures':[]},'task_status':{'management':'complete'}}
        bad=lambda *a:({'selections':[{'id':'D1','quote':'즉시 경보를 발령하라.'}]},{'raw_output':'bad','tokens':{'prompt':1,'output':1}})
        ans=generate(r,e,bad)
        self.assertNotIn('즉시 경보를 발령하라',ans['display_text']);self.assertTrue(ans['llm_selection_fallback'])

    def test_rule_user_value_never_official_alert(self):
        from rule_engine import evaluate
        registry=json.loads((config.MODEL_DIR/'specs/runtime_rule_registry.json').read_text())
        r=self.parse('칠서 유해남조류 15000 cells/mL 경보 발령해야 하나요?')
        v={'id':'U1','kind':'user','variable':'Cyanocell','unit':'cells/mL','value':15000}
        result=evaluate(r,v,[{'doc':registry['document']}])
        self.assertEqual(result['band'],'경계');self.assertEqual(result['determination'],'conditional');self.assertEqual(result['actual_alert_issued'],'unknown')
        r['site']='CGB';self.assertEqual(evaluate(r,v,[{'doc':registry['document']}])['determination'],'not_applicable')

    def test_excel_records_clarification_and_formula_as_text(self):
        from excel_log import ExcelRecorder
        from assistant import Response
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as folder:
            recorder=ExcelRecorder(Path(folder)/'test.xlsx')
            r=self.parse('칠서 다음주 농도');response=Response('날짜를 알려주세요','clarify',{'request':r,'site':'CS'})
            recorder.record('=1+1',response,'test',1,'strict',0)
            wb=load_workbook(recorder.path);self.assertEqual(wb['질문·답변'].cell(2,2).data_type,'s');wb.close()

if __name__=='__main__':unittest.main()
