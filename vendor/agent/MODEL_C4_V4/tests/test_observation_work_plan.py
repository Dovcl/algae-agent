import csv,math,unittest
from copy import deepcopy
from datetime import date
from unittest.mock import patch
import numpy as np
import config
from assistant import Assistant
from answer_validation import validate
from observation_service import run_query
from observation_analysis import calculate

class ObservationWorkPlanTests(unittest.TestCase):
    def bot(self,**kw):return Assistant(classifier=None,selector=None,clock=lambda:date(2026,10,29),**kw)
    def record(self,q):
        a=self.bot().ask(q);self.assertEqual(a.intent,'observation',a.text);self.assertTrue(a.data['record']['final_validation']['passed']);return a.data['record']
    def raw(self,site):
        from observation_catalog import registry
        with (config.ROOT/registry()[site]['path']).open(encoding='cp949') as f:return list(csv.DictReader(f))
    def test_explicit_basis_recent_change_uses_two_week_endpoints(self):
        r=self.record('2023-06-12 기준 칠서 최근 2주 동안 유해남조류 세포수는 얼마나 증가하거나 감소했나?')
        q=r['request']['observation_query'];self.assertEqual((q['start'],q['end']),('2023-05-29','2023-06-12'))
        c=r['evidence']['observation_analysis']['items'][0];self.assertEqual((c['before'],c['after'],c['delta']),(2602,33499,30897));self.assertAlmostEqual(c['percent'],30897/2602*100);self.assertIn('30,897',r['display_text'].split('관측 근거')[0])
    def test_recent_four_returns_four_original_dates_and_mixed_trend(self):
        r=self.record('칠서 2023-06-12 기준 최근 4회 유해남조류 측정값과 증감 추세 설명')
        self.assertEqual([o['date'] for o in r['evidence']['observations']],['2023-05-22','2023-05-29','2023-06-05','2023-06-12'])
        self.assertIn('증감이 섞여',r['display_text']);self.assertNotIn('2023-06-09',r['display_text'])
    def test_basis_is_invariant_under_clock_changes(self):
        q='칠서 2023-06-12 기준 최근 4주 유해남조류 측정은 몇 차례이며 간격은?'
        results=[]
        for clock in [date(2026,10,29),date(2030,1,1)]:
            r=Assistant(classifier=None,selector=None,clock=lambda:clock).ask(q).data['record'];results.append(r['evidence']['observation_analysis']['items'])
        self.assertEqual(results[0],results[1]);self.assertEqual(results[0][0]['count'],4);self.assertEqual(results[0][0]['interval_days'],[7,7,7])
    def test_calendar_month_peak_reports_original_date(self):
        r=self.record('칠서 2023-06-12 기준 최근 한 달간 세포수가 가장 높았던 날짜와 측정값')
        c=r['evidence']['observation_analysis']['items'][0];self.assertEqual(c['maximum'],33499);self.assertEqual(c['max_dates'],['2023-06-12'])
    def test_two_sites_difference_is_computed_from_both_sources(self):
        r=self.record('2023-06-12 기준 창녕함안보와 칠서의 최근 유해남조류 세포수는 얼마나 차이 나는가?')
        c=r['evidence']['observation_analysis']['items'][0];self.assertEqual(c['delta'],15061);self.assertEqual(len(c['source_ids']),2)
    def test_top_five_uses_all_registered_sites_and_leads_with_ranking(self):
        from observation_catalog import registry
        r=self.record('2023-06-12 기준 관리 대상 지점 중 유해남조류 세포수가 가장 높은 5개 지점은 어디인가?')
        expected=[]
        for site in registry():
            valid=[]
            for row in self.raw(site):
                if row['Date']>'2023-06-12':continue
                try:v=float(row[f'Cyanocell_{site}'])
                except ValueError:continue
                if math.isfinite(v) and v>=0:valid.append((row['Date'],v))
            if valid:expected.append((site,valid[-1][1]))
        expected.sort(key=lambda x:(-x[1],x[0]));a=r['evidence']['observation_analysis'];rank=next(c for c in a['items'] if c['operation']=='rank')
        self.assertEqual([(c['site'],c['value']) for c in rank['entries']],expected[:5]);self.assertIn('순위',r['display_text'].split('관측 근거')[0]);self.assertEqual(a['plan']['operations'],['rank'])
    def test_summary_expands_actual_main_indicators_without_prediction(self):
        r=self.record('2023-06-12 기준 칠서 주요 수질·기상 관측지표를 수치와 측정일을 포함해 요약해줘')
        self.assertEqual(len(r['evidence']['observations']),7);self.assertNotIn('forecast',r['evidence']);self.assertIn('관측 근거',r['display_text'])
    def test_latest_age_is_computed_against_explicit_basis(self):
        r=self.record('2023-06-12 기준 칠서 가장 최근 관측자료는 며칠 전 자료이며 얼마나 최신인가?')
        c=next(c for c in r['evidence']['observation_analysis']['items'] if c['operation']=='freshness');self.assertEqual(c['age_days'],0)
    def test_co_trend_is_paired_and_matches_independent_numpy(self):
        r=self.record('2023-06-12 기준 칠서 최근 Chl-a와 유해남조류 세포수는 비슷한 변화 경향인가?')
        c=next(c for c in r['evidence']['observation_analysis']['items'] if c['operation']=='co_trend');raw=[x for x in self.raw('CS') if x['Date'] in c['paired_dates']]
        expected=np.corrcoef([float(x['Chla_CS']) for x in raw],[float(x['Cyanocell_CS']) for x in raw])[0,1];self.assertAlmostEqual(c['pearson'],expected);self.assertEqual(c['count'],4)
    def test_quality_reports_missing_without_substituting_zero(self):
        fixture={'site':'CS','name':'칠서','source':'fixture','version':'v','catalog_version':'c','units':{'WT':'°C'},'columns':{'WT':'WT_CS'},'invalid':{},'rows':{'2023-06-05':{'WT':None},'2023-06-12':{'WT':0}}}
        with patch('observation_service.load_site',return_value=fixture):
            r=self.record('칠서 2023-06-12 기준 최근 2회 수온 결측 여부를 확인해줘')
        c=r['evidence']['observation_analysis']['items'][0];self.assertEqual(c['missing_dates'],['2023-06-05']);self.assertEqual(c['valid_count'],1)
    def test_missing_endpoint_blocks_change_and_marks_partial(self):
        fixture={'site':'CS','name':'칠서','source':'fixture','version':'v','catalog_version':'c','units':{'WT':'°C'},'columns':{'WT':'WT_CS'},'invalid':{},'rows':{'2023-06-05':{'WT':None},'2023-06-12':{'WT':3}}}
        with patch('observation_service.load_site',return_value=fixture):r=self.record('칠서 2023-06-12 기준 최근 2회 수온 증감량')
        self.assertNotEqual(r['task_status']['observation'],'complete');self.assertIsNone(r['evidence']['observation_analysis']['items'][0].get('delta'))
    def test_calculation_tampering_fails_final_validator(self):
        r=self.record('칠서 2023-06-12 기준 최근 2주 유해남조류 증감량');execution={'packet':__import__('json').loads(r['packet']),'task_status':r['task_status']}
        execution['packet']['evidence']['observation_analysis']['items'][0]['delta']=1
        self.assertFalse(validate(execution,r)['passed']);self.assertIn('OBSERVATION_ANALYSIS_MISMATCH',validate(execution,r)['issues'])
    def test_exaone_can_plan_only_grounded_allowlisted_operations(self):
        calls=[]
        def model(system,text,schema,budget):
            calls.append(system);return {'operations':[{'operation':'change','quote':__import__('json').loads(text)['question']}]},{'raw_output':'plan','tokens':{'prompt':1,'output':1}}
        b=Assistant(classifier=model,selector=None);a=b.ask('칠서 2023-06-12 기준 최근 2주 유해남조류 증감량');p=a.data['request']['observation_query']['analysis'];self.assertEqual(p['plan_source'],'exaone');self.assertTrue(calls)
    def test_ungrounded_model_plan_cannot_change_numeric_slots(self):
        def model(*args):return {'operations':[{'operation':'rank','quote':'없는 질문'}]},{}
        a=Assistant(classifier=model,selector=None).ask('칠서 2023-06-12 기준 최근 2주 유해남조류 증감량');q=a.data['request']['observation_query'];self.assertEqual(q['analysis']['plan_source'],'rules_after_semantic_failure');self.assertEqual(q['sites'],['CS']);self.assertEqual(q['end'],'2023-06-12')
    def test_explanation_model_cannot_inject_new_values_or_drop_work(self):
        def model(*args):return {'lead_ids':['C999'],'invented':'농도999999'},{}
        a=Assistant(classifier=None,selector=model).ask('칠서 2023-06-12 기준 최근 2주 유해남조류 증감량과 추세')
        self.assertNotIn('999999',a.text)
        self.assertEqual(a.data['record']['status'],'partial')
        self.assertEqual(a.data['record']['answer_generation']['status'],'evidence_only')
        self.assertIn('30,897',a.text);self.assertIn('확보한 근거 직접 표시',a.text)
        # Tool facts are explicitly labeled as direct evidence, not a generated answer.
        internal=a.data['record']['template_answer']['display_text']
        self.assertIn('30,897',internal);self.assertIn('증감이 섞여',internal)
    def test_seasonal_query_does_not_silently_return_one_latest_value(self):
        a=self.bot().ask('칠서 2023-06-12 기준 최근 유해남조류 변화가 과거 같은 계절과 비교하면 어떤가?');self.assertEqual(a.intent,'clarify');self.assertNotIn('record',a.data)
    def test_seasonal_period_reply_executes_two_exact_windows(self):
        b=self.bot();b.ask('칠서 2023-06-12 유해남조류 변화가 과거 같은 계절과 비교하면 어떤가?');a=b.ask('2023년 3~5월과 2022년 3~5월');self.assertEqual(a.intent,'observation',a.text)
        c=a.data['record']['evidence']['observation_analysis']['items'][0]
        raw=self.raw('CS')
        for p in c['periods']:
            valid=[float(x['Cyanocell_CS']) for x in raw if p['start']<=x['Date']<=p['end'] and x['Cyanocell_CS'].lower() not in ('','nan')]
            self.assertEqual(p['count'],len(valid));self.assertAlmostEqual(p['mean'],sum(valid)/len(valid));self.assertEqual(p['maximum'],max(valid))
        self.assertTrue(all(x['date'][5:7] in ('03','04','05') for x in a.data['record']['evidence']['observations']))
    def test_date_and_variable_replies_preserve_recent_record_work(self):
        b=self.bot();b.ask('칠서 2023-06-12 기준 최근 4회 유해남조류 추세');a=b.ask('2023-06-05');self.assertEqual(a.data['request']['observation_query']['mode'],'last_n');self.assertEqual(len(a.data['record']['evidence']['observations']),4)
        a=b.ask('총인도 추가해줘');self.assertEqual(set(a.data['request']['observation_query']['variables']),{'Cyanocell','TP'});self.assertEqual(a.data['request']['observation_query']['end'],'2023-06-05')
    def test_exaone_cannot_add_freshness_to_override_explicit_four_records(self):
        import json
        def model(system,text,schema,budget):return {'operations':[{'operation':'freshness','quote':json.loads(text)['question']}]},{}
        a=Assistant(classifier=model,selector=None).ask('칠서 2023-06-12 최근 4회 유해남조류 추세');q=a.data['request']['observation_query'];self.assertEqual(q['mode'],'last_n');self.assertEqual(q['analysis']['last_n'],4);self.assertEqual(len(a.data['record']['evidence']['observations']),4)
    def test_semantic_window_count_is_grounded_in_korean_number_quote(self):
        import json
        def model(system,text,schema,budget):
            q=json.loads(text)['question'];return {'operations':[{'operation':'trend','quote':q}],'window':{'kind':'last_n','count':4,'unit':'record','quote':q}},{}
        a=Assistant(classifier=model,selector=None).ask('칠서 2023-06-12 지난 네 번 측정한 세포수 흐름');self.assertEqual(a.data['request']['observation_query']['analysis']['last_n'],4);self.assertEqual(a.data['request']['observation_query']['analysis']['plan_source'],'exaone')
    def test_missing_middle_pairs_do_not_imply_constant_trend(self):
        fixture={'site':'CS','name':'칠서','source':'fixture','version':'v','catalog_version':'c','units':{'WT':'°C'},'columns':{'WT':'WT_CS'},'invalid':{},'rows':{'2023-05-29':{'WT':1},'2023-06-05':{'WT':None},'2023-06-12':{'WT':2}}}
        with patch('observation_service.load_site',return_value=fixture):r=self.record('칠서 2023-06-12 기준 최근 3회 수온 추세')
        c=r['evidence']['observation_analysis']['items'][0];self.assertEqual(c['delta'],1);self.assertEqual(c['status'],'partial');self.assertIn('인접 관측쌍이 없어',c['message']);self.assertNotIn('관측값은 같습니다',c['message'])
    def test_quality_can_be_complete_when_all_requested_values_are_missing(self):
        fixture={'site':'CS','name':'칠서','source':'fixture','version':'v','catalog_version':'c','units':{'WT':'°C'},'columns':{'WT':'WT_CS'},'invalid':{},'rows':{'2023-06-05':{'WT':None},'2023-06-12':{'WT':None}}}
        with patch('observation_service.load_site',return_value=fixture):r=self.record('칠서 2023-06-12 기준 최근 2회 수온 결측 확인')
        self.assertEqual(r['task_status']['observation'],'complete');self.assertEqual(len(r['evidence']['observation_analysis']['items'][0]['missing_dates']),2)
    def test_interval_comparison_does_not_silently_drop_dates_after_fifty(self):
        from datetime import timedelta
        days=[(date(2023,1,2)+timedelta(days=7*i)).isoformat() for i in range(52)]
        def fixture(site):return {'site':site,'name':site,'source':'fixture_'+site,'version':'v','catalog_version':'c','units':{'WT':'°C'},'columns':{'WT':'WT_'+site},'invalid':{},'rows':{d:{'WT':10+i if site=='CS' else 2*i} for i,d in enumerate(days)}}
        with patch('observation_service.load_site',side_effect=fixture):r=self.record('칠서와 해평 2023년 수온의 차이는?')
        items=r['evidence']['observation_analysis']['items'];self.assertEqual([c['date'] for c in items],days)
        for i,c in enumerate(items):self.assertEqual(c['delta'],10-i)
    def test_excessive_pair_work_is_reported_instead_of_silently_truncated(self):
        r=self.record('모든 지점 2023년 유해남조류 세포수의 차이는?');self.assertNotEqual(r['task_status']['observation'],'complete');self.assertIn('2,000건을 초과',r['display_text']);self.assertEqual(r['evidence']['observation_analysis']['coverage'][0]['status'],'unavailable')

if __name__=='__main__':unittest.main()
