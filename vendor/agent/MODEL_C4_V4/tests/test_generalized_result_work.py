"""Operation-level contracts, boundaries and independent branch execution."""
import json,unittest
from unittest.mock import patch
from question_understanding import Understanding,parse_changes
from conversation_state import ConversationState
from assistant import Assistant
from answer_validation import validate
from test_forecast_expansion import fake_preflight,fake_predict

class ResultWorkTests(unittest.TestCase):
    def parse(self,text):return Understanding().parse(text,ConversationState())
    def test_threshold_quantities_and_inequalities(self):
        from result_operations import calculate
        for sign,truth in [('이상',True),('이하',True),('초과',False),('미만',False)]:
            for value in [0,37,999.9,12000]:
                r=self.parse(f'해평 2023-08-07 기준 7일 후 조류 예측이 {value} cells/mL {sign}인지 알려줘')
                self.assertEqual(r['status'],'ready')
                f=fake_predict(fake_preflight(r));f['q_cells']['q0.5']=value
                self.assertEqual(calculate({'query':r['forecast_query'],'forecasts':[f]})[0]['passed'],truth)
    def test_ratio_requires_observation_and_preserves_zero(self):
        from result_operations import calculate
        for before in [0,11.5,780]:
            r=self.parse('칠서 2023-08-07 다음주 예측은 현재 관측값의 몇 배인가?')
            self.assertTrue(r['forecast_query']['compare_observation'])
            f=fake_predict(fake_preflight(r));f['q_cells']['q0.5']=51
            result={'query':r['forecast_query'],'forecasts':[f],'calculations':[{'id':'C1','site':'CS','asof':'2023-08-07','before':before,'source_ids':['O1','F1']}]}
            self.assertEqual(calculate(result)[0]['ratio'],51/before if before else None)
    def test_output_and_tamper_rejection(self):
        with patch('forecast_batch.ds.forecast_preflight',side_effect=fake_preflight),patch('forecast_batch.ds.prepare_forecast',side_effect=lambda r,p:p),patch('forecast_batch.ds.predict',side_effect=fake_predict):a=Assistant(classifier=None,selector=None).ask('칠서 2023-06-12 다음주 예측이 2000 cells/mL 이상인가?')
        self.assertIn('조건을 충족합니다',a.screen_text)
        record=a.data['record'];e={'packet':json.loads(record['packet']),'task_status':record['task_status']};e['packet']['evidence']['result_operations'][0]['passed']=False
        self.assertIn('RESULT_OPERATION_MISMATCH',validate(e,record)['issues'])
    def test_alternatives_and_joint_conditions(self):
        r=self.parse('칠서 2023-08-07 최근 2주 TP 15% 감소하는 경우와 35% 감소하는 경우 다음주 예측 비교')
        self.assertEqual(r['status'],'ready');self.assertEqual([c['changes'][0]['value'] for c in r['scenario_query']['cases']],[.85,.65])
        r=self.parse('칠서 2023-08-07 최근 2주 TP와 TN을 각각 15% 감소하면 다음주 예측')
        self.assertFalse(r.get('scenario_query'));self.assertEqual(len(r['scenario_changes']),2)
    def test_alternative_directions_do_not_bleed(self):
        self.assertEqual([c['value'] for c in parse_changes('최근 2주 TP 15% 감소하는 경우와 35% 증가하는 경우를 비교해줘')],[.85,1.35])
        self.assertEqual(parse_changes('최근 2주 TP 15% 높이면 다음주 예측은 낮아질까?')[0]['value'],1.15)
    def test_ambiguous_case_edit_does_not_collapse_alternatives(self):
        state=ConversationState();u=Understanding()
        r=u.parse('칠서 2023-08-07 최근 2주 TP 15% 감소하는 경우와 35% 감소하는 경우 다음주 예측 비교',state)
        state.remember(r,{})
        edited=u.parse('그럼 TP 5% 감소로 바꿔줘',state)
        self.assertEqual(edited['status'],'clarify');self.assertEqual(len(edited['scenario_query']['cases']),2)
    def test_conflict_still_clarifies(self):
        self.assertEqual(self.parse('칠서 2023-08-07 최근 2주 TP 15% 감소 35% 감소 다음주 예측')['status'],'clarify')
    def test_complex_grouping_is_not_silently_split(self):
        r=self.parse('칠서 2023-08-07 최근 2주 TN 10% 감소와 수온 1도 감소하는 경우와 TP 20% 감소하는 경우 다음주 예측 비교')
        self.assertEqual(r['status'],'clarify')
        self.assertIn('AMBIGUOUS_SCENARIO_GROUPS',[i['code'] for i in r['issues']])
    def test_independent_cases_and_partial_failure(self):
        from scenario_batch import run,render
        r=self.parse('칠서 2023-08-07 최근 2주 TP 15% 감소하는 경우와 35% 감소하는 경우 다음주 예측 비교');seen=[]
        def apply(p,changes):seen.append(p['value']);return {'value':p['value']*changes[0]['value'],'changes':changes}
        def predict(p,scenario=None):
            f=fake_predict(p);f['q_cells']['q0.5']=(scenario or p)['value'];f['applied_changes']=(scenario or {}).get('changes',[]);return f
        with patch('data_services.forecast_preflight',side_effect=fake_preflight),patch('data_services.prepare_forecast',side_effect=lambda r,p:dict(p,value=100)),patch('data_services.apply_scenario',side_effect=apply),patch('data_services.predict',side_effect=predict):batch=run(r)
        self.assertEqual(seen,[100,100]);self.assertEqual([c['changed'] for c in batch['comparisons']],[85,65]);self.assertEqual(batch['result_status'],'complete')
        batch['forecasts']=batch['forecasts'][:2];batch['comparisons']=batch['comparisons'][:1];self.assertIn('최저값을 확정하지','\n'.join(render(batch)[0]))
    def test_series_count_is_not_concentration(self):
        r=self.parse('해평 유해남조류 3회 연속 1300 cells/mL, 1600 cells/mL, 1800 cells/mL가 측정됐다면 조치를 알려줘')
        self.assertEqual(r['status'],'ready');self.assertEqual([v['value'] for v in r['supplied_values']],[1300,1600,1800])
    def test_technical_management_route(self):
        for text in ['정수장 활성탄의 접촉시간은 얼마나 확보하나?','조류 시료의 운반과 보관 온도는?','상수원 호소 수심이 3m일 때 채취 위치는?','정수장 슬러지 회수는 어떻게 하나?']:self.assertEqual(self.parse(text)['intent'],'management',text)

if __name__=='__main__':unittest.main()
