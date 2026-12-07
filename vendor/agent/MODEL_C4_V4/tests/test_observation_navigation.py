import unittest
from copy import deepcopy
from unittest.mock import patch
from assistant import Assistant
from question_understanding import Understanding
from conversation_state import ConversationState
from query_router import build_plan
from execution import Executor

class ObservationNavigationTests(unittest.TestCase):
    def bot(self):return Assistant(classifier=None,selector=None)
    def rows(self,a):return a.data.get('record',{}).get('evidence',{}).get('observations',[])
    def test_reported_all_site_conversation_advances_twice_and_goes_back(self):
        b=self.bot();b.ask('2023-06-12에 모든 지점의 녹조 조회해줘')
        for text,expected in [('그럼 그 다음 시점','2023-06-19'),('그 다음 시점도','2023-06-26'),('그럼 직전 관측일','2023-06-19')]:
            a=b.ask(text);self.assertEqual(a.data['request']['status'],'ready')
            self.assertEqual({r['date'] for r in self.rows(a)}, {expected});self.assertEqual(len(self.rows(a)),38)
    def test_unrecognized_time_change_blocks_execution(self):
        for text in ['그럼 그 다음 타이밍','그 다음 날짜로 좀 다르게','날짜를 바꿔줘','이전 시간대로','그전꺼']:
            b=self.bot();b.ask('칠서 2023-06-12 수온')
            with patch('assistant.c4.execute',side_effect=AssertionError('unresolved time change executed')):
                a=b.ask(text)
            self.assertEqual(a.intent,'clarify');self.assertNotIn('record',a.data)
    def test_absolute_date_repairs_unresolved_change(self):
        b=self.bot();b.ask('칠서 2023-06-12 수온');b.ask('그 다음 타이밍')
        a=b.ask('2023-06-26');self.assertEqual({r['date'] for r in self.rows(a)},{'2023-06-26'})
    def test_calendar_week_and_observation_step_are_different_operations(self):
        data={'site':'CS','name':'칠서','source':'fixture','version':'v','catalog_version':'c','units':{'WT':'°C'},'columns':{'WT':'WT_CS'},'invalid':{},
              'rows':{'2023-06-12':{'WT':1},'2023-06-22':{'WT':2},'2023-07-03':{'WT':3}}}
        with patch('observation_service.load_site',return_value=data):
            b=self.bot();b.ask('칠서 2023-06-12 수온')
            a=b.ask('그 다음 관측일');self.assertEqual(self.rows(a)[0]['date'],'2023-06-22')
            b.ask('칠서 2023-06-12 수온');a=b.ask('그 다음 주 관측값')
            self.assertEqual(self.rows(a)[0]['date'],'2023-06-19');self.assertEqual(self.rows(a)[0]['code'],'DATE_ABSENT')
    def test_missing_value_is_not_skipped_when_moving(self):
        data={'site':'CS','name':'칠서','source':'fixture','version':'v','catalog_version':'c','units':{'WT':'°C'},'columns':{'WT':'WT_CS'},'invalid':{},
              'rows':{'2023-06-12':{'WT':1},'2023-06-19':{'WT':None},'2023-06-26':{'WT':3}}}
        with patch('observation_service.load_site',return_value=data):
            b=self.bot();b.ask('칠서 2023-06-12 수온');a=b.ask('그 다음 시점')
            self.assertEqual(self.rows(a)[0]['date'],'2023-06-19');self.assertIsNone(self.rows(a)[0]['value'])
            a=b.ask('그 다음 시점');self.assertEqual(self.rows(a)[0]['date'],'2023-06-26')
    def test_end_of_data_does_not_return_last_value_again(self):
        b=self.bot();b.ask('칠서 2023-12-25 수온');a=b.ask('그 다음 관측일')
        self.assertEqual(self.rows(a)[0]['code'],'ADJACENT_OBSERVATION_ABSENT');self.assertIsNone(self.rows(a)[0]['value'])
        self.assertIn('대신 반환하지 않았습니다',a.text)
        a=b.ask('2023-06-12');self.assertEqual(self.rows(a)[0]['date'],'2023-06-12')
    def test_variable_edit_after_move_stays_at_resolved_date(self):
        b=self.bot();b.ask('칠서 2023-06-12 수온');b.ask('그 다음 시점')
        a=b.ask('총인도 추가해줘')
        self.assertEqual({r['date'] for r in self.rows(a)},{'2023-06-19'})
        self.assertEqual({r['variable'] for r in self.rows(a)},{'WT','TP'})
    def test_range_navigation_starts_after_end_of_range(self):
        b=self.bot();b.ask('칠서 2023년 6월 수온 평균');a=b.ask('그 다음 관측일')
        self.assertEqual(self.rows(a)[0]['date'],'2023-07-03');self.assertFalse(a.data['record']['evidence']['observation_result']['summaries'])
    def test_no_context_or_multiple_reference_dates_requires_clarification(self):
        for base in [None,'칠서 2023-06-05와 2023-06-12 수온']:
            b=self.bot()
            if base:b.ask(base)
            a=b.ask('그 다음 시점');self.assertEqual(a.intent,'clarify');self.assertNotIn('record',a.data)
    def test_explicit_date_is_not_overridden_by_navigation_words(self):
        b=self.bot();b.ask('칠서 2023-06-12 수온')
        a=b.ask('그 다음 시점은 2023-06-26으로 조회해줘')
        self.assertEqual(self.rows(a)[0]['date'],'2023-06-26')
    def test_explicit_reference_before_direction_is_an_anchor(self):
        b=self.bot();a=b.ask('칠서 2023-06-12 기준 다음 관측 시점의 수온')
        self.assertEqual(self.rows(a)[0]['date'],'2023-06-19')
