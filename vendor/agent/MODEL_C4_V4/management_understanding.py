"""Management dialogue: retain a grounded value/reference, edit policy time separately."""
from copy import deepcopy
from datetime import date
import re
import config
from request_types import new_request,issue,provenance,validate_contract
from quantity_parsing import numbers,normalize,canonical_unit

from task_planning import MG

def _reference_candidates(record,source,site):
    ev=(record or {}).get('evidence',{})
    if source=='observation':items=ev.get('observations',[])
    elif source=='scenario':items=[ev.get('scenario_forecast')]
    else:items=ev.get('forecasts') or [ev.get('forecast')]
    return [x for x in items if x and x.get('status')=='ok' and (not site or x.get('site')==site)]

def stated_pair(text):
    from measurement_contract import concentration_numbers
    if not (re.search(MG,text) and re.search('실측|관측|측정',text) and re.search('예측|전망',text)):return None
    observed=[];predicted=[];end=0
    for item in concentration_numbers(text):
        match,value,unit=item
        if unit not in ('cells/mL','cells/L'):continue
        prefix=text[end:match.start()]
        roles=re.findall('예측|전망|관측|실측|측정',prefix)
        is_prediction=(roles and roles[-1] in ('예측','전망')) or re.match(r'\s*(?:로|으로)?\s*예측',text[match.end():])
        (predicted if is_prediction else observed).append(item)
        end=match.end()
    return (observed,predicted) if observed and predicted else None


