"""Question-level work contract. Slots and tool execution remain independently checked."""
from copy import deepcopy
import re
from request_types import new_request,issue,validate_contract,provenance

MG=r'조치|대응|관리|경보|발령|해제|하향|상향|모니터링|점검|매뉴얼|지침|규정|채수|채취|분석\s*방법|담당|관계기관|기관별|대국민|주민.*안내|완화|통보|업무|방류량.*조정'
MG+=r'|정수장|정수처리|분말활성탄|전염소|중염소|역세척|침전슬러지|현미경\s*계수|시료.*(?:운반|보관|분석)|채취일|채수\s*시간'
def management_goal(text):
    return bool(re.search(MG,text))

def document_topics(text):
    topics=[]
    checks=[('sampling',r'채수|채취|현미경|계수|시험기준|시료.*(?:운반|보관|분석)|분석\s*방법'),('frequency',r'모니터링\s*(?:횟수|주기)|필수\s*분석|측정\s*횟수|채취일|채수\s*시간|주\s*2회.*간격'),('release',r'하향|해제|완화|(?:경보\s*)?단계.*조정|(?:대응|조치).*(?:줄여|줄이)'),('flow',r'(?:방류량|방류).*?(?:기관|업무|고려|조정)'),('versions',r'버전|서로\s*다른\s*연도|어느\s*기준'),('roles',r'기관별|각각.*(?:무엇|해야)|누가|통보|대국민|담당|대응계획'),('toxin',r'독소.*(?:검출|낮|관리)|독소.*경보'),('stage_compare',r'관심.*경계|경계.*관심|단계에\s*따라|단계별.*조치')]
    for topic,pattern in checks:
        if re.search(pattern,text):topics.append(topic)
    if re.search(r'발령.*기준|기준.*발령|한\s*(?:번|차례)|단회|연속|초과.*가능|판단할\s*수',text):topics.append('criteria')
    if re.search(r'조치|대응|준비|점검|어떻게.*관리|관리(?:해야|할|방안)|관리.*(?:방법|하나요|권고)',text):topics.append('actions')
    return list(dict.fromkeys(topics or ['general']))

def annotate(r,text=None):
    from request_types import context_text
    text=text or context_text(r);ops=[]
    if 'forecast' in r['tasks']:
        ops=['forecast']
        q=r.get('forecast_query') or {}
        if q.get('compare_observation'):ops.append('observed_comparison')
        if q.get('context_sites') or q.get('context_variables'):ops.append('context_observations')
        if q.get('analysis'):ops.extend(q['analysis'])
        ops.extend(q.get('result_operations',[]))
    if 'scenario' in r['tasks']:
        ops+=['scenario_conditions','scenario_pair']
        ops+=(r.get('scenario_query') or {}).get('comparison',{}).get('operations',[])
    if 'management' in r['tasks']:ops+=['document_'+t for t in document_topics(text)]
    if 'forecast' in r['tasks'] and 'management' in r['tasks'] and re.search(r'(?:과제|위험요인|검토\s*사항|항목)(?:들)?\s*(?:을|를|은|는)?\s*(?:3|세)\s*(?:가지|개)|(?:3|세)\s*(?:가지|개)(?:의)?\s*(?:과제|위험요인|검토\s*사항|항목)',text):ops.append('integrated_report_3')
    r['work_plan']={'operations':list(dict.fromkeys(ops)),'evidence_quote':text}
    return r

def special(text,state,clock,default_asof):
    from question_understanding import parse_changes,FUTURE,_dates
    from forecast_understanding import parse_forecast
    from management_understanding import stated_pair,parse_management
    if stated_pair(text):return parse_management(text,state,clock)
    if re.search(r'(?:향후|앞으로).*7\s*일\s*중|일별.*(?:최고|최대)|어느\s*날짜.*(?:가장|최고)',text) and re.search(r'예상|예측|향후|앞으로',text):
        r=new_request(text);r.update(intent='forecast',tasks=['forecast'])
        issue(r,'DAILY_FORECAST_UNAVAILABLE','/time','현재 TFT는 기준일의 정확히 7일 뒤 한 시점만 예측합니다. 향후 일별 예측이 없어 7일 중 최고 발생일을 판단할 수 없습니다.','unsupported');return r
    if re.search(r'예측\s*(?:결과|값).*?(?:없|제공되지|제공되지\s*않)',text):
        r=new_request(text);r.update(intent='management',tasks=['management'],status='ready',target_variable='Cyanocell')
        dates=_dates(text,r,clock);r['time']['policy_asof']=dates[0] if dates else clock.isoformat()
        r['management'].update(scope='general',concentration_source='none')
        r['work_plan']={'operations':['missing_forecast'],'evidence_quote':text};return r
    compound=bool(management_goal(text) and re.search(FUTURE+r'|전망',text) and not parse_changes(text))
    if not compound:
        if management_goal(text) and set(document_topics(text)) & {'sampling','frequency','release','flow','versions','roles'} and not parse_changes(text):
            from management_understanding import parse_management
            return parse_management(text,state,clock)
        return None
    r=parse_forecast(text,state,clock,default_asof,allow_management=True)
    if r is None:return None
    from forecast_context import annotate as annotate_context
    annotate_context(r,text)
    r['tasks']=['forecast','management'];r['management'].update(scope='site_specific' if r['site'] and len((r.get('forecast_query') or {}).get('sites',[]))==1 else 'general',concentration_source='forecast',decision_support=False)
    r['time']['policy_asof']=clock.isoformat() if re.search(r'(?:현재|최신|오늘).*관리\s*문서|관리\s*문서.*(?:현재|최신|오늘)',text) else r['time']['asof'] or clock.isoformat()
    from management_evidence import requested_scope
    stage,segment,topic=requested_scope(text);r['management'].update(requested_stage=stage,segment=segment,topic=topic)
    if re.search(r'현재[^.?!,]{0,40}(?:상태|관측|녹조|유해남조류|세포수)|관측값|관측.*예측|우선\s*관리|증가폭',text) and r.get('forecast_query'):r['forecast_query']['compare_observation']=True
    annotate(r);validate_contract(r);return r


def continue_required_tasks(r,text,state,clock):
    """A slot/scope answer completes the pending question, including auxiliary work."""
    from question_understanding import slot_only
    from request_types import context_text
    prior=state.pending_request or state.last_completed_request
    if not prior or r['intent'] not in ('forecast','scenario') or 'management' not in prior['tasks'] or 'management' in r['tasks']:return r
    if re.search(r'새\s*질문|다른\s*질문|별개로|예측(?:값)?\s*만|기본\s*예측|변경\s*없이|시나리오\s*말고|관리.*(?:빼|제외|말고)',text):return r
    if not any(p['source']=='prior_user_turn' and p['source_ref']==prior['request_id'] for p in r['provenance']):return r
    if not state.pending_request and not slot_only(text) and not re.search(r'그럼|같은|기준일|입력|조건|추가|빼|바꿔|수정',text):return r
    r['tasks'].append('management');r['management']=deepcopy(prior['management'])
    r['management'].update(concentration_source=r['intent'],scope='general' if len((r.get('forecast_query') or {}).get('sites',[]))>1 else 'site_specific')
    explicit_current=bool(re.search(r'(?:현재|최신|오늘).*관리\s*문서|관리\s*문서.*(?:현재|최신|오늘)',context_text(prior)))
    r['time']['policy_asof']=clock.isoformat() if explicit_current else r['time']['asof'] or clock.isoformat()
    provenance(r,'/tasks',prior['original_text'],'prior_user_turn',prior['request_id'],'retain_pending_auxiliary_work')
    return r
