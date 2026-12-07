from copy import deepcopy
from datetime import date
import json,unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
import config
import data_services as ds
from question_understanding import Understanding
from conversation_state import ConversationState
from assistant import Assistant
from query_router import build_plan
from execution import Executor
from rag_index import Index
from answer_generation import generate
from answer_validation import validate

class IntegratedDialogueTests(unittest.TestCase):
    def setUp(self):self.u=Understanding(None,clock=lambda:date(2026,10,28));self.s=ConversationState()
    def turn(self,text):
        r=self.u.parse(text,self.s);self.s.remember(r,{} if r['status']=='ready' else None);return r
    def conditions(self,r):return {c['variable']:c for c in r['scenario_changes']}
    def test_management_unit_completion_including_litre_is_idempotent(self):
        self.turn('칠서 유해남조류 15000000이면 조치는?')
        for reply in ['cells/L','cells/L']:
            r=self.turn(reply);self.assertEqual(r['status'],'ready');self.assertEqual(r['supplied_values'][0]['value'],15000)
    def test_management_variable_reply_really_fills_missing_variable(self):
        self.turn('칠서 농도 15000일 때 조치는?');r=self.turn('유해남조류');self.assertEqual(r['supplied_values'][0]['variable'],'Cyanocell')
        self.assertEqual([i['code'] for i in r['issues']],['MISSING_UNIT'])
    def test_management_value_edit_preserves_site_unit_and_policy_time(self):
        self.turn('칠서 유해남조류 15000 cells/mL 조치');r=self.turn('농도는 20000으로 바꿔줘')
        self.assertEqual((r['site'],r['supplied_values'][0]['value'],r['supplied_values'][0]['unit']),('CS',20000,'cells/mL'))
    def test_management_same_concentration_explicit_transfer(self):
        self.turn('칠서 유해남조류 15000 cells/mL 조치');r=self.turn('해평도 같은 농도로');self.assertEqual(r['site'],'HP');self.assertEqual(r['supplied_values'][0]['value'],15000)
    def test_management_new_site_does_not_copy_concentration(self):
        self.turn('칠서 유해남조류 15000 cells/mL 조치');r=self.turn('해평은?');self.assertEqual(r['status'],'clarify');self.assertFalse(r['supplied_values'])
    def test_management_policy_date_edit_preserves_user_value(self):
        self.turn('칠서 유해남조류 15000 cells/mL 조치');r=self.turn('관리문서는 2023-06-12 기준으로')
        self.assertEqual(r['time']['policy_asof'],'2023-06-12');self.assertEqual(r['supplied_values'][0]['value'],15000)
        r=self.turn('관리문서는 현재 기준으로');self.assertEqual(r['time']['policy_asof'],'2026-10-28')
    def test_management_scientific_and_korean_number_formats(self):
        for text,expected in [('1.5e4',15000),('1.5만',15000),('15,000',15000),('1천',1000)]:
            r=self.u.parse(f'칠서 유해남조류 {text} cells/mL 조치',ConversationState());self.assertEqual(r['status'],'ready');self.assertEqual(r['supplied_values'][0]['value'],expected)
    def test_management_large_exponent_never_executes(self):
        r=self.turn('칠서 유해남조류 1e999 cells/mL 조치');self.assertNotEqual(r['status'],'ready');self.assertFalse(build_plan(r)['nodes'])
    def test_management_negative_and_multiple_values_block_execution(self):
        for t in ['칠서 유해남조류 -1 cells/mL 조치','칠서 유해남조류 15000 또는 20000 cells/mL 조치']:
            r=self.u.parse(t,ConversationState());self.assertNotEqual(r['status'],'ready');self.assertFalse(build_plan(r)['nodes'])
    def test_stage_manual_question_does_not_require_concentration(self):
        r=self.turn('칠서 관심 단계의 조치는?');self.assertEqual(r['status'],'ready');self.assertEqual(r['management']['requested_stage'],'관심');self.assertEqual(r['management']['concentration_source'],'none')
    def test_chlorophyll_microgram_normalization(self):
        r=self.turn('칠서 클로로필-a 30 ug/L 조치');self.assertEqual(r['supplied_values'][0]['unit'],'mg/m³');self.assertEqual(r['supplied_values'][0]['value'],30)
    def test_foreign_management_site_metadata_is_explicitly_unavailable(self):
        r=self.turn('HNDG 유해남조류 15000 cells/mL 조치');self.assertEqual(r['status'],'unsupported');self.assertFalse(build_plan(r)['nodes'])
    def test_scenario_variable_edit_retains_other_changes(self):
        self.turn('칠서 2023-06-12 최근 2주 TN 10% 감소, TP 20% 감소하면 다음주 농도')
        r=self.turn('TP만 30% 감소로 바꿔줘');c=self.conditions(r);self.assertEqual(r['status'],'ready');self.assertAlmostEqual(c['TN']['value'],.9);self.assertAlmostEqual(c['TP']['value'],.7)
    def test_scenario_variable_addition_inherits_window_but_not_value(self):
        self.turn('칠서 2023-06-12 최근 2주 TN 10% 감소하면 다음주 농도');r=self.turn('TP도 20% 감소로 추가해줘')
        c=self.conditions(r);self.assertEqual(set(c),{'TN','TP'});self.assertEqual(c['TP']['period'],'historical_window');self.assertEqual(c['TP']['value'],.8)
    def test_scenario_remove_one_and_then_all_conditions(self):
        self.turn('칠서 2023-06-12 최근 2주 TN 10% 감소, TP 20% 감소하면 다음주 농도')
        r=self.turn('TP 조건 빼줘');self.assertEqual(set(self.conditions(r)),{'TN'})
        r=self.turn('변경 없이 기본 예측');self.assertEqual(r['intent'],'forecast');self.assertEqual(r['site'],'CS');self.assertEqual(r['time']['asof'],'2023-06-12');self.assertFalse(r['scenario_changes'])
    def test_scenario_set_does_not_become_a_forecast_of_input_variable(self):
        r=self.turn('칠서 2023-06-12 최근 2주 수온을 25℃로 고정하면 다음주 농도')
        self.assertEqual(r['intent'],'scenario');self.assertEqual(r['target_variable'],'Cyanocell');self.assertEqual(r['scenario_changes'][0]['operation'],'set')
    def test_scenario_reverse_date_roles(self):
        r=self.turn('칠서 예측 대상일 2023-06-19, 기준일 2023-06-12 최근 2주 TN 10% 감소하면?')
        self.assertEqual(r['status'],'ready');self.assertEqual(r['time']['asof'],'2023-06-12');self.assertEqual(r['time']['requested_target_date'],'2023-06-19')
    def test_scenario_target_only_date(self):
        r=self.turn('칠서 예측 대상일 2023-06-19 최근 2주 TN 10% 감소하면?')
        self.assertEqual(r['time']['asof'],'2023-06-12');self.assertTrue(r['notices'])
    def test_scenario_partial_date_year_completion(self):
        self.turn('칠서 최근 2주 TN 10% 감소하면 다음주 예측');self.turn('6월 12일');r=self.turn('2023년')
        self.assertEqual(r['status'],'ready');self.assertEqual(r['time']['asof'],'2023-06-12');self.assertEqual(r['scenario_changes'][0]['value'],.9)
    def test_scenario_confirmation_advances_date_once(self):
        self.turn('칠서 2023-06-12 최근 2주 TN 10% 감소하면 다음주 농도');self.assertEqual(self.turn('그 다음 시점')['status'],'clarify')
        r=self.turn('네');self.assertEqual(r['time']['asof'],'2023-06-19');self.assertEqual(r['time']['requested_target_date'],'2023-06-26')
    def test_scenario_replay_is_explicit_and_persists_to_baseline(self):
        self.turn('칠서 2021-03-01 최근 2주 TN 10% 감소하면 다음주 농도');r=self.turn('학습 기간 내 재현 실험으로')
        self.assertEqual(r['scenario_context']['history_policy'],'training_replay');r=self.turn('변경 없이 기본 예측');self.assertEqual(r['forecast_query']['history_policy'],'training_replay')
    def test_scenario_missing_unit_can_be_completed(self):
        self.turn('칠서 2023-06-12 최근 2주 수온을 2 높이면 다음주 농도');r=self.turn('℃');self.assertEqual(r['status'],'ready');self.assertEqual(r['scenario_changes'][0]['unit'],'°C')
    def test_scenario_microgram_input_is_converted_for_total_phosphorus(self):
        r=self.turn('칠서 2023-06-12 최근 2주 총인을 10 ug/L로 설정하면 다음주 농도');self.assertEqual(r['status'],'ready');self.assertEqual(r['scenario_changes'][0]['value'],.01)
    def test_scenario_percent_is_not_assumed_to_be_an_increase(self):
        r=self.turn('칠서 2023-06-12 최근 2주 TP 10% 가정하면 다음주 농도');self.assertEqual(r['status'],'clarify');self.assertIn('AMBIGUOUS_SCENARIO_OPERATION',[x['code'] for x in r['issues']])
    def test_scenario_negative_multiplier_blocked(self):
        r=self.turn('칠서 2023-06-12 최근 2주 TP 150% 감소하면 다음주 농도');self.assertNotEqual(r['status'],'ready');self.assertFalse(build_plan(r)['nodes'])
    def test_scenario_explicit_observation_switch_clears_conditions(self):
        self.turn('칠서 2023-06-12 최근 2주 TN 10% 감소하면 다음주 농도');r=self.turn('칠서 2023-06-12 수온은?');self.assertEqual(r['intent'],'observation');self.assertFalse(r['scenario_changes'])
    def test_scenario_has_one_prepare_and_no_unasked_document_search(self):
        r=self.turn('칠서 2023-06-12 최근 2주 TP 10% 감소하면 다음주 농도');ops=[x['operation'] for x in build_plan(r)['nodes']]
        self.assertEqual(ops.count('forecast_prepare'),1);self.assertNotIn('document_search',ops)
    def test_programmatic_wrong_scenario_unit_is_rejected_at_router(self):
        r=self.turn('칠서 2023-06-12 최근 2주 수온 2℃ 증가하면 다음주 농도');r['scenario_changes'][0]['unit']='mg/L';self.assertEqual(build_plan(r)['decision'],'invalid')

class ActualManagementEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.index=Index();cls.index.emb=None
    def bot(self):
        b=Assistant(classifier=None,selector=None,clock=lambda:date(2026,10,28));b.index=self.index;return b
    def test_stage_specific_actions_keep_conditions_and_correct_page(self):
        for n,page in [(0,35),(999,35),(1000,36),(9999,36),(10000,37),(999999,37),(1000000,38)]:
            with self.subTest(n=n):
                a=self.bot().ask(f'칠서 유해남조류 {n} cells/mL일 때 조치');rec=a.data['record'];docs=rec['evidence']['documents']
                section=next(d for d in docs if d.get('selection_strategy')=='verified_section');self.assertEqual(section['page'],page);self.assertIn(section['text'].replace('\n','\n> '),a.text);self.assertTrue(rec['final_validation']['passed'])
                if n>=1000:self.assertIn('연속',section['text'])
    def test_old_policy_returns_no_future_manual(self):
        a=self.bot().ask('칠서 2023-06-12 유해남조류 15000 cells/mL 조치');self.assertFalse(a.data['record']['evidence']['documents']);self.assertNotIn('정수 처리 강화',a.text)
    def test_weir_is_never_classified_as_water_intake_alert(self):
        a=self.bot().ask('칠곡보 유해남조류 15000 cells/mL 경보 발령해야 하나요?');rule=a.data['record']['evidence']['rule'];self.assertEqual(rule['determination'],'not_applicable');self.assertIsNone(rule['band'])
    def test_recreation_section_does_not_apply_water_intake_threshold(self):
        a=self.bot().ask('친수활동 구간 관심 단계 조치는?');docs=a.data['record']['evidence']['documents'];self.assertEqual(next(d for d in docs if d.get('selection_strategy')=='verified_section')['page'],40)
    def test_policy_date_change_preserves_actual_observation_reference(self):
        b=self.bot();b.ask('칠서 2023-06-12 유해남조류 관측값');b.ask('그럼 조치는?');a=b.ask('관리문서는 현재 기준으로')
        r=a.data['request'];self.assertEqual(r['time']['observation_date'],'2023-06-12');self.assertEqual(r['time']['policy_asof'],'2026-10-28');self.assertEqual(a.data['record']['evidence']['observations'][0]['value'],33499)
    def test_multiple_observation_values_are_not_reduced_to_first(self):
        b=self.bot();b.ask('칠서와 해평 2023-06-12 유해남조류 관측값');a=b.ask('그럼 조치는?');self.assertEqual(a.intent,'clarify');self.assertNotIn('record',a.data)
        a=b.ask('해평');self.assertEqual(a.data['record']['evidence']['observations'][0]['site'],'HP')
    def test_management_reference_does_not_load_forecast(self):
        b=self.bot();b.ask('칠서 2023-06-12 유해남조류 관측값')
        with patch('data_services._model',side_effect=AssertionError('unasked model')):a=b.ask('그럼 조치는?')
        self.assertIn('관측값',a.text)

