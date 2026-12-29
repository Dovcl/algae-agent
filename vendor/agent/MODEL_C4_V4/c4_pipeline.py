"""C4 V4: normalized request -> route plan -> services -> evidence -> checked answer."""
from datetime import datetime
import json
import time
import urllib.request
from zoneinfo import ZoneInfo
import config
import query_runtime as runtime
from query_router import build_plan
from execution import Executor
from answer_generation import generate
from llm_client import structured,structured_once,chat
_DEFAULT_WRITER = object()
_DEFAULT_CONTROLLER = object()


def server_ready():
    try:
        with urllib.request.urlopen(config.OLLAMA_URL+'/api/version',timeout=2):return True
    except OSError:return False


def ollama_chat(messages,schema=None):
    return chat(messages,schema or {'type':'object'})


def write_log(record):
    config.LOG_DIR.mkdir(parents=True,exist_ok=True)
    day=datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y%m%d')
    with (config.LOG_DIR/f'c4_v4_{day}.jsonl').open('a',encoding='utf-8') as f:
        f.write(json.dumps(record,ensure_ascii=False,allow_nan=False,default=str)+'\n')


@runtime.budgeted_pipeline
def execute(request,index=None,reference=None,truth=False,selector=structured,executor=None,answer_writer=_DEFAULT_WRITER,controller=_DEFAULT_CONTROLLER):
    from result_contract import goals
    requirements=goals(request)
    started=time.monotonic();plan=build_plan(request)
    if plan['decision']!='planned':
        raise ValueError('실행할 수 없는 요청: '+'; '.join(i['message'] for i in plan['issues']))
    controller = (structured if selector is structured else None) if controller is _DEFAULT_CONTROLLER else controller
    if controller is not None:
        from agent_controller import AgentExecutor
        execution=AgentExecutor(controller,index=index,backend=executor).run(plan,request,reference)
    else:
        execution=(executor or Executor(index)).run(plan,request,reference)
    evidence_seconds=time.monotonic()-started
    runtime.stage('실행 결과와 근거를 정리하고 있습니다')
    generated=generate(request,execution,selector)
    from answer_validation import enforce
    generated['final_validation']=enforce(execution,generated)
    if generated['llm_selection_fallback'] and execution['task_status'].get('management')=='complete':
        execution['task_status']['management']='partial'
        generated['display_text']+='\n\n관리 답변은 관련성 확인이 충분하지 않아 부분 완료로 기록했습니다.'
        generated['answer']['answer']=generated['display_text']
    packet=json.dumps(execution['packet'],ensure_ascii=False,allow_nan=False,default=str)
    record={'engine_version':'4.7.5','requirements':requirements,'request_id':request['request_id'],'time':datetime.now(ZoneInfo('Asia/Seoul')).isoformat(),
            'condition':'C4_V4','site':request['site'],'asof':request['time']['asof'] or request['time']['observation_date'],
            'question':request['original_text'],'request':request,'plan':plan,'execution':execution['nodes'],
            'task_status':execution['task_status'],'packet':packet,'evidence':execution['packet']['evidence'],
            'scenario':request['scenario_changes'],'leak_policy':'strict','llm':config.LLM_MODEL,
            'agent_control':execution.get('agent_control',{'mode':'workflow','status':'disabled','reason':'controller_not_configured'}),
            'seconds':{'evidence':round(evidence_seconds,2),'llm':round(time.monotonic()-started-evidence_seconds,2)},**generated}
    record['status']='answered' if all(x=='complete' for x in record['task_status'].values()) else 'partial' if any(x in ('complete','partial') for x in record['task_status'].values()) else 'unavailable'
    from grounded_response import apply, validate_published
    writer=selector if answer_writer is _DEFAULT_WRITER else answer_writer
    # Final-answer repair already owns the retry budget. Tool control retains its policy.
    apply(record, structured_once if writer is structured else writer)
    blocked = runtime.failure()
    publication = record.get('answer_generation', {})
    if blocked and publication.get('status') not in ('generated','constrained_generation','reviewed_structured'):
        publication['reason'] = blocked.kind
        if not any(status in ('complete', 'partial') for status in record['task_status'].values()):
            raise blocked
    runtime.stage('표시할 결과를 최종 확인하고 있습니다')
    check=validate_published(record)
    if not check['passed']:
        from data_services import ServiceError
        raise ServiceError('GENERATED_ANSWER_VALIDATION_FAILED', '생성 답변 검증 실패: '+', '.join(check['issues']))
    if record['agent_control']['status']=='workflow_fallback' and record.get('answer_generation',{}).get('status')!='failed':
        from agent_controller import fallback_notice
        notice = fallback_notice(record['agent_control'])
        if not record.get('answer_text') and notice not in record['display_text']:record['display_text']+='\n\n'+notice
    record['seconds']['llm']=round(time.monotonic()-started-evidence_seconds,2)
    if truth and 'scenario' not in request['tasks'] and record['evidence'].get('forecast'):
        # Evaluation occurs strictly after answer generation. It never enters the evidence packet.
        from data_services import observation
        from copy import deepcopy
        truth_request=deepcopy(request);truth_request['target_variable']='Cyanocell'
        truth_request['time'].update(observation_date=record['evidence']['forecast']['target_date'],lookup_mode='exact_date')
        o=observation(truth_request)
        record['ground_truth']={'cells_per_mL':o['value']} if o['status']=='ok' else None
    metrics = runtime.profile()
    if metrics is not None:
        record['runtime_profile'] = metrics
    write_log(record)
    return record


def run(site,asof,question='다음 주 유해남조류 농도',k=None,policy='strict',show_packet=False,truth=False,index=None,scenario=None):
    """Explicit Python API. Scenario entries declare past-window/target-week scopes.

    The historical var/op/value format is accepted only here, where the caller
    explicitly selects the scenario API. Natural-language chat must resolve scopes.
    """
    from request_types import new_request,VARIABLES,provenance,validate_contract
    from datetime import date,timedelta
    import re
    request=new_request(question);request.update(intent='scenario' if scenario else 'forecast',status='ready',site=site,target_variable='Cyanocell')
    request['tasks']=[request['intent']]
    request['time'].update(asof=str(asof),horizon_days=7,requested_target_date=(date.fromisoformat(str(asof))+timedelta(days=7)).isoformat())
    if re.search('조치|관리|대응',question):
        request['tasks'].append('management');request['management'].update(scope='site_specific',concentration_source=request['intent']);request['time']['policy_asof']=str(asof)
    for change in scenario or []:
        if 'variable' in change:request['scenario_changes'].append(change);continue
        var=change['var'];op=change['op']
        if var not in VARIABLES or op not in ('set','add','mul'):raise ValueError('Unsupported scenario change')
        request['scenario_changes'].append({'variable':var,'operation':op,'value':change['value'],'unit':'ratio' if op=='mul' else VARIABLES[var][1],
            'period':'target_week' if var=='Forecast_Temp' else 'historical_window','date':None,'column_scope':'all_matching','raw_text':json.dumps(change,ensure_ascii=False)})
    provenance(request,'/scenario_changes',None,'configured_default',transformation='explicit_python_api_scope')
    validate_contract(request)
    rec=execute(request,index,truth=truth)
    if show_packet:print(rec['packet'])
    return rec
