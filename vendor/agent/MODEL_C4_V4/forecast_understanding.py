"""Typed forecast requests: dates have roles, sites are explicit, changes stay scenarios."""
from copy import deepcopy
from datetime import date,timedelta
import re,math
import config
from request_types import new_request,issue,provenance,validate_contract
from observation_understanding import site_mentions,variable_names,typo_candidates
from observation_time import time_change_requested


def blank_query():return {'sites':[],'asof_dates':[],'target_date':None,'horizon_days':7,'history_policy':'independent','site_candidates':[]}

def explicit_date_roles(text):
    from question_understanding import DATE_RE
    roles={};conflicts=[]
    for match in DATE_RE.finditer(text):
        before=text[max(0,match.start()-16):match.start()];after=text[match.end():match.end()+12]
        role='asof' if re.search(r'기준(?:일|날짜)?\s*(?:은|는|:|이|을|를)?\s*$',before) else 'target' if re.search(r'(?:대상일|목표일|예측일)\s*(?:은|는|:|이|을|를)?\s*$',before) else 'asof' if re.match(r'\s*(?:을|를)?\s*기준',after) else 'target' if re.match(r'\s*(?:을|를)?\s*(?:예측\s*)?(?:대상일|대상으로|목표일)',after) else None
        if role=='asof' and 'asof' in roles and re.search(r'DATE\s*기준\s*$',DATE_RE.sub('DATE',before)):role=None
        if role:
            try:value=date(*map(int,match.groups())).isoformat()
            except ValueError:continue
            if role in roles and roles[role]!=value:conflicts.append(role)
            roles[role]=value
    return roles,conflicts

def validate_query(q):
    from observation_catalog import registry
    errors=[]
    if not q['sites']:errors.append(('MISSING_SITE','예측할 지점을 알려주세요. /sites로 조회할 수 있습니다.'))
    if not q['asof_dates']:errors.append(('MISSING_ASOF','예측 기준일을 알려주세요. 예: 2023-06-12'))
    if any(s not in registry() for s in q['sites']+q.get('context_sites',[])):errors.append(('UNKNOWN_SITE','등록된 지점이나 지점 코드를 선택해 주세요.'))
    if q['horizon_days']!=7:errors.append(('HORIZON_UNSUPPORTED','현재 TFT는 기준일에서 정확히 7일 뒤 한 시점만 예측합니다.'))
    if q['target_date'] and (len(q['asof_dates'])!=1 or (date.fromisoformat(q['target_date'])-date.fromisoformat(q['asof_dates'][0])).days!=7):errors.append(('HORIZON_UNSUPPORTED','대상일은 단일 기준일의 정확히 7일 뒤여야 합니다.'))
    for key,value in q.get('screen',{}).items():
        if key in ('observed_max','observed_min','delta_min') and (isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value) or value<0):errors.append(('INVALID_SCREEN_VALUE','선별 기준은 유한한 음이 아닌 수치여야 합니다.'))
    if len(q['sites'])*len(q['asof_dates'])>64:errors.append(('FORECAST_TOO_LARGE','한 번에 최대 64개 지점·기준일 조합을 예측합니다. 요청을 나누어 주세요.'))
    return errors


