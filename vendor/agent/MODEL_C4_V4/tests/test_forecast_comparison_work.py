import json,unittest
from unittest.mock import patch
from assistant import Assistant
from answer_validation import validate
from test_forecast_expansion import fake_preflight,fake_predict

def prediction(p):
    f=fake_predict(p);f['q_cells']={'q0.2':619.381103515625,'q0.5':13364.8798828125,'q0.8':80132.5390625};return f

class ForecastComparisonWorkTests(unittest.TestCase):
    def setUp(self):
        self.patches=[patch('forecast_batch.ds.forecast_preflight',side_effect=fake_preflight),patch('forecast_batch.ds.prepare_forecast',side_effect=lambda r,p:p),patch('forecast_batch.ds.predict',side_effect=prediction)]
        for p in self.patches:p.start()
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
    def bot(self):return Assistant(classifier=None,selector=None)
    def test_future_observed_comparison_is_forecast_with_both_parents(self):
        a=self.bot().ask('2023-06-12 기준 칠서 7일 후 유해남조류 세포수는 현재 관측값보다 얼마나 증가하거나 감소하는가?');self.assertEqual(a.intent,'forecast');r=a.data['record'];self.assertEqual(r['task_status']['forecast'],'complete')
        c=r['evidence']['forecast_calculations'][0];self.assertEqual(c['before'],33499);self.assertEqual(c['after'],13364.8798828125);self.assertAlmostEqual(c['delta'],-20134.1201171875);self.assertIn('20,134 cells/mL 감소',a.text.split('예측 조건')[0]);self.assertIn('60.10%',a.text)
    def test_multi_site_comparison_keeps_separate_observation_ids(self):
        a=self.bot().ask('칠서와 해평 2023-06-12 기준 7일 후 유해남조류는 현재 관측값 대비 얼마나 증가하나?');ev=a.data['record']['evidence'];self.assertEqual(len(ev['forecast_calculations']),2);self.assertEqual(len({o['id'] for o in ev['observations']}),2);self.assertTrue(a.data['record']['final_validation']['passed'])
    def test_regular_forecast_does_not_add_an_observation_query(self):
        with patch('observation_service.run_query',side_effect=AssertionError('unrequested observation')):a=self.bot().ask('칠서 2023-06-12 다음주 녹조 예측')
        self.assertEqual(a.data['record']['evidence']['forecast_calculations'],[])
    def test_comparison_tampering_is_rejected(self):
        r=self.bot().ask('칠서 2023-06-12 다음주 녹조는 현재 관측값 대비 얼마나 감소해?').data['record'];e={'packet':json.loads(r['packet']),'task_status':r['task_status']};e['packet']['evidence']['forecast_calculations'][0]['delta']=1
        self.assertIn('FORECAST_COMPARISON_ARITHMETIC_MISMATCH',validate(e,r)['issues'])
    def test_explicit_plain_forecast_edit_clears_comparison_work(self):
        b=self.bot();b.ask('칠서 2023-06-12 다음주 녹조는 현재 관측값 대비 얼마나 감소해?')
        with patch('observation_service.run_query',side_effect=AssertionError('comparison not requested')):a=b.ask('비교 없이 기본 예측만 보여줘')
        self.assertEqual(a.data['record']['evidence']['forecast_calculations'],[])

if __name__=='__main__':unittest.main()
