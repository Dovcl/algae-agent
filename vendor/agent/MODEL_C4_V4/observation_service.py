"""Bounded multi-site/variable observation reads and explicit sample aggregates."""
import csv,math
from datetime import date
from uuid import uuid4
import config
from observation_catalog import load_site,CatalogError
from request_types import today

MAX_ROWS=20000

def validate_query(q):
    from observation_catalog import registry,OBS_VARS
    errors=[]
    if not q['sites']:errors.append(('MISSING_SITE','조회 지점을 알려주세요.'))
    if not q['variables']:errors.append(('MISSING_VARIABLE','조회할 변수를 알려주세요. 예: 녹조 농도, 수온, 총인'))
    if any(s not in registry() for s in q['sites']):errors.append(('UNKNOWN_SITE','등록된 지점이나 지점 코드를 선택해 주세요.'))
    if any(v not in OBS_VARS for v in q['variables']):errors.append(('INVALID_VARIABLE','지원하지 않는 관측 변수입니다.'))
    if q['mode']=='exact' and not q['dates']:errors.append(('MISSING_OBSERVATION_DATE','조회할 날짜를 알려주세요. 최신값이면 “가장 최근 관측값”이라고 말씀해 주세요.'))
    if q['mode'] in ('next_available','previous_available') and len(q['dates'])!=1:errors.append(('MISSING_REFERENCE_DATE','관측 이동의 기준 날짜를 하나로 알려주세요.'))
    if q['mode']=='range':
        if not q['start'] or not q['end']:errors.append(('MISSING_DATE_RANGE','기간의 시작일과 종료일을 알려주세요.'))
        elif q['start']>q['end']:errors.append(('REVERSED_RANGE','시작일이 종료일보다 늦습니다. 기간을 다시 알려주세요.'))
    if q['mode']=='last_n':
        n=(q.get('analysis') or {}).get('last_n')
        if isinstance(n,bool) or not isinstance(n,int) or not 1<=n<=500:errors.append(('INVALID_ROW_COUNT','최근 관측 횟수를 1~500회 사이로 알려주세요.'))
        elif len(q['sites'])*len(q['variables'])*n>MAX_ROWS:errors.append(('QUERY_TOO_LARGE','최근 관측 횟수와 지점·변수의 조합이 결과 한도를 초과합니다. 범위를 줄여 주세요.'))
    p=q.get('value_filter')
    if p and (len(q['variables'])!=1 or p['variable']!=q['variables'][0] or p['unit']!=__import__('request_types').VARIABLES[p['variable']][1]):errors.append(('INVALID_FILTER_SCOPE','수치 조건의 변수와 단위가 조회 대상과 다릅니다.'))
    a=q.get('analysis') or {}
    for p in a.get('comparison_periods',[]):
        if p['start']>p['end']:errors.append(('REVERSED_RANGE','비교 기간의 시작일이 종료일보다 늦습니다.'))
    if a and set(a.get('operations',[]))!={x['operation'] for x in a.get('requirements',[])}:errors.append(('PLAN_COVERAGE_MISMATCH','질문에 필요한 작업과 실행 계획이 일치하지 않습니다.'))
    if q['group_by']!='none' and q['aggregate']=='rows':errors.append(('MISSING_AGGREGATION','월별·연도별로 어떤 통계를 볼까요? 평균, 최솟값, 최댓값, 합계, 관측 개수를 지원합니다.'))
    if q['mode']=='latest' and q['aggregate']!='rows':errors.append(('AMBIGUOUS_AGGREGATION','최신 한 값 대신 집계할 기간을 알려주세요.'))
    if len(q['sites'])*len(q['variables'])*max(1,len(q['dates']))>MAX_ROWS:errors.append(('QUERY_TOO_LARGE','조회 조합이 너무 많습니다. 지점·변수·날짜를 줄여 주세요.'))
    return errors

