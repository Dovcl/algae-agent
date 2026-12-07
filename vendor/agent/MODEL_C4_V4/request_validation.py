"""Semantic validation repeated at the router boundary, including programmatic calls."""
from datetime import date
import math
import config
from request_types import VARIABLES

def semantic_errors(r):
    errors=[]
    def add(code,message):errors.append({'code':code,'message':message})
    tasks=r['tasks'];t=r['time']
    scope=(r.get('service_scope') or {}).get('category')
    if scope in ('out_of_scope','mixed','unclear'):add('SERVICE_SCOPE_BLOCKED','해당 서비스 범위 판정으로는 자료·모델 실행을 허용하지 않습니다.')
    if scope=='concept' and (tasks!=['management'] or r['site'] is not None or r.get('forecast_query') or r.get('observation_query') or r['scenario_changes'] or r['supplied_values']):add('CONCEPT_ROUTE_MISMATCH','개념 설명은 관측·모델 입력 없이 문서 검색으로만 처리합니다.')
    if r.get('scenario_query'):
        from copy import deepcopy
        q=r['scenario_query']
        if tasks!=['scenario'] or r['intent']!='scenario':add('SCENARIO_TASK_MISMATCH','조건별 비교는 시나리오 작업으로 실행합니다.')
        if not q['sites']:add('MISSING_SITE','조건별 비교할 지점이 필요합니다.')
        if len(q['sites'])*len(q['cases'])>12:add('SCENARIO_TOO_LARGE','최대 12개 지점·조건 조합입니다.')
        if len({c['id'] for c in q['cases']})!=len(q['cases']):add('SCENARIO_CASE_ID_CONFLICT','조건 식별자가 중복됩니다.')
        for site in q['sites']:
            for case in q['cases']:
                child=deepcopy(r);child.pop('scenario_query',None);child['site']=site;child['scenario_changes']=case['changes']
                errors.extend(semantic_errors(child))
        return errors
    if r.get('forecast_query') is not None:
        from forecast_understanding import validate_query
        if tasks not in (['forecast'],['forecast','management']) or r['intent']!='forecast':add('FORECAST_TASK_MISMATCH','복합 예측은 예측 작업으로만 실행합니다.')
        if r['target_variable']!='Cyanocell':add('TARGET_UNSUPPORTED','현재 예측 대상은 유해남조류 세포수입니다.')
        if r['site']!=(r['forecast_query']['sites'][0] if r['forecast_query']['sites'] else None):add('FORECAST_SITE_MISMATCH','대표 지점과 예측 지점 목록이 일치하지 않습니다.')
        for code,msg in validate_query(r['forecast_query']):add(code,msg)
        if 'management' in tasks and not t['policy_asof']:add('MISSING_POLICY_DATE','문서 기준일이 필요합니다.')
        return errors
    if r.get('observation_query') is not None:
        from observation_service import validate_query
        if tasks!=['observation'] or r['intent']!='observation':add('OBSERVATION_TASK_MISMATCH','복합 조회는 조회 작업으로만 실행합니다.')
        for code,message in validate_query(r['observation_query']):add(code,message)
        return errors
    if r['intent'] not in tasks:add('TASK_INTENT_MISMATCH','주 의도에 해당하는 작업이 없습니다.')
    if r['site'] is not None and r['site'] not in config.SITE_META:add('UNKNOWN_SITE','등록되지 않은 지점입니다.')
    if any(x in tasks for x in ('observation','forecast','scenario')) and not r['site']:add('MISSING_SITE','지점이 필요합니다.')
    if 'observation' in tasks:
        if r['target_variable'] not in VARIABLES:add('INVALID_VARIABLE','조회 변수가 필요합니다.')
        if t['lookup_mode']!='latest_available' and not t['observation_date']:add('MISSING_DATE','조회 날짜가 필요합니다.')
    if any(x in tasks for x in ('forecast','scenario')):
        if r['target_variable']!='Cyanocell':add('TARGET_UNSUPPORTED','예측 대상 변수를 지원하지 않습니다.')
        if not t['asof'] or not t['requested_target_date']:add('MISSING_ASOF','예측 기준일과 대상일이 필요합니다.')
        elif (date.fromisoformat(t['requested_target_date'])-date.fromisoformat(t['asof'])).days!=7:add('HORIZON_UNSUPPORTED','예측 기간은 7일이어야 합니다.')
        if t['horizon_days']!=7:add('HORIZON_UNSUPPORTED','예측 기간은 7일이어야 합니다.')
    if 'scenario' in tasks:
        if not r['scenario_changes']:add('MISSING_SCENARIO_VALUE','조건 변경이 없습니다.')
        seen=set()
        for c in r['scenario_changes']:
            if c['variable'] not in VARIABLES or c['operation'] not in ('add','mul','set'):add('INVALID_SCENARIO','변수·연산을 확인하세요.')
            if isinstance(c['value'],bool) or not isinstance(c['value'],(int,float)) or not math.isfinite(c['value']):add('INVALID_VALUE','유한한 숫자만 허용합니다.')
            if c['variable'] in seen:add('CONFLICTING_VALUES','같은 변수에 여러 변경을 적용할 수 없습니다.')
            seen.add(c['variable'])
            expected='target_week' if c['variable']=='Forecast_Temp' else 'historical_window'
            if c['period']!=expected:add('SCENARIO_SCOPE','지원하지 않는 시나리오 기간입니다.')
            if c['column_scope'] not in ('site','upstream','all_matching'):add('SCENARIO_SCOPE','지원하지 않는 열 범위입니다.')
            if c['operation']=='mul' and (c['unit']!='ratio' or not isinstance(c['value'],(int,float)) or c['value']<0):add('INVALID_UNIT','배율은 음이 아닌 ratio여야 합니다.')
            if c['operation']!='mul' and c['variable'] in VARIABLES and c['unit']!=VARIABLES[c['variable']][1]:add('INVALID_UNIT','변수와 변경 단위가 일치하지 않습니다.')
    if r['management'].get('site_contexts'):
        from measurement_contract import child_request
        contexts=r['management']['site_contexts']
        if r['supplied_values']!=contexts[0]['supplied_values']:add('MANAGEMENT_SITE_VALUE_MISMATCH','대표 지점 제공값과 지점별 제공값이 다릅니다.')
        if r['site']!=contexts[0]['site']:add('MANAGEMENT_PRIMARY_SITE_MISMATCH','대표 지점이 지점별 목록과 다릅니다.')
        if tasks!=['management']:add('MANAGEMENT_SCOPE_TASK_MISMATCH','복수 지점 사용자 관측 상황은 관리 작업으로 처리합니다.')
        if len({x['site'] for x in contexts})!=len(contexts):add('DUPLICATE_MANAGEMENT_SITE','지점이 중복됩니다.')
        for context in contexts:
            errors.extend(semantic_errors(child_request(r,context)))
        return errors
    if 'management' in tasks:
        if not t['policy_asof']:add('MISSING_POLICY_DATE','문서 기준일이 필요합니다.')
        if r['management']['concentration_source']=='user' and not r['supplied_values']:add('MISSING_VALUE','사용자 제공 농도가 없습니다.')
        count=r['management'].get('reported_consecutive_count')
        if count and len(r['supplied_values'])>1 and count!=len(r['supplied_values']):add('MEASUREMENT_COUNT_MISMATCH','관측 횟수와 제시된 값 개수가 다릅니다.')
        for v in r['supplied_values']:
            if v['variable'] not in VARIABLES or v['unit']!=VARIABLES[v['variable']][1]:add('INVALID_UNIT','농도 변수·단위를 확인하세요.')
            if not math.isfinite(v['value']) or v['value']<0:add('INVALID_VALUE','농도는 유한한 음이 아닌 값이어야 합니다.')
    return errors