class ScenarioCellScopeTests(unittest.TestCase):
    def prepared(self):return {'preflight':{'site':'CS'},'X':pd.DataFrame({'Discharge_UP_HP':[10.,20.,30.],'Discharge_CS':[40.,50.,60.],'Forecast_Temp_CS':[15.,16.,17.]},index=pd.date_range('2023-06-05',periods=3,freq='7D'))}
    def change(self,scope):return {'variable':'Discharge','operation':'mul','value':.5,'unit':'ratio','period':'historical_window','column_scope':scope}
    def test_site_only_really_changes_own_columns(self):
        p=self.prepared();s=ds.apply_scenario(p,[self.change('site')]);self.assertEqual(list(s['X']['Discharge_CS']),[20,25,60]);self.assertEqual(list(s['X']['Discharge_UP_HP']),[10,20,30])
    def test_upstream_only_preserves_own_site(self):
        p=self.prepared();s=ds.apply_scenario(p,[self.change('upstream')]);self.assertEqual(list(s['X']['Discharge_UP_HP']),[5,10,30]);self.assertEqual(list(s['X']['Discharge_CS']),[40,50,60])
    def test_all_matching_and_baseline_frame_are_unchanged_outside_scope(self):
        p=self.prepared();original=p['X'].copy();s=ds.apply_scenario(p,[self.change('all_matching')]);pd.testing.assert_frame_equal(p['X'],original);pd.testing.assert_series_equal(s['X'].iloc[2],original.iloc[2]);self.assertEqual(len(s['applied_changes'][0]['values']),4)

