import io,json,unittest
from copy import deepcopy
from contextlib import redirect_stdout
from datetime import date
from unittest.mock import patch
from assistant import Assistant
from presentation import validate
from chat import Progress
from test_forecast_expansion import fake_predict,fake_preflight

class PresentationTests(unittest.TestCase):
    def bot(self):return Assistant(classifier=None,selector=None,clock=lambda:date(2026,10,30))
    def test_maximum_answers_only_requested_extremum_and_keeps_raw_evidence(self):
        b=self.bot();a=b.ask('2023-06-12 기준으로 낙동강 칠서에서 최근 한 달간 유해남조류 세포수가 가장 높았던 날짜와 측정값은?')
        self.assertIn('[답변]',a.screen_text);self.assertIn('33,499',a.screen_text);self.assertIn('2023-06-12',a.screen_text)
        self.assertNotIn('최솟값',a.screen_text);self.assertNotIn('374',a.screen_text);self.assertNotIn('|---',a.screen_text)
        self.assertIn('[조회 기준]',a.screen_text);self.assertIn('2023-05-12 ~ 2023-06-12',a.screen_text)
        with patch.object(b,'ask',side_effect=AssertionError('Evidence display must not execute')):
            details=b.evidence_text()
        self.assertIn('374',details);self.assertIn('2023-05-22',details);self.assertIn('|---',details)
        self.assertRegex(details,r'2023-05-29[^\n]*2,602')
        self.assertIn('CS_nak_total.csv',a.screen_text);self.assertTrue(a.data['presentation']['validation']['passed'])
    def test_change_has_verified_delta_and_uncluttered_basic_view(self):
        a=self.bot().ask('칠서 2023-06-12 기준 최근 2주 동안 유해남조류가 얼마나 증가하거나 감소했는가?')
        for s in ['30,897','1,187.43%','2023-05-29','2023-06-12']:self.assertIn(s,a.screen_text)
        for s in ['유효값 3건','원본에 존재하는 날짜의 행','관측 근거\n','observation_exports/']:self.assertNotIn(s,a.screen_text)
    def test_ambiguous_aggregate_keeps_clarification_instead_of_old_results(self):
        a=self.bot().ask('칠서 2023-06-12 기준 최근 한 달 유해남조류 최댓값과 최솟값은?')
        self.assertIn('[확인 필요]',a.screen_text);self.assertIn('집계 방식',a.screen_text)
        self.assertNotIn('33,499',a.screen_text)
    def test_missing_date_stays_visible_and_never_uses_adjacent_value(self):
        a=self.bot().ask('칠서 2023-06-08 조류 농도 알려줘')
        self.assertIn('[주의·자료 한계]',a.screen_text);self.assertIn('관측 행이 없습니다',a.screen_text)
        self.assertIn('2023-06-05',a.screen_text);self.assertNotIn('1,871',a.screen_text)
    def test_material_disclosure_tampering_is_rejected(self):
        a=self.bot().ask('칠서 2023-06-08 조류 농도 알려줘');view=deepcopy(a.data['presentation']['sections']);view['notices']=[]
        self.assertIn('MATERIAL_DISCLOSURE_MISSING',validate(view,a.data['record'])['issues'])
    def test_unknown_screen_citation_is_rejected(self):
        a=self.bot().ask('칠서 2023-06-12 조류 농도 알려줘');view=deepcopy(a.data['presentation']['sections']);view['answer'].append('가짜 근거 [O999]')
        self.assertIn('UNKNOWN_SCREEN_CITATION',validate(view,a.data['record'])['issues'])
    def test_pending_answer_does_not_reuse_previous_result_as_current_evidence(self):
        b=self.bot();b.ask('칠서 2023-06-12 조류 농도');a=b.ask('해평 다음주 농도 예측해줘')
        self.assertEqual(a.intent,'clarify');self.assertIn('[확인 필요]',a.screen_text)
        self.assertNotIn('33,499',b.evidence_text());self.assertIn('실행 전 안내',b.evidence_text())
    def test_reset_clears_view_and_commands_do_not_change_conversation(self):
        b=self.bot();b.ask('칠서 2023-06-12 조류 농도');prior=deepcopy(b.state.last_record);turn=b.turn
        b.evidence_text();debug=b.debug_text();self.assertIn('[개발 정보]',debug)
        self.assertEqual(b.turn,turn);self.assertEqual(b.state.last_record,prior)
        b.reset();self.assertIn('아직 답변한 질문이 없습니다',b.evidence_text())
    def test_management_source_summary_is_visible_without_full_quotes(self):
        b=self.bot();a=b.ask('현재 칠서 조류대발생 단계에서 기관별 조치는?')
        self.assertIn('[적용 기준]',a.screen_text);self.assertIn('취수구',a.screen_text)
        self.assertIn('[출처]',a.screen_text);self.assertNotIn('\n> ',a.screen_text)
        self.assertIn('규정 효력',a.screen_text);self.assertIn('원문',b.evidence_text())
    def test_forecast_basic_view_keeps_uncertainty_hides_internal_versions(self):
        with patch('forecast_batch.ds.forecast_preflight',side_effect=fake_preflight),patch('forecast_batch.ds.prepare_forecast',side_effect=lambda r,p:p),patch('forecast_batch.ds.predict',side_effect=fake_predict):
            a=self.bot().ask('칠서 2023-06-12 다음주 예측해줘')
        for s in ['[답변]','2023-06-19','예측값','연구용 잠정','예보 발행시각','[적용 기준]']:self.assertIn(s,a.screen_text)
        self.assertNotIn('20~80 백분위',a.screen_text)
        for hidden in ['중앙값','분위수','백분위']:
            self.assertNotIn(hidden,a.text);self.assertNotIn(hidden,a.screen_text)
        self.assertIn('q0.5',a.data['record']['evidence']['forecasts'][0]['q_cells'])
        self.assertNotIn('model_version',a.screen_text);self.assertNotIn('preprocessing',a.screen_text)
    def test_missing_context_feature_stays_visible(self):
        with patch('forecast_batch.ds.forecast_preflight',side_effect=fake_preflight),patch('forecast_batch.ds.prepare_forecast',side_effect=lambda r,p:p),patch('forecast_batch.ds.predict',side_effect=fake_predict):
            a=self.bot().ask('칠서 2023-06-12 집중강우로 유량이 바뀌었다. 다음주 예측을 관리판단에 활용할 때 주의할 것은?')
        self.assertIn('Discharge_CS',a.screen_text);self.assertIn('다른 지점 자료로 대체하지 않습니다',a.screen_text)
        self.assertIn('관리 조치를 확정하지 않았습니다',a.screen_text)
    def test_many_comparisons_do_not_push_management_out_of_basic_answer(self):
        with patch('forecast_batch.ds.forecast_preflight',side_effect=fake_preflight),patch('forecast_batch.ds.prepare_forecast',side_effect=lambda r,p:p),patch('forecast_batch.ds.predict',side_effect=fake_predict):
            a=self.bot().ask('2023-06-12 전체 지점의 현재 관측과 다음주 예측을 비교하고 최신 관리문서 기준 조류대발생 단계 기관별 조치도 알려줘')
        self.assertIn('취수구',a.screen_text)
    def test_excel_keeps_screen_answer_and_full_evidence_separately(self):
        from excel_log import row_values
        a=self.bot().ask('칠서 2023-06-12 조류 농도');row=row_values('질문',a,'strict')
        self.assertEqual(row['화면 답변 (전체)'],a.screen_text);self.assertEqual(row['상세 검증 답변'],a.text)
    def test_terminal_commands_and_debug_toggle_use_saved_response(self):
        import chat
        b=self.bot();stream=io.StringIO()
        with patch('chat.ensure_server'),patch('chat.Assistant',return_value=b),patch('sys.argv',['chat.py']),patch('builtins.input',side_effect=['칠서 2023-06-12 조류 농도','/근거','/debug','/debug on','/debug off','/reset','/근거','/quit']),redirect_stdout(stream):chat.main()
        text=stream.getvalue();self.assertEqual(b.turn,1);self.assertIn('[상세 근거]',text);self.assertIn('[개발 정보]',text)
        self.assertIn('개발 정보 자동 표시: 켜짐',text);self.assertIn('아직 답변한 질문이 없습니다',text)
        primary=text[:text.index('[상세 근거]')];self.assertIn('[답변]',primary);self.assertNotIn('request_id',primary)
    def test_progress_is_transient_on_terminal_and_labelled_in_capture(self):
        class Terminal(io.StringIO):
            def isatty(self):return True
        stream=Terminal();p=Progress(stream);p('해석');p('조회');p.finish();self.assertIn('\r\x1b[2K',stream.getvalue());self.assertFalse(p.active)
        stream=io.StringIO();p=Progress(stream);p('해석');p.finish();self.assertEqual(stream.getvalue(),'[처리 중] 해석\n')
