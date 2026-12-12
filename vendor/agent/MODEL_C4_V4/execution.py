"""Sequential bounded DAG execution with per-task outcomes and partial results."""
import time
from copy import deepcopy
import config
import query_runtime as runtime
import data_services as data
from query_router import validate_plan
from request_types import VARIABLES

def packet_from(request,results):
    evidence={'observations':[],'documents':[]}
    artifacts=[];failures=[]
    for key,env in results.items():
        a=env['artifact']
        if env['status'] in ('error','empty'):failures.append({'node':key,'code':env['code'],'message':env.get('message','')})
        if key in ('prepared','changed','query','history_requirement','site','obs_check','forecast_check') or not a:continue
        if key=='documents':
            evidence['documents']=a['documents'];evidence['retrieval']=a['retrieval'];artifacts.extend(a['documents']);continue
        if key=='reference':
            a=deepcopy(a);a['reused']=True
        if a.get('kind')=='observation_result':
            evidence['observation_result']=a;evidence['observations'].extend(a['rows']);artifacts.extend(a['rows']);continue
        if a.get('kind')=='observation_analysis':
            evidence['observation_analysis']=a;artifacts.extend(a['items']);continue
        if a.get('kind')=='forecast_result':
            evidence['forecast_result']=a;evidence['forecasts']=a['forecasts'];artifacts.extend(a['forecasts'])
            evidence['observations'].extend(a.get('observations',[]));artifacts.extend(a.get('observations',[]))
            evidence['forecast_calculations']=a.get('calculations',[]);artifacts.extend(a.get('calculations',[]))
            evidence['forecast_analysis']=a.get('analysis',[]);artifacts.extend(a.get('analysis',[]))
            evidence['result_operations']=a.get('result_operations',[]);artifacts.extend(a.get('result_operations',[]))
            if len(a['forecasts'])==1:evidence['forecast']=a['forecasts'][0]
            continue
        if a.get('kind')=='scenario_result':
            evidence['scenario_result']=a;evidence['forecasts']=a['forecasts']
            artifacts.extend(a['forecasts']);artifacts.extend(a['comparisons']);artifacts.extend(a.get('derived_calculations',[]));continue
        if a.get('kind')=='management_result':
            evidence['management_result']=a;evidence.pop('supplied_value',None)
            for item in a['items']:
                artifacts.append(item['rule'])
                if item['value']:artifacts.append(item['value'])
            continue
        if a.get('kind')=='observation':evidence['observations'].append(a)
        elif a.get('kind')=='forecast':evidence['forecast']=a
        elif a.get('kind')=='scenario':evidence['scenario_forecast']=a
        elif a.get('kind')=='rule':evidence['rule']=a
        elif a.get('kind')=='calculation':evidence['comparison']=a
        elif a.get('kind') in ('user','hypothesis'):evidence['supplied_value']=a
        if a.get('id'):artifacts.append(a)
    return {'request':request,'artifacts':artifacts,'evidence':evidence,'failures':failures}

