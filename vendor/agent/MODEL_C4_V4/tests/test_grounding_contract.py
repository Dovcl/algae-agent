import unittest
from copy import deepcopy
from grounding_contract import required_results, provenance, expand_sources
from grounded_response import check_and_render
from claim_guard import unsupported_issuance


def paragraph(text, refs):
    return {'paragraphs':[{'text':text,'citations':refs}]}


class AnswerContractTests(unittest.TestCase):
    def context(self, tasks, ev, facts):
        return dict(tasks=tasks,question='결과를 알려줘',facts=facts,documents=[],criteria=[],
                    source_parents=provenance(ev),required_results=required_results({'tasks':tasks},ev,facts))

    def test_month_heading_is_temporal_but_wrong_month_still_fails(self):
        facts=[dict(text='2021-08-09 총질소 2.17 mg/L [O1]',source_ids=['O1'])]
        ctx=self.context(['observation'],{},facts)
        answer=paragraph('2021년 8월 관측값: 2021-08-09 총질소 2.17 mg/L',['O1'])
        self.assertFalse(check_and_render(answer,ctx)[1])
        for old,new in [('2021년','2020년'),('8월','9월'),('2.17','2.71')]:
            changed=deepcopy(answer);changed['paragraphs'][0]['text']=changed['paragraphs'][0]['text'].replace(old,new)
            self.assertTrue(check_and_render(changed,ctx)[1])

    def test_alternative_max_requires_result_not_all_intermediates(self):
        ev={'scenario_result':{'derived_calculations':[dict(id='C3',operation='case_argmax',status='ok',value=870,unit='cells/mL',parents=['F2','F3'])]}}
        facts=[dict(text=t,source_ids=[i]) for t,i in [
            ('기본 예측 900 cells/mL [F1]','F1'),('조건 A 예측 870 cells/mL [F2]','F2'),
            ('조건 B 예측 830 cells/mL [F3]','F3'),
            ('입력 수온 24 → 25°C [F2]','F2'),('최고 조건 A 870 cells/mL [C3]','C3')]]
        ctx=self.context(['scenario'],ev,facts)
        self.assertFalse(check_and_render(paragraph('예측값이 더 높은 조건은 A이며 870 cells/mL입니다.',['C3']),ctx)[1])
        self.assertTrue(check_and_render(paragraph('예측값이 더 높은 조건은 A이며 871 cells/mL입니다.',['C3']),ctx)[1])
        self.assertTrue(check_and_render(paragraph('예측값이 더 높은 조건은 B이며 830 cells/mL입니다.',['F3']),ctx)[1])
        # Correct numbers with a wrong winner need the separate semantic review;
        # this numeric/citation contract does not claim to prove free-text meaning.

    def test_ancestry_covers_inputs_without_borrowing_sibling_values(self):
        ev={'forecast_calculations':[dict(id='C2',operation='ratio_observation',source_ids=['O1','F1'],ratio=2.3456)]}
        facts=[dict(text=t,source_ids=[i]) for t,i in [('관측 100 cells/mL [O1]','O1'),('예측 235 cells/mL [F1]','F1'),('다른 지점 900 cells/mL [F2]','F2'),('2.3456배 [C2]','C2')]]
        ctx=self.context(['forecast'],ev,facts)
        good=paragraph('관측 100 cells/mL 대비 예측 235 cells/mL로 약 2.35배입니다.',['C2'])
        self.assertFalse(check_and_render(good,ctx)[1])
        for old,new in [('235','900'),('2.35','2.36'),('2.35배','2.35 cells/mL')]:
            bad=deepcopy(good);bad['paragraphs'][0]['text']=bad['paragraphs'][0]['text'].replace(old,new)
            self.assertTrue(check_and_render(bad,ctx)[1])
        expanded=expand_sources({'O1':'observation','F1':'forecast','C2':'ratio','F2':'another site'},ctx['source_parents'])
        self.assertIn('observation',expanded['C2']);self.assertNotIn('another site',expanded['C2'])
        self.assertNotIn('ratio',expanded['O1'])

    def test_delta_difference_minimal_answer_preserves_quantity(self):
        ev={'scenario_result':{'derived_calculations':[dict(id='C9',operation='delta_difference',status='ok',value=310,unit='cells/mL',parents=['C1','C2'])]}}
        ctx=self.context(['scenario'],ev,[dict(text='두 지점의 변화량 차이는 310 cells/mL [C9]',source_ids=['C9'])])
        self.assertFalse(check_and_render(paragraph('변화량 차이는 310 cells/mL입니다.',['C9']),ctx)[1])
        self.assertTrue(check_and_render(paragraph('변화량 차이는 310 mg/L입니다.',['C9']),ctx)[1])

    def test_management_cites_rule_and_document_without_reciting_inputs(self):
        rule=dict(id='R1',source_ids=['U1'],actual_alert_issued='unknown')
        ev={'rule':rule,'documents':[dict(id='D1')]}
        facts=[dict(text='제시값 2300 cells/mL [U1]',source_ids=['U1']),dict(text='발령 여부 미확인 [R1]',source_ids=['R1'])]
        ctx=self.context(['management'],ev,facts)
        ctx['documents']=[dict(id='D1',text='모니터링을 강화한다.')]
        ctx['tool_results']={'management_result':{'items':[{'rule':rule}]}}
        good=paragraph('실제 발령 여부는 확인되지 않았습니다. 모니터링을 강화합니다.',['R1','D1'])
        self.assertFalse(check_and_render(good,ctx)[1])
        for text in ['조치를 취할 수 없습니다.','조치를 강화하는 것은 적절하지 않습니다.']:
            bad=paragraph(text,['R1','D1'])
            self.assertTrue(any(x.startswith('UNSUPPORTED_ACTION_DEFERRAL') for x in check_and_render(bad,ctx)[1]))

    def test_unknown_issuance_is_not_an_assertion_of_no_issuance(self):
        for text in ['경보 발령은 이루어지지 않았습니다.','기준을 충족하여 현재 경보가 발령되었습니다.']:
            self.assertTrue(unsupported_issuance(text),text)
        for text in ['경보가 발령되면 조치를 수행합니다.','실제 발령 여부는 확인되지 않았습니다.']:
            self.assertFalse(unsupported_issuance(text),text)

    def test_small_calculated_differences_keep_source_precision(self):
        for number in [0.035,0.000003,-0.064]:
            ev={'scenario_result':{'derived_calculations':[dict(id='C3',operation='delta_difference',status='ok',value=number,unit='cells/mL')]}}
            facts=[dict(text=f'변화량 차이 {number} cells/mL [C3]',source_ids=['C3'])]
            ctx=self.context(['scenario'],ev,facts)
            self.assertFalse(check_and_render(paragraph(f'변화량 차이는 {number} cells/mL입니다.',['C3']),ctx)[1])
            self.assertTrue(check_and_render(paragraph('변화량 차이는 0 cells/mL입니다.',['C3']),ctx)[1])

    def test_rate_precision_and_input_percentage_do_not_create_new_obligations(self):
        ev={'scenario_result':{'forecasts':[dict(id='F2',case_id='S1',q_cells={'q0.5':100})],
            'comparisons':[dict(id='C1',delta=3.42,relative_percent=3.42)]}}
        facts=[dict(text='변경 예측 100 cells/mL [F2]',source_ids=['F2']),
               dict(text='차이 3 cells/mL, 변화율 3.42% [C1]',source_ids=['C1'])]
        for question,answer in [('TN 입력을 10% 낮췄을 때 예측 변화율은?','변화율은 3.42%입니다.'),
                                ('TN 입력을 10% 낮췄을 때 예측값 차이는?','차이는 3 cells/mL입니다.')]:
            ctx=self.context(['scenario'],ev,facts);ctx['question']=question
            ctx['required_results']=required_results({'tasks':['scenario'],'original_text':question},ev,facts)
            self.assertFalse(check_and_render(paragraph(answer,['C1']),ctx)[1])

    def test_scalar_precision_is_reused_only_from_its_own_source_and_unit(self):
        from grounding_contract import displayed_scalar
        facts=[dict(text='3.42%와 3 cells/mL [C1]',source_ids=['C1']),
               dict(text='3.419% [C2]',source_ids=['C2'])]
        self.assertEqual(displayed_scalar(3.419,'%', 'C1',facts,'fallback'),'3.42')
        self.assertEqual(displayed_scalar(3.419,'cells/mL', 'C1',facts,'fallback'),'3')
        self.assertEqual(displayed_scalar(8.25,'%', 'C1',facts,'fallback'),'fallback')


if __name__=='__main__':unittest.main()
