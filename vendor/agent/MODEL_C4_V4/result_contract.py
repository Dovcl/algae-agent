"""Turn-specific output requirements compiled before the first tool is run."""
import re,itertools
from datetime import date,timedelta
from copy import deepcopy
from request_types import VARIABLES

def shift(day,n):
    return (date.fromisoformat(day)+timedelta(days=n)).isoformat()

def goals(r):
    text=r['original_text'];wants=lambda pat:bool(re.search(pat,text))
    m=r['management'];o=r.get('observation_query') or {};q=r.get('forecast_query') or {};s=r.get('scenario_query') or {}
    items=[]
    def add(kind,**kw):items.append(dict(key=str(len(items)+1),kind=kind,**deepcopy(kw)))
    tasks=r['tasks']
    if tasks==['observation'] and o.get('mode')!='exact' and (o.get('analysis') or {}).get('operations') and set(o['analysis']['operations'])<={'change','trend'}:
        for op in o['analysis']['operations']:add('analysis',operation=op,sites=o['sites'],variables=o['variables'],span=[o.get('start'),o.get('end')])
    elif tasks==['observation'] and o.get('mode')=='exact' and o.get('aggregate')=='rows' and not o.get('filter') and not o.get('filters'):
        ops=set(o.get('analysis',{}).get('operations',[]))
        compare=wants(r'비교|차이|얼마나|더\s*(높|낮)|어느\s*(지점|쪽)')
        if ops-{'change','site_difference','rank','missing','completeness'} or wants('비율|변화율|몇 배|평균|최대|최소|순위|증감률|%|이상|이하|초과|미만'):return []
        for v in o['variables']:
            for site,day in itertools.product(o['sites'],o['dates']):
                add('observation',site=site,day=day,variable=v,unit=VARIABLES[v][1],presence=wants('기록|유무|있는지'))
            if compare or 'site_difference' in ops or 'change' in ops:
                for a,b in itertools.combinations(o['sites'],2):
                    for day in o['dates']:add('difference',variable=v,left=[a,day],right=[b,day],axis='site')
                if len(o['sites'])==1 and len(o['dates'])>1:
                    days=sorted(o['dates']);site=o['sites'][0]
                    for a,b in zip(days,days[1:]):add('difference',variable=v,left=[site,a],right=[site,b],axis='date')
    elif 'forecast' in tasks and q and not q.get('screen') and not q.get('analysis') and not set(q.get('result_operations',[]))-{'observed_comparison'} and not wants('몇\\s*배|변화율|백분위|분위수|초과|미만|이상|이하'):
        if 'management' in tasks and not wants('발령|공식|실제'):return []
        if q.get('context_sites') or set(q.get('context_variables',[]))-{'WT'}:return []
        if wants('분포|구간|확률|범위|백분위|상위|불확실성'):return []
        for site,d in itertools.product(q['sites'],q['asof_dates']):
            target=shift(d,7)
            def need(kind,**kw):add(kind,site=site,asof=d,target=target,**kw)
            need('forecast',unit='cells/mL',variable='Cyanocell',stat='q0.5')
            if wants('(?i)stage|위험\\s*단계|모델\\s*단계'):need('model_stage')
            if wants('사용|입력|관측일|수온'):need('history',dates=[shift(d,-7),d],water=wants('수온'))
            if wants(r'기온|예보값|예보\s*대상'):need('weather',variable='Forecast_Temp',unit='°C')
            if wants(r'(실측|관측값).*(사용|활용|입력)|(?:사용|활용).{0,16}실측'):need('future_mask')
            if q.get('compare_observation'):
                from forecast_context import comparison_day
                need('actual_difference',day=comparison_day(q,d,target))
            if 'management' in tasks or wants(r'경보.*발령'):need('issuance',cutoff=r['time'].get('policy_asof') or d)
    elif tasks==['scenario']:
        if (s.get('comparison') or {}).get('operations') or wants('몇\\s*배|이상|초과|이하|미만|최솟|최댓'):return []
        cases=s.get('cases') or [dict(id='S1',changes=r['scenario_changes'])]
        for site in s.get('sites') or [r['site']]:
            d=r['time']['asof']
            for case in cases:
                def need(kind,**kw):add(kind,site=site,asof=d,target=shift(d,7),case=case['id'],**kw)
                need('scenario',changes=case['changes'],unit='cells/mL')
                for i,c in enumerate(case['changes']):
                    for day in ([shift(d,7)] if c['period']=='target_week' else [shift(d,-7),d]):
                        need('changed_input',term=i,day=day,condition=c,unit=VARIABLES[c['variable']][1])
                need('delta')
                if wants(r'몇\s*(?:%|퍼센트)|변화율|변동률|증감률|상대\s*변화'):need('percent')
        add('causality')
    elif tasks==['management'] and r['site'] and not m.get('comparison_sites') and m.get('segment')!='recreation':
        vals=r['supplied_values']
        if any(v['variable']!='Cyanocell' or v['unit']!='cells/mL' for v in vals):return []
        from manual_actions import B
        if vals and any(x['value']>=B[-1]['lower'] for x in vals):return []
        if not vals and m.get('current_stage') not in ('관심','경계'):return []
        if wants('연차보고서|가이드라인|실제.*이력|발령일자|발령됐었'):return []
        roles=[key for key,pattern in [('survey','조사기관|조사업무|측정기관'),('plant',r'(취수장|정수장|취·정수장)\s*관리'),('surface','수면관리'),('issuer','발령기관|발령권자')] if wants(pattern)]
        if not roles and wants(r'조사\s*(절차|방법)|채수\s*(방법|절차)') and not wants('기관별|관계기관'):roles=['survey']
        vals=[v['value'] for v in vals]
        def need(kind,**kw):add(kind,site=r['site'],stage=m.get('current_stage'),cutoff=r['time']['policy_asof'],**kw)
        need('scope',scope_role=roles[0] if len(roles)==1 else 'general')
        if vals:
            for i in range(max(len(vals)-1,1)):need('decision',pair=vals[i:i+2],index=i+1)
        for role in roles or ['general']:need('actions',role=role,procedure=wants(r'조사\s*(절차|방법)|채수|시료|조사기관'))
        if m.get('reported_predictions'):need('exclude_prediction',values=m['reported_predictions'])
    return items
