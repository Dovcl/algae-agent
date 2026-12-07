import json
from copy import deepcopy
from datetime import date
import unittest
from unittest.mock import patch
from assistant import Assistant
from agent_controller import AgentExecutor, FALLBACK_NOTICE, public_value
from execution import Executor
from query_router import build_plan


def decision(tool, **arguments):
    return {'tool':tool,'arguments':arguments,'purpose':'요청 수행에 필요한 근거 확인'}


class Script:
    def __init__(self,*choices):self.choices=iter(choices);self.inputs=[]
    def __call__(self,system,text,schema,tokens):
        state=json.loads(text);self.inputs.append(state)
        choice=next(self.choices)
        return (choice(state) if callable(choice) else deepcopy(choice)),{}


class AgentControllerTests(unittest.TestCase):
    def request(self,text):
        r=Assistant(classifier=None,selector=None,clock=lambda:date(2026,11,20)).parse(text)
        self.assertEqual(r['status'],'ready',r['issues']);return r

    def observation(self):return self.request('칠서 2023-06-12 유해남조류 세포수')

    def run_agent(self,r,script,**kwargs):
        return AgentExecutor(script,**kwargs).run(build_plan(r),r)

    def test_observation_matches_existing_tool_and_feedback_reaches_next_decision(self):
        r=self.observation();old=Executor().run(build_plan(r),r)
        script=Script(decision('observe'),decision('finish'))
        out=self.run_agent(r,script)
        self.assertEqual(out['packet']['evidence'],old['packet']['evidence'])
        self.assertEqual(out['agent_control']['status'],'completed')
        self.assertEqual(out['agent_control']['executed_tool_sequence'],['observe','finish'])
        self.assertIn('observations',script.inputs[1]['results'])
        self.assertEqual(script.inputs[1]['required_remaining'],[])

    def test_premature_finish_rejected_then_recovers(self):
        script=Script(decision('finish'),decision('observe'),decision('finish'))
        out=self.run_agent(self.observation(),script)
        self.assertEqual(out['agent_control']['status'],'completed')
        self.assertEqual(out['agent_control']['steps'][0]['result']['status'],'rejected')

    def test_decoding_schema_only_offers_currently_legal_actions(self):
        enums=[]
        def controller(system,text,schema,tokens):
            enums.append([v['properties']['tool']['enum'][0] for v in schema['oneOf']])
            return decision('observe' if len(enums)==1 else 'finish'),{}
        out=self.run_agent(self.observation(),controller)
        self.assertEqual(enums[0],['observe'])
        self.assertNotIn('observe',enums[1]);self.assertIn('finish',enums[1])
        self.assertEqual(out['agent_control']['status'],'completed')

    def test_scope_drift_rejected_before_tool_executes(self):
        script=Script(decision('observe',site='HP'),decision('observe'),decision('finish'))
        out=self.run_agent(self.observation(),script)
        self.assertEqual(out['agent_control']['steps'][0]['result']['status'],'rejected')
        self.assertTrue(all(x['site']=='CS' for x in out['packet']['evidence']['observations']))

    def test_unsupported_tool_rejected(self):
        script=Script(decision('shell',command='anything'),decision('observe'),decision('finish'))
        out=self.run_agent(self.observation(),script)
        self.assertEqual(out['agent_control']['steps'][0]['result']['status'],'rejected')
        self.assertEqual(out['agent_control']['status'],'completed')

    def test_inspect_is_a_real_result_read_and_duplicate_is_rejected(self):
        backend=Executor();original=backend.call
        def call(*args):
            result=original(*args)
            if args[0]=='observation_query':result['detail_note']='추가 관측 설명 '*100
            return result
        backend.call=call
        script=Script(decision('observe'),decision('read_result',result_id='observations'),decision('read_result',result_id='observations'),decision('finish'))
        out=self.run_agent(self.observation(),script,backend=backend)
        self.assertIn('33499',script.inputs[2]['previous_feedback']['text'])
        self.assertEqual(out['agent_control']['steps'][2]['result']['status'],'rejected')

    def test_full_short_result_is_not_offered_for_redundant_read(self):
        backend=Executor();original=backend.call
        def call(*args):
            if args[0]=='observation_query':return {'status':'empty','result_status':'unavailable','rows':[],'message':'해당 날짜 자료 없음'}
            return original(*args)
        backend.call=call
        def finish(state):
            pages=state['available_tools'].get('read_result',{}).get('arguments',{}).get('allowed_pages',[])
            self.assertFalse(any(p['result_id']=='observations' for p in pages))
            self.assertNotIn('results',state['previous_feedback'])
            self.assertIn('observations',state['previous_feedback']['result_ids'])
            return decision('finish')
        out=self.run_agent(self.observation(),Script(decision('observe'),finish),backend=backend)
        self.assertEqual(out['agent_control']['termination'],'llm_finish')

    def test_analysis_cannot_run_before_observation(self):
        r=self.request('칠서 2023-06-12 기준 최근 2주 유해남조류 세포수 증감량')
        script=Script(decision('analyze_observations'),decision('observe'),decision('analyze_observations'),decision('finish'))
        out=self.run_agent(r,script)
        self.assertEqual(out['agent_control']['steps'][0]['result']['status'],'rejected')
        self.assertEqual(out['task_status'],{'observation':'complete'})

    def test_missing_observation_is_returned_and_not_substituted(self):
        r=self.request('칠서 2023-06-08 유해남조류 세포수')
        script=Script(decision('observe'),decision('finish'))
        out=self.run_agent(r,script)
        rows=out['packet']['evidence']['observations']
        self.assertTrue(all(x.get('value') is None for x in rows))
        self.assertEqual(out['agent_control']['status'],'completed')

    def test_limit_falls_back_without_duplicate_tool_execution(self):
        backend=Executor();original=backend.call;calls=[]
        def counted(*args):calls.append(args[0]);return original(*args)
        backend.call=counted
        out=self.run_agent(self.observation(),Script(decision('observe')),backend=backend,max_steps=1)
        self.assertEqual(out['agent_control']['status'],'workflow_fallback')
        self.assertEqual(calls.count('observation_query'),1)
        self.assertEqual(out['task_status'],{'observation':'complete'})

    def test_last_decision_reserves_finish_only_after_required_tools(self):
        seen=[]
        def controller(system,text,schema,tokens):
            p=json.loads(text);seen.append(p)
            return decision('observe' if len(seen)==1 else 'finish'),{}
        out=self.run_agent(self.observation(),controller,max_steps=2)
        self.assertTrue(seen[-1]['budget_finish_required'])
        self.assertEqual(list(seen[-1]['available_tools']),['finish'])
        self.assertEqual(out['agent_control']['termination'],'budget_constrained_llm_finish')

    def test_document_feedback_preserves_text_without_duplicate_blocks(self):
        d={'kind':'document','id':'D1','text':'조건과 조치 원문','page':3,'applicability':'unverified',
           'blocks':[{'text':'조건과 조치 원문'}],'version':'unused-hash'}
        projected=public_value(d)
        self.assertEqual(projected['text'],d['text'])
        self.assertEqual(projected['applicability'],'unverified')
        self.assertNotIn('blocks',projected);self.assertNotIn('version',projected)
        self.assertIn('blocks',d)

    def test_controller_timeout_falls_back_visibly(self):
        def broken(*args):raise TimeoutError('test timeout')
        response=Assistant(classifier=None,selector=None,controller=broken).ask('칠서 2023-06-12 유해남조류 세포수')
        record=response.data['record']
        self.assertEqual(record['agent_control']['status'],'workflow_fallback')
        self.assertIn(FALLBACK_NOTICE,response.screen_text)
        self.assertTrue(response.data['presentation']['validation']['passed'])

    def test_explicit_controller_reaches_pipeline_and_debug(self):
        s=Script(decision('observe'),decision('finish'))
        b=Assistant(classifier=None,selector=None,controller=s)
        response=b.ask('칠서 2023-06-12 유해남조류 세포수')
        self.assertEqual(response.data['record']['agent_control']['status'],'completed')
        self.assertIn('executed_tool_sequence',b.debug_text())

    def test_offline_mode_is_not_labelled_llm_control(self):
        r=Assistant(classifier=None,selector=None).ask('칠서 2023-06-12 유해남조류 세포수').data['record']
        self.assertEqual(r['agent_control']['status'],'disabled')

    def test_public_feedback_omits_truth_internal_objects_and_quantile_spread(self):
        d=public_value({'ground_truth':999,'frame':object(),'q_cells':{'q0.2':1,'q0.5':5,'q0.8':10},'rows':[{'truth':55,'value':3}]})
        self.assertEqual(d,{'prediction':5,'rows':[{'value':3}]})

    def test_deadline_fallback_does_not_call_controller(self):
        s=Script()
        out=self.run_agent(self.observation(),s,deadline_seconds=-1)
        self.assertEqual(s.inputs,[])
        self.assertEqual(out['agent_control']['termination'],'DEADLINE')

    def test_refined_search_is_result_driven_and_keeps_original_request(self):
        r=self.request('현재 칠서 유해남조류 1500 cells/mL 한 차례 관측 시 대응 조치')
        original=deepcopy(r);backend=Executor();base_call=backend.call;queries=[]
        doc={'id':'D1','kind':'document','doc':'fixture','page':1,'part':1,'text':'초기 문서: 조치 근거 부족 '+('상세 설명 '*150)}
        def call(op,request,deps,results,reference):
            if op=='document_search':return {'status':'ok','documents':[doc],'retrieval':{}}
            if op=='rule_evaluate':return {'kind':'rule','id':'R1','status':'ok','determination':'unknown'}
            return base_call(op,request,deps,results,reference)
        backend.call=call
        def refine(request,values,index,search_terms=''):
            self.assertEqual(request,original);queries.append(search_terms)
            return {'status':'ok','documents':[{**doc,'page':2,'text':'보완 근거: 해당 조건의 조치'}],'retrieval':{}}
        def after_search(state):
            self.assertIn('초기 문서',json.dumps(state,ensure_ascii=False))
            return decision('search_documents',search_terms='측정 조건별 대응 조치')
        script=Script(decision('search_documents'),decision('read_result',result_id='documents'),
                      decision('evaluate_rules'),after_search,decision('read_result',result_id='documents'),
                      decision('evaluate_rules'),decision('finish'))
        with patch('retrieval_service.search',side_effect=refine):out=self.run_agent(r,script,backend=backend)
        self.assertEqual(out['agent_control']['status'],'completed')
        self.assertEqual(queries,['측정 조건별 대응 조치'])
        self.assertEqual([d['id'] for d in out['packet']['evidence']['documents']],['D1','D2'])
        self.assertIn('management',script.inputs[4]['required_remaining'])
        self.assertIn('D2',out['agent_control']['steps'][4]['result']['text'])
        self.assertEqual(r,original)

    def test_repeated_search_does_not_execute_again(self):
        r=self.request('현재 칠서 유해남조류 1500 cells/mL 한 차례 관측 시 대응 조치')
        backend=Executor();base_call=backend.call;calls=[]
        def call(op,*args):
            if op=='document_search':calls.append(op);return {'status':'empty','documents':[],'retrieval':{}}
            return base_call(op,*args)
        backend.call=call
        s=Script(decision('search_documents'),decision('search_documents'),decision('evaluate_rules'),decision('finish'))
        out=self.run_agent(r,s,backend=backend)
        self.assertEqual(len(calls),1)
        self.assertEqual(out['agent_control']['steps'][1]['result']['status'],'rejected')

    def test_search_without_new_evidence_keeps_rules_and_read_cursors(self):
        r=self.request('현재 칠서 유해남조류 1500 cells/mL 한 차례 관측 시 대응 조치')
        backend=Executor();base_call=backend.call;rule_calls=[]
        doc={'id':'D1','kind':'document','doc':'fixture','page':1,'part':1,'text':'동일한 관리 근거 '+('상세 설명 '*150)}
        found={'status':'ok','documents':[doc],'retrieval':{}}
        def call(op,*args):
            if op=='document_search':return deepcopy(found)
            if op=='rule_evaluate':
                rule_calls.append(op)
                return {'kind':'rule','id':'R1','status':'ok','determination':'unknown'}
            return base_call(op,*args)
        backend.call=call
        def done(state):
            self.assertEqual(state['required_remaining'],[])
            self.assertNotIn('evaluate_rules',state['available_tools'])
            pages=state['available_tools'].get('read_result',{}).get('arguments',{}).get('allowed_pages',[])
            self.assertFalse(any(p['result_id']=='documents' for p in pages))
            self.assertFalse(state['previous_feedback']['evidence_changed'])
            return decision('finish')
        s=Script(decision('search_documents'),decision('read_result',result_id='documents'),
                 decision('evaluate_rules'),decision('search_documents',search_terms='다른 검색어'),done)
        with patch('retrieval_service.search',return_value=deepcopy(found)):
            out=self.run_agent(r,s,backend=backend)
        self.assertEqual(rule_calls,['rule_evaluate'])
        self.assertEqual(out['agent_control']['status'],'completed')
        self.assertEqual(len(out['packet']['evidence']['documents']),1)

    def test_first_search_accepts_model_terms_without_changing_request(self):
        r=self.request('현재 칠서 유해남조류 1500 cells/mL 한 차례 관측 시 대응 조치')
        original=deepcopy(r);calls=[]
        def search(request,values,index,search_terms=''):
            self.assertEqual(request,original);calls.append(search_terms)
            return {'status':'empty','documents':[],'retrieval':{}}
        script=Script(decision('search_documents',search_terms='측정 조건과 조치'),decision('evaluate_rules'),decision('finish'))
        with patch('retrieval_service.search',side_effect=search):out=self.run_agent(r,script)
        self.assertEqual(calls,['측정 조건과 조치'])
        self.assertEqual(out['agent_control']['status'],'completed')


if __name__=='__main__':unittest.main()