def run_query(request):
    q=request['observation_query'];errors=validate_query(q)
    if errors:raise CatalogError(*errors[0])
    cutoff=today().isoformat();rows=[];summaries=[];failures=[];warnings=[];versions={};serial=0
    for site in q['sites']:
        try:d=load_site(site)
        except CatalogError as e:failures.append({'site':site,'code':e.code,'message':str(e)});continue
        versions[site]={'source':d['source'],'version':d['version'],'catalog_version':d['catalog_version']}
        dates=sorted(d['rows']);available=[x for x in dates if x<=cutoff]
        if q['mode']=='range' and dates and (q['start']<dates[0] or q['end']>min(dates[-1],cutoff)):
            warnings.append(f'{d["name"]}: 요청 기간 일부가 자료 범위({dates[0]}~{min(dates[-1],cutoff)}) 밖입니다.')
        for var in q['variables']:
            if var not in d['columns']:
                failures.append({'site':site,'variable':var,'code':'OBSERVATION_COLUMN_MISSING','dates_present':{day:day in d['rows'] for day in q['dates']},'message':f'{d["name"]}: {var}_{site} 관측 열이 없습니다. 다른 지점 자료로 대체하지 않습니다.'});continue
            if q['mode']=='exact':selected=q['dates']
            elif q['mode']=='latest':
                valid=[x for x in available if (not q['end'] or x<=q['end']) and d['rows'][x].get(var) is not None]
                selected=[valid[-1]] if valid else [None]
            elif q['mode']=='last_n':
                n=q['analysis']['last_n'];selected=[x for x in available if not q['end'] or x<=q['end']][-n:]
                if len(selected)<n:warnings.append(f'{d["name"]}: 최근 {n}회를 요청했지만 기준일까지 존재하는 원본 관측 행은 {len(selected)}회입니다.')
            elif q['mode'] in ('next_available','previous_available'):
                anchor=q['dates'][0];forward=q['mode']=='next_available'
                candidates=[x for x in available if (x>anchor if forward else x<anchor)]
                selected=[min(candidates) if forward else max(candidates)] if candidates else [None]
                if selected[0] and not (selected[0]>anchor if forward else selected[0]<anchor):
                    raise CatalogError('TIME_NAVIGATION_VIOLATION','관측 시점 이동 조건을 위반하여 결과를 반환하지 않습니다.')
            else:
                periods=(q.get('analysis') or {}).get('comparison_periods') or [{'start':q['start'],'end':q['end']}]
                selected=[x for x in available if any(p['start']<=x<=p['end'] for p in periods)]
            if q['mode']=='range' and not selected:
                failures.append({'site':site,'variable':var,'code':'DATE_RANGE_ABSENT','message':f'{d["name"]}: 지정한 기간에 {var} 관측 행이 없습니다.'})
            if len(rows)+len(selected)>MAX_ROWS:raise CatalogError('QUERY_TOO_LARGE',f'결과가 {MAX_ROWS:,}행을 초과합니다. 기간이나 지점·변수를 줄여 주세요.')
            cells=[]
            for day in selected:
                serial+=1;value=None
                if day is None:code='ADJACENT_OBSERVATION_ABSENT' if q['mode'] in ('next_available','previous_available') else 'OBSERVATION_MISSING'
                elif day>cutoff:code='FUTURE_OBSERVATION'
                elif day not in d['rows']:code='DATE_ABSENT'
                elif (day,var) in d['invalid']:code=d['invalid'][(day,var)]
                else:
                    value=d['rows'][day].get(var);code='OK' if value is not None else 'OBSERVATION_MISSING'
                row={'id':f'O{serial}','kind':'observation','site':site,'name':d['name'],'date':day,'variable':var,'unit':d['units'][var],
                     'row_present':day in d['rows'],'value':value,'status':'ok' if code=='OK' else 'empty','code':code,'column':d['columns'][var],'source':d['source'],'version':d['version']}
                if code=='DATE_ABSENT':row['adjacent_dates']=sorted(sorted(dates,key=lambda x:abs((date.fromisoformat(x)-date.fromisoformat(day)).days))[:2])
                rows.append(row);cells.append(row)
            if q['aggregate']!='rows':
                groups={}
                for c in cells:
                    key=c['date'][:7] if q['group_by']=='month' else c['date'][:4] if q['group_by']=='year' else '전체'
                    groups.setdefault(key,[]).append(c)
                for period,items in groups.items():
                    from observation_filters import matches
                    values=[c['value'] for c in items if c['status']=='ok' and (not q.get('value_filter') or matches(c,q['value_filter']))];n=len(values);op=q['aggregate']
                    if op=='count':value=n
                    elif not n:value=None
                    else:value=math.fsum(values)/n if op=='mean' else min(values) if op=='min' else max(values) if op=='max' else math.fsum(values)
                    summaries.append({'id':f'A{len(summaries)+1}','site':site,'name':d['name'],'variable':var,'unit':'건' if op=='count' else d['units'][var],
                                      'aggregate':op,'period':period,'start':items[0]['date'],'end':items[-1]['date'],'value':value,
                                      'n_valid':n,'n_missing':sum(c['code']=='OBSERVATION_MISSING' for c in items),
                                      'n_invalid':sum(c['code']=='INVALID_OBSERVATION' for c in items),
                                      'n_absent':sum(c['code'] in ('DATE_ABSENT','FUTURE_OBSERVATION') for c in items),'n_rows':len(items),
                                      'source_ids':[c['id'] for c in items],'source':d['source'],'version':d['version']})
    good=sum(r['status']=='ok' for r in rows);bad=len(rows)-good
    state='complete' if good and not (bad or failures or warnings) else 'partial' if good else 'unavailable'
    result={'kind':'observation_result','status':'ok','result_status':state,'rows':rows,'summaries':summaries,
            'failures':failures,'warnings':warnings,'versions':versions,'query':q,'n_valid':good,'n_empty':bad,
            'aggregation_basis':'원본에 존재하는 유효 관측행의 단순 통계. 결측·비정상값 제외, 날짜 보간 및 일평균 추정 없음.'}
    from observation_filters import selection
    result['selection']=selection(result)
    if len(rows)>50 or summaries or 'rank' in ((q.get('analysis') or {}).get('operations',[])):result['export']=export_result(result)
    return result

def export_result(result):
    folder=config.LOG_DIR/'observation_exports';folder.mkdir(parents=True,exist_ok=True)
    path=folder/f'observation_{uuid4().hex}.csv'
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f);writer.writerow(['kind','id','site','variable','date_or_period','value','unit','status','valid_count','missing_count','invalid_count','source','version'])
        for r in result['rows']:writer.writerow(['raw',r['id'],r['site'],r['variable'],r['date'],r['value'],r['unit'],r['code'],'','','',r['source'],r['version']])
        for s in result['summaries']:writer.writerow(['aggregate',s['id'],s['site'],s['variable'],s['period'],s['value'],s['unit'],s['aggregate'],s['n_valid'],s['n_missing'],s['n_invalid'],s['source'],s['version']])
    return str(path)
