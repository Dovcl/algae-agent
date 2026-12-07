import csv
from datetime import date
from pathlib import Path
import unittest
from unittest.mock import patch
from assistant import Assistant
from conversation_state import ConversationState
from question_understanding import Understanding
from query_router import build_plan
from execution import Executor
import data_services as ds
import config

class ObservationAccuracyTests(unittest.TestCase):
    def parse(self,text,state=None):
        return Understanding(clock=lambda:date(2026,10,28)).parse(text,state or ConversationState())

    def test_spaced_variable_names_do_not_fall_back_to_algae(self):
        for name,var in [('총 인','TP'),('총 질소','TN'),('물 온도','WT'),('대기 온도','Temp')]:
            request=self.parse(f'칠서 2023-06-12 {name} 측정값')
            self.assertEqual(request['target_variable'],var)
            observed=ds.observation(request)
            with (config.DATA_DIR/'NAK/CS_nak_total.csv').open(encoding='cp949') as f:
                row=next(r for r in csv.DictReader(f) if r['Date']=='2023-06-12')
            self.assertEqual(observed['value'],float(row[f'{var}_CS']))

    def test_latest_respects_historical_cutoff_and_empty_prefix(self):
        request=self.parse('강동대교 2021-02-01 기준 가장 최근 강수량 관측값')
        self.assertEqual(request['time']['observation_date'],'2021-02-01')
        observed=ds.observation(request)
        self.assertEqual((observed['date'],observed['value']),('2021-02-01',4.9))
        request=self.parse('칠서 2010-01-01 기준 가장 최근 수온 관측값')
        observed=ds.observation(request)
        self.assertEqual(observed['code'],'OBSERVATION_MISSING');self.assertIsNone(observed['value'])

    def test_foreign_input_columns_never_become_site_observations(self):
        for site,var in [('GJGR','Temp'),('GJGR','Prec'),('CS','WL')]:
            r=self.parse(f'{site} 2023-06-12 {var} 관측값')
            with self.assertRaises(ds.ServiceError) as error:ds.observation(r)
            self.assertEqual(error.exception.code,'OBSERVATION_COLUMN_MISSING')
            result=Executor().run(build_plan(r),r)
            self.assertEqual(result['task_status']['observation'],'unavailable')
        observed=ds.observation(self.parse('백제보 2023-06-12 수위 관측값'))
        self.assertEqual(observed['column'],'WL_BJB')

    def test_same_day_cross_site_reference(self):
        s=ConversationState();r=self.parse('칠서 2023-06-12 총인 관측값');s.remember(r,{})
        r=self.parse('같은 날 합천창녕보의 총질소도 알려줘',s)
        self.assertEqual((r['status'],r['site'],r['target_variable'],r['time']['observation_date']),('ready','HCB','TN','2023-06-12'))

    def test_date_after_latest_switches_back_to_exact_lookup(self):
        s=ConversationState();r=self.parse('칠서 가장 최근 수온 관측값');s.remember(r,{})
        r=self.parse('2021-03-01의 총인은?',s)
        self.assertEqual((r['status'],r['site'],r['target_variable'],r['time']['lookup_mode'],r['time']['observation_date']),('ready','CS','TP','exact_date','2021-03-01'))

    def test_multi_date_request_cannot_return_first_date_only(self):
        r=self.parse('칠서 2023-06-05부터 2023-06-12까지 수온 관측값')
        self.assertEqual(r['status'],'ready')
        result=Executor().run(build_plan(r),r)
        self.assertEqual([x['date'] for x in result['packet']['evidence']['observations']],['2023-06-05','2023-06-12'])