class Executor:
    def __init__(self,index=None,deadline_seconds=300):self.index=index;self.deadline_seconds=deadline_seconds

    def run(self,plan,request,reference=None,initial_results=None):
        validate_plan(plan)
        if plan['decision']!='planned':return {'nodes':{},'task_status':{},'packet':{'request':request,'artifacts':[],'evidence':{},'failures':[]}}
        start=time.monotonic();results=dict(initial_results or {})
        for node in plan['nodes']:
            if node['id'] in results:continue
            t=time.monotonic();id=node['id'];deps={k:results[k] for k in node['depends_on']}
            usable=all(d['status']=='ok' for d in deps.values())
            skip=node['run_when']=='dependencies_usable' and not usable
            if node['run_when']=='history_requested':skip=not (deps['history_requirement']['artifact'] or {}).get('needed',False)
            if skip:
                results[id]={'node_id':id,'status':'skipped','code':'DEPENDENCY_UNAVAILABLE','artifact':None,'elapsed_ms':0};continue
            try:
                if time.monotonic()-start>self.deadline_seconds and id!='packet':raise data.ServiceError('DEADLINE_EXCEEDED','요청 처리 시간 한도를 초과했습니다.')
                a=self.call(node['operation'],request,deps,results,reference)
                status=a.get('status','ok') if isinstance(a,dict) else 'ok'
                results[id]={'node_id':id,'status':status,'code':a.get('code','OK'),'artifact':a,'elapsed_ms':round((time.monotonic()-t)*1000)}
            except Exception as exc:
                results[id]={'node_id':id,'status':'error','code':getattr(exc,'code','SERVICE_ERROR'),
                             'message':str(exc),'artifact':None,'elapsed_ms':round((time.monotonic()-t)*1000)}
        return self.finish(plan,request,results)

    def finish(self,plan,request,results):
        """Finalize already executed tools without another model/data execution."""
        task_status={}
        for task in plan['task_outputs']:
            states=[results[k]['status'] for k in task['node_ids']]
            status='complete' if all(s=='ok' for s in states) else 'partial' if any(s=='ok' for s in states) else 'unavailable'
            if task['task']=='management' and request['management']['decision_support']:
                if results['rule']['artifact'] and results['rule']['artifact'].get('determination','indeterminate') not in ('conditions_met','conditions_not_met','not_applicable'):status='partial' if results['documents']['status']=='ok' else 'unavailable'
            task_status[task['task']]=status
        if request.get('observation_query') and results.get('observations',{}).get('artifact'):
            task_status['observation']=results['observations']['artifact']['result_status']
            if (request['observation_query'].get('analysis') or {}).get('operations'):
                a=(results.get('analysis') or {}).get('artifact')
                analysis_status=a['result_status'] if a else 'unavailable'
                if analysis_status!='complete':
                    task_status['observation']='partial' if task_status['observation'] in ('complete','partial') else 'unavailable'
                elif request['observation_query']['analysis']['operations']==['quality']:
                    observed=results['observations']['artifact']
                    if observed['rows'] and not observed['failures']:task_status['observation']='complete'
        if request.get('forecast_query') and results.get('forecasts',{}).get('artifact'):
            task_status['forecast']=results['forecasts']['artifact']['result_status']
        if request.get('scenario_query') and results.get('scenarios',{}).get('artifact'):
            task_status['scenario']=results['scenarios']['artifact']['result_status']
        packet=(results.get('packet') or {}).get('artifact') or packet_from(request,results)
        # Prepared frames/model instances are internal, never serialized or sent to the LLM.
        public={k:{**v,'artifact':({'internal_prepared_input':True} if k in ('prepared','changed') and v['artifact'] else v['artifact'])} for k,v in results.items() if k!='packet'}
        return {'nodes':public,'task_status':task_status,'packet':packet}

    def call(self,op,r,deps,results,reference):
        # Keep the results already acquired when time expires. Packet assembly
        # and publication remain available without another model/data call.
        if op != 'packet_assemble':
            runtime.remaining(self.deadline_seconds)
        if op in runtime.TOOL_STAGES:
            runtime.stage(runtime.TOOL_STAGES[op])
        if op=='scenario_query':
            from scenario_batch import run
            return run(r,runtime.remaining(self.deadline_seconds))
        if op=='forecast_query':
            from forecast_batch import run_query
            return run_query(r,runtime.remaining(self.deadline_seconds))
        if op=='observation_query':
            from observation_service import run_query
            return run_query(r)
        if op=='observation_analyze':
            from observation_analysis import calculate
            return calculate(r,deps['observations']['artifact']) if deps['observations']['artifact'] else {'kind':'observation_analysis','status':'empty','result_status':'unavailable','items':[],'coverage':[]}
        artifact=lambda key:deps[key]['artifact']
        def values():
            out=[]
            for d in deps.values():
                a=d.get('artifact') or {}
                if a.get('kind')=='forecast_result':out.extend(a.get('forecasts',[]))
                elif d['status']=='ok' and a.get('kind') in ('observation','forecast','scenario','user','hypothesis'):out.append(a)
            return out
        if op=='site_metadata':return dict(config.SITE_META[r['site']],site=r['site'])
        if op=='observation_preflight':
            df=data.frame(r['site']);data.column(df,r['target_variable'],r['site']);return {'status':'ok'}
        if op=='observation_read':return data.observation(r)
        if op=='forecast_preflight':return data.forecast_preflight(r)
        if op=='forecast_prepare':return data.prepare_forecast(r,artifact('forecast_check'))
        if op=='forecast_base':return data.predict(artifact('prepared'))
        if op=='scenario_apply':return data.apply_scenario(artifact('prepared'),r['scenario_changes'])
        if op=='forecast_scenario':return data.predict(artifact('prepared'),artifact('changed'))
        if op=='scenario_compare':return data.compare_forecasts(artifact('forecast'),artifact('scenario'))
        if op=='supplied_value':
            v=deepcopy(r['supplied_values'][-1]);v.update(id='H1' if v['source']=='scenario' else 'U1',kind='hypothesis' if v['source']=='scenario' else 'user',site=r['site'],status='ok')
            if len(r['supplied_values'])>1:v['sequence']=deepcopy(r['supplied_values'])
            return v
        if op=='result_reference':
            if not reference:raise data.ServiceError('REFERENCE_UNAVAILABLE','검증된 이전 결과를 찾을 수 없습니다. 조건을 다시 알려주세요.')
            ev=reference['evidence'];source=r['management']['concentration_source']
            if source=='observation':
                candidates=[o for o in ev.get('observations',[]) if o.get('site')==r['site'] and o.get('variable')==r['target_variable']
                            and (not r['time']['observation_date'] or o.get('date')==r['time']['observation_date'])]
                if len(candidates)!=1:raise data.ServiceError('REFERENCE_AMBIGUOUS','직전 복합 조회에서 사용할 지점·변수·날짜를 하나로 선택해 주세요.')
                a=candidates[0]
            else:
                candidates=([ev.get('scenario_forecast')] if source=='scenario' else ev.get('forecasts') or [ev.get('forecast')])
                candidates=[x for x in candidates if x and x.get('site')==r['site'] and x.get('status')=='ok'
                            and (not r['time']['asof'] or x['asof']==r['time']['asof'])
                            and (not r['time']['requested_target_date'] or x['target_date']==r['time']['requested_target_date'])]
                if len(candidates)!=1:raise data.ServiceError('REFERENCE_AMBIGUOUS','관리할 예측 결과의 지점과 기준일을 하나로 선택해 주세요.')
                a=candidates[0]
            if not a or a.get('status')!='ok':raise data.ServiceError('REFERENCE_UNAVAILABLE','재사용할 유효한 결과가 없습니다.')
            from resource_registry import version,site_paths
            if a.get('kind') in ('forecast','scenario'):
                if version(a['model_path'])!=a['model_version'] or version(a['source'])!=a['data_version']:raise data.ServiceError('REFERENCE_STALE','자료 또는 모델이 바뀌어 이전 결과를 재사용하지 않습니다.')
                if r['time']['asof'] and a['asof']!=r['time']['asof']:raise data.ServiceError('REFERENCE_MISMATCH','이전 결과의 기준일이 요청과 다릅니다.')
            elif version(a['source'])!=a['version']:raise data.ServiceError('REFERENCE_STALE','관측 자료가 바뀌었습니다.')
            return deepcopy(a)
        if op=='retrieval_query':return {'values':values()}
        if op=='document_search':
            from retrieval_service import search
            if getattr(self,'search_terms',''):
                return search(r,artifact('query')['values'],self.index,search_terms=self.search_terms)
            return search(r,artifact('query')['values'],self.index)
        if op=='history_requirement':return {'needed':False,'reason':'규정 효력·측정 절차 메타데이터 미확인. 주간 CSV 행을 공식 연속 측정으로 간주하지 않음.'}
        if op=='observation_history':raise data.ServiceError('HISTORY_NOT_VERIFIED','공식 측정 절차 메타데이터가 없습니다.')
        if op=='rule_evaluate':
            from rule_engine import evaluate
            docs=(artifact('documents') or {}).get('documents',[])
            if r['management'].get('site_contexts'):
                from management_batch import evaluate as evaluate_batch
                return evaluate_batch(r,docs)
            vs=values();v=next((v for v in vs if v.get('kind')=='scenario'),vs[0] if vs else None)
            if len({x.get('site') for x in vs})>1:
                result=evaluate({**r,'site':None},None,docs);result['reason']='다지점 예측의 순위는 농도 참고 비교입니다. 지점별 적용 구간·공식 경보 판단은 별도 확인이 필요합니다.';return result
            return evaluate(r,v,docs)
        if op=='packet_assemble':return packet_from(r,results)
        raise data.ServiceError('OPERATION_NOT_ALLOWED','허용되지 않은 처리입니다.')