def parse_management(text,state,clock):
    from question_understanding import DATE_RE,FUTURE,parse_changes,variable_mentions,_dates,slot_only
    from observation_understanding import site_mentions,variable_names
    prior=state.pending_request or state.last_completed_request
    old=bool(prior and prior['intent']=='management');explicit=bool(re.search(MG,text))
    new_topic=bool(re.search(r'새\s*질문|다른\s*질문|별개로',text))
    if new_topic:prior=None;old=False
    names=site_mentions(text);mentions=list(dict.fromkeys(v for _,_,v in variable_mentions(text)))
    # Combined data/model work is handled by the shared planner; never convert a
    # conditional model-input change into a supplied concentration.
    pair=stated_pair(text)
    edits=[] if pair else parse_changes(text)
    stated_measurements=bool(explicit and re.search(r'측정|관측|연속',text) and not re.search(r'%|퍼센트|다음\s*주|예측',text) and all(c['variable']=='Cyanocell' and c['unit']=='cells/mL' for c in edits))
    if edits and not stated_measurements and (any(c['variable']!='Cyanocell' or c['operation']!='set' for c in edits) or re.search(FUTURE,text)) and (not old or re.search(FUTURE,text)):return None
    if not pair and re.search(FUTURE,text) and re.search(r'예측|예보|다음\s*주|뒤|후',text):return None
    if re.search(r'관측|조회|실측|측정',text) and not explicit and not (old and slot_only(text)):return None
    follow=bool(prior and not new_topic and (re.search(r'그럼|그\s*결과|그\s*예측|그\s*관측|그\s*조건|거기|그\s*지점|같은|그날|문서.*기준|규정.*기준',text) or
          (old and (slot_only(text) or canonical_unit(text.strip()) or names or mentions or numbers(DATE_RE.sub(' ',text)) or re.search(r'농도|단위|기준|그대로|다시',text)))))
    if not (explicit or (old and follow)):return None
    inherit=bool(prior and follow)
    r=deepcopy(prior) if inherit else new_request(text)
    r.update(request_id=new_request(text)['request_id'],original_text=text,intent='management',tasks=['management'],status='ready',issues=[],clarification_questions=[],notices=[])
    r['forecast_query']=r['observation_query']=None;r['scenario_changes']=[];r['scenario_context']=None
    r.pop('scenario_query',None)
    if inherit:
        for p in r['provenance']:
            if p['source']=='user_text':p['source']='prior_user_turn'
        provenance(r,'/management',prior['original_text'],'prior_user_turn',prior['request_id'],'continue_management_context')
    else:r['supplied_values']=[]
    applicability_comparison=bool(len(names)>1 and re.search(r'(?:같은|동일한).*(?:기준|조치)|(?:기준|구분|유형).*(?:비교|차이)|적용할\s*수',text))
    if len(names)>8:issue(r,'MANAGEMENT_TOO_LARGE','/management','한 번에 최대 8개 지점을 비교합니다.','unsupported')
    if '칠곡' in text and not names:issue(r,'AMBIGUOUS_SITE','/site','칠곡보와 해평 중 어느 지점인가요?')
    old_site=r['site']
    if names:r['site']=names[0]
    if r['site'] and r['site'] not in config.SITE_META:
        issue(r,'MANAGEMENT_SITE_METADATA_MISSING','/site','이 지점은 관측 조회는 가능하지만 관리 적용 구간이 등록되지 않았습니다. 지점별 경보 기준을 적용할 수 없습니다.','unsupported')
    if old_site and r['site']!=old_site and not re.search(r'같은\s*(?:농도|값)|농도.*그대로',text):
        r['supplied_values']=[];r['management']['concentration_source']='none'
        r['notices'].append('지점을 바꾸어 이전 지점의 농도를 자동 재사용하지 않았습니다.')
    m=r['management'];m['scope']='site_specific' if r['site'] else 'general'
    if applicability_comparison:m['comparison_sites']=names
    elif names:m.pop('comparison_sites',None)
    from measurement_contract import count_info,concentration_numbers,bind_sites
    reported_count,ordered_measurements=count_info(text)
    count=re.search(r'(\d+)\s*회\s*연속',text)
    if count:m['reported_consecutive_count']=int(count[1])
    elif reported_count is not None:m['reported_consecutive_count']=reported_count
    current=re.search(r'(관심|경계|조류\s*대발생)(?:\s*경보)?(?:가|이)?\s*발령(?:된|돼|되어)',text)
    if current:m['current_stage']=current[1].replace(' ','')
    if re.search(r'경보(?:가|는)?\s*발령(?:되지\s*않|되지\s*못)|발령\s*중인\s*(?:조류)?경보(?:가|는)?\s*없|경보\s*미발령|경보가\s*없는',text):
        m['current_stage']='없음'
    from management_evidence import requested_scope
    stage,segment,topic=requested_scope(text)
    if stage:m['requested_stage']=stage
    if segment:m['segment']=segment
    m['topic']=topic
    m['decision_support']=bool(re.search(r'발령.*(?:해야|여부|확정|가능)|발령할',text))
    if inherit and not old:
        m['concentration_source']=prior['intent'] if prior['intent'] in ('observation','forecast','scenario') else 'none'
        r['supplied_values']=[]
        fq=prior.get('forecast_query') or {};oq=prior.get('observation_query') or {}
        if len(fq.get('sites',[]) or oq.get('sites',[]))>1 and not names:r['site']=None;m['scope']='general'
    dates=_dates(text,r,clock)
    # A policy-date edit preserves the concentration's observation/asof date.
    policy_edit=bool(re.search(r'(?:문서|규정|지침|매뉴얼|메뉴얼).*(?:기준일|기준으로|현재|최신|오늘)|(?:현재|최신|오늘).*(?:문서|규정|지침|매뉴얼|메뉴얼)',text))
    if policy_edit:
        if dates:r['time']['policy_asof']=dates[0]
        elif re.search(r'현재|최신|오늘',text):r['time']['policy_asof']=clock.isoformat()
        else:issue(r,'MISSING_POLICY_DATE','/time/policy_asof','관리문서 조회 기준일을 알려주세요.')
    elif dates:
        r['time']['policy_asof']=dates[0]
        if inherit and m['concentration_source'] in ('forecast','scenario'):
            issue(r,'AMBIGUOUS_MANAGEMENT_DATE','/time','예측 기준일을 바꾸나요, 관리문서 기준일만 바꾸나요? “관리문서 기준일” 또는 새 예측 요청으로 알려주세요.')
    qtext=DATE_RE.sub(' ',text)
    qtext=re.sub(r'\d+\s*회',lambda m:' '*len(m[0]),qtext)
    quantities=concentration_numbers(text)
    if pair:
        quantities,forecasts=pair
        m['reported_predictions']=[match[0] for match,v,u in forecasts]
        if len(quantities)==1 and reported_count is None:reported_count=1
        m['reported_consecutive_count']=reported_count or 1
        r['notices'].append('제시된 예측값은 연속 실측 횟수에 포함하지 않았습니다.')
    if quantities and reported_count is None:m.pop('reported_consecutive_count',None)
    sequence=bool(len(quantities)>1 and ordered_measurements and set(mentions)<= {'Cyanocell'} and any(u in ('cells/mL','cells/L') for _,_,u in quantities))
    if sequence and reported_count is None:m['reported_consecutive_count']=len(quantities)
    if sequence and reported_count is not None and reported_count!=len(quantities):issue(r,'MEASUREMENT_COUNT_MISMATCH','/supplied_values','연속 측정 횟수와 제시한 값의 개수가 다릅니다. 관측 순서와 값을 확인해 주세요.')
    if old and follow and not quantities and not policy_edit and not dates and not names and re.search(r'농도|값',text) and re.search(r'바꿔|수정|변경',text):
        issue(r,'UNRESOLVED_VALUE_CHANGE','/supplied_values','변경할 농도 값과 단위를 알려주세요. 이전 값으로 다시 실행하지 않았습니다.')
    # Strip numbers used only as stage labels rather than supplied concentrations.
    if not re.search(r'농도|녹조|남조류|세포|cells|클로로필|mg\s*/|[µμu]g\s*/',qtext,re.I) and not (old and follow):quantities=[]
    if len(quantities)>1 and not sequence:issue(r,'CONFLICTING_VALUES','/supplied_values','농도 값이 여러 개입니다. 관리에 사용할 변수와 값 하나를 알려주세요.')
    if quantities:
        _,v,unit=quantities[0]
        variable=mentions[0] if len(mentions)==1 else None
        if unit in ('cells/mL','cells/L'):variable='Cyanocell'
        old_value=(r['supplied_values'] or [None])[0]
        if old_value and follow:
            variable=variable or old_value['variable'];unit=unit or old_value['unit']
        input_value,input_unit=v,unit
        v,unit=normalize(v,unit,variable)
        r['supplied_values']=[{'variable':variable,'value':v,'unit':unit,'input_value':input_value,'input_unit':input_unit,'date':dates[0] if dates and not policy_edit else (old_value or {}).get('date'),'source':'scenario' if re.search(r'가정|라면|이면',text) else 'user','raw_text':text}]
        m['concentration_source']='user'
        provenance(r,'/supplied_values',text,transformation='grounded_quantity_and_unit_conversion')
        import math
        if not math.isfinite(v):
            r['supplied_values']=[]
            issue(r,'INVALID_VALUE','/supplied_values','표현 가능한 유한한 농도 값을 알려주세요.')
        elif unit==input_unit and old_value and follow and quantities[0][2] is None:r['notices'].append('생략한 단위는 직전 정규화 단위 '+str(unit)+'를 유지했습니다.')
        if sequence:
            common_unit=next(u for _,_,u in quantities if u in ('cells/mL','cells/L'))
            r['supplied_values']=[]
            for _,raw_value,raw_unit in quantities:
                value,unit=normalize(raw_value,raw_unit or common_unit,'Cyanocell')
                r['supplied_values'].append({'variable':'Cyanocell','value':value,'unit':unit,'input_value':raw_value,'input_unit':raw_unit or common_unit,'date':None,'source':'user','raw_text':text})
            r['notices'].append('여러 농도는 제시한 순서의 사용자 제공 관측 상황으로 보존했습니다. 실제 측정일·절차·공식 발령 이력은 검증되지 않았습니다.')
    elif r['supplied_values'] and inherit:
        v=r['supplied_values'][0]
        if len(mentions)==1:v['variable']=mentions[0]
        unit=canonical_unit(text.strip())
        if unit:
            if unit in ('cells/mL','cells/L'):v['variable']='Cyanocell'
            v.setdefault('input_value',v['value']);v['input_unit']=unit
            v['value'],v['unit']=normalize(v['input_value'],unit,v['variable'])
            provenance(r,'/supplied_values',text,transformation='complete_unit_and_normalize_once')
    r['target_variable']=(r['supplied_values'][0]['variable'] if r['supplied_values'] else mentions[0] if len(mentions)==1 else r['target_variable']) or 'Cyanocell'
    if names:bind_sites(r,text,names)
    elif m.get('site_contexts') and (concentration_numbers(text) or canonical_unit(text.strip())):
        if re.search(r'모두|둘\s*다|두\s*지점\s*다|각\s*지점',text) and concentration_numbers(text):
            bind_sites(r,text,[c['site'] for c in m['site_contexts']])
        else:
            issue(r,'AMBIGUOUS_SITE_EDIT','/management/site_contexts','여러 지점 중 어느 지점의 관측 상황을 바꿀까요? 지점을 지정하거나 모두 같은 값으로 변경한다고 알려주세요.')
    if m['concentration_source'] in ('forecast','scenario','observation'):
        candidates=_reference_candidates(state.last_record,m['concentration_source'],r['site'])
        if len(candidates)==1:
            selected=candidates[0];r['site']=selected['site'];r['target_variable']=selected['variable']
            if selected['kind']=='observation':r['time']['observation_date']=selected['date'];r['time']['lookup_mode']='exact_date'
            else:r['time']['asof']=selected['asof'];r['time']['requested_target_date']=selected['target_date']
            provenance(r,'/management/concentration_source',text,'validated_result',(state.last_record or {}).get('request_id'),'select_one_verified_artifact')
        elif len(candidates)>1:issue(r,'AMBIGUOUS_REFERENCE','/management','직전 결과에 여러 지점·변수·날짜가 있습니다. 관리에 사용할 결과 하나를 지정해 주세요.')
        else:issue(r,'REFERENCE_UNAVAILABLE','/management','재사용할 성공한 관측·예측 결과가 없습니다. 농도와 단위 또는 관측 날짜를 알려주세요.')
    m['scope']='site_specific' if r['site'] else 'general'
    from task_planning import document_topics
    informational=bool(set(document_topics(text)) & {'sampling','frequency','release','flow','versions','roles','criteria','stage_compare'})
    if m['scope']=='site_specific' and m['concentration_source']=='none' and not m.get('requested_stage') and not informational:
        if dates and not policy_edit:
            r['tasks']=['observation','management'];m['concentration_source']='observation'
            r['time'].update(observation_date=dates[0],lookup_mode='exact_date')
        else:issue(r,'MISSING_MANAGEMENT_CONTEXT','/management','관리 판단에 사용할 농도와 단위, 또는 관측값을 조회할 날짜를 알려주세요.')
    from request_types import VARIABLES
    import math
    for v in r['supplied_values']:
        if v['unit'] is None:issue(r,'MISSING_UNIT','/supplied_values','제공하신 농도의 단위가 무엇인가요? 예: cells/mL')
        if v['variable'] is None:issue(r,'AMBIGUOUS_VARIABLE','/supplied_values','유해남조류 세포수인지 클로로필-a인지 알려주세요.')
        if not math.isfinite(v['value']) or v['value']<0:issue(r,'INVALID_VALUE','/supplied_values','농도는 유한한 음이 아닌 값이어야 합니다.')
        if v['variable'] and v['unit'] and v['unit']!=VARIABLES[v['variable']][1]:issue(r,'INVALID_UNIT','/supplied_values','변수와 단위가 맞지 않습니다. 값을 확인해 주세요.')
    if any(i['code'] in ('INVALID_DATE','MISSING_YEAR') for i in r['issues']):r['time']['policy_asof']=None
    else:r['time']['policy_asof']=r['time']['policy_asof'] or r['time']['asof'] or r['time']['observation_date'] or clock.isoformat()
    if r['time']['policy_asof'] and r['time']['policy_asof']>clock.isoformat():issue(r,'FUTURE_POLICY_UNSUPPORTED','/time/policy_asof','미래에 적용될 관리 규정은 확인할 수 없습니다.','unsupported')
    if r['status']=='unsupported':r['clarification_questions']=[]
    else:r['clarification_questions']=r['clarification_questions'][:3]
    if r['status']=='ready':
        from request_validation import semantic_errors
        for e in semantic_errors(r):issue(r,e['code'],'/management',e['message'])
    validate_contract(r);return r
