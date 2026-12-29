"""Independent scenario alternatives: every case starts from the same prepared baseline."""
from copy import deepcopy
import re,time
from request_types import new_request,issue,provenance,validate_contract


def parse(text,state,clock,default_asof=None,scope_resolver=None):
    from question_understanding import parse_changes,DATE_RE
    from observation_understanding import site_mentions
    from scenario_understanding import parse_scenario
    prior=state.pending_request or state.last_completed_request
    prior_q=(prior or {}).get('scenario_query')
    if prior_q and prior.get('intent')!='scenario':prior_q=None
    from scenario_language import prediction_sites
    names=prediction_sites(text);changes=parse_changes(text)
    repeat=bool(changes and len({c['variable'] for c in changes})<len(changes))
    comparison_text=re.sub(r'(?:기존|기본|원래|변경\s*전)\s*(?:조건|가정)(?:과|와)','BASELINE',text)
    alternatives=bool(re.search(r'(?:경우|가정|조건)(?:와|과)|대안|각\s*조건|각\s*경우',comparison_text) or repeat and re.search(r'각각.*(?:비교|어느)',text))
    if not ((changes and (len(names)>1 or alternatives and len(changes)>1)) or prior_q and not re.search(r'새\s*질문|다른\s*질문|별개로',text)):
        return None
    # Reuse single-case validation, with a representative condition per variable.
    # Alternative separation happens before semantic conflict validation, never by stacking edits.
    if changes:
        groups=[]
        if alternatives and len(changes)>1:
            if repeat:
                current=[];seen=set()
                for c in changes:
                    if c['variable'] in seen:groups.append(current);current=[];seen=set()
                    current.append(c);seen.add(c['variable'])
                if current:groups.append(current)
            elif re.search(r'(?:경우|가정|조건)(?:와|과)\s*(?:여기에|이에|거기에|위\s*조건에)',text):
                groups=[deepcopy(changes[:1]),deepcopy(changes)]
            else:groups=[[c] for c in changes]
        else:groups=[changes]
    elif prior_q:groups=[deepcopy(c['changes']) for c in prior_q['cases']]
    else:return None
    sites=names or (prior_q or {}).get('sites',[]) or ([prior['site']] if prior and prior.get('site') else [])
    r=parse_scenario(text,state,clock,default_asof,scope_resolver)
    if r is None:return None
    if r['intent']!='scenario':
        r.pop('scenario_query',None);return r
    ambiguous_case_edit=bool(prior_q and len(prior_q['cases'])>1 and changes and not alternatives)
    # Inherited pending scope/date answers apply to every case, without changing its values.
    if prior_q and not changes:
        for group in groups:
            for c in group:
                match=next((x for x in r['scenario_changes'] if x['variable']==c['variable']),None)
                if match:
                    for key in ('period','column_scope','unit'):
                        if c[key] in (None,'unknown'):c[key]=match[key]
    # Explicit shared period/scope from existing typed parser.
    if changes and prior_q:
        for group in groups:
            for c in group:
                old=next((x for case in prior_q['cases'] for x in case['changes'] if x['variable']==c['variable']),None)
                if old:
                    for key in ('period','column_scope','unit'):
                        if c[key] in (None,'unknown'):c[key]=old[key]
    r['scenario_changes']=deepcopy(groups[0]);r['site']=sites[0] if sites else None
    from comparison_contract import interpret
    r['scenario_query']={'sites':sites,'cases':[{'id':f'S{i}','changes':g} for i,g in enumerate(groups,1)],'comparison':interpret(text)}
    if prior_q and not changes and not r['scenario_query']['comparison']['operations']:
        r['scenario_query']['comparison']=deepcopy(prior_q.get('comparison',r['scenario_query']['comparison']))
    removable={'MULTI_SITE_SCENARIO','CONFLICTING_VALUES','AMBIGUOUS_REFERENCE_SITE'}
    r['issues']=[x for x in r['issues'] if x['code'] not in removable]
    r['clarification_questions']=[x['message'] for x in r['issues'] if x['blocking']][:3]
    if not r['issues']:r['status']='ready'
    explicit_boundaries=len(re.findall(r'(?:경우|가정|조건)(?:와|과)',comparison_text))
    if explicit_boundaries and len(groups)!=explicit_boundaries+1:
        issue(r,'AMBIGUOUS_SCENARIO_GROUPS','/scenario_query','대안별로 함께 바꿀 변수의 묶음을 확정하지 못했습니다. 각 대안의 변수·값을 분리해서 알려주세요. 임의로 대안을 나눠 실행하지 않았습니다.')
    if ambiguous_case_edit:
        r['scenario_query']=deepcopy(prior_q);r['scenario_changes']=deepcopy(prior_q['cases'][0]['changes'])
        issue(r,'AMBIGUOUS_SCENARIO_CASE','/scenario_query','직전 비교에 여러 조건이 있습니다. 바꿀 대안들을 함께 명시해 주세요. 예: TP 5% 감소하는 경우와 20% 감소하는 경우. 기존 대안을 하나로 합쳐 실행하지 않았습니다.')
    if len(sites)*len(groups)>12:issue(r,'SCENARIO_TOO_LARGE','/scenario_query','한 번에 최대 12개 지점·조건 조합을 비교합니다. 요청을 나누어 주세요.','unsupported')
    if 'management' in r['tasks']:issue(r,'SCENARIO_MANAGEMENT_SELECTION','/scenario_query','여러 조건의 예측 비교 후, 관리 판단에 사용할 지점과 조건을 하나 선택해 주세요.')
    from request_validation import semantic_errors
    for error in semantic_errors(r):issue(r,error['code'],'/scenario_query',error['message'])
    provenance(r,'/scenario_query',text,transformation='independent_scenario_cases')
    validate_contract(r);return r


