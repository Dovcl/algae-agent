"""Typed result operations. Quantities come only from the user's numeric spans."""
import re

COMPARE = r'비교|대비|차이|증감|증가|감소|몇\s*배|몇배|배율|비율'
NUM = r'\d[\d,]*(?:\.\d+)?'
UNIT = r'(?:cells\s*/\s*m[lL]|세포\s*/\s*m[lL])'

def parse(text):
    ops=[]
    if re.search(r'몇\s*배|배율|몇\s*퍼센트.*해당',text):ops.append('ratio_observation')
    if re.search(r'관측|실측|현재|기준일(?:의)?\s*(?:농도|값)',text) and re.search(COMPARE,text):ops.append('observed_comparison')
    # The unit is required: a date/horizon/percentage is never a concentration threshold.
    tests=[]
    for m in re.finditer(rf'({NUM})\s*{UNIT}\s*(?:을|를|보다)?\s*(이상|이하|미만|초과|넘지\s*않|넘는|넘을|넘|못\s*미치)',text,re.I):
        op='le' if m[2].startswith('넘지') else 'lt' if m[2].startswith('못') else {'이상':'ge','이하':'le','미만':'lt','초과':'gt'}.get(m[2],'gt')
        tests.append({'operator':op,'value':float(m[1].replace(',','')),'unit':'cells/mL','quote':m[0]})
    if tests:ops.append('threshold')
    return {'operations':list(dict.fromkeys(ops)),'thresholds':tests}

def attach(q,text):
    parsed=parse(text)
    if re.search(r'비교\s*(?:없이|말고)|기본\s*예측|예측(?:값)?\s*만',text):
        q.pop('result_operations',None);q.pop('thresholds',None);return
    if parsed['operations']:
        q['result_operations']=parsed['operations']
        if 'ratio_observation' in parsed['operations'] or 'observed_comparison' in parsed['operations']:q['compare_observation']=True
        if parsed['thresholds']:q['thresholds']=parsed['thresholds']


def calculate(result):
    q=result['query'];out=[];ops=q.get('result_operations',[])
    def add(kind,parents,**values):
        out.append(dict(id=f"C{len(result.get('calculations',[]))+len(result.get('analysis',[]))+len(out)+1}",kind='result_operation',operation=kind,source_ids=parents,**values))
    for f in result['forecasts']:
        v=f['q_cells']['q0.5'];scope=dict(site=f['site'],asof=f['asof'],target_date=f['target_date'])
        if 'threshold' in ops:
            for t in q.get('thresholds',[]):
                bound=t['value'];passed={'ge':v>=bound,'gt':v>bound,'le':v<=bound,'lt':v<bound}[t['operator']]
                add('threshold',[f['id']],value=v,threshold=bound,operator=t['operator'],passed=passed,**scope)
        if 'ratio_observation' in ops:
            c=next((c for c in result.get('calculations',[]) if c['site']==f['site'] and c['asof']==f['asof']),None)
            if c:add('ratio_observation',c['source_ids'],observation_date=c.get('observation_date',f['asof']),numerator=v,denominator=c['before'],ratio=v/c['before'] if c['before'] else None,**scope)
    if len(q['asof_dates'])>1 and 'compare_dates' in ops:
        from itertools import combinations
        for site in q['sites']:
            fs=sorted((f for f in result['forecasts'] if f['site']==site),key=lambda f:f['asof'])
            for a,b in combinations(fs,2):
                av=a['q_cells']['q0.5'];bv=b['q_cells']['q0.5']
                add('compare_dates',[a['id'],b['id']],site=site,asof=a['asof'],other_asof=b['asof'],target_date=a['target_date'],other_target_date=b['target_date'],before=av,after=bv,delta=bv-av)
    if 'compare_sites' in q.get('analysis',[]):
        from itertools import combinations
        for asof in q['asof_dates']:
            fs=[f for f in result['forecasts'] if f['asof']==asof]
            for a,b in combinations(fs,2):
                av=a['q_cells']['q0.5'];bv=b['q_cells']['q0.5']
                add('site_difference',[a['id'],b['id']],site=a['site'],other_site=b['site'],asof=asof,target_date=a['target_date'],before=av,after=bv,delta=bv-av)
    return out

def render(items):
    from answer_generation import fmt
    from observation_catalog import site_name
    lines=[];sources=[]
    for c in items:
        label=f"{site_name(c['site'])} · {c['asof']} 기준"
        if c['operation']=='threshold':
            op={'ge':'이상','gt':'초과','le':'이하','lt':'미만'}[c['operator']]
            line=f"{label}: {c['target_date']} 예측값 {fmt(c['value'])} cells/mL는 {fmt(c['threshold'],2)} cells/mL {op} 조건을 {'충족합니다' if c['passed'] else '충족하지 않습니다'}. 반올림 전 예측값으로 비교했습니다."
        elif c['operation']=='ratio_observation':
            ratio=(fmt(c['ratio'],4)+'배입니다') if c['ratio'] is not None else '비교 관측값이 0이므로 배수를 정의할 수 없습니다'
            line=f"{label}: {c['target_date']} 예측값은 {c.get('observation_date',c['asof'])} 관측값({fmt(c['denominator'])} cells/mL) 대비 {ratio}. 배수는 반올림 전 예측값으로 계산했습니다."
        elif c['operation']=='site_difference':
            line=f"{label} · {c['target_date']} 대상: {site_name(c['other_site'])} 예측 {fmt(c['after'])} − {site_name(c['site'])} 예측 {fmt(c['before'])} = {fmt(c['delta'])} cells/mL."
        else:
            line=f"{site_name(c['site'])}: {c['asof']} 기준({c['target_date']} 대상) 예측 {fmt(c['before'])} → {c['other_asof']} 기준({c['other_target_date']} 대상) 예측 {fmt(c['after'])} cells/mL. 차이는 {fmt(c['delta'])} cells/mL입니다. 서로 다른 대상일의 예측 비교입니다."
        lines.append(line+f" [{c['id']}]");sources.append((c['id'],'검증된 예측·관측의 코드 계산',str(c)))
    return lines,sources
