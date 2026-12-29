"""Runtime checks over evidence and citations; model prose cannot approve itself."""
from datetime import date
import math
import re
from data_services import ServiceError


def validate(execution,generated):
    ev=execution['packet']['evidence'];issues=[]
    def fail(code):issues.append(code)
    forecasts=list(ev.get('forecasts',[]))
    for key in ('forecast','scenario_forecast'):
        if ev.get(key) and not any(x is ev[key] for x in forecasts):forecasts.append(ev[key])
    for f in forecasts:
        try:
            q=[f['q_cells'][key] for key in ('q0.2','q0.5','q0.8')]
            if any(isinstance(n,bool) or not isinstance(n,(int,float)) or not math.isfinite(n) or n<0 for n in q) or q!=sorted(q):fail('INVALID_FORECAST_QUANTILES')
            if (date.fromisoformat(f['target_date'])-date.fromisoformat(f['asof'])).days!=7:fail('INVALID_FORECAST_DATES')
            if f['unit']!='cells/mL' or f['variable']!='Cyanocell':fail('INVALID_FORECAST_TARGET')
        except (KeyError,TypeError,ValueError):fail('INCOMPLETE_FORECAST_EVIDENCE')
    compare=ev.get('comparison')
    if compare:
        base=ev.get('forecast');scn=ev.get('scenario_forecast')
        if not base or not scn:fail('COMPARISON_PARENT_MISSING')
        else:
            a=base['q_cells']['q0.5'];b=scn['q_cells']['q0.5']
            if not math.isclose(compare['delta'],b-a,rel_tol=1e-9,abs_tol=1e-9):fail('COMPARISON_DELTA_MISMATCH')
            percent=compare['relative_percent']
            if a==0 and percent is not None or a!=0 and (percent is None or not math.isclose(percent,100*(b-a)/a,rel_tol=1e-9,abs_tol=1e-9)):fail('COMPARISON_RATIO_MISMATCH')
    for c in [c for f in forecasts for c in f.get('applied_changes',[])]:
        for cell in c['values']:
            before=cell['before'];after=cell['after'];v=c['value']
            expected=before*v if c['operation']=='mul' else before+v if c['operation']=='add' else v
            if not math.isclose(after,expected,rel_tol=1e-9,abs_tol=1e-9):fail('SCENARIO_CELL_MISMATCH')
    rule=ev.get('rule') or {}
    if rule.get('actual_alert_issued','unknown')!='unknown':fail('OFFICIAL_ALERT_UNVERIFIED')
    request=execution['packet']['request']
    if ev.get('management_result'):
        from management_batch import evaluate as evaluate_management_batch
        if ev['management_result']!=evaluate_management_batch(request,ev.get('documents',[])):fail('MANAGEMENT_SITE_RESULTS_MISMATCH')
    if rule.get('reported_sequence'):
        from rule_engine import evaluate,sequence_explanation
        expected=evaluate(request,ev.get('supplied_value'),ev.get('documents',[]))
        if rule.get('reported_sequence')!=expected.get('reported_sequence'):fail('MANAGEMENT_SEQUENCE_MISMATCH')
        if any(line not in generated['display_text'] for line in sequence_explanation(rule)):fail('MANAGEMENT_SEQUENCE_ANSWER_MISSING')
    if ev.get('scenario_result'):
        from scenario_batch import render as render_cases
        batch=ev['scenario_result'];byid={f['id']:f for f in batch['forecasts']}
        if len(byid)!=len(batch['forecasts']):fail('SCENARIO_DUPLICATE_ID')
        for c in batch['comparisons']:
            parents=[byid.get(i) for i in c['parents']]
            if len(parents)!=2 or not all(parents):fail('SCENARIO_PARENT_MISSING');continue
            base,changed=parents
            if base['case_id']!='baseline' or changed['case_id']!=c['case_id']:fail('SCENARIO_CASE_MISMATCH')
            if any(base.get(k)!=changed.get(k) for k in ('site','asof','target_date','model_version','data_version')):fail('SCENARIO_PARENT_SCOPE_MISMATCH')
            a=base['q_cells']['q0.5'];b=changed['q_cells']['q0.5']
            if c['baseline']!=a or c['changed']!=b or c['delta']!=b-a or c['relative_percent']!=(100*(b-a)/a if a else None):fail('SCENARIO_BATCH_ARITHMETIC_MISMATCH')
            wanted=next((x['changes'] for x in request['scenario_query']['cases'] if x['id']==c['case_id']),[])
            actual=changed.get('applied_changes',[])
            if len(actual)!=len(wanted) or any(not any(all(x.get(k)==y.get(k) for k in ('variable','operation','value','period','column_scope')) for x in actual) for y in wanted):fail('SCENARIO_CASE_CONDITIONS_MISMATCH')
        from comparison_contract import calculate as calculate_derived
        if batch.get('derived_calculations',[])!=calculate_derived(batch):fail('SCENARIO_DERIVED_COMPARISON_MISMATCH')
        if any(line not in generated['display_text'] for line in render_cases(batch)[0]):fail('SCENARIO_BATCH_ANSWER_MISSING')
    for c in ev.get('forecast_calculations',[]):
        byid={x['id']:x for x in [*ev.get('observations',[]),*forecasts]}
        parents=[byid.get(id) for id in c['source_ids']]
        if len(parents)!=2 or not all(parents):fail('FORECAST_COMPARISON_PARENT_MISSING');continue
        o,f=parents
        from forecast_context import comparison_day
        day=comparison_day(request.get('forecast_query') or {},f['asof'],f['target_date'])
        if o.get('status')!='ok' or o['site']!=f['site'] or o['date']!=day or c.get('observation_date',day)!=day or o['variable']!='Cyanocell':fail('FORECAST_COMPARISON_SCOPE_MISMATCH')
        before=o['value'];after=f['q_cells']['q0.5'];percent=100*(after-before)/before if before else None
        if c['before']!=before or c['after']!=after or not math.isclose(c['delta'],after-before,rel_tol=1e-9,abs_tol=1e-9) or c['percent']!=percent:fail('FORECAST_COMPARISON_ARITHMETIC_MISMATCH')
    if (request.get('forecast_query') or {}).get('compare_observation') and execution.get('task_status',{}).get('forecast')=='complete' and len(ev.get('forecast_calculations',[]))!=len(forecasts):fail('FORECAST_COMPARISON_WORK_MISSING')
    if ev.get('forecast_result'):
        from result_operations import calculate as result_calculate,render as result_render
        expected=result_calculate(ev['forecast_result'])
        if ev.get('result_operations',[])!=expected:fail('RESULT_OPERATION_MISMATCH')
        if any(line not in generated['display_text'] for line in result_render(expected)[0]):fail('RESULT_OPERATION_ANSWER_MISSING')
        from forecast_analysis import calculate as forecast_analysis
        if ev.get('forecast_analysis',[])!=forecast_analysis(ev['forecast_result']):fail('FORECAST_ANALYSIS_MISMATCH')
        if (request.get('forecast_query') or {}).get('context_sites') or (request.get('forecast_query') or {}).get('context_variables'):
            from forecast_context import render as context_render
            if any(part not in generated['display_text'] for part in context_render(ev['forecast_result'])):fail('CONTEXT_OBSERVATION_EXPLANATION_MISSING')
    if request.get('work_plan'):
        from work_coverage import calculate as work_coverage
        if generated.get('work_coverage')!=work_coverage(request,ev):fail('WORK_COVERAGE_MISMATCH')
        for x in generated.get('work_coverage',[]):
            if x['operation'].startswith('document_') and x['status']!='supported' and execution.get('task_status',{}).get('management')=='complete':fail('INCOMPLETE_WORK_MARKED_COMPLETE')
    from request_types import context_text
    if request.get('work_plan') and 'management' in request['tasks'] and (request.get('service_scope') or {}).get('category')!='concept':
        from management_response import notes,grounded_summary
        expected_explanations=notes(request,ev)+grounded_summary(request,ev)
        if any(part not in generated['display_text'] for part in expected_explanations):fail('MANAGEMENT_EXPLANATION_MISSING')
    if (request.get('work_plan') or {}).get('evidence_quote') not in (None,request['original_text'],context_text(request)):fail('WORK_PLAN_EVIDENCE_MISMATCH')
    observed=ev.get('observation_result')
    if observed and observed['query'].get('value_filter'):
        from observation_filters import selection,describe
        if observed.get('selection')!=selection(observed):fail('OBSERVATION_FILTER_MISMATCH')
        if describe(observed) not in generated['display_text']:fail('OBSERVATION_FILTER_ANSWER_MISSING')
    analysis=(request.get('observation_query') or {}).get('analysis') or {}
    if analysis.get('operations'):
        actual=ev.get('observation_analysis');observed=ev.get('observation_result')
        if not actual or not observed:fail('OBSERVATION_WORK_NOT_EXECUTED')
        else:
            from observation_analysis import calculate
            expected=calculate(request,observed)
            if actual!=expected:fail('OBSERVATION_ANALYSIS_MISMATCH')
            if {x['operation'] for x in actual['coverage']}!=set(analysis['operations']):fail('OBSERVATION_TASK_COVERAGE_MISMATCH')
            if actual['result_status']!='complete' and execution.get('task_status',{}).get('observation')=='complete':fail('INCOMPLETE_WORK_MARKED_COMPLETE')
    for d in ev.get('documents',[]):
        if d.get('published') and d['published']>request['time']['policy_asof']:fail('FUTURE_DOCUMENT')
        if d.get('source_kind')=='parsed_json':
            from parsed_retrieval import valid_evidence,notices
            if not valid_evidence(d):fail('PARSED_DOCUMENT_PROVENANCE_MISMATCH')
    if any(d.get('source_kind')=='parsed_json' for d in ev.get('documents',[])):
        from parsed_retrieval import notices
        if any(n not in generated['display_text'] for n in notices(ev['documents'])):fail('PARSED_DOCUMENT_DISCLOSURE_MISSING')
    ids={x['id'] for x in execution['packet'].get('artifacts',[]) if x.get('id')}
    obs=ev.get('observation_result') or {}
    ids.update(x['id'] for x in obs.get('summaries',[]))
    ids.update(x['id'] for x in obs.get('rows',[]))
    byid={x['id']:x for x in ev.get('documents',[])}
    for id,_,claim in generated['citations']:
        if id not in ids:fail('CITATION_ID_NOT_IN_PACKET')
        if id in byid and claim not in byid[id]['text']:fail('DOCUMENT_QUOTE_NOT_EXACT')
    displayed_ids=set(re.findall(r'\[((?:D|F|C|R|U|H|O|A)\d+)\]',generated['display_text']))
    if not displayed_ids<=ids:fail('DISPLAYED_CITATION_NOT_IN_PACKET')
    return {'passed':not issues,'issues':list(dict.fromkeys(issues)),
            'scope':'Evidence dates/quantiles/calculations/applied cells/citation identity/exact quotes/publication cutoff. Not predictive or semantic accuracy.'}


def enforce(execution,generated):
    result=validate(execution,generated)
    if not result['passed']:raise ServiceError('ANSWER_VALIDATION_FAILED','최종 근거 검증에 실패하여 답변을 확정하지 않았습니다: '+', '.join(result['issues']))
    return result
