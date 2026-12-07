import json,unittest
from copy import deepcopy
from datetime import date
from unittest.mock import patch
from assistant import Assistant
from question_understanding import Understanding,parse_changes
from conversation_state import ConversationState
from query_router import build_plan
from answer_validation import validate
from forecast_analysis import calculate
from rag_index import Index
from test_forecast_expansion import fake_preflight,fake_predict

class ConditionBindingTests(unittest.TestCase):
    def changes(self,text):return {c['variable']:c for c in parse_changes(text)}
    def test_shared_predicate_is_add_not_set(self):
        c=self.changes('최근 2주 수온 2℃·관측 기온 3℃·다음 주 예보 최고기온 3℃가 높고 강수가 없었다면 다음주 농도는?')
        self.assertEqual({k:(v['operation'],v['value']) for k,v in c.items()},{'WT':('add',2),'Temp':('add',3),'Forecast_Temp':('add',3),'Prec':('set',0)})
    def test_coordinated_amount_retains_every_variable(self):
        c=self.changes('TP·TN 20% 증가, 수온·예보 최고기온 3℃ 상승, 방류량 30% 감소, 강수 없음이 한꺼번에 나타난다면 다음주 농도는?')
        self.assertEqual(set(c),{'TP','TN','WT','Forecast_Temp','Discharge','Prec'})
        self.assertEqual([(c[k]['operation'],c[k]['value']) for k in ['TP','TN','WT','Forecast_Temp','Discharge','Prec']],[('mul',1.2),('mul',1.2),('add',3),('add',3),('mul',.7),('set',0)])
    def test_increase_synonym_and_half(self):
        c=self.changes('최근 2주 방류량을 50% 늘리고 TP를 10% 줄였다면 다음주 예측')
        self.assertEqual(c['Discharge']['value'],1.5);self.assertEqual(c['TP']['value'],.9)
        self.assertEqual(self.changes('최근 유해남조류 세포수가 절반 수준이었다면 다음주 예측')['Cyanocell']['value'],.5)
    def test_explicit_set_stays_set_and_units_bind(self):
        c=self.changes('최근 2주 수온을 2℃로 설정하고 TN을 3 mg/L로 설정하면 다음주 예측')
        self.assertEqual(c['WT']['operation'],'set');self.assertEqual(c['TN']['operation'],'set');self.assertEqual(c['TN']['value'],3)
    def test_all_conditions_survive_period_followup(self):
        b=Assistant(classifier=None,selector=None)
        a=b.ask('칠서 2023-06-12 TP·TN 20% 증가, 수온·예보 최고기온 3℃ 상승, 방류량 30% 감소, 강수 없음이면 다음주 농도는?')
        self.assertEqual(a.intent,'clarify');self.assertEqual(len(a.data['request']['scenario_changes']),6)
        # Only the period is answered: column ambiguity must remain and conditions must not disappear.
        a=b.ask('2주 입력 모두');self.assertEqual(len(a.data['request']['scenario_changes']),6)
        self.assertTrue(all(c['period']=='historical_window' for c in a.data['request']['scenario_changes'] if c['variable']!='Forecast_Temp'))
        self.assertIn('AMBIGUOUS_COLUMN_SCOPE',[i['code'] for i in a.data['request']['issues']])

