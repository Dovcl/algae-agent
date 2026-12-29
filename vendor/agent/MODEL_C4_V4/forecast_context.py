"""Observed background evidence is independent of the forecast target/model."""
import re


def comparison_role(text):
    from question_understanding import DATE_RE
    from datetime import date
    observed=r'\s*(?:의|에|당일)?\s*(?:유해남조류\s*)?(?:세포수\s*)?(?:실측|관측|측정)'
    for m in DATE_RE.finditer(text):
        if re.match(observed,text[m.end():]):
            try:return date(*map(int,m.groups())).isoformat()
            except ValueError:continue
    year=DATE_RE.search(text)
    if year:
        for m in re.finditer(r'(\d{1,2})\s*월\s*(\d{1,2})\s*일',text):
            if re.match(observed,text[m.end():]):
                try:return date(int(year[1]),int(m[1]),int(m[2])).isoformat()
                except ValueError:continue
    if re.search(r'(?:대상일|예측일|목표일|대상\s*날짜|7\s*일\s*후)'+observed,text):return 'target'
    return 'asof'


def comparison_day(q,asof,target):
    role=q.get('comparison_date','asof')
    return {'target':target,'asof':asof}.get(role,role)


def annotate(request,text):
    from observation_understanding import site_mentions,variable_names
    from observation_catalog import registry
    q=request['forecast_query'];names=site_mentions(text)
    # A uniquely qualified subject is the target; explicit multi-site requests keep all.
    if len(names)>1 and not re.search(r'각각|둘\s*다|두\s*지점|모든|전체|지점별|서로\s*비교',text):
        targets=[]
        for site in names:
            for alias in [site,*registry()[site]['aliases']]:
                pattern=re.escape(alias)+r'\s*(?:지점)?\s*의\s*현재[^.?!,]{0,50}(?:예측|전망)'
                if re.search(pattern,text,re.I):targets.append(site);break
        if len(targets)==1:
            q['context_sites']=[s for s in names if s not in targets];q['sites']=targets
            request['site']=targets[0]
    variables=[v for v in variable_names(text) if v not in ('Cyanocell','Forecast_Temp')]
    if re.search('영양염류',text):variables+=['TN','TP']
    if variables:q['context_variables']=list(dict.fromkeys(variables))
    return request


def required(q):
    pairs=[(s,'Cyanocell') for s in q.get('context_sites',[])]
    pairs += [(s,v) for s in q['sites'] for v in q.get('context_variables',[])]
    return list(dict.fromkeys((s,v,d) for s,v in pairs for d in q['asof_dates']))


def read(request):
    from request_types import new_request
    from observation_understanding import blank_query
    from observation_service import run_query
    rows=[];failures=[]
    for site,var,day in required(request['forecast_query']):
        r=new_request(request['original_text']);q=blank_query()
        q.update(sites=[site],variables=[var],mode='exact',dates=[day]);r['observation_query']=q
        try:actual=run_query(r)
        except Exception as exc:
            failures.append({'site':site,'variable':var,'asof':day,'code':getattr(exc,'code','CONTEXT_OBSERVATION_ERROR'),'message':str(exc)})
            continue
        for o in actual['rows']:
            o['id']=f'O{len(rows)+1}';rows.append(o)
        failures += [dict(x,asof=day) for x in actual['failures']]
    return rows,failures


def render(result):
    from observation_catalog import site_name
    from request_types import VARIABLES
    from answer_generation import fmt
    q=result['query'];wanted=required(q)
    if not wanted:return []
    lines=['[배경 지점·수질 관측]']
    for o in result.get('observations',[]):
        if (o['site'],o['variable'],o['date']) not in wanted:continue
        value=f"{fmt(o['value'],3)} {o['unit']}" if o['status']=='ok' else '유효 관측값 없음'
        lines.append(f"- {site_name(o['site'])} · {o['date']} · {VARIABLES[o['variable']][0]}: {value} [{o['id']}]")
    for f in result.get('context_failures',[]):lines.append('- '+f['message'])
    lines.append('위 값은 기준일 관측입니다. 최근 상승 추세·강우의 원인 효과·지점 간 전파를 입증한 결과가 아닙니다. 배경 지점은 별도의 예측 대상으로 계산하지 않았습니다.')
    return lines
