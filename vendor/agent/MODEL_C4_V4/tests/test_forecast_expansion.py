from copy import deepcopy
from datetime import date,timedelta
import unittest
from unittest.mock import patch
import numpy as np
import config
from assistant import Assistant
from conversation_state import ConversationState
from question_understanding import Understanding
from query_router import build_plan
from execution import Executor
from request_types import new_request
import data_services as ds


def fake_preflight(r):
    d=r['time']['asof']
    return {'site':r['site'],'asof':d,'target_date':(date.fromisoformat(d)+timedelta(days=7)).isoformat()}

def fake_predict(p):
    d=p['asof'];v=date.fromisoformat(d).toordinal()+sum(map(ord,p['site']))
    return dict(p,id='F1',kind='forecast',status='ok',unit='cells/mL',variable='Cyanocell',model_file='fixture.pt',model_version='model',data_version='data',history_policy='independent',
                q_cells={'q0.2':v-1,'q0.5':v,'q0.8':v+1},encoder_weeks=[{'date':(date.fromisoformat(d)-timedelta(days=7)).isoformat()},{'date':d}])

class ForecastExpansionTests(unittest.TestCase):
    def parse(self,t,s=None):return Understanding(clock=lambda:date(2026,10,28)).parse(t,s or ConversationState())
    def setUp(self):
        self.patches=[patch('forecast_batch.ds.forecast_preflight',side_effect=fake_preflight),patch('forecast_batch.ds.prepare_forecast',side_effect=lambda r,p:p),patch('forecast_batch.ds.predict',side_effect=fake_predict)]
        self.started=[p.start() for p in self.patches]
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
    def bot(self):return Assistant(classifier=None,selector=None)
    def test_split_date_and_sites_are_preserved(self):
        b=self.bot();a=b.ask('칠서와 해평 다음주 녹조 예측');self.assertEqual(a.intent,'clarify')
        a=b.ask('2023-06-12');self.assertEqual(a.data['record']['task_status'],{'forecast':'complete'})
        self.assertEqual({f['site'] for f in a.data['record']['evidence']['forecasts']},{'CS','HP'})
    def test_year_reply_completes_month_day_and_keeps_site_edit(self):
        b=self.bot();b.ask('칠서 다음주 예측');a=b.ask('6월 12일');self.assertEqual(a.intent,'clarify')
        a=b.ask('해평');self.assertEqual(a.intent,'clarify')
        a=b.ask('2023년이야');self.assertEqual(a.data['request']['time']['asof'],'2023-06-12');self.assertEqual(a.data['request']['site'],'HP')
    def test_partial_target_date_keeps_its_role(self):
        b=self.bot();b.ask('칠서 예측 대상일 6월 19일로 예측');a=b.ask('2023년')
        self.assertEqual((a.data['request']['time']['asof'],a.data['request']['time']['requested_target_date']),('2023-06-12','2023-06-19'))
    def test_confirmation_advances_date_instead_of_repeating(self):
        b=self.bot();b.ask('칠서 2023-06-12 다음주 예측')
        a=b.ask('그 다음주는?');self.assertEqual(a.intent,'clarify')
        a=b.ask('네');f=a.data['record']['evidence']['forecasts'][0]
        self.assertEqual((f['asof'],f['target_date']),('2023-06-19','2023-06-26'))
    def test_unrecognized_change_does_not_execute(self):
        b=self.bot();b.ask('칠서 2023-06-12 다음주 예측')
        for text in ['그 다음 시점','그 다음 예측','날짜를 바꿔줘']:
            a=b.ask(text);self.assertEqual(a.intent,'clarify');self.assertNotIn('record',a.data)
    def test_site_change_and_addition_keep_dates(self):
        b=self.bot();b.ask('칠서 2023-06-12 다음주 예측')
        a=b.ask('해평은?');self.assertEqual(a.data['request']['forecast_query']['sites'],['HP'])
        a=b.ask('칠서도 같이 예측해줘');self.assertEqual(a.data['request']['forecast_query']['sites'],['HP','CS'])
        self.assertEqual(a.data['request']['time']['asof'],'2023-06-12')
    def test_reverse_date_roles_are_honored(self):
        r=self.parse('칠서 예측 대상일 2023-06-19, 기준일 2023-06-12로 예측해줘')
        self.assertEqual(r['status'],'ready');self.assertEqual(r['time']['asof'],'2023-06-12');self.assertEqual(r['time']['requested_target_date'],'2023-06-19')
    def test_target_only_derives_base_with_disclosure(self):
        r=self.parse('칠서 2023-06-19를 예측 대상일로 예측')
        self.assertEqual(r['time']['asof'],'2023-06-12');self.assertTrue(r['notices'])
    def test_wrong_horizon_and_target_are_blocked(self):
        for t in ['칠서 2023-06-12 기준 2주 뒤 예측','칠서 2023-06-12 기준 내일 예측','칠서 2023-06-12 기준 대상일 2023-06-26 예측','칠서 2023-06-12 다음주 금요일 예측']:
            r=self.parse(t);self.assertEqual(r['status'],'unsupported');self.assertFalse(build_plan(r)['nodes'])
    def test_multiple_explicit_asof_dates(self):
        a=self.bot().ask('칠서와 해평 2023-06-05와 2023-06-12를 각각 기준일로 다음주 녹조 예측')
        self.assertEqual(len(a.data['record']['evidence']['forecasts']),4)
    def test_missing_model_is_partial_not_silent_first_site(self):
        a=self.bot().ask('칠서와 HNDG 2023-06-12 다음주 녹조 예측')
        self.assertEqual(a.data['record']['task_status']['forecast'],'partial')
        result=a.data['record']['evidence']['forecast_result'];self.assertEqual(result['failures'][0]['site'],'HNDG')
    def test_all_sites_and_all_models_have_distinct_coverage(self):
        from observation_catalog import registry
        r=self.parse('모든 지점 2023-06-12 다음주 예측');self.assertEqual(len(r['forecast_query']['sites']),len(registry()))
        r=self.parse('모델이 있는 모든 지점 2023-06-12 다음주 예측');self.assertEqual(len(r['forecast_query']['sites']),21)
    def test_preflight_failure_is_separate_from_success(self):
        def pre(r):
            if r['site']=='HP':raise ds.ServiceError('INPUT_GAP','missing weekly row')
            return fake_preflight(r)
        with patch('forecast_batch.ds.forecast_preflight',side_effect=pre):a=self.bot().ask('칠서와 해평 2023-06-12 다음주 예측')
        self.assertEqual(a.data['record']['task_status']['forecast'],'partial');self.assertIn('INPUT_GAP',a.text)
    def test_replay_policy_requires_explicit_words(self):
        b=self.bot();a=b.ask('칠서 2021-03-01 다음주 예측');self.assertEqual(a.data['request']['forecast_query']['history_policy'],'independent')
        a=b.ask('학습 기간 내 재현 실험으로');self.assertEqual(a.data['request']['forecast_query']['history_policy'],'training_replay')
    def test_multi_observation_site_reference_is_confirmed(self):
        b=self.bot();b.ask('칠서와 해평 2023-06-12 총인 관측값')
        a=b.ask('그럼 2023-06-12 기준 다음주 녹조 예측');self.assertEqual(a.intent,'clarify')
        a=b.ask('모두');self.assertEqual(len(a.data['record']['evidence']['forecasts']),2)
    def test_semantic_intent_never_supplies_numbers(self):
        fake=lambda *a:({'intent':'forecast','tasks':['forecast'],'evidence':'어떻게 될까'},{})
        r=Understanding(fake).parse('칠서 2023-06-12 기준 녹조가 어떻게 될까?',ConversationState())
        self.assertEqual(r['intent'],'forecast');self.assertEqual(r['time']['asof'],'2023-06-12')
        fake=lambda *a:({'intent':'unknown','tasks':[],'evidence':''},{})
        r=Understanding(fake).parse('칠서 2023-06-12 기준 녹조가 어떻게 될까?',ConversationState())
        self.assertEqual(r['status'],'clarify');self.assertFalse(build_plan(r)['nodes'])
    def test_unsupported_target_is_not_replaced_by_cyanocell(self):
        r=self.parse('칠서 2023-06-12 기준 다음주 수온을 예측해줘');self.assertEqual(r['status'],'unsupported')
    def test_input_alias_is_a_copy_and_only_registered_same_site(self):
        original=ds.frame('JSCG');changed,aliases=ds.forecast_frame('JSCG')
        self.assertIn('Prec_JSCG\\',original);self.assertIn('Prec_JSCG',changed)
        self.assertEqual(aliases,{'Prec_JSCG\\':'Prec_JSCG'})
        np.testing.assert_equal(original['Prec_JSCG\\'].values,changed['Prec_JSCG'].values)
    def test_multi_job_limit_blocks_before_any_model(self):
        r=self.parse('모든 지점 2023-06-05와 2023-06-12와 2023-06-19와 2023-06-26을 각각 기준일로 다음주 예측')
        self.assertEqual(r['status'],'unsupported');self.assertFalse(build_plan(r)['nodes'])
    def test_exact_explicit_date_repairs_pending_shift(self):
        b=self.bot();b.ask('칠서 2023-06-12 다음주 예측');b.ask('그 다음 시점')
        a=b.ask('2023-06-26');self.assertEqual(a.data['request']['time']['asof'],'2023-06-26')
    def test_rendered_conditions_include_input_and_target_dates(self):
        a=self.bot().ask('칠서 2023-06-12 다음주 예측')
        for word in ['2023-06-05','2023-06-12','2023-06-19','모델 버전','예측값','예보 발행시각']:
            self.assertIn(word,a.text)

