"""Pure allowlisted execution planning; no IO and no LLM calls."""
import json
from pathlib import Path
from uuid import uuid4
import jsonschema
from request_types import validate_contract

SCHEMA=json.loads((Path(__file__).parent/'specs/route_plan.schema.json').read_text())

def validate_plan(plan):
    jsonschema.validate(plan,SCHEMA)
    seen=set()
    for node in plan['nodes']:
        if node['id'] in seen or not set(node['depends_on'])<=seen:raise ValueError('Invalid/cyclic execution graph')
        for b in node['bindings'].values():
            if b['source']=='node' and b['ref'] not in node['depends_on']:raise ValueError('Undeclared dependency')
        seen.add(node['id'])
    for output in plan['task_outputs']:
        if not set(output['node_ids'])<=seen:raise ValueError('Missing output node')
    if plan['decision']=='planned' and {x['task'] for x in plan['task_outputs']}!=set(plan['requested_tasks']):raise ValueError('Task coverage mismatch')
    if plan['decision']!='planned' and (plan['nodes'] or plan['task_outputs']):raise ValueError('Deferred plan must not execute tools')

def build_plan(request):
    validate_contract(request)
    plan={'plan_version':'1.0','router_version':'2.0','plan_id':uuid4().hex,'request_id':request['request_id'],
          'decision':'planned','requested_tasks':request['tasks'][:],'route_key':'+'.join(request['tasks']) or 'unknown',
          'capability_snapshot':'v2-single-site-7d','policy_snapshot':'strict-documents-research-forecast-v2',
          'resource_snapshot':'registered-resources-versioned-at-read','nodes':[],'task_outputs':[],'issues':[],
          'answer_contract':{'style':'grounded_explanation','partial_results':'report_per_task',
                             'required_disclosures':[],'numeric_authority':'validated_artifacts_only'}}
    if request['status']!='ready':
        plan['decision']='unsupported' if request['status']=='unsupported' else 'defer'
    elif request['intent']=='control':plan['decision']='control'
    else:
        from request_validation import semantic_errors
        plan['issues']=semantic_errors(request)
        if plan['issues']:plan['decision']='invalid'
    if plan['decision']!='planned':
        plan['issues'] += [{'code':x['code'],'message':x['message']} for x in request['issues']]
        plan['answer_contract']['style']='status_only';validate_plan(plan);return plan
    def add(id,op,deps=(),kind='none',when='dependencies_usable'):
        plan['nodes'].append({'id':id,'operation':op,'depends_on':list(deps),
          'bindings':{'request':{'source':'request','ref':request['request_id'],'pointer':''},
                      **{d:{'source':'node','ref':d,'pointer':'/artifact'} for d in deps}},
          'run_when':when,'evidence_kind':kind,'failure_policy':'report'})
    def output(task,nodes,rule):plan['task_outputs'].append({'task':task,'node_ids':nodes,'completion_rule':rule})
    tasks=request['tasks'];values=[]
    if request.get('scenario_query'):
        plan['capability_snapshot']='independent-scenario-cases-v1'
        add('scenarios','scenario_query',kind='F1');output('scenario',['scenarios'],'scenario_pair_valid')
        add('packet','packet_assemble',['scenarios'],'packet','after_dependencies_terminal')
        plan['answer_contract']['style']='template';validate_plan(plan);return plan
    if (request.get('service_scope') or {}).get('category')=='concept':
        plan['capability_snapshot']='water-concept-documents-v1'
        add('query','retrieval_query',when='after_dependencies_terminal')
        add('documents','document_search',['query'],'D')
        output('management',['documents'],'management_supported')
        add('packet','packet_assemble',['documents'],'packet','after_dependencies_terminal')
        validate_plan(plan);return plan
    if request.get('forecast_query') is not None:
        plan['capability_snapshot']='forecast-sites-dates-7d-v3'
        add('forecasts','forecast_query',kind='F1');output('forecast',['forecasts'],'forecast_valid')
        outputs=['forecasts']
        if 'management' in tasks:
            add('query','retrieval_query',['forecasts'],when='after_dependencies_terminal')
            add('documents','document_search',['query'],'D')
            add('history_requirement','history_requirement',['documents'],when='after_dependencies_terminal')
            add('history','observation_history',['history_requirement'],'O','history_requested')
            add('rule','rule_evaluate',['forecasts','documents','history'],'R','after_dependencies_terminal')
            output('management',['documents','rule'],'management_supported');outputs+=['documents','rule']
        add('packet','packet_assemble',outputs,'packet','after_dependencies_terminal')
        plan['answer_contract']['style']='template';validate_plan(plan);return plan
    if request.get('observation_query') is not None:
        plan['capability_snapshot']='observation-multi-site-variable-range-v3'
        add('observations','observation_query',kind='O')
        outputs=['observations']
        if (request['observation_query'].get('analysis') or {}).get('operations'):
            add('analysis','observation_analyze',['observations'],'C','after_dependencies_terminal');outputs.append('analysis')
        output('observation',outputs,'observation_available')
        add('packet','packet_assemble',outputs,'packet','after_dependencies_terminal')
        plan['answer_contract']['style']='template';validate_plan(plan);return plan
    if request['site']:add('site','site_metadata')
    if 'observation' in tasks:
        add('obs_check','observation_preflight',['site']);add('observation','observation_read',['obs_check'],'O')
        output('observation',['observation'],'observation_available')
        if request['management']['concentration_source']=='observation':values.append('observation')
    if 'forecast' in tasks or 'scenario' in tasks:
        add('forecast_check','forecast_preflight',['site']);add('prepared','forecast_prepare',['forecast_check'])
        add('forecast','forecast_base',['prepared'],'F1')
        if 'forecast' in tasks:output('forecast',['forecast'],'forecast_valid')
        if 'scenario' in tasks:
            add('changed','scenario_apply',['prepared'],'S');add('scenario','forecast_scenario',['prepared','changed'],'F2')
            add('comparison','scenario_compare',['forecast','scenario'],'C')
            output('scenario',['forecast','scenario','comparison'],'scenario_pair_valid');values.extend(['forecast','scenario'])
        else:values.append('forecast')
    if 'management' in tasks:
        source=request['management']['concentration_source']
        if source=='user':add('user_value','supplied_value',kind='U_or_H');values=['user_value']
        elif source in ('observation','forecast','scenario') and not values:
            add('reference','result_reference',kind='referenced');values=['reference']
        add('query','retrieval_query',values,when='after_dependencies_terminal')
        add('documents','document_search',['query'],'D')
        add('history_requirement','history_requirement',['documents'],when='after_dependencies_terminal')
        add('history','observation_history',['history_requirement'],'O','history_requested')
        add('rule','rule_evaluate',[*values,'documents','history'],'R','after_dependencies_terminal')
        output('management',['documents','rule',*values],'management_supported')
    add('packet','packet_assemble',[n['id'] for n in plan['nodes']],'packet','after_dependencies_terminal')
    if tasks==['observation']:plan['answer_contract']['style']='template'
    validate_plan(plan);return plan