def parse_forecast(text,state,clock,default_asof=None,semantic_forecast=False,allow_management=False):
    from question_understanding import DATE_RE,FUTURE,MANAGEMENT,parse_changes,slot_only,_dates
    prior=state.pending_request or state.last_completed_request
    explicit=semantic_forecast or bool(re.search(FUTURE+r'|내일|전망|예상\s*농도|(?i:forecast|predict)',text));is_prior=bool(prior and prior['intent']=='forecast')
    from result_operations import parse as result_plan
    compare_observed=bool(set(result_plan(text)['operations']) & {'observed_comparison','ratio_observation'})
    if prior and prior['intent']=='scenario' and prior['status']=='clarify' and not re.search(r'변경\s*없이|시나리오\s*말고',text):return None
    if prior and prior['intent']=='observation' and not re.search(r'예측|예보',text) and (re.search(r'그\s*(?:다음|전)\s*(?:주|달|날)',text) or re.fullmatch(r'\s*(?:다음|이전|전)\s*(?:주|달|날)(?:은|는|도)?[?.!\s]*',text)):return None
    if (re.search(MANAGEMENT,text) and not allow_management) or parse_changes(text):return None
    if re.search(r'현재와|관측값도|관측값과|관측.*예측.*함께',text) and not allow_management and not compare_observed:return None
    if re.search(r'관측|실측|조회|측정',text) and not re.search(r'예측|예보',text) and not compare_observed and not allow_management:return None
    names=site_mentions(text);variables=variable_names(text)
    follow=bool(re.search(r'그럼|같은|다음\s*기준일|기준일.*(?:바꿔|변경|옮겨)|그\s*다음|재현|그대로',text) or time_change_requested(text))
    date_text=bool(DATE_RE.search(text) or re.search(r'\d+\s*월\s*\d+\s*일|오늘|지금|어제',text) or (is_prior and (prior.get('forecast_query') or {}).get('pending_month_day') and re.search(r'20\d{2}\s*년',text)))
    criteria_reply=bool(is_prior and (prior.get('forecast_query') or {}).get('screen') and re.search(r'\d.*(?:미만|이하|이상|초과)',text))
    short=criteria_reply or slot_only(text) or bool(re.fullmatch(r'\s*(?:모두|전체|전부|네|응|맞아|맞아요)[.?!\s]*',text))
    if not (explicit or (is_prior and (short or follow or date_text or names))):return None
    if is_prior and re.search(r'새\s*질문|다른\s*질문',text):prior=None;is_prior=False
    q=deepcopy(prior.get('forecast_query')) if is_prior and prior.get('forecast_query') else blank_query()
    if is_prior and not prior.get('forecast_query'):
        q['sites']=[prior['site']] if prior['site'] else [];q['asof_dates']=[prior['time']['asof']] if prior['time']['asof'] else []
    original_dates=q['asof_dates'][:]
    r=new_request(text);r.update(intent='forecast',tasks=['forecast'],status='ready',target_variable='Cyanocell')
    if is_prior:provenance(r,'/forecast_query',prior['original_text'],'prior_user_turn',prior['request_id'],'forecast_context')
    if not is_prior and prior and prior['intent']=='observation' and follow:
        oq=prior.get('observation_query') or {};oldsites=oq.get('sites') or ([prior['site']] if prior['site'] else [])
        if len(oldsites)==1:q['sites']=oldsites
        elif oldsites and not names and not re.search(r'모든|전체|모두|그\s*지점들',text):
            q['site_candidates']=oldsites;issue(r,'AMBIGUOUS_REFERENCE_SITE','/forecast_query/sites','직전 조회에는 여러 지점이 있습니다. 모두 예측할지, 특정 지점인지 알려주세요.')
        elif oldsites:q['sites']=oldsites
        if re.search(r'그날|같은\s*날|그\s*기준일',text):
            days=oq.get('dates',[])
            if len(days)==1:q['asof_dates']=days[:]
            else:issue(r,'AMBIGUOUS_TIME','/forecast_query/asof_dates','예측에 사용할 기준일을 하나로 알려주세요.')
    if re.search(r'모든\s*지점|전체\s*지점',text):
        from observation_catalog import registry
        names=list(config.SITE_META) if re.search(r'모델.*(?:있는|보유|등록)',text) else list(registry())
    if q['site_candidates'] and re.fullmatch(r'\s*(모두|전체|전부)[.?!\s]*',text):names=q['site_candidates'][:]
    candidates=typo_candidates(text,names)
    if candidates:
        q['site_candidates']=candidates;q['sites']=[]
        issue(r,'AMBIGUOUS_SITE','/forecast_query/sites','지점 이름을 확인해 주세요: '+', '.join(candidates))
    if q['site_candidates'] and len(q['site_candidates'])==1 and re.fullmatch(r'\s*(네|응|맞아|맞아요)[.?!\s]*',text):names=q['site_candidates'][:]
    if names:
        if re.search('제외|빼',text):q['sites']=[s for s in q['sites'] if s not in names]
        elif is_prior and re.search(r'추가|도\s*(같이|함께|예측|보여)',text):q['sites']=list(dict.fromkeys(q['sites']+names))
        else:q['sites']=names
        q['site_candidates']=[]
    if '칠곡' in text and not names:issue(r,'AMBIGUOUS_SITE','/forecast_query/sites','칠곡보와 해평 중 어느 지점인가요?')
    if DATE_RE.search(text):q.pop('pending_month_day',None)
    pending_partial=q.get('pending_month_day');year_reply=re.search(r'(20\d{2})\s*년',text)
    completed_partial=bool(pending_partial and year_reply and not DATE_RE.search(text))
    date_input=(f"{year_reply[1]}년 {pending_partial['month']}월 {pending_partial['day']}일" if completed_partial else text)
    values=_dates(date_input,r,clock)
    if completed_partial:
        q.pop('pending_month_day',None)
        r['notices'].append('이전 답변의 월·일에 이번에 알려준 연도를 결합했습니다.')
    partial_match=re.search(r'(\d{1,2})\s*월\s*(\d{1,2})\s*일',text) if not DATE_RE.search(text) else None
    if partial_match and not values:
        if 1<=int(partial_match[1])<=12 and 1<=int(partial_match[2])<=31:q['pending_month_day']={'month':int(partial_match[1]),'day':int(partial_match[2]),'role':'target' if re.search('대상일|목표일|예측일',text) else 'asof'}
        else:issue(r,'INVALID_DATE','/forecast_query','존재하지 않는 월·일입니다.')
    confirmation=bool(re.fullmatch(r'\s*(네|응|맞아|맞아요|그래)[.?!\s]*',text))
    pending_shift=q.get('pending_time_shift')
    if pending_shift and confirmation and not values:
        q['asof_dates']=[(date.fromisoformat(d)+timedelta(days=pending_shift)).isoformat() for d in q['asof_dates']]
        q['target_date']=None;q.pop('pending_time_shift',None)
        provenance(r,'/forecast_query/asof_dates',text,transformation='confirmed_asof_shift')
    elif values or re.search(r'기준일.*그대로|같은\s*기준일|기준일.*(?:일주일|한\s*주|7\s*일).*바꿔|다음\s*기준일',text):q.pop('pending_time_shift',None)
    role_dates,conflicts=explicit_date_roles(text)
    if compare_observed:
        from forecast_context import comparison_role
        role=comparison_role(text)
        q['comparison_date']=role
        if role in values and len(values)>1 and role not in role_dates.values():
            values.remove(role)

    comparing_dates=bool(len(values)>1 and re.search(r'비교|달라|차이',text) and re.search(r'각각|각기|기준일별|기준.*기준',text))
    if conflicts and not comparing_dates and not re.search(r'각각|각기|기준일별|여러\s*기준일',text):issue(r,'CONFLICTING_DATE_ROLES','/forecast_query','기준일이나 대상일이 중복 지정됐습니다. 각각 기준일로 쓸지, 단일 기준일·대상일인지 알려주세요.')
    target_only=bool(re.search(r'대상일|목표일|예측\s*대상|예측일',text)) and not re.search(r'기준일|기준으로|기준',text)
    if len(values)==1 and role_dates:target_only='target' in role_dates
    if completed_partial:target_only=pending_partial['role']=='target'
    if values:
        if len(values)>1 and (comparing_dates or re.search(r'각각|각기|기준일별|여러\s*기준일',text)):q['asof_dates']=values;q['target_date']=None
        elif len(values)>2:issue(r,'AMBIGUOUS_DATE_ROLES','/forecast_query','여러 날짜를 각각 기준일로 쓸까요? “각각 기준일”이라고 알려주세요.')
        elif 'asof' in role_dates and 'target' in role_dates:q['asof_dates']=[role_dates['asof']];q['target_date']=role_dates['target']
        elif target_only:
            if len(values)!=1:issue(r,'AMBIGUOUS_DATE_ROLES','/forecast_query','예측 대상일을 하나로 알려주세요.')
            else:
                q['target_date']=values[0];q['asof_dates']=[(date.fromisoformat(values[0])-timedelta(days=7)).isoformat()]
                r['notices'].append('명시한 대상일에서 7일을 역산해 기준일을 정했습니다.')
        else:q['asof_dates']=[values[0]];q['target_date']=values[1] if len(values)>1 else None
        provenance(r,'/forecast_query/asof_dates',text,transformation='explicit_date_roles')
    if any(i['code'] in ('INVALID_DATE','MISSING_YEAR') for i in r['issues']):q['asof_dates']=[];q['target_date']=None
    if q.get('pending_month_day'):issue(r,'MISSING_YEAR','/forecast_query/asof_dates','몇 년의 날짜인지 알려주세요. 월·일은 유지하고 있습니다.')
    if not values and re.search(r'20\d{2}\s*년.*\d+\s*월|부터.*까지',text):issue(r,'MISSING_ASOF','/forecast_query/asof_dates','예측 기준일을 날짜로 지정해 주세요. 여러 기준일은 날짜와 “각각 기준일”을 함께 알려주세요.')
    if is_prior and not values and re.search(r'기준일.*(?:일주일|한\s*주|7\s*일).*바꿔|다음\s*기준일',text):
        q['asof_dates']=[(date.fromisoformat(d)+timedelta(days=7)).isoformat() for d in q['asof_dates']];q['target_date']=None
    elif is_prior and not values and not DATE_RE.search(text) and re.search(r'그\s*다음\s*주|다음\s*(?:시점|예측|결과)|이전\s*(?:예측|결과|시점)',text):
        q['pending_time_shift']=-7 if '이전' in text else 7
        issue(r,'AMBIGUOUS_TIME','/forecast_query','기준일을 '+('7일 전' if q['pending_time_shift']<0 else '7일 뒤')+'로 옮길까요? “네”, 원하는 날짜 또는 “같은 기준일”로 알려주세요. 이전 기준일로 다시 실행하지 않았습니다.')
    if q.get('pending_time_shift'):issue(r,'AMBIGUOUS_TIME','/forecast_query','예측 기준일 이동 여부를 확인해 주세요. “네”, 날짜 또는 “같은 기준일”로 알려주세요.')
    if is_prior and time_change_requested(text) and not values and q['asof_dates']==original_dates and not q.get('pending_time_shift') and not re.search('같은\s*기준일|그대로',text):
        issue(r,'UNRESOLVED_TIME_CHANGE','/forecast_query','기준일 변경을 해석하지 못했습니다. 날짜 또는 “다음 기준일”로 알려주세요. 이전 조건으로 다시 예측하지 않았습니다.')
    rank=bool(re.search(r'가장.*(?:높|클|큰)|우선.*관리|관리.*우선|최고(?!\s*기온)|높은\s*순|큰\s*순|순위|더\s*많이.*증가',text))
    screen_new=bool(re.search(r'현재.*(?:낮|높).*?(?:증가|감소)',text) and re.search(FUTURE,text))
    if screen_new or q.get('screen'):
        if screen_new:q['screen']={'direction':'decrease' if re.search(r'감소',text) else 'increase'}
        screen=q['screen'];q['analysis']=['rank_change'];q['compare_observation']=True
        if not names and not q['sites']:q['sites']=list(config.SITE_META);q['scope_note']='등록된 TFT 모델 지점 전체에서 지정한 관측값·증감량 조건을 검사합니다.'
        for match in re.finditer(r'(?:현재|관측값|농도)\s*(?:이|는|가)?\s*([\d,]+(?:\.\d+)?)\s*(?:cells/mL\s*)?(미만|이하|초과|이상)',text):
            key='observed_max' if match[2] in ('미만','이하') else 'observed_min'
            screen[key]=float(match[1].replace(',',''));screen[key+'_inclusive']=match[2] in ('이하','이상')
        delta_match=re.search(r'(?:증가량|증가폭|감소량|감소폭)\s*(?:이|은|는)?\s*([\d,]+(?:\.\d+)?)\s*(?:cells/mL\s*)?(이상|초과)',text)
        if delta_match:screen['delta_min']=float(delta_match[1].replace(',',''));screen['delta_min_inclusive']=delta_match[2]=='이상'
        if not ({'observed_min','observed_max'} & screen.keys()) or (screen['direction']=='increase' and 'delta_min' not in screen):issue(r,'MISSING_SCREEN_CRITERIA','/forecast_query/screen','낮음/높음과 급증의 기준을 수치로 알려주세요. 예: 현재 1000 이하, 증가량 10000 이상. 감소는 관측 대비 예측값의 감소로 비교합니다.')
    elif rank:
        q['analysis']=['rank_change' if re.search(r'증가폭|증가량|더\s*많이.*증가',text) else 'rank_median']
        if q['analysis']==['rank_change']:q['compare_observation']=True
        if not names:
            rivers=[river for river,name in config.RIVER_NAMES.items() if name in text]
            q['sites']=[s for river,sites in config.SITES.items() if not rivers or river in rivers for s in sites]
            q['scope_note']='등록된 '+('/'.join(config.RIVER_NAMES[x] for x in rivers) if rivers else '전체')+' TFT 모델 지점 대상입니다. 실행 불가 지점은 순위에서 제외하고 따로 표시합니다.'
            r['issues']=[x for x in r['issues'] if x['code']!='MISSING_SITE'];r['clarification_questions']=[]
    elif len(q['sites'])>1 and re.search(r'더\s*높|비교',text):q['analysis']=['compare_sites']
    if re.search(r'분위수.*(?:넓|해석)|구간.*넓',text):q['analysis']=list(dict.fromkeys(q.get('analysis',[])+['uncertainty']))
    if not q['asof_dates'] and default_asof and not r['issues']:q['asof_dates']=[default_asof]
    for length,unit in re.findall(r'(\d+)\s*(주|일)\s*(?:뒤|후)',text):
        if int(length)*(7 if unit=='주' else 1)!=7:q['horizon_days']=int(length)*(7 if unit=='주' else 1)
    if re.search(r'다다음\s*주|2\s*주\s*(뒤|후)|다음\s*달|한\s*달|한달',text):q['horizon_days']=14
    elif re.search(r'내일',text):q['horizon_days']=1
    elif re.search(r'다음\s*주|일주일\s*(뒤|후)|7\s*일\s*(뒤|후)',text):q['horizon_days']=7
    if re.search(r'다음\s*주\s*[월화수목금토일]요일',text):issue(r,'HORIZON_UNSUPPORTED','/forecast_query','요일 지정 예측은 지원하지 않습니다. 현재 모델은 기준일의 정확히 7일 뒤만 예측합니다. 기준일·대상일 날짜를 알려주세요.','unsupported')
    if re.search(r'학습\s*기간.*재현|학습.*포함.*(?:허용|재현)|재현\s*실험|과거\s*재현',text):q['history_policy']='training_replay'
    elif re.search(r'독립\s*(평가|예측)|재현\s*말고',text):q['history_policy']='independent'
    extra=[v for v in variables if v!='Cyanocell']
    input_detail=('Cyanocell' in variables and
                  (set(extra)=={'Forecast_Temp'} or re.search(r'입력|실측|관측|예보값|사용할|참고',text)))
    if extra and not input_detail and not allow_management:
        r['target_variable']=variables[0];issue(r,'TARGET_UNSUPPORTED','/target_variable','현재 TFT의 예측 대상은 유해남조류 세포수입니다. 수온·TN·TP 등은 입력 변수이며 직접 예측하지 않습니다.','unsupported')
    if input_detail and not allow_management and not re.search('실측.*(?:사용|입력|가능)',text):
        context_vars=[v for v in extra if v!='Forecast_Temp']
        if context_vars:q['context_variables']=context_vars
    for code,msg in validate_query(q):issue(r,code,'/forecast_query',msg,'unsupported' if code in ('HORIZON_UNSUPPORTED','FORECAST_TOO_LARGE') else 'clarify')
    if q['site_candidates'] and not any(i['code'] in ('AMBIGUOUS_SITE','AMBIGUOUS_REFERENCE_SITE') for i in r['issues']):issue(r,'AMBIGUOUS_SITE','/forecast_query/sites','예측할 지점을 확인해 주세요.')
    if re.search(r'비교\s*(?:없이|말고)|기본\s*예측|예측(?:값)?\s*만',text):
        q.pop('compare_observation',None);q.pop('analysis',None);q.pop('screen',None)
        q.pop('context_sites',None);q.pop('context_variables',None)
    elif compare_observed:q['compare_observation']=True
    from result_operations import attach
    attach(q,text)
    if comparing_dates:q['result_operations']=list(dict.fromkeys(q.get('result_operations',[])+['compare_dates']))
    r['forecast_query']=q;r['site']=q['sites'][0] if q['sites'] else None
    r['time'].update(asof=q['asof_dates'][0] if q['asof_dates'] else None,horizon_days=q['horizon_days'],requested_target_date=q['target_date'] or ((date.fromisoformat(q['asof_dates'][0])+timedelta(days=7)).isoformat() if q['asof_dates'] else None))
    if r['status']=='unsupported':r['clarification_questions']=[]
    else:r['clarification_questions']=r['clarification_questions'][:3]
    provenance(r,'/forecast_query',text,transformation='typed_forecast_query');validate_contract(r)
    return r