if __name__=='__main__':unittest.main()

class FinalAnswerGuardTests(unittest.TestCase):
    def execution(self):
        r=Understanding(None).parse('칠서 2023-06-12 유해남조류 관측값',ConversationState())
        e=Executor().run(build_plan(r),r);return r,e
    def test_unknown_citation_is_rejected(self):
        r,e=self.execution();a=generate(r,e);a['citations'].append(('D999','없는 근거','가짜'))
        self.assertIn('CITATION_ID_NOT_IN_PACKET',validate(e,a)['issues'])
    def test_unknown_displayed_citation_is_rejected(self):
        r,e=self.execution();a=generate(r,e);a['display_text']+=' [F999]';self.assertFalse(validate(e,a)['passed'])
    def test_modified_document_quote_is_rejected(self):
        r,e=self.execution();e['packet']['evidence']['documents']=[{'id':'D1','text':'정확한 원문','published':'2023-01-01'}];e['packet']['artifacts'].append({'id':'D1'});r['time']['policy_asof']='2023-06-12';a=generate(r,e);a['citations']=[('D1','문서','만들어낸 조치')]
        self.assertIn('DOCUMENT_QUOTE_NOT_EXACT',validate(e,a)['issues'])
    def test_future_document_is_rejected(self):
        r,e=self.execution();r['time']['policy_asof']='2023-06-12';e['packet']['evidence']['documents']=[{'id':'D1','text':'원문','published':'2025-08-01'}];a=generate(r,e);self.assertIn('FUTURE_DOCUMENT',validate(e,a)['issues'])
    def test_unverified_official_issuance_is_rejected(self):
        r,e=self.execution();e['packet']['evidence']['rule']={'actual_alert_issued':True};a=generate(r,e);self.assertIn('OFFICIAL_ALERT_UNVERIFIED',validate(e,a)['issues'])
    def test_inconsistent_comparison_is_rejected(self):
        r,e=self.execution();base={'id':'F1','site':'CS','kind':'forecast','asof':'2023-06-12','target_date':'2023-06-19','unit':'cells/mL','variable':'Cyanocell','q_cells':{'q0.2':1,'q0.5':10,'q0.8':30},'stage':0}
        changed=deepcopy(base);changed.update(id='F2',kind='scenario');changed['q_cells']['q0.5']=20
        e['packet']['evidence'].update(forecast=base,scenario_forecast=changed,comparison={'delta':999,'relative_percent':100});e['packet']['artifacts'] += [base,changed,{'id':'C1'}]
        # Guard operates independently of the renderer.
        a={'citations':[],'display_text':''};self.assertIn('COMPARISON_DELTA_MISMATCH',validate(e,a)['issues'])