class WorkRoutingTests(unittest.TestCase):
    def parse(self,text):return Understanding(None,lambda:date(2026,10,30)).parse(text,ConversationState(),'2023-06-12')
    def test_roles_and_sampling_do_not_route_to_concept(self):
        for text in ['조류대발생 단계에서 취정수장과 수면관리자, 환경당국이 각각 무엇을 해야 하는가?','조류경보제 시료 채취 위치와 수심 및 분석 방법은?','녹조 발생시 댐보 방류량 조정은 어떤 기관의 업무인가?']:
            r=self.parse(text);self.assertEqual(r['intent'],'management');self.assertEqual(r['status'],'ready');self.assertEqual(r['service_scope']['category'],'business')
    def test_context_variables_do_not_replace_target(self):
        r=self.parse('칠서 2023-06-12 수온과 영양염류가 상승하는 상황에서 현재 관측과 다음주 예측을 종합해 관리조치를 알려줘')
        self.assertEqual(r['tasks'],['forecast','management']);self.assertEqual(r['target_variable'],'Cyanocell');self.assertEqual(r['status'],'ready')
        p=build_plan(r);self.assertEqual({o['task'] for o in p['task_outputs']},{'forecast','management'})
        self.assertIn('documents',[n['id'] for n in p['nodes']])
    def test_integrated_report_retains_current_observation_and_three_items(self):
        r=self.parse('2023-06-12 기준 이번 주 낙동강 주요 관리지점의 현재 녹조 상태와 7일 후 전망을 종합하여 정책결정자에게 핵심 위험요인과 우선 대응과제 3가지를 제시해줘')
        self.assertTrue(r['forecast_query'].get('compare_observation'))
        self.assertIn('integrated_report_3',r['work_plan']['operations'])
    def test_background_site_is_observed_without_forecasting_its_blocked_model(self):
        from forecast_batch import run_query
        r=self.parse('2023-06-12 기준 창녕함안보에서 세포수가 증가하고 있다. 칠서의 현재 상태와 7일 후 예측결과를 고려하면 어떤 대응이 필요한가?')
        self.assertEqual(r['forecast_query']['sites'],['CS']);self.assertEqual(r['forecast_query']['context_sites'],['CHB']);self.assertEqual(r['site'],'CS')
        with patch('forecast_batch.ds.forecast_preflight',side_effect=fake_preflight) as pre,patch('forecast_batch.ds.prepare_forecast',side_effect=lambda r,p:p),patch('forecast_batch.ds.predict',side_effect=fake_predict):
            result=run_query(r)
        self.assertEqual([c.args[0]['site'] for c in pre.call_args_list],['CS']);self.assertFalse(result['failures'])
        self.assertTrue(any(o['site']=='CHB' and o['value']==48560 for o in result['observations']))
    def test_background_variables_are_real_observations_with_explicit_missing_columns(self):
        from forecast_batch import run_query,render
        from work_coverage import calculate as coverage
        for question,wanted in [('칠서 2023-06-12 수온과 영양염류가 상승하는 상황에서 현재 관측과 다음주 예측을 종합해 관리조치를 알려줘',{'WT','TN','TP'}),('칠서 2023-06-12 집중강우로 유량이 바뀌었다. 다음주 예측을 관리판단에 활용할 때 주의할 것은?',{'Prec','Discharge'})]:
            r=self.parse(question);self.assertEqual(set(r['forecast_query']['context_variables']),wanted)
            with patch('forecast_batch.ds.forecast_preflight',side_effect=fake_preflight),patch('forecast_batch.ds.prepare_forecast',side_effect=lambda r,p:p),patch('forecast_batch.ds.predict',side_effect=fake_predict):result=run_query(r)
            self.assertEqual(len(result['forecasts']),1)
            cov={c['operation']:c['status'] for c in coverage(r,{'forecasts':result['forecasts'],'observations':result['observations'],'forecast_calculations':result['calculations']})}
            if 'Discharge' in wanted:
                self.assertEqual(cov['context_observations'],'unavailable');self.assertIn('Discharge_CS', '\n'.join(render(result)[0]));self.assertFalse(any(o['variable']=='Discharge' for o in result['observations']))
            else:self.assertEqual(cov['context_observations'],'supported');self.assertTrue(all(o['site']=='CS' for o in result['observations']))
    def test_work_priority_is_not_unsupported_numeric_rank(self):
        r=self.parse('칠서 2023-06-12 현재 관측상태와 7일 후 녹조 전망을 바탕으로 대응계획을 기관별 역할과 우선순위에 따라 작성해줘')
        self.assertEqual(r['status'],'ready');self.assertIn('document_roles',r['work_plan']['operations'])
    def test_daily_peak_never_substitutes_current_observation(self):
        a=Assistant(classifier=None,selector=None,executor=object()).ask('칠서 2023-06-12 향후 7일 중 어느 날짜에 녹조가 가장 심할 것으로 예상돼?')
        self.assertEqual(a.intent,'unsupported');self.assertIn('일별 예측이 없어',a.text)
    def test_missing_forecast_hypothesis_never_calls_model(self):
        r=self.parse('칠서 2023-06-12 7일 후 예측 결과가 제공되지 않았다면 현재 정보만으로 미래 농도를 어떻게 판단할까?')
        self.assertEqual(r['tasks'],['management']);self.assertEqual(r['work_plan']['operations'],['missing_forecast'])
        self.assertFalse(any('forecast' in n['operation'] for n in build_plan(r)['nodes']))
    def test_registration_scope_and_river_are_disclosed(self):
        r=self.parse('2023-06-12 낙동강에서 7일 후 농도가 가장 높은 지점은?')
        import config
        self.assertEqual(r['forecast_query']['sites'],config.SITES['NAK']);self.assertIn('낙동강',r['forecast_query']['scope_note'])
    def test_screen_clarifies_thresholds_and_keeps_all_sites(self):
        b=Assistant(classifier=None,selector=None)
        a=b.ask('2023-06-12 현재 농도는 낮지만 7일 후 급격한 증가가 예상되는 지점은?')
        self.assertEqual(a.intent,'clarify');self.assertIn('MISSING_SCREEN_CRITERIA',[i['code'] for i in a.data['request']['issues']])
        r=b.parse('현재 1000 미만, 증가량 10000 이상')
        self.assertEqual(r['status'],'ready');self.assertEqual(r['forecast_query']['screen']['observed_max'],1000);self.assertFalse(r['forecast_query']['screen']['observed_max_inclusive']);self.assertEqual(r['forecast_query']['screen']['delta_min'],10000)
    def test_single_lookup_format_has_result_and_source(self):
        a=Assistant(classifier=None,selector=None).ask('칠서 2023-06-12 조류 농도 알려줘')
        self.assertIn('[조회 결과]',a.text);self.assertIn('[출처]',a.text);self.assertNotIn('자료 오류 0건',a.text)
    def test_pending_compound_tasks_survive_date_and_scope_replies(self):
        u=Understanding(None,lambda:date(2026,10,30))
        for question,reply,main in [('칠서 다음주 예측하고 조치 알려줘','2023-06-12','forecast'),('칠서 2023-06-12 TN 10% 감소하면 다음주 농도와 관리 조치는?','2주 입력 모두','scenario')]:
            state=ConversationState();initial=u.parse(question,state);self.assertEqual(initial['status'],'clarify');state.remember(initial);r=u.parse(reply,state)
            self.assertEqual(r['tasks'],[main,'management']);self.assertEqual(r['management']['concentration_source'],main);self.assertEqual(r['time']['policy_asof'],'2023-06-12');self.assertIn('management',[x['task'] for x in build_plan(r)['task_outputs']])
    def test_explicit_current_document_date_is_separate(self):
        r=self.parse('칠서 2023-06-12 다음주 예측하고 최신 관리문서로 조치 알려줘')
        self.assertEqual(r['time']['asof'],'2023-06-12');self.assertEqual(r['time']['policy_asof'],'2026-10-30')

class GroundedManagementWorkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.index=Index();cls.index.emb=None
    def ask(self,text):
        from execution import Executor
        return Assistant(classifier=None,selector=None,clock=lambda:date(2026,10,30),executor=Executor(self.index)).ask(text)
    def test_sampling_uses_actual_method_depth_chunks(self):
        a=self.ask('현재 조류경보제의 시료 채취 위치와 수심 및 분석 방법은?');r=a.data['record']
        docs=r['evidence']['documents'];self.assertTrue(any(d['page']==47 for d in docs));self.assertFalse(any(d.get('covers_year') for d in docs));self.assertIn('수심 50 cm',a.text);self.assertTrue(r['final_validation']['passed'])
    def test_roles_use_actions_instead_of_algae_definition(self):
        a=self.ask('조류대발생 단계에서 취정수장과 수면관리자, 환경당국이 각각 무엇을 해야 하는가?')
        docs=a.data['record']['evidence']['documents'];self.assertTrue(any(d['page']==39 for d in docs));self.assertFalse(any(d['page']==3 for d in docs));self.assertIn('취수구',a.text);self.assertIn('[질문에 대한 관리 근거 요약]',a.text)
    def test_source_spans_do_not_mislabel_adjacent_stage_or_segment(self):
        a=self.ask('칠서 조류대발생 단계에서 기관별 조치는?')
        for d in a.data['record']['evidence']['documents']:
            if d.get('section_stage')=='조류대발생':self.assertNotIn('1.4.1.4 경보 해제',d['text'])
        a=self.ask('칠서 시료 채취 위치와 수심 및 분석 방법은?')
        self.assertFalse(any('2.5.1.2 친수활동 구간' in d['text'] for d in a.data['record']['evidence']['documents']))
    def test_alert_site_does_not_mix_recreation_action_sections(self):
        a=self.ask('칠서 관심 단계에서 관계기관 조치를 알려줘')
        self.assertFalse(any(d.get('section_segment')=='recreation' for d in a.data['record']['evidence']['documents']))
    def test_single_measurement_gets_a_direct_document_grounded_answer(self):
        a=self.ask('유해남조류가 1200 cells/mL로 한 차례 관측됐다면 관심 단계 발령이 가능한가?')
        self.assertIn('한 차례의 관측만으로',a.text);self.assertTrue(a.data['record']['final_validation']['passed'])
    def test_historical_document_filter_is_not_relaxed(self):
        a=self.ask('2023-06-12 기준 조류대발생 단계에서 기관별 조치는?')
        self.assertEqual(a.data['record']['evidence']['documents'],[]);self.assertIn('답변하지 못한 부분',a.text);self.assertNotEqual(a.data['record']['task_status']['management'],'complete')
    def test_version_question_does_not_retrieve_unrequested_stage_actions(self):
        a=self.ask('조류경보제 운영 매뉴얼의 서로 다른 연도 버전에서 관리기준이 다르면 어느 기준을 적용해야 하는가?')
        self.assertFalse(a.data['record']['evidence']['documents'])
    def test_versions_do_not_claim_verified_effectivity(self):
        a=self.ask('조류경보제 운영 매뉴얼 서로 다른 연도 버전에서 기준이 다르면 어느 기준을 적용해야 하나?')
        self.assertIn('효력 이력',a.text);self.assertIn('document_versions',[c['operation'] for c in a.data['record']['work_coverage'] if c['status']=='unavailable'])
    def test_retrieved_sources_without_requested_explanation_are_rejected(self):
        r=self.ask('조류대발생 단계에서 기관별 조치를 알려줘').data['record'];g=deepcopy(r);g['display_text']='문서만 검색했습니다.'
        self.assertIn('MANAGEMENT_EXPLANATION_MISSING',validate({'packet':json.loads(r['packet']),'task_status':r['task_status']},g)['issues'])
    def test_completion_coverage_tampering_is_rejected(self):
        r=self.ask('조류경보제 시료 채취 위치와 수심 및 분석 방법은?').data['record'];g=deepcopy(r);g['work_coverage']=[]
        self.assertIn('WORK_COVERAGE_MISMATCH',validate({'packet':json.loads(r['packet']),'task_status':r['task_status']},g)['issues'])

