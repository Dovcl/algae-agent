"""Scenario requests edit a typed condition set, never the prediction target."""
from copy import deepcopy
from datetime import date,timedelta
import math,re
import config
from request_types import new_request,issue,provenance,validate_contract,VARIABLES
from quantity_parsing import canonical_unit,normalize


def _context(prior):
    c=deepcopy((prior or {}).get('scenario_context') or {})
    c.setdefault('history_policy',((prior or {}).get('forecast_query') or {}).get('history_policy','independent'))
    return c

def parse_scenario(text,state,clock,default_asof=None,scope_resolver=None):
    from question_understanding import DATE_RE,FUTURE,MANAGEMENT,parse_changes,slot_only,_dates,HISTORY
    from observation_understanding import site_mentions,variable_names
    from observation_time import time_change_requested
    prior=state.pending_request or state.last_completed_request
    if re.search(r'새\s*질문|다른\s*질문|별개로',text):prior=None
    is_prior=bool(prior and prior['intent']=='scenario')
    changes=parse_changes(text);mg=bool(re.search(MANAGEMENT,text));future=bool(re.search(FUTURE,text))
    from scenario_language import prediction_sites
    names=prediction_sites(text);vars_=variable_names(text)
    edit=bool(re.search(r'바꿔|수정|추가|제외|빼|취소|다시.*(?:계산|예측)|재계산|재예측',text))
    baseline=bool(is_prior and re.search(r'변경\s*없이|조건.*(?:빼|제외|취소)|기본\s*예측|원래.*예측|시나리오\s*말고',text))
    follow=bool(is_prior and (slot_only(text) or canonical_unit(text.strip()) or changes or edit or names or DATE_RE.search(text) or re.search(r'\d{1,2}\s*월\s*\d{1,2}\s*일|그럼|같은|그날|재현|독립|기준|최근|입력|전체|모두|전부',text) or time_change_requested(text) or (prior.get('scenario_context') or {}).get('pending_month_day') and re.search(r'20\d{2}\s*년',text)))
    if mg and not changes and not future:return None
    if re.search(r'조회|관측값|실측값|측정값',text) and not changes and not future:return None
    if names and DATE_RE.search(text) and vars_ and not changes and not future and not edit:return None
    if not ((changes and (future or not mg)) or follow or baseline):return None
    if not is_prior and not changes:return None
    unresolved_edit=bool(is_prior and edit and vars_ and not changes and not baseline and not DATE_RE.search(text))
    inherit=bool(prior and (is_prior or prior['intent']=='forecast') and not re.search(r'새\s*질문|다른\s*질문|별개로',text))
    r=new_request(text);r.update(intent='scenario',tasks=['scenario']+(['management'] if mg else []),status='ready',target_variable='Cyanocell')
    c=_context(prior if inherit else None);r['scenario_context']=c
    if unresolved_edit:issue(r,'UNRESOLVED_SCENARIO_EDIT','/scenario_changes','변경할 변수의 새 값·연산·단위를 알려주세요. 이전 조건으로 다시 실행하지 않았습니다.')
    if inherit:
        r['site']=prior['site'];r['time'].update({k:prior['time'][k] for k in ('asof','requested_target_date')})
        r['scenario_changes']=deepcopy(prior['scenario_changes']) if is_prior else []
        provenance(r,'/scenario_changes',prior['original_text'],'prior_user_turn',prior['request_id'],'retain_unchanged_scenario_fields')
        fq=prior.get('forecast_query') or {}
        if len(fq.get('sites',[]))>1 and not names:r['site']=None;issue(r,'AMBIGUOUS_REFERENCE_SITE','/site','직전 예측에는 여러 지점이 있습니다. 조건 변경 실험에 사용할 지점 하나를 알려주세요.')
        if len(fq.get('asof_dates',[]))>1 and not DATE_RE.search(text):r['time']['asof']=None;issue(r,'AMBIGUOUS_REFERENCE_DATE','/time/asof','직전 예측에는 여러 기준일이 있습니다. 사용할 기준일 하나를 알려주세요.')
    if len(names)>1:issue(r,'MULTI_SITE_SCENARIO','/site','조건 변경 실험은 같은 지점·기준일의 두 예측을 비교합니다. 지점 하나를 알려주세요.')
    if names:r['site']=names[0]
    if '칠곡' in text and not names:issue(r,'AMBIGUOUS_SITE','/site','칠곡보와 해평 중 어느 지점인가요?')
    if r['site'] and r['site'] not in config.SITE_META:issue(r,'MODEL_UNAVAILABLE','/site','이 관측 지점에는 등록된 예측모델이 없습니다.','unsupported')
    if baseline and not changes:
        # Removing one condition retains the others; removing all returns a plain forecast.
        if vars_ and not re.search(r'기본\s*예측|변경\s*없이|시나리오\s*말고',text):r['scenario_changes']=[x for x in r['scenario_changes'] if x['variable'] not in vars_]
        else:r['scenario_changes']=[]
    if changes:
        previous={x['variable']:x for x in r['scenario_changes']}
        replace_all=bool(re.search(r'조건.*(?:전부|모두|전체).*(?:교체|바꿔)|이\s*조건만\s*적용',text))
        if replace_all:r['scenario_changes']=[]
        for change in changes:
            old=previous.get(change['variable'])
            if change['period']=='unknown' and inherit:
                scopes={x['period'] for x in previous.values()}
                if old:change['period']=old['period']
                elif scopes=={'historical_window'}:change['period']='historical_window'
            if change['column_scope']=='unknown' and old:change['column_scope']=old['column_scope']
            if change['unit'] is None and old and change['operation']!='mul':change['unit']=old['unit']
        variables={x['variable'] for x in changes}
        r['scenario_changes']=[x for x in r['scenario_changes'] if x['variable'] not in variables]+changes
        provenance(r,'/scenario_changes',text,transformation='merge_explicit_variable_edits')
    elif scope_resolver and state.pending_request and is_prior:
        completion=scope_resolver(text,state.pending_request)
        for key,value in completion.items():
            for change in r['scenario_changes']:
                if change[key]=='unknown':change[key]=value
            provenance(r,'/scenario_changes',text,transformation='complete_pending_'+key)
        from question_understanding import NEGATIVE_SCOPE
        if not re.search(NEGATIVE_SCOPE,text):
            scope='site' if re.search(r'지점만|지점\s*자체',text) else 'upstream' if re.search(r'상류만|상류\s*열',text) else None
            if scope:
                for change in r['scenario_changes']:
                    if change['column_scope']=='unknown':change['column_scope']=scope
    missing_units=[x for x in r['scenario_changes'] if x['unit'] is None]
    unit=canonical_unit(text.strip())
    if unit and len(missing_units)==1:
        change=missing_units[0]
        if change['value'] is not None:change['value'],change['unit']=normalize(change['value'],unit,change['variable'])
    if DATE_RE.search(text):c.pop('pending_month_day',None)
    partial=c.get('pending_month_day');year=re.search(r'(20\d{2})\s*년',text)
    completed=bool(partial and year and not DATE_RE.search(text))
    dates=_dates(f"{year[1]}년 {partial['month']}월 {partial['day']}일" if completed else text,r,clock)
    if completed:c.pop('pending_month_day',None)
    md=re.search(r'(\d{1,2})\s*월\s*(\d{1,2})\s*일',text) if not DATE_RE.search(text) else None
    if md and not dates:c['pending_month_day']={'month':int(md[1]),'day':int(md[2]),'role':'target' if re.search('대상일|목표일|예측일',text) else 'asof'}
    if dates:
        from forecast_understanding import explicit_date_roles
        roles,conflicts=explicit_date_roles(text)
        if conflicts:issue(r,'CONFLICTING_DATE_ROLES','/time','조건 변경 실험의 기준일과 대상일을 하나씩 알려주세요.')
        target_only=(partial['role']=='target' if completed else bool(re.search(r'대상일|목표일|예측일',text) and not re.search('기준',text)))
        if len(dates)>2:issue(r,'MULTI_DATE_SCENARIO','/time','조건 변경 실험의 기준일과 대상일을 하나씩 알려주세요.')
        elif 'asof' in roles and 'target' in roles:r['time'].update(asof=roles['asof'],requested_target_date=roles['target'])
        elif target_only:
            r['time'].update(asof=(date.fromisoformat(dates[0])-timedelta(days=7)).isoformat(),requested_target_date=dates[0]);r['notices'].append('명시한 대상일에서 7일을 역산한 기준일을 사용합니다.')
        else:r['time'].update(asof=dates[0],requested_target_date=dates[1] if len(dates)>1 else None)
        c.pop('pending_time_shift',None)
        provenance(r,'/time',text,transformation='scenario_date_roles')
    elif c.get('pending_time_shift') and re.fullmatch(r'\s*(?:네|응|그래|맞아|맞아요)[.!?\s]*',text):
        if r['time']['asof']:r['time']['asof']=(date.fromisoformat(r['time']['asof'])+timedelta(days=c['pending_time_shift'])).isoformat();r['time']['requested_target_date']=None
        c.pop('pending_time_shift',None)
    elif re.search(r'같은\s*기준일|기준일.*그대로',text):c.pop('pending_time_shift',None)
    elif is_prior and re.search(r'다음\s*기준일|기준일.*(?:7\s*일|일주일|한\s*주).*(?:뒤|옮|바꿔)',text):
        if r['time']['asof']:r['time']['asof']=(date.fromisoformat(r['time']['asof'])+timedelta(days=7)).isoformat();r['time']['requested_target_date']=None
    elif is_prior and re.search(r'그\s*다음\s*주|다음\s*(?:시점|예측|결과)|이전\s*(?:시점|예측|결과)',text):c['pending_time_shift']=-7 if '이전' in text else 7
    elif is_prior and time_change_requested(text) and not dates and not md and not re.search(r'2\s*주|두\s*주|같은|그대로',text):issue(r,'UNRESOLVED_TIME_CHANGE','/time','변경할 기준일을 날짜로 알려주세요. 이전 날짜로 다시 실행하지 않았습니다.')
    if c.get('pending_time_shift'):issue(r,'AMBIGUOUS_TIME','/time','기준일을 '+('7일 전' if c['pending_time_shift']<0 else '7일 뒤')+'로 옮길까요? “네” 또는 원하는 날짜로 알려주세요.')
    if c.get('pending_month_day'):issue(r,'MISSING_YEAR','/time','몇 년의 날짜인지 알려주세요. 월·일과 변경 조건은 유지하고 있습니다.')
    if any(x['code'] in ('INVALID_DATE','MISSING_YEAR') for x in r['issues']):r['time']['asof']=r['time']['requested_target_date']=None
    if not r['time']['asof'] and default_asof and not r['issues']:r['time']['asof']=default_asof
    if re.search(r'학습\s*기간.*재현|재현\s*실험|과거\s*재현',text):c['history_policy']='training_replay'
    elif re.search(r'독립\s*(평가|예측)|재현\s*말고',text):c['history_policy']='independent'
    if re.search(r'다다음\s*주|다음\s*달|한\s*달|한달|내일|다음\s*주\s*[월화수목금토일]요일',text) or any(int(n)*(7 if unit=='주' else 1)!=7 for n,unit in re.findall(r'(\d+)\s*(주|일)\s*(?:뒤|후)',text)):issue(r,'HORIZON_UNSUPPORTED','/time','현재 모델은 기준일로부터 정확히 7일 뒤 한 시점만 예측합니다.','unsupported')
    r['time']['horizon_days']=7
    if r['time']['asof']:
        target=(date.fromisoformat(r['time']['asof'])+timedelta(days=7)).isoformat()
        if r['time']['requested_target_date'] and r['time']['requested_target_date']!=target:issue(r,'HORIZON_UNSUPPORTED','/time','대상일은 기준일의 정확히 7일 뒤여야 합니다.','unsupported')
        else:r['time']['requested_target_date']=target
    else:issue(r,'MISSING_ASOF','/time/asof','조건 변경 예측의 기준일을 알려주세요. 예: 2023-06-12')
    if not r['site']:issue(r,'MISSING_SITE','/site','어느 지점인가요? 예: 칠서, 칠곡보, 해평')
    if baseline and not r['scenario_changes']:
        from forecast_understanding import blank_query,validate_query
        q=blank_query();q.update(sites=[r['site']] if r['site'] else [],asof_dates=[r['time']['asof']] if r['time']['asof'] else [],history_policy=c['history_policy'])
        r.update(intent='forecast',tasks=['forecast'],forecast_query=q,scenario_context=None)
        r['notices'].append('조건 변경을 해제하고 동일 지점·기준일의 기본 예측을 요청했습니다.')
    elif not r['scenario_changes']:issue(r,'MISSING_SCENARIO_VALUE','/scenario_changes','변경할 변수와 값, 단위와 적용 기간을 알려주세요.')
    for change in r['scenario_changes']:
        if change['variable']=='Forecast_Temp' and not re.search(r'최고\s*기온|Forecast_Temp',text,re.I):
            issue(r,'AMBIGUOUS_VARIABLE','/scenario_changes','예보 최고기온을 변경할까요?')
        if change['variable']=='Temp' and '예보' in text and not any(x['variable']=='Forecast_Temp' for x in r['scenario_changes']):issue(r,'AMBIGUOUS_VARIABLE','/scenario_changes','예측 대상 주의 예보 최고기온을 뜻하나요? “예보 최고기온”으로 알려주세요.')
        if change['value'] is None or not math.isfinite(change['value']):issue(r,'INVALID_VALUE','/scenario_changes','유한한 변경값을 알려주세요.')
        if change['operation'] is None:issue(r,'AMBIGUOUS_SCENARIO_OPERATION','/scenario_changes','증가·감소·설정 중 어떤 변경인가요? 변수와 변경값을 함께 알려주세요.')
        if change['period']=='unknown':issue(r,'MISSING_SCENARIO_SCOPE','/scenario_changes','최근 2주 입력을 모두 바꾸는 가정인가요? 적용 기간을 알려주세요.')
        if change['column_scope']=='unknown':issue(r,'AMBIGUOUS_COLUMN_SCOPE','/scenario_changes','상류·지점의 모든 관련 열을 바꾸나요? “관련 열 모두”, “지점만” 또는 “상류만”으로 알려주세요.')
        if change['unit'] is None:issue(r,'MISSING_UNIT','/scenario_changes','변경값의 단위를 알려주세요.')
        if change['operation']=='mul' and change['value'] is not None and change['value']<0:issue(r,'INVALID_VALUE','/scenario_changes','음수 배율은 사용할 수 없습니다.')
        expected='target_week' if change['variable']=='Forecast_Temp' else 'historical_window'
        if change['period'] not in ('unknown',expected):issue(r,'FUTURE_VARIABLE_UNSUPPORTED','/scenario_changes','실측 변수는 최근 2주 입력 전체, 예보 최고기온은 대상 주 입력만 변경할 수 있습니다.','unsupported')
        if change['unit'] and change['operation'] and change['unit']!=('ratio' if change['operation']=='mul' else VARIABLES[change['variable']][1]):issue(r,'INVALID_UNIT','/scenario_changes','변수와 변경값의 단위가 맞지 않습니다.')
    cv=[x['variable'] for x in r['scenario_changes']]
    if len(set(cv))!=len(cv):issue(r,'CONFLICTING_VALUES','/scenario_changes','같은 변수의 변경값이 여러 개입니다. 적용할 조건 하나를 알려주세요.')
    if mg:r['management'].update(scope='site_specific',concentration_source='scenario');r['time']['policy_asof']=r['time']['asof'] or clock.isoformat()
    if mg and re.search(r'(?:현재|최신|오늘).*관리\s*문서|관리\s*문서.*(?:현재|최신|오늘)',text):r['time']['policy_asof']=clock.isoformat()
    if r['status']=='ready':
        from request_validation import semantic_errors
        for e in semantic_errors(r):issue(r,e['code'],'/scenario_changes',e['message'])
    if r['status']=='unsupported':r['clarification_questions']=[]
    else:r['clarification_questions']=r['clarification_questions'][:3]
    provenance(r,'/scenario_changes',text,transformation='typed_scenario_edit');validate_contract(r);return r