class ForecastNumericIntegrityTests(unittest.TestCase):
    def test_integer_or_invalid_future_observations_are_never_read(self):
        import pandas as pd
        index=pd.to_datetime(['2023-06-05','2023-06-12','2023-06-19'])
        original=pd.DataFrame({'Cyanocell_CS':[1,2,3],'WT_CS':[20,21,22],'Forecast_Temp_CS':[25.,26.,27.]},index=index)
        for replacement in [None,'unusable future observation']:
            frame=original.copy()
            if replacement is not None:frame['Cyanocell_CS']=frame['Cyanocell_CS'].astype(object);frame.loc[index[-1],'Cyanocell_CS']=replacement
            captured=[]
            def prepare(x):captured.append(x.copy());return {'X':x}
            r=new_request('test');r['site']='CS';pre={'site':'CS','asof':'2023-06-12','target_date':'2023-06-19','model_version':'fixture'}
            with patch('data_services.frame',return_value=frame),patch('forecast_service.prepare_features',side_effect=prepare),patch('data_services._model',return_value=(None,None)):
                ds.prepare_forecast(r,pre)
            self.assertTrue(captured[0].loc[index[-1],['Cyanocell_CS','WT_CS']].isna().all())
            self.assertEqual(captured[0].loc[index[-1],'Forecast_Temp_CS'],27.)
        self.assertEqual(original['Cyanocell_CS'].dtype,np.dtype('int64'))
    def prepared(self):
        import pandas as pd
        index=pd.to_datetime(['2023-06-05','2023-06-12','2023-06-19'])
        X=pd.DataFrame({'Cyanocell_CS':[1.,2.,3.],'WT_CS':[.4,.5,.6]},index=index)
        feat={'flags':X*0,'out_var':'Cyanocell_CS'}
        pre={'site':'CS','asof':'2023-06-12','target_date':'2023-06-19'}
        return {'X':X,'features':feat,'preflight':pre,'model':None}
    def test_invalid_output_schema_or_nonfinite_is_rejected(self):
        p=self.prepared()
        for raw,code in [(np.array([1.,2.]),'INVALID_MODEL_OUTPUT_SCHEMA'),(np.array([1.,np.nan,2.]),'INVALID_MODEL_OUTPUT')]:
            with patch('forecast_service.scale',return_value=p['X']),patch('forecast_service.predict_one',return_value=raw):
                with self.assertRaises(ds.ServiceError) as error:ds.predict(p)
            self.assertEqual(error.exception.code,code)
    def test_output_adjustments_and_actual_input_hash_are_recorded(self):
        p=self.prepared()
        with patch('forecast_service.scale',return_value=p['X']),patch('forecast_service.predict_one',return_value=np.array([3.,-1.,2.])):
            f=ds.predict(p)
        self.assertEqual(f['q_cells'],{'q0.2':0.,'q0.5':99.,'q0.8':999.})
        self.assertTrue(f['postprocessing']['negative_log_clipped']);self.assertTrue(f['postprocessing']['quantiles_sorted'])
        self.assertEqual(len(f['scaled_input_sha256']),64)
    def test_invalid_history_cannot_be_imputed_as_valid_input(self):
        from question_understanding import Understanding
        r=Understanding().parse('칠서 2023-06-12 다음주 예측',ConversationState())
        original=ds.frame('CS')
        for value in [float('inf'),-1]:
            modified=original.copy();modified.loc['2023-06-05','TN_CS']=value
            with patch('data_services.frame',return_value=modified):
                with self.assertRaises(ds.ServiceError) as error:ds.forecast_preflight(r)
            self.assertEqual(error.exception.code,'INVALID_SOURCE_VALUE')
