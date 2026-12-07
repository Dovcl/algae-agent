import csv,json,math,tempfile,unittest
from pathlib import Path
from datetime import date
from unittest.mock import patch,Mock
from contextlib import contextmanager
import config
from assistant import Assistant
from observation_catalog import registry,load_site,CatalogError
from observation_service import run_query
from question_understanding import Understanding
from conversation_state import ConversationState
from query_router import build_plan
from execution import Executor

class ExpandedObservationTests(unittest.TestCase):
    def parse(self,text,state=None):return Understanding(clock=lambda:date(2026,10,28)).parse(text,state or ConversationState())
    def execute(self,text):
        r=self.parse(text);self.assertEqual(r['status'],'ready',r['clarification_questions'])
        return Executor().run(build_plan(r),r)['packet']['evidence']['observation_result']
    def raw(self,site,var,start,end):
        m=registry()[site]
        with (config.ROOT/m['path']).open(encoding='cp949') as f:
            rows=[r for r in csv.DictReader(f) if start<=r['Date']<=end]
        return [float(r[f'{var}_{site}']) for r in rows if r[f'{var}_{site}'].lower() not in ('','nan')]

    def test_multi_site_variable_and_discrete_dates(self):
        result=self.execute('칠서와 해평 2023-06-05와 2023-06-12 수온과 총인 관측값')
        self.assertEqual(len(result['rows']),8)
        for row in result['rows']:
            self.assertEqual(row['value'],self.raw(row['site'],row['variable'],row['date'],row['date'])[0])
            self.assertEqual(row['column'],f'{row["variable"]}_{row["site"]}')
    def test_period_and_all_supported_aggregates_match_raw_csv(self):
        for word,op in [('평균','mean'),('최솟값','min'),('최댓값','max'),('합계','sum'),('관측 개수','count')]:
            result=self.execute(f'칠서와 해평 2023년 6월 수온과 총인 {word}')
            self.assertEqual(len(result['summaries']),4)
            for summary in result['summaries']:
                values=self.raw(summary['site'],summary['variable'],'2023-06-01','2023-06-30')
                expected={'mean':sum(values)/len(values),'min':min(values),'max':max(values),'sum':sum(values),'count':len(values)}[op]
                self.assertAlmostEqual(summary['value'],expected)
    def test_monthly_grouping_and_partial_coverage(self):
        result=self.execute('칠서 2023년 1월부터 3월까지 총인 월별 평균')
        self.assertEqual([s['period'] for s in result['summaries']],['2023-01','2023-02','2023-03'])
        for s in result['summaries']:
            values=self.raw('CS','TP',s['period']+'-01',s['period']+'-31')
            if values:self.assertAlmostEqual(s['value'],sum(values)/len(values))
            else:self.assertIsNone(s['value'])
        result=self.execute('칠서 2010년부터 2023년까지 수온 평균')
        self.assertTrue(result['warnings']);self.assertEqual(result['result_status'],'partial')
    def test_nulls_are_excluded_and_counts_are_visible(self):
        result=self.execute('칠서와 해평 2023년 7월 수온 평균')
        self.assertTrue(any(s['n_missing'] for s in result['summaries']))
        for s in result['summaries']:
            values=self.raw(s['site'],'WT','2023-07-01','2023-07-31')
            self.assertAlmostEqual(s['value'],sum(values)/len(values));self.assertEqual(s['n_valid'],len(values))
    def test_source_word_does_not_cancel_requested_statistic(self):
        result=self.execute('칠서 2023-06-01부터 2023-06-30까지 총인 최솟값을 원자료로 확인해 줘')
        self.assertEqual(result['query']['aggregate'],'min')
        self.assertAlmostEqual(result['summaries'][0]['value'],min(self.raw('CS','TP','2023-06-01','2023-06-30')))
    def test_latest_cutoff_per_variable(self):
        result=self.execute('칠서와 해평 2021-03-01 기준 가장 최근 수온과 총인 관측값')
        self.assertEqual(len(result['rows']),4)
        self.assertTrue(all(r['date']<='2021-03-01' for r in result['rows']))
    def test_malformed_or_missing_mapping_returns_partial(self):
        result=self.execute('강정·고령과 칠서 2023-06-12 기온과 총인 관측값')
        self.assertTrue(result['failures']);self.assertEqual(result['result_status'],'partial')
        self.assertFalse(any(r['site']=='GJGR' and r['variable']=='Temp' for r in result['rows']))
    def test_data_sites_without_tft_are_queryable(self):
        result=self.execute('HNDG 2023-06-12 수온 관측값')
        self.assertEqual(result['rows'][0]['site'],'HNDG');self.assertEqual(result['rows'][0]['column'],'WT_HNDG')
    def test_long_conversation_edits_do_not_change_unmentioned_conditions(self):
        b=Assistant(classifier=None,selector=None)
        b.ask('칠서와 해평 2023년 6월 수온과 총인 평균')
        for _ in range(3):b.ask('안녕');b.ask('뭐해')
        a=b.ask('그럼 7월은?');q=a.data['request']['observation_query']
        self.assertEqual((q['sites'],q['variables'],q['start']),(['CS','HP'],['WT','TP'],'2023-07-01'))
        a=b.ask('총질소도 추가해줘');self.assertEqual(a.data['request']['observation_query']['variables'],['WT','TP','TN'])
        a=b.ask('해평은 빼고');self.assertEqual(a.data['request']['observation_query']['sites'],['CS'])
        a=b.ask('집계 말고 원자료 보여줘');self.assertEqual(a.data['request']['observation_query']['aggregate'],'rows')
        a=b.ask('그 다음 달은?');self.assertEqual(a.data['request']['observation_query']['start'],'2023-08-01')
    def test_full_new_request_resets_aggregate(self):
        b=Assistant(classifier=None,selector=None);b.ask('칠서 2023년 6월 총인 평균')
        a=b.ask('모든 지점의 2023-06-12 총인 비교')
        self.assertEqual(a.data['request']['observation_query']['aggregate'],'rows')
        self.assertEqual(len(a.data['request']['observation_query']['sites']),len(registry()))
    def test_forecast_after_multi_site_query_cannot_choose_first_site(self):
        b=Assistant(classifier=None,selector=None);b.ask('칠서와 해평 2023-06-12 총인 관측값')
        a=b.ask('그럼 다음주 녹조 예측해줘')
        self.assertEqual(a.intent,'clarify');self.assertIsNone(a.data['request']['site'])
        self.assertIn('AMBIGUOUS_REFERENCE_SITE',[x['code'] for x in a.data['request']['issues']])
    def test_unrelated_text_does_not_execute_or_forget_observation(self):
        b=Assistant(classifier=None,selector=None);b.ask('칠서 2023-06-12 수온')
        prior=b.state.last_observation_request
        with patch('assistant.c4.execute',side_effect=AssertionError('unrelated text executed lookup')):
            a=b.ask('ㅋㅋㅋㅋ');self.assertEqual(a.data['request']['intent'],'unknown')
        self.assertEqual(b.state.last_observation_request,prior)
        a=b.ask('같은 날 해평은?');self.assertEqual(a.data['request']['observation_query']['sites'],['HP'])
    def test_same_day_after_latest_uses_verified_date(self):
        b=Assistant(classifier=None,selector=None);a=b.ask('칠서 가장 최근 총인 관측값')
        observed=a.data['record']['evidence']['observations'][0]['date']
        a=b.ask('같은 날 해평 총인도 보여줘')
        self.assertEqual(a.data['request']['observation_query']['dates'],[observed])
    def test_typo_requires_confirmation_and_preserves_date(self):
        b=Assistant(classifier=None,selector=None);a=b.ask('칠셔 2023-06-12 수온')
        self.assertEqual(a.intent,'clarify');self.assertEqual(a.data['request']['observation_query']['site_candidates'],['CS'])
        a=b.ask('네');self.assertEqual(a.data['request']['site'],'CS');self.assertEqual(a.data['request']['time']['observation_date'],'2023-06-12')
    def test_unknown_metric_never_defaults_to_algae(self):
        r=self.parse('칠서 2023-06-12 pH와 수온 관측값')
        self.assertNotEqual(r['status'],'ready');self.assertFalse(build_plan(r)['nodes'])
    def test_no_year_invalid_date_reversed_range_ask_for_clarification(self):
        for text,code in [('칠서 6월 12일 수온','MISSING_YEAR'),('칠서 2023-02-30 수온','INVALID_DATE'),('칠서 2023-06-30부터 2023-06-01까지 총인','REVERSED_RANGE')]:
            r=self.parse(text);self.assertIn(code,[x['code'] for x in r['issues']]);self.assertFalse(build_plan(r)['nodes'])
    def test_relative_dates_and_inherited_year_are_disclosed(self):
        b=Assistant(classifier=None,selector=None,clock=lambda:date(2026,10,28));b.ask('칠서 2023년 6월 수온 평균')
        a=b.ask('7월 3일은?');self.assertEqual(a.data['request']['observation_query']['dates'],['2023-07-03'])
        self.assertIn('2023년',a.text)
        a=b.ask('어제 칠서 수온 관측값');self.assertIn('2026-10-27',a.text)
    def test_large_output_is_explicitly_exported(self):
        result=self.execute('칠서 2023년 수온과 총인 원자료')
        self.assertGreater(len(result['rows']),50);self.assertTrue(Path(result['export']).exists())
        with Path(result['export']).open(encoding='utf-8-sig') as f:self.assertEqual(len(list(csv.DictReader(f))),len(result['rows']))
    def test_too_large_query_fails_without_silent_truncation(self):
        r=self.parse('모든 지점 2010년부터 2023년까지 수온과 총인 원자료')
        out=Executor().run(build_plan(r),r)
        self.assertEqual(out['task_status']['observation'],'unavailable')
        self.assertTrue(any(f['code']=='QUERY_TOO_LARGE' for f in out['packet']['failures']))
    def test_semantic_variable_proposal_is_confirmed_not_executed(self):
        fake=lambda *a:({'intent':'observation','variable':'TP','quote':'인의 양'},{'raw_output':'proposal'})
        b=Assistant(classifier=fake,selector=None);a=b.ask('칠서 2023-06-12 인의 양을 조회해줘')
        self.assertEqual(a.intent,'clarify');self.assertEqual(a.data['request']['observation_query']['variable_candidates'],['TP'])
        a=b.ask('네');self.assertEqual(a.data['request']['target_variable'],'TP')
        fake=lambda *a:({'intent':'observation','variable':'TP','quote':'원문에 없는 말'},{})
        r=Understanding(fake).parse('칠서 2023-06-12 뭔가 조회해줘',ConversationState())
        self.assertNotEqual(r['status'],'ready')
    def test_confirming_proposed_addition_keeps_existing_variable(self):
        fake=lambda *a:({'intent':'observation','variable':'TP','quote':'인의 양'},{'raw_output':'proposal'})
        b=Assistant(classifier=fake,selector=None);b.ask('칠서 2023-06-12 수온')
        a=b.ask('인의 양도 변수로 추가해줘');self.assertEqual(a.intent,'clarify')
        a=b.ask('네');self.assertEqual(a.data['request']['observation_query']['variables'],['WT','TP'])
        b=Assistant(classifier=None,selector=None);b.ask('칠서 2023-06-12 수온')
        a=b.ask('확인 못한 변수도 추가해줘');self.assertEqual(a.intent,'clarify')
        a=b.ask('총인(TP)');self.assertEqual(a.data['request']['observation_query']['variables'],['WT','TP'])
    @contextmanager
    def fixture(self,body):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            root=Path(tmp);folder=root/'DATA';folder.mkdir();p=folder/'x.csv';p.write_text(body,encoding='cp949')
            meta={'X':{'name':'시험 지점','path':'DATA/x.csv','encoding':'cp949','header':['Date','WT_X','TP_X'],'columns':{'WT':'WT_X','TP':'TP_X'},'units':{'WT':'°C','TP':'mg/L'}}}
            with patch('observation_catalog.registry',return_value=meta),patch.object(config,'ROOT',root),patch.object(config,'DATA_DIR',folder):yield p
    def test_appended_values_change_hash_and_are_read(self):
        with self.fixture('Date,WT_X,TP_X\n2023-06-05,1,0.1\n') as path:
            a=load_site('X');path.write_text(path.read_text()+'2023-06-12,2,0.2\n')
            b=load_site('X');self.assertNotEqual(a['version'],b['version']);self.assertEqual(b['rows']['2023-06-12']['WT'],2)
    def test_duplicate_or_changed_header_blocks_file(self):
        for body,code in [('Date,WT_X,TP_X\n2023-06-05,1,.1\n2023-06-05,2,.2\n','DUPLICATE_DATES'),('Date,WT_OTHER,TP_X\n2023-06-05,1,.1\n','SCHEMA_CHANGED'),('Date,WT_X,TP_X\nbad-date,1,.1\n','INVALID_SOURCE_DATE')]:
            with self.fixture(body):
                with self.assertRaises(CatalogError) as error:load_site('X')
                self.assertEqual(error.exception.code,code)
    def test_invalid_cells_are_flagged_not_clipped(self):
        with self.fixture('Date,WT_X,TP_X\n2023-06-05,-2,-1\n2023-06-12,nonsense,NaN\n'):
            d=load_site('X');self.assertEqual(d['rows']['2023-06-05']['WT'],-2)
            self.assertIsNone(d['rows']['2023-06-05']['TP']);self.assertEqual(len(d['invalid']),2)