def run(request,deadline_seconds=300):
    import data_services as ds
    from scenario_conditions import describe_change
    q=request['scenario_query'];forecasts=[];comparisons=[];failures=[];started=time.monotonic()
    for site in q['sites']:
        r=deepcopy(request);r['site']=site
        try:
            if time.monotonic()-started>deadline_seconds:raise ds.ServiceError('DEADLINE_EXCEEDED','시나리오 처리 시간 한도를 초과했습니다.')
            pre=ds.forecast_preflight(r);prepared=ds.prepare_forecast(r,pre)
            base=ds.predict(prepared);base.update(id=f'F{len(forecasts)+1}',case_id='baseline');forecasts.append(base)
        except Exception as e:
            failures.append({'site':site,'case_id':'baseline','code':getattr(e,'code','SCENARIO_ERROR'),'message':str(e)});continue
        for case in q['cases']:
            try:
                if time.monotonic()-started>deadline_seconds:raise ds.ServiceError('DEADLINE_EXCEEDED','시나리오 처리 시간 한도를 초과했습니다.')
                changed=ds.apply_scenario(prepared,case['changes']);f=ds.predict(prepared,changed)
                f.update(id=f'F{len(forecasts)+1}',case_id=case['id'],case_label=' · '.join(describe_change(c) for c in case['changes']));forecasts.append(f)
                c=ds.compare_forecasts(base,f);c.update(id=f'C{len(comparisons)+1}',parents=[base['id'],f['id']],site=site,case_id=case['id']);comparisons.append(c)
            except Exception as e:failures.append({'site':site,'case_id':case['id'],'code':getattr(e,'code','SCENARIO_ERROR'),'message':str(e)})
    result={'kind':'scenario_result','status':'ok','result_status':'complete' if comparisons and not failures else 'partial' if forecasts else 'unavailable','query':q,'forecasts':forecasts,'comparisons':comparisons,'failures':failures}
    from comparison_contract import calculate
    result['derived_calculations']=calculate(result)
    return result


def render(result):
    from answer_generation import fmt,fmt_delta
    from observation_catalog import site_name
    from scenario_conditions import applied_conditions
    from answer_generation import scenario_value,scenario_percent
    peers=[f["q_cells"]["q0.5"] for f in result["forecasts"]]
    lines=[];sources=[];byid={f['id']:f for f in result['forecasts']}
    lines.append('조건별 실험은 동일한 기본 입력에서 각각 시작하며, 다른 조건의 변경을 누적하지 않습니다.')
    for f in result['forecasts']:
        label='기본 조건' if f['case_id']=='baseline' else f['case_id']+' · '+f['case_label']
        lines.append(f"{site_name(f['site'])} · {f['asof']} 기준 → {f['target_date']} · {label}: 예측값 {scenario_value(f['q_cells']['q0.5'],peers)} cells/mL. [{f['id']}]")
        sources.append((f['id'],'조건별 TFT 예측',str(f['q_cells']['q0.5'])))
        if f['case_id']!='baseline':lines.append(applied_conditions(f))
    for c in result['comparisons']:
        ratio=f" ({scenario_percent(c['relative_percent'],2)}%)" if c['relative_percent'] is not None else ' (기본 예측값 0: 변화율 정의 불가)'
        lines.append(f"{site_name(c['site'])} · {c['case_id']}: 기본 예측 대비 차이 {fmt_delta(c['delta'])} cells/mL{ratio}. [{c['id']}]")
        sources.append((c['id'],'같은 지점·기준일의 조건 변경 비교',str(c)))
    from comparison_contract import calculate,render as render_derived
    # Recompute from the provided result to preserve partial-result behaviour.
    more,refs=render_derived(calculate(result));lines.extend(more);sources.extend(refs)
    for f in result['failures']:lines.append(f"처리하지 못한 조건: {site_name(f['site'])} · {f['case_id']} · {f['code']}: {f['message']}")
    lines.append('조건 변경은 나머지 입력을 유지한 모델 민감도 실험이며 실제 환경의 인과효과를 의미하지 않습니다.')
    return lines,sources
