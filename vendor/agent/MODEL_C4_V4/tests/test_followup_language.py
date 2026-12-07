from copy import deepcopy
from datetime import date
import csv,unittest
from unittest.mock import patch,Mock
import config
from assistant import Assistant
from conversation_state import ConversationState
from question_understanding import Understanding
from observation_time import calendar_fragment

class FollowupLanguageTests(unittest.TestCase):
    def bot(self):return Assistant(classifier=None,selector=None,clock=lambda:date(2026,10,29))
    def rows(self,a):return a.data.get('record',{}).get('evidence',{}).get('observations',[])
    def test_social_variants_are_control_without_llm_or_tools(self):
        b=self.bot();b.ask('칠서 다음주 농도');before=deepcopy(b.state.__dict__);b.understanding.classifier=Mock(side_effect=AssertionError('social called LLM'))
        with patch('assistant.c4.execute',side_effect=AssertionError('social executed')):
            for text in ['하이','하이!','하이ㅎㅎ','헬로','헬로우','ㅎㅇ','HI','ＨＩ','안뇽','고마워요ㅎㅎ']:
                a=b.ask(text);self.assertEqual(a.intent,'control',text);self.assertEqual(before,b.state.__dict__);self.assertNotIn('record',a.data)
    def test_social_word_inside_a_business_question_is_not_a_greeting(self):
        r=self.bot().parse('하이, 칠서 2023-06-12 수온 조회해줘');self.assertEqual(r['intent'],'observation');self.assertEqual(r['status'],'ready')
    def test_reported_full_conversation_and_annual_rows_match_raw_csv(self):
        b=self.bot()
        for text in ['안녕','하이','칠서 조류 농도','가장 최근 관측값']:a=b.ask(text)
        self.assertEqual((self.rows(a)[0]['date'],self.rows(a)[0]['value']),('2023-12-25',96))
        a=b.ask('그럼 그 전');self.assertEqual((self.rows(a)[0]['date'],self.rows(a)[0]['value']),('2023-12-18',53))
        a=b.ask('그 전 주');self.assertEqual((self.rows(a)[0]['date'],self.rows(a)[0]['value']),('2023-12-11',2071))
        a=b.ask('2023년 1년을 모두');r=a.data['request'];q=r['observation_query'];self.assertEqual((q['sites'],q['variables'],q['mode'],q['start'],q['end']),(['CS'],['Cyanocell'],'range','2023-01-01','2023-12-31'))
        with (config.ROOT/'DATA/NAK/CS_nak_total.csv').open(encoding='cp949') as f:raw=[x for x in csv.DictReader(f) if x['Date'].startswith('2023-')]
        actual=self.rows(a);self.assertEqual(len(actual),len(raw));self.assertEqual(len(actual),52)
        for x,y in zip(actual,raw):
            self.assertEqual(x['date'],y['Date']);self.assertEqual(x['value'],None if y['Cyanocell_CS'].lower() in ('','nan','na') else float(y['Cyanocell_CS']))
    def test_calendar_only_year_replies_pass_scope_without_classifier(self):
        for text in ['2023년 1년을 모두','2023년 한 해 전체','2023년치 전부','2023년도 모두','2023년','2023년 전체 조회해줘']:
            b=self.bot();b.ask('칠서 최신 조류 농도');b.understanding.classifier=Mock(side_effect=AssertionError('calendar slot called LLM'))
            a=b.ask(text);q=a.data['request']['observation_query'];self.assertEqual(a.data['request']['status'],'ready',text);self.assertEqual((q['start'],q['end']),('2023-01-01','2023-12-31'),text);self.assertEqual(len(self.rows(a)),52)
    def test_month_reply_uses_latest_result_year_not_current_year(self):
        b=self.bot();b.ask('칠서 최신 조류 농도');a=b.ask('6월 전체');q=a.data['request']['observation_query'];self.assertEqual((q['start'],q['end']),('2023-06-01','2023-06-30'))
    def test_multiple_years_are_an_explicit_range_with_same_variables(self):
        b=self.bot();b.ask('칠서 2023-06-12 총인 관측값');a=b.ask('2022년부터 2023년까지 모두');q=a.data['request']['observation_query'];self.assertEqual((q['variables'],q['start'],q['end']),(['TP'],'2022-01-01','2023-12-31'))
    def test_short_backward_and_forward_repeatedly_follow_actual_rows(self):
        b=self.bot();b.ask('칠서 가장 최근 조류 농도')
        for text,expected in [('그전','2023-12-18'),('그럼 그 전','2023-12-11'),('그 다음은?','2023-12-18'),('그 뒤는?','2023-12-25')]:
            a=b.ask(text);self.assertEqual(self.rows(a)[0]['date'],expected,text)
    def test_omitted_unit_and_calendar_week_differ_on_irregular_dates(self):
        fixture={'site':'CS','name':'칠서','source':'fixture','version':'v','catalog_version':'c','units':{'WT':'°C'},'columns':{'WT':'WT_CS'},'invalid':{},'rows':{'2023-06-12':{'WT':1},'2023-06-22':{'WT':2}}}
        with patch('observation_service.load_site',return_value=fixture):
            b=self.bot();b.ask('칠서 2023-06-22 수온');a=b.ask('그럼 그 전');self.assertEqual(self.rows(a)[0]['date'],'2023-06-12')
            b.ask('칠서 2023-06-22 수온');a=b.ask('그 전 주');self.assertEqual(self.rows(a)[0]['date'],'2023-06-15');self.assertEqual(self.rows(a)[0]['code'],'DATE_ABSENT')
    def test_short_navigation_without_context_or_after_range_is_blocked(self):
        for base in [None,'칠서 2023년 수온 전체','칠서 2023년 6월 수온 평균','칠서 2023-06-05와 2023-06-12 수온']:
            b=self.bot()
            if base:b.ask(base)
            with patch('assistant.c4.execute',side_effect=AssertionError('ambiguous shorthand executed')):a=b.ask('그럼 그 전')
            self.assertEqual(a.intent,'clarify');self.assertNotIn('record',a.data)
    def test_short_navigation_cannot_reuse_a_boundary_absence_as_a_row(self):
        b=self.bot();b.ask('칠서 가장 최근 조류 농도');a=b.ask('그다음');self.assertEqual(self.rows(a)[0]['code'],'ADJACENT_OBSERVATION_ABSENT')
        with patch('assistant.c4.execute',side_effect=AssertionError('absent row reused')):a=b.ask('그다음')
        self.assertEqual(a.intent,'clarify')
    def test_missing_value_is_not_skipped_by_short_navigation(self):
        fixture={'site':'CS','name':'칠서','source':'fixture','version':'v','catalog_version':'c','units':{'WT':'°C'},'columns':{'WT':'WT_CS'},'invalid':{},'rows':{'2023-06-05':{'WT':1},'2023-06-12':{'WT':None},'2023-06-19':{'WT':3}}}
        with patch('observation_service.load_site',return_value=fixture):
            b=self.bot();b.ask('칠서 2023-06-19 수온');a=b.ask('그전');self.assertEqual(self.rows(a)[0]['date'],'2023-06-12');self.assertIsNone(self.rows(a)[0]['value'])
            a=b.ask('그전');self.assertEqual(self.rows(a)[0]['date'],'2023-06-05')
    def test_calendar_fragment_is_not_a_year_plus_unrelated_topic(self):
        self.assertTrue(calendar_fragment('2023년 1년을 모두'));self.assertFalse(calendar_fragment('2023년 야구 경기 결과 모두'))
        b=self.bot();b.ask('칠서 최신 조류 농도');before=deepcopy(b.state.__dict__);a=b.ask('2023년 야구 경기 결과 모두');self.assertEqual(a.intent,'out_of_scope');self.assertEqual(before,b.state.__dict__)
    def test_forecast_context_does_not_interpret_bare_previous_as_observation(self):
        b=self.bot();r=b.parse('칠서 2023-06-12 다음주 예측');b.state.remember(r,{'site':'CS','evidence':{}})
        with patch('assistant.c4.execute',side_effect=AssertionError('forecast date guessed')):a=b.ask('그럼 그 전')
        self.assertEqual(a.intent,'clarify')
    def test_year_range_is_not_silently_a_repeat_of_a_forecast(self):
        b=self.bot();r=b.parse('칠서 2023-06-12 다음주 예측');b.state.remember(r,{'site':'CS','evidence':{}})
        with patch('assistant.c4.execute',side_effect=AssertionError('old forecast repeated')):a=b.ask('그럼 2023년 1년을 모두')
        self.assertNotEqual(a.data['request']['status'],'ready')

if __name__=='__main__':unittest.main()
