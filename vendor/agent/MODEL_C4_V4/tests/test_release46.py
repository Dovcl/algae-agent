import unittest
from assistant import Assistant
from claim_guard import role_errors,complete_dates
from grounding_contract import required_results
from forecast_context import comparison_day
from grounded_response import check_and_render


class Release46(unittest.TestCase):
    def parse(self,text):
        return Assistant(classifier=None).parse(text)

    def test_calendar(self):
        r=self.parse('강동대교에서 2023년 4월 3일과 10일, 17일의 수온을 비교해 줘.')
        self.assertEqual(r['observation_query']['dates'],['2023-04-03','2023-04-10','2023-04-17'])

    def test_time(self):
        r=self.parse('칠곡보에서 2023년 4월 17일을 대상으로 7일 앞서 예측한 유해남조류 세포수와 기온 예보값, 기준일을 알려줘.')
        self.assertEqual(r['status'],'ready')
        self.assertEqual(r['time']['asof'],'2023-04-10')
        r=self.parse('칠곡보 2023-04-10 기준 7일 후 유해남조류 세포수 예측값과 예측 대상일의 실측값을 비교해 줘.')
        self.assertEqual(comparison_day(r['forecast_query'],'a','t'),'t')
        self.assertEqual(self.parse('칠곡보 2023-04-10 기준 수온을 예측해줘.')['status'],'unsupported')

    def test_r(self):
        ev={'rule':{'id':'R1','reason':'관찰지점에는 경보 기준을 적용하지 않습니다.'}}
        facts=[]
        req=required_results({'tasks':['management']},ev,facts)
        self.assertTrue(req[0]['text'])
        self.assertEqual(facts[0]['source_ids'],['R1'])

    def test_supplied(self):
        r=self.parse('경보가 없는 광진교에서 처음 13000 cells/mL로 관측했고 다음 주 예측값은 16000 cells/mL라면 경계 발령 기준을 충족하는가?')
        self.assertEqual(r['tasks'],['management'])
        self.assertEqual([x['value'] for x in r['supplied_values']],[13000])
        self.assertEqual(r['management']['current_stage'],'없음')

    def test_sources(self):
        r=self.parse('2023년 7월 17일 기준 최근 2주간 상류 구미보의 방류량만 5% 늘리면 칠곡보의 세포수 예측값은?')
        self.assertEqual(r['site'],'CGB')
        self.assertEqual(r['scenario_changes'][0]['column_scope'],'upstream')

    def test_cases(self):
        r=self.parse('2023-07-17 기준 강동대교에서 최근 2주간 총인 농도를 5% 낮춘 경우와 여기에 수온을 2℃ 높인 경우 7일 후 예측값을 비교해줘.')
        self.assertEqual([[c['variable'] for c in x['changes']] for x in r['scenario_query']['cases']],[['TP'],['TP','WT']])

    def test_signed(self):
        ctx={'facts':[{'source_ids':['C1'],'text':'차이는 0.125 cells/mL 감소입니다.'}],
             'tool_results':{'comparisons':[dict(source_id='C1',delta='-0.125',direction='decrease')]},
             'required_results':[{'source_ids':['C1'],'text':'-0.125 cells/mL'}],
             'criteria':[],'documents':[],'limitations':[],'tasks':['scenario'],'question':'변화량은?'}
        for text in ('변화량은 −0.125 cells/mL입니다.','차이는 0.125 cells/mL 감소입니다.'):
            self.assertFalse(check_and_render({'paragraphs':[dict(citations=['C1'],text=text)]},ctx)[1])
        self.assertTrue(check_and_render({'paragraphs':[dict(citations=['C1'],text='차이는 0.125 cells/mL 증가입니다.')]},ctx)[1])

    def test_precision(self):
        from answer_generation import scenario_value
        self.assertNotEqual(scenario_value(7.12),scenario_value(7.30))
        self.assertEqual(scenario_value(1000),'1,000')
        self.assertEqual(scenario_value(0),'0')
        self.assertEqual(scenario_value(7.1456123),'7.145612')

    def test_binding(self):
        tools={'forecasts':[dict(site='CGB',source_id='F1',asof='2023-07-17',target_date='2023-07-24',role='baseline',prediction='230')],
               'comparisons':[dict(source_id='C1',delta='-20',direction='decrease')]}
        def check(s):return role_errors(s,['F1','C1'],{'tool_results':tools})
        self.assertFalse(check('기준일은 2023년 7월 17일, 예측값은 230 cells/mL로 20 cells/mL 감소했습니다.'))
        self.assertTrue(check('대상일은 2023년 7월 17일입니다.'))
        self.assertTrue(check('변화량은 230 cells/mL, 예측값은 20 cells/mL입니다.'))
        self.assertTrue(check('변화가 없습니다.'))
        self.assertTrue(check('해평 예측값은 230 cells/mL입니다.'))
        self.assertEqual(complete_dates('7월 17일',{'2023-07-17'}),'2023-07-17')
