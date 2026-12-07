"""Counterexamples to accidental success on a fixed questionnaire."""
import json,unittest
from copy import deepcopy
from datetime import date
from unittest.mock import patch
from question_understanding import Understanding
from conversation_state import ConversationState
from observation_filters import selection,selected_rows
from observation_service import run_query

class CompositionTests(unittest.TestCase):
    def parse(self,q):return Understanding(clock=lambda:date(2026,11,10)).parse(q,ConversationState())
    def test_observation_predicate_boundaries_missing_and_units(self):
        for var,unit in [('총인','mg/L'),('수온','℃'),('유해남조류','cells/mL')]:
            for word,expected in [('이상',[10,20]),('초과',[20]),('이하',[0,10]),('미만',[0])]:
                with self.subTest(var=var,word=word):
                    r=self.parse(f'해평 2022년 4월 {var} 10 {unit} {word}인 날짜와 값 알려줘')
                    self.assertEqual(r['status'],'ready',r['issues']);q=r['observation_query'];v=q['variables'][0]
                    rows=[dict(id=f'O{i}',variable=v,value=n,status='ok' if n is not None else 'empty') for i,n in enumerate([0,10,20,None])]
                    result={'query':q,'rows':rows};result['selection']=selection(result)
                    self.assertEqual([x['value'] for x in selected_rows(result)],expected)
                    self.assertEqual(result['selection']['unknown'],1)
        r=self.parse('해평 2022년 4월 총인 50 ug/L 이상인 날짜 알려줘')
        self.assertEqual(r['observation_query']['value_filter']['tests'][0]['value'],.05)
    def test_predicate_intersection_union_empty_and_aggregate(self):
        for phrase,expected in [('10 이상 20 미만',[10]),('10 미만 또는 20 이상',[0,20]),('25 이상',[])]:
            r=self.parse(f'해평 2022년 4월 총질소 {phrase}인 값의 평균 알려줘')
            self.assertEqual(r['status'],'ready',r['issues']);q=r['observation_query']
            fixture={'name':'낙동강 해평','source':'fixture','version':'fixture','catalog_version':'fixture','columns':{'TN':'TN_HP'},'units':{'TN':'mg/L'},'invalid':{},'rows':{f'2022-04-{d:02}':{'TN':v} for d,v in [(4,0),(11,10),(18,20),(25,None)]}}
            with patch('observation_service.load_site',return_value=fixture):result=run_query(r)
            self.assertEqual([x['value'] for x in selected_rows(result)],expected)
            self.assertEqual(result['summaries'][0]['value'],sum(expected)/len(expected) if expected else None)
            self.assertEqual(result['n_empty'],1)
            self.assertEqual(len(result['rows']),4)  # preserve excluded original evidence
    def test_invalid_or_ambiguous_filter_does_not_run_unfiltered(self):
        for q in ['해평 2022년 4월 수온과 총인 10 이상 날짜 알려줘','해평 2022년 4월 수온 10 mg/L 이상 날짜 알려줘','해평 2022년 4월 총인 10 이상 또는 20 이하 그리고 5 미만 날짜 알려줘']:
            self.assertEqual(self.parse(q)['status'],'clarify',q)
    def test_short_second_asof_and_invalid_short_date(self):
        for site in ['해평','칠곡보']:
            for year in [2022,2023]:
                r=self.parse(f'{site} {year}년 8월 7일 기준 예측과 8월 14일 기준 예측에서 각각 7일 뒤 농도가 어떻게 달라졌나?')
                self.assertEqual(r['status'],'ready',r['issues']);q=r['forecast_query']
                self.assertEqual(q['asof_dates'],[f'{year}-08-07',f'{year}-08-14']);self.assertIn('compare_dates',q['result_operations'])
        self.assertEqual(self.parse('해평 2023년 2월 20일 기준과 2월 30일 기준 각각 다음주 예측 비교')['status'],'clarify')
    def test_shared_condition_vs_alternative_scope(self):
        for amount in [5,17,30]:
            for suffix in ['기존 조건과 비교해줘','기존 조건과 비교해서 어떻게 돼?','어떻게 달라지나?','기본 예측보다 감소하나?']:
                r=self.parse(f'해평 2023-08-21 최근 2주 TN과 TP를 각각 {amount}%씩 낮추면 다음주 예측은 {suffix}')
                self.assertEqual(r['status'],'ready',r['issues']);self.assertFalse(r.get('scenario_query'));self.assertEqual(len(r['scenario_changes']),2)
            r=self.parse(f'해평 2023-08-21 최근 2주 TN만 {amount}% 낮추는 경우와 TP만 {amount}% 낮추는 경우 다음주 예측 비교')
            self.assertEqual(len(r['scenario_query']['cases']),2)
    def test_partial_rank_and_ties_do_not_invent_winner(self):
        from forecast_analysis import render
        item={'id':'C1','operation':'rank_median','asof':'2023-08-21','entries':[{'site':'HP','value':10}],'registered_sites':2,'evaluated_count':1,'failures':1}
        text='\n'.join(render({'query':{},'analysis':[item]})[0]);self.assertIn('확정할 수 없습니다',text);self.assertNotIn('가장 큰 지점은',text)
        item['entries'].append({'site':'CS','value':10});item['evaluated_count']=2;item['failures']=0
        self.assertIn('공동',render({'query':{},'analysis':[item]})[0][0])
    def test_conditional_sequences_and_current_stage(self):
        from rule_engine import evaluate,sequence_explanation
        for values,expected in [('1600 cells/mL와 2500 cells/mL','하향'),('1000 cells/mL와 10000 cells/mL','확인되지'),('500 cells/mL와 900 cells/mL','해제 수치')]:
            r=self.parse(f'해평에 경계 경보가 발령된 상태에서 유해남조류가 2회 연속 {values}라면 경보 단계와 조치는?')
            self.assertEqual(r['status'],'ready',r['issues'])
            v=r['supplied_values'][-1];rule=evaluate(r,dict(v,id='U1'),[{'doc':'DOC02.json'}])
            self.assertIn(expected,sequence_explanation(rule)[0]);self.assertEqual(rule['actual_alert_issued'],'unknown')
        r=self.parse('해평 유해남조류가 3회 연속 1600 cells/mL와 2500 cells/mL일 때 조치는?')
        self.assertEqual(r['status'],'clarify')
    def test_applicability_comparison_and_ordinary_multisite_ambiguity(self):
        r=self.parse('칠곡보 유해남조류가 16000 cells/mL라면 해평과 동일한 경보 기준을 적용할 수 있나?')
        self.assertEqual(r['status'],'ready',r['issues']);self.assertEqual(set(r['management']['comparison_sites']),{'CGB','HP'})
        self.assertEqual(self.parse('칠곡보와 해평의 유해남조류가 16000 cells/mL일 때 조치는?')['status'],'clarify')
    def test_filter_edit_and_removal_preserve_observation_context(self):
        u=Understanding();state=ConversationState()
        for question,expected in [('해평 2023년 9월 총인 0.05 mg/L 이상 관측값',.05),('그럼 0.1 mg/L 미만은?',.1),('조건 없이 전체 값 보여줘',None)]:
            r=u.parse(question,state);self.assertEqual(r['intent'],'observation');self.assertEqual(r['status'],'ready',r['issues'])
            q=r['observation_query'];self.assertEqual(q['sites'],['HP']);self.assertEqual(q['variables'],['TP']);self.assertEqual(q['start'],'2023-09-01')
            self.assertEqual(q.get('value_filter',{}).get('tests',[{}])[0].get('value'),expected);state.remember(r,{})

if __name__=='__main__':unittest.main()