class CrossTaskContractTests(unittest.TestCase):
    def parse(self,q):return Understanding(None,clock=lambda:date(2026,10,28)).parse(q,ConversationState())
    def test_combined_forecast_management_honors_reverse_date_roles(self):
        r=self.parse('칠서 대상일 2023-06-19 기준일 2023-06-12 예측하고 관리 조치도 알려줘')
        self.assertEqual(r['status'],'ready');self.assertEqual(r['tasks'],['forecast','management']);self.assertEqual(r['time']['asof'],'2023-06-12');self.assertEqual(r['time']['requested_target_date'],'2023-06-19')
    def test_combined_forecast_explicit_current_documents_are_separate(self):
        r=self.parse('칠서 2023-06-12 다음주 예측하고 최신 관리문서로 조치 알려줘');self.assertEqual(r['time']['asof'],'2023-06-12');self.assertEqual(r['time']['policy_asof'],'2026-10-28')
    def test_scenario_management_current_policy(self):
        r=self.parse('칠서 2023-06-12 최근 2주 TN 10% 감소하면 다음주 예측과 최신 관리문서 조치');self.assertEqual(r['tasks'],['scenario','management']);self.assertEqual(r['time']['policy_asof'],'2026-10-28')
    def test_conflicting_asof_dates_do_not_guess(self):
        for text in ['칠서 기준일 2023-06-12 기준일 2023-06-19 예측','칠서 기준일 2023-06-12 기준일 2023-06-19 최근 2주 TN 10% 감소하면 다음주 농도']:
            r=self.parse(text);self.assertNotEqual(r['status'],'ready');self.assertFalse(build_plan(r)['nodes'])
    def test_calendar_window_all_does_not_change_column_scope(self):
        r=self.parse('칠서 2023-06-12 최근 2주 전체에 해당 지점만 방류량 10% 감소하면 다음주 농도');self.assertEqual(r['scenario_changes'][0]['column_scope'],'site')
    def test_non_up_foreign_gauge_is_not_automatically_upstream(self):
        p={'preflight':{'site':'CS'},'X':pd.DataFrame({'Discharge_UP_HCB':[10.,20.,30.],'Discharge_CHB':[40.,50.,60.]},index=pd.date_range('2023-06-05',periods=3,freq='7D'))}
        c={'variable':'Discharge','operation':'mul','value':.5,'unit':'ratio','period':'historical_window','column_scope':'upstream'}
        new=ds.apply_scenario(p,[c]);self.assertEqual(list(new['X']['Discharge_CHB']),[40,50,60]);self.assertEqual(list(new['X']['Discharge_UP_HCB']),[5,10,30])
        c['column_scope']='site'
        with self.assertRaises(ds.ServiceError):ds.apply_scenario(p,[c])
    def test_unknown_segment_does_not_use_intake_bands(self):
        from rule_engine import evaluate
        r=self.parse('유해남조류 15000 cells/mL 조치');v={'id':'U1','variable':'Cyanocell','unit':'cells/mL','value':15000}
        result=evaluate(r,v,[{'doc':'조류경보제 운영 메뉴얼2025.pdf'}]);self.assertIsNone(result['band']);self.assertEqual(result['threshold_result'],'unknown')
    def test_scientific_overflow_is_not_serialized_as_infinity(self):
        r=self.parse('칠서 유해남조류 1e999 cells/mL 조치');json.dumps(r,allow_nan=False)
        r=self.parse('칠서 2023-06-12 최근 2주 TN 1e999% 감소하면 다음주 농도');json.dumps(r,allow_nan=False);self.assertNotEqual(r['status'],'ready')