class ForecastWorkArithmeticTests(unittest.TestCase):
    def test_rank_is_grouped_by_asof_and_excludes_failures(self):
        q={'analysis':['rank_median'],'sites':['CS','HP','CHB']}
        r={'query':q,'calculations':[],'forecasts':[{'site':'CS','asof':'2023-06-12','id':'F1','q_cells':{'q0.5':10}},{'site':'HP','asof':'2023-06-12','id':'F2','q_cells':{'q0.5':20}}],'failures':[{'site':'CHB','asof':'2023-06-12'}]}
        c=calculate(r)[0];self.assertEqual([e['site'] for e in c['entries']],['HP','CS']);self.assertEqual(c['registered_sites'],3);self.assertEqual(c['failures'],1)
    def test_screen_excludes_exact_boundary_for_less_than(self):
        r={'query':{'analysis':['rank_change'],'sites':['CS','HP'],'screen':{'direction':'increase','observed_max':1000,'observed_max_inclusive':False,'delta_min':10}},'forecasts':[{'site':'CS','asof':'2023-06-12','id':'F1','q_cells':{'q0.5':1010}},{'site':'HP','asof':'2023-06-12','id':'F2','q_cells':{'q0.5':1010}}],'failures':[],'calculations':[{'site':'CS','asof':'2023-06-12','before':1000,'delta':10,'source_ids':['O1','F1']},{'site':'HP','asof':'2023-06-12','before':999,'delta':11,'source_ids':['O2','F2']}]}
        self.assertEqual([x['site'] for x in calculate(r)[0]['entries']],['HP'])
        r['query']['screen']['observed_max_inclusive']=True;self.assertEqual(len(calculate(r)[0]['entries']),2)
        r['query']['screen']['delta_min_inclusive']=False;self.assertEqual([x['site'] for x in calculate(r)[0]['entries']],['HP'])
    def test_compound_execution_includes_documents_and_validates(self):
        index=Index();index.emb=None
        from execution import Executor
        with patch('forecast_batch.ds.forecast_preflight',side_effect=fake_preflight),patch('forecast_batch.ds.prepare_forecast',side_effect=lambda r,p:p),patch('forecast_batch.ds.predict',side_effect=fake_predict):
            a=Assistant(classifier=None,selector=None,clock=lambda:date(2026,10,30),executor=Executor(index)).ask('칠서 2023-06-12 현재 관측값과 다음주 예측을 고려해 최신 관리문서로 기관별 대응계획을 작성해줘')
        r=a.data['record'];self.assertIn('forecasts',r['execution']);self.assertIn('documents',r['execution']);self.assertTrue(r['final_validation']['passed']);self.assertTrue(r['evidence']['forecast_calculations'])
        with patch('forecast_batch.ds.forecast_preflight',side_effect=fake_preflight),patch('forecast_batch.ds.prepare_forecast',side_effect=lambda r,p:p),patch('forecast_batch.ds.predict',side_effect=fake_predict):
            a=Assistant(classifier=None,selector=None,clock=lambda:date(2026,10,30),executor=Executor(index)).ask('칠서 2023-06-12 현재 녹조 상태와 다음주 전망을 종합해 최신 관리문서로 위험요인과 대응과제 3가지를 제시해줘')
        self.assertIn('[자료 기반 검토과제 3가지]',a.text);self.assertTrue(a.data['record']['evidence']['observations']);self.assertTrue(a.data['record']['final_validation']['passed'])
        with patch('forecast_batch.ds.forecast_preflight',side_effect=fake_preflight),patch('forecast_batch.ds.prepare_forecast',side_effect=lambda r,p:p),patch('forecast_batch.ds.predict',side_effect=fake_predict):
            a=Assistant(classifier=None,selector=None,clock=lambda:date(2026,10,30),executor=Executor(index)).ask('구미보와 칠서 2023-06-12 다음주 예측하고 최신 관리문서로 기관별 조치를 알려줘')
        self.assertTrue(a.data['record']['evidence']['documents']);self.assertFalse(any(d.get('section_segment')=='recreation' for d in a.data['record']['evidence']['documents']));self.assertIsNone(a.data['record']['evidence']['rule']['band']);self.assertTrue(a.data['record']['final_validation']['passed'])

if __name__=='__main__':unittest.main()
