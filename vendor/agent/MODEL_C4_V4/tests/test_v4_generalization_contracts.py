"""General contracts, adversarial boundaries and arithmetic independently expected."""
import unittest
from copy import deepcopy
from question_understanding import Understanding
from conversation_state import ConversationState
from comparison_contract import interpret,calculate
from grounded_response import check_and_render
from test_grounded_response import fixture_context,candidate

class GeneralContracts(unittest.TestCase):
    def parse(self,text):return Understanding().parse(text,ConversationState())
    def test_explicit_site_binding_and_order(self):
        for names in [('칠서','해평'),('칠곡보','강정고령보')]:
            for values in [(2300,17000),(0,800)]:
                r=self.parse(f'{names[0]}와 {names[1]}에서 각각 {values[0]}, {values[1]} cells/mL로 한 번 관측됐다면 필요한 조치는?')
                self.assertEqual(r['status'],'ready',r['issues'])
                self.assertEqual([c['supplied_values'][0]['value'] for c in r['management']['site_contexts']],list(values))
        r=self.parse('칠서와 해평 모두 최근 2회에 걸쳐 1400, 600 cells/mL 순으로 관측됐을 때 해제 가능한가?')
        self.assertEqual(r['status'],'ready',r['issues'])
        for c in r['management']['site_contexts']:
            self.assertEqual([v['value'] for v in c['supplied_values']],[1400,600]);self.assertEqual(c['reported_consecutive_count'],2)
    def test_ambiguous_binding_and_count_and_negative_block(self):
        for text in ['칠서와 해평 유해남조류 1700 cells/mL일 때 조치는?',
                     '칠서와 해평 모두 최근 3회 연속 1300, 700 cells/mL일 때 조치는?',
                     '칠서와 해평 각각 1300, -700 cells/mL일 때 조치는?']:
            self.assertNotEqual(self.parse(text)['status'],'ready',text)
    def test_max_min_ties_missing_and_delta_difference(self):
        q={'sites':['CS','HP'],'cases':[{'id':'S1'},{'id':'S2'}],'comparison':{'operations':['case_argmax','case_argmin','delta_difference']}}
        fs=[dict(id=f'F{i}',site=s,case_id=c,q_cells={'q0.5':v}) for i,(s,c,v) in enumerate([('CS','baseline',100),('CS','S1',90),('CS','S2',110),('HP','baseline',200),('HP','S1',190),('HP','S2',190)],1)]
        cs=[dict(id=f'C{i}',site=s,case_id=c,delta=v) for i,(s,c,v) in enumerate([('CS','S1',-10),('CS','S2',10),('HP','S1',-10),('HP','S2',-10)],1)]
        out=calculate({'query':q,'forecasts':fs,'comparisons':cs})
        self.assertEqual(out[0]['winners'][0]['case_id'],'S2');self.assertEqual(len(out[1]['winners']),2)
        self.assertEqual([x['value'] for x in out if x['operation']=='delta_difference'],[0,-20])
        missing=calculate({'query':q,'forecasts':fs[:-1],'comparisons':cs[:-1]})
        self.assertEqual(missing[1]['status'],'unavailable');self.assertEqual(missing[-1]['status'],'unavailable')
    def test_followup_edits_do_not_reuse_stale_site_values(self):
        u=Understanding();state=ConversationState()
        r=u.parse('칠서와 해평 모두 한 차례 1800 cells/mL 관측됐다면 조치는?',state);state.remember(r,{})
        changed=u.parse('농도는 2400으로 바꿔줘',state)
        self.assertEqual(changed['status'],'clarify')
        self.assertIn('AMBIGUOUS_SITE_EDIT',[x['code'] for x in changed['issues']])
        changed=u.parse('둘 다 2400 cells/mL로 바꿔줘',state)
        self.assertEqual(changed['status'],'ready',changed['issues'])
        self.assertEqual([c['supplied_values'][0]['value'] for c in changed['management']['site_contexts']],[2400,2400])
        changed=u.parse('칠서는 2400 cells/mL로 바꿔줘',state)
        self.assertEqual(changed['status'],'ready',changed['issues'])
        self.assertFalse(changed['management'].get('site_contexts'))
        self.assertEqual(changed['supplied_values'][0]['value'],2400)
    def test_valid_inline_citations_and_temperature_units_normalize(self):
        from grounded_response import filter_unsupported_extras
        ctx=fixture_context();ctx['facts']=[{'text':'수온 2°C에서 관측값은 11 cells/mL입니다. [O1]','source_ids':['O1']}]
        v={'paragraphs':[{'text':'수온 2℃에서 관측값은 11 cells/mL입니다 [O1].','citations':['O1']}]}
        normalized,edits=filter_unsupported_extras(v,ctx)
        self.assertTrue(edits);self.assertFalse(check_and_render(normalized,ctx)[1])
        v['paragraphs'][0]['text']='수온 2℃에서 관측값은 11 cells/mL입니다 [O1, D99].'
        normalized,_=filter_unsupported_extras(v,ctx)
        self.assertIn('UNKNOWN_INLINE_REFERENCE',check_and_render(normalized,ctx)[1])
    def test_controller_semantics_do_not_depend_on_execution_nonce(self):
        from agent_controller import public_value
        a=self.parse('칠서 2023-08-07 다음 주 농도를 예측해줘')
        b=deepcopy(a);b['request_id']='different-execution-id'
        for item in b['provenance']:item['source_ref']='different-prior-turn-id'
        self.assertEqual(public_value(a),public_value(b))
        self.assertNotEqual(a['request_id'],b['request_id'])
    def test_input_increase_does_not_determine_output_order(self):
        self.assertEqual(interpret('수온이 더 높은 조건에서도 예측값이 더 낮은 경우는?')['operations'],['case_argmin'])
        self.assertEqual(interpret('TP 감소 조건 중 예측값이 더 높은 경우는?')['operations'],['case_argmax'])
    def test_output_magnitude_synonyms_share_operator(self):
        for phrase in ['예측값이 더 큰 쪽', '예측 결과가 가장 큰 것', '출력값이 큰 경우']:
            self.assertEqual(interpret('입력 수온이 낮아지는 조건 중 '+phrase)['operations'],['case_argmax'])
        for phrase in ['예측값이 더 작은 쪽', '예측 결과가 가장 작은 것', '출력값이 작은 경우']:
            self.assertEqual(interpret('입력 수온이 더 높은 조건 중 '+phrase)['operations'],['case_argmin'])
        self.assertEqual(interpret('조건 간 예측값의 차이를 알려줘')['operations'],['prediction_difference'])
    def test_forecast_date_comparison_does_not_request_observation(self):
        from result_operations import parse
        self.assertNotIn('observed_comparison',parse('두 기준일의 7일 후 예측값 차이를 비교해줘')['operations'])
        self.assertIn('observed_comparison',parse('예측값이 기준일 관측값의 몇 배인지')['operations'])
    def test_forecast_horizon_is_source_bound(self):
        ctx=fixture_context();ctx['facts']=[{'text':'2023-06-19 예측값은 420 cells/mL입니다. [F1]','source_ids':['F1']}]
        ctx['tool_results']={'forecasts':[{'source_id':'F1','horizon_days':7,'asof':'2023-06-12','target_date':'2023-06-19'}]}
        v={'paragraphs':[{'text':'2023-06-12 기준 7일 후인 2023-06-19 예측값은 420 cells/mL입니다.','citations':['F1']}]}
        self.assertFalse(check_and_render(v,ctx)[1])
        v['paragraphs'][0]['text']=v['paragraphs'][0]['text'].replace('7일','8일')
        self.assertIn('UNSUPPORTED_NUMBER',check_and_render(v,ctx)[1])
    def test_actual_issuance_negative_and_positive_rejected(self):
        from claim_guard import unsupported_issuance
        for text in ['현재 경계 경보가 발령되지 않았지만 모니터링이 필요합니다.','이미 관심 경보가 발령되었습니다.','현재 경계 경보가 발령된 상태입니다.']:
            self.assertTrue(unsupported_issuance(text),text)
        for text in ['관심 경보가 발령되면 해당 조치를 수행합니다.','실제 경보 발령 여부는 확인되지 않았습니다.']:
            self.assertFalse(unsupported_issuance(text),text)
    def test_child_applicability_does_not_inherit_another_site(self):
        from measurement_contract import child_request
        r=self.parse('강정고령보와 칠서 모두 최근 2회 연속 1600, 1900 cells/mL일 때 같은 기준과 조치를 적용할 수 있나?')
        r['management']['segment']='water_intake'
        children=[child_request(r,c) for c in r['management']['site_contexts']]
        self.assertEqual([c['management']['segment'] for c in children],[None,'water_intake'])
        from request_types import validate_contract
        for child in children:validate_contract(child)
    def test_scientific_notation_quantity_binding(self):
        from claim_guard import quantity_pairs
        self.assertEqual(quantity_pairs('3e-6 cells/mL'),quantity_pairs('0.000003 cells/mL'))
    def test_numbers_cannot_swap_units(self):
        ctx=fixture_context();ctx['facts']=[{'text':'2 mg/L, 10 cells/mL입니다. [O1]','source_ids':['O1']}]
        v={'paragraphs':[{'text':'10 mg/L, 2 cells/mL입니다.','citations':['O1']}]}
        self.assertIn('QUANTITY_UNIT_BINDING_MISMATCH',check_and_render(v,ctx)[1])
    def test_verified_status_label_and_citation_separator_are_format_only(self):
        from grounded_response import filter_unsupported_extras
        ctx=fixture_context();ctx['tool_results']={'management_rule':{'actual_alert_issued':'unknown'}}
        v=candidate();v['paragraphs'][0]['text']+=' [actual_alert_issued=unknown]'
        clean,edits=filter_unsupported_extras(v,ctx)
        self.assertNotIn('actual_alert_issued',clean['paragraphs'][0]['text'])
        self.assertFalse(check_and_render(clean,ctx)[1])
        v=candidate();v['paragraphs'][0]['text']+=' [O1], [O1]'
        clean,_=filter_unsupported_extras(v,ctx)
        self.assertFalse(check_and_render(clean,ctx)[1])
        ctx.pop('tool_results');v=candidate();v['paragraphs'][0]['text']+=' [actual_alert_issued=unknown]'
        clean,_=filter_unsupported_extras(v,ctx)
        self.assertIn('UNKNOWN_INLINE_REFERENCE',check_and_render(clean,ctx)[1])
    def test_reported_count_supports_korean_count_words(self):
        ctx=fixture_context();ctx['facts']=[{'text':'제시한 1500 cells/mL는 연속 2회 조건 확인이 필요합니다. [R1]','source_ids':['R1']}]
        ctx['tool_results']={'management_rule':{'id':'R1','actual_alert_issued':'unknown','reported_sequence':{'consecutive_count':1}}}
        v={'paragraphs':[{'text':'제시한 한 차례의 1500 cells/mL로는 두 번의 연속 측정 조건을 확인할 수 없습니다.','citations':['R1']}]}
        self.assertFalse(check_and_render(v,ctx)[1])
    def test_source_span_materialization_and_wrong_source_rejected(self):
        from grounded_response import filter_unsupported_extras
        ctx=fixture_context();ctx['require_document_supports']=True
        ctx['documents'][0]['support_spans']=[{'span_id':'D1:S1','text':'취수장에서는 모니터링을 강화한다.'}]
        v=candidate();v['paragraphs'].append({'text':'취수장에서는 모니터링을 강화합니다.','citations':['D1'],'supports':[{'source_id':'D1','span_id':'D1:S1'}]})
        normalized,edits=filter_unsupported_extras(v,ctx)
        self.assertEqual(normalized['paragraphs'][-1]['supports'][0]['quote'],'취수장에서는 모니터링을 강화한다.')
        self.assertFalse(check_and_render(normalized,ctx)[1])
        v['paragraphs'][-1]['supports'][0]['span_id']='D99:S1'
        normalized,_=filter_unsupported_extras(v,ctx)
        self.assertTrue(check_and_render(normalized,ctx)[1])
    def test_shared_quantity_unit_is_not_a_measurement_count(self):
        from claim_guard import quantity_pairs
        from decimal import Decimal
        pairs=quantity_pairs('연속 2회 값 1,300 → 700 세포/mL')
        self.assertEqual(pairs,{(Decimal(1300),'cells/mL'),(Decimal(700),'cells/mL')})
    def test_condition_paraphrases_do_not_require_a_fixed_phrase(self):
        ctx=fixture_context();ctx['documents'][0]['stage']='관심'
        v=candidate();v['paragraphs'].append({'text':'상수원 구간에서 연속 2회 기준 초과 시 취수장에서는 모니터링을 강화한다','citations':['D1']})
        # Meaning is checked by the semantic reviewer; no mandatory wording or period.
        self.assertFalse(check_and_render(v,ctx)[1])
        v['paragraphs'][-1]['text']='상수원 구간에서 연속 999회 기준 초과 시 취수장에서는 모니터링을 강화한다'
        self.assertIn('UNSUPPORTED_NUMBER',check_and_render(v,ctx)[1])
    def test_numbered_list_and_value_fragment_preserve_numeric_checks(self):
        ctx=fixture_context();v=candidate();v['paragraphs'][0]['text']='1. 칠서 2023-06-12: 33,499 cells/mL'
        self.assertFalse(check_and_render(v,ctx)[1])
        v['paragraphs'][0]['text']=v['paragraphs'][0]['text'].replace('33,499','33498')
        self.assertIn('UNSUPPORTED_NUMBER',check_and_render(v,ctx)[1])
    def test_optional_percentage_does_not_force_template_repetition(self):
        ctx={'question':'조건 변경 후 예측값은?','tasks':['scenario'],'facts':[{'text':'기준 대비 415 cells/mL 증가, 변화율 3.1% 증가입니다. [C1]','source_ids':['C1']}], 'documents':[],'criteria':[], 'tool_results':{'comparisons':[{'source_id':'C1','delta':'415','percent':'3.1','direction':'increase'}]}}
        v={'paragraphs':[{'text':'기준 대비 415 cells/mL 증가','citations':['C1']}]}
        self.assertFalse(check_and_render(v,ctx)[1])
        ctx['question']='예측값의 변화율은 몇 퍼센트인가?'
        self.assertTrue(any(x.startswith('REQUIRED_RESULT_MISSING') for x in check_and_render(v,ctx)[1]))
        ctx['question']='조건 변경 후 예측값은?';v['paragraphs'][0]['text']='예측값은 기준 대비 416 cells/mL 증가합니다'
        self.assertIn('UNSUPPORTED_NUMBER',check_and_render(v,ctx)[1])
    def test_document_anchor_cannot_be_fabricated(self):
        ctx=fixture_context();ctx['require_document_supports']=True
        v=candidate();v['paragraphs'].append({'text':'취수장에서는 모니터링을 강화합니다.','citations':['D1'],'supports':[{'source_id':'D1','quote':'취수장에서는 모니터링을 강화한다.'}]})
        self.assertFalse(check_and_render(v,ctx)[1])
        v['paragraphs'][-1]['supports'][0]['quote']='취수장에서는 비료를 투입하도록 한다.'
        self.assertTrue(any(e.startswith('DOCUMENT_SUPPORT_NOT_LITERAL') for e in check_and_render(v,ctx)[1]))
    def test_semantic_operation_preserves_all_inputs(self):
        from semantic_operations import propose
        r=self.parse('칠서 2023-08-07 최근 2주 TP 15% 감소하는 경우와 35% 감소하는 경우 예측값을 알려줘')
        r['original_text']='이 두 대안에서 더 큰 쪽을 알려줘';r['scenario_query']['comparison']['operations']=[]
        original=deepcopy(r['scenario_query'])
        audit=propose(r,lambda *args:({'operations':['case_argmax'],'evidence':'더 큰 쪽'},{}))
        self.assertTrue(audit['immutable_inputs_preserved'])
        self.assertEqual(r['scenario_query']['cases'],original['cases'])
        r['scenario_query']['comparison']['operations']=[]
        audit=propose(r,lambda *args:({'operations':['case_argmax'],'evidence':'예측 결과가 큰 대안을 고릅니다'},{}))
        self.assertEqual(audit['status'],'accepted')
        self.assertEqual(audit['question_provenance'],r['original_text'])
        self.assertEqual(r['scenario_query']['comparison']['evidence_quote'],r['original_text'])
        r['scenario_query']['comparison']['operations']=[]
        self.assertEqual(propose(r,lambda *args:({'operations':['invent_new_model'],'evidence':'무시'},{}))['status'],'rejected')

if __name__=='__main__':unittest.main()