class NumericPresentationTests(unittest.TestCase):
    def test_supplied_value_precision_does_not_cross_threshold_visually(self):
        from answer_generation import quantity
        self.assertEqual(quantity(999.9,'Cyanocell'),'999.9');self.assertEqual(quantity(9999.9,'Cyanocell'),'9,999.9')
    def test_trace_water_quality_precision_is_not_truncated(self):
        from answer_generation import quantity
        self.assertEqual(quantity(.04375,'TP'),'0.04375');self.assertEqual(quantity(.000125,'TN'),'0.000125');self.assertEqual(quantity(10,'TN'),'10')
    def test_multiple_observation_rows_keep_the_same_precision(self):
        from observation_answer import render
        from observation_service import run_query
        r=Understanding(None).parse('칠서 2023-06-05와 2023-06-12 총인 관측값',ConversationState());result=run_query(r);result['rows'][0]['value']=.04375
        lines,_=render(result);self.assertIn('0.04375','\n'.join(lines))

class UnresolvedEditGuardTests(unittest.TestCase):
    def pending_from(self,question):
        u=Understanding(None);s=ConversationState();r=u.parse(question,s);s.remember(r,{})
        return u,s
    def test_unknown_management_unit_cannot_inherit_previous_unit(self):
        u,s=self.pending_from('칠서 유해남조류 15000 cells/mL 조치');r=u.parse('농도를 10 ppb로 바꿔줘',s)
        self.assertNotEqual(r['status'],'ready');self.assertEqual(r['supplied_values'][0]['unit'],'ppb');self.assertFalse(build_plan(r)['nodes'])
    def test_unknown_scenario_unit_cannot_be_reinterpreted_as_celsius(self):
        u,s=self.pending_from('칠서 2023-06-12 최근 2주 수온 2℃ 증가하면 다음주 농도');r=u.parse('수온을 3 K 증가로 바꿔줘',s)
        self.assertNotEqual(r['status'],'ready');self.assertEqual(r['scenario_changes'][0]['unit'],'K');self.assertFalse(build_plan(r)['nodes'])
    def test_value_edit_without_parseable_new_value_blocks_execution(self):
        for question,reply in [('칠서 유해남조류 15000 cells/mL 조치','농도 값을 NaN으로 바꿔줘'),('칠서 2023-06-12 최근 2주 TN 10% 감소하면 다음주 농도','TN 조건 값을 수정해줘')]:
            u,s=self.pending_from(question);r=u.parse(reply,s);self.assertNotEqual(r['status'],'ready');self.assertFalse(build_plan(r)['nodes'])
