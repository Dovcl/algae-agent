"""Explicit scenario result operations; never infer an optimum from input direction.

The contract describes the requested output operation independently of sites,
variables and values. Calculations use only successful, paired tool results.
"""
from itertools import combinations
import re

OPERATIONS=('case_argmin','case_argmax','delta_difference','prediction_difference')

def interpret(text):
    operations=[]
    # The last prediction mention separates input adjectives (e.g. warmer water)
    # from the requested ordering of model outputs.
    tails=list(re.finditer(r'예측\s*(?:값|결과)|출력\s*값',text))
    tail=text[tails[-1].end():] if tails else text
    high=bool(re.search(r'더\s*(?:높|큰)|가장\s*(?:높|큰)|최대|최고|큰\s*(?:조건|경우|쪽|것)|상위',tail))
    low=bool(re.search(r'더\s*(?:낮|작은)|가장\s*(?:낮|작은)|최소|최저|작은\s*(?:조건|경우|쪽|것)|하위',tail))
    if high:operations.append('case_argmax')
    if low:operations.append('case_argmin')
    if re.search(r'(?:변화량|증감량|증가량|감소량|차분)(?:의|\s|간|사이|두\s*지점)*차이|차이.*(?:변화량|증감량)',text):
        operations.append('delta_difference')
    elif re.search(r'(?:조건|경우|대안).*(?:간|사이|두).*차이|예측\s*값(?:의|\s|간|사이)*차이',text) and not re.search(r'기존|기본|변경\s*전',text):
        operations.append('prediction_difference')
    if not operations and '비교' in text and not re.search(r'기존|기본|변경\s*전',text):operations.extend(['case_argmin','case_argmax'])
    return {'operations':list(dict.fromkeys(operations)),'evidence_quote':text}

def calculate(result):
    query=result['query'];contract=query.get('comparison') or {'operations':['case_argmin']}
    fs=result['forecasts'];cs=result['comparisons'];derived=[]
    def add(item):
        item.update(id=f'C{len(cs)+len(derived)+1}',kind='calculation',unit='cells/mL')
        derived.append(item)
    for op in contract['operations']:
        if op in ('case_argmin','case_argmax'):
            if len(query['cases'])<2:continue
            for site in query['sites']:
                choices=[f for f in fs if f['site']==site and f['case_id']!='baseline']
                complete=len(choices)==len(query['cases'])
                if not complete or not choices:
                    add(dict(operation=op,site=site,status='unavailable',parents=[f['id'] for f in choices]));continue
                value=(max if op=='case_argmax' else min)(f['q_cells']['q0.5'] for f in choices)
                add(dict(operation=op,site=site,status='ok',value=value,
                         winners=[{'case_id':f['case_id'],'forecast_id':f['id']} for f in choices if f['q_cells']['q0.5']==value],parents=[f['id'] for f in choices]))
        elif op=='delta_difference':
            for case in query['cases']:
                for left,right in combinations(query['sites'],2):
                    a=next((c for c in cs if c['site']==left and c['case_id']==case['id']),None)
                    b=next((c for c in cs if c['site']==right and c['case_id']==case['id']),None)
                    if a is None or b is None:
                        add(dict(operation=op,status='unavailable',left_site=left,right_site=right,case_id=case['id'],parents=[]));continue
                    add(dict(operation=op,status='ok',left_site=left,right_site=right,case_id=case['id'],
                             left_delta=a['delta'],right_delta=b['delta'],value=b['delta']-a['delta'],absolute_difference=abs(b['delta']-a['delta']),parents=[a['id'],b['id']]))
        elif op=='prediction_difference':
            for site in query['sites']:
                for left,right in combinations(query['cases'],2):
                    a=next((f for f in fs if f['site']==site and f['case_id']==left['id']),None)
                    b=next((f for f in fs if f['site']==site and f['case_id']==right['id']),None)
                    if a is None or b is None:
                        add(dict(operation=op,status='unavailable',site=site,left_case=left['id'],right_case=right['id'],parents=[]));continue
                    value=b['q_cells']['q0.5']-a['q_cells']['q0.5']
                    add(dict(operation=op,status='ok',site=site,left_case=left['id'],right_case=right['id'],value=value,absolute_difference=abs(value),parents=[a['id'],b['id']]))
    return derived

def render(items):
    from answer_generation import fmt,fmt_delta
    from observation_catalog import site_name
    lines=[];sources=[]
    for c in items:
        op=c['operation'];cid=c['id']
        if c['status']!='ok':
            lines.append('일부 조건 실행이 실패하여 전체 대안의 최저값을 확정하지 않았습니다.' if op=='case_argmin' else '일부 조건 실행이 실패하여 요청한 비교 결과를 확정하지 않았습니다.')
            continue
        if op.startswith('case_arg'):
            word='높은' if op=='case_argmax' else '낮은'
            lines.append(site_name(c['site'])+f'에서 예측값이 가장 {word} 조건: '+', '.join(w['case_id'] for w in c['winners'])+f" · {fmt(c['value'])} cells/mL. 동률 조건은 함께 표시했습니다. [{cid}]")
        elif op=='delta_difference':
            lines.append(f"{c['case_id']}의 두 지점 변화량 차이({site_name(c['right_site'])} − {site_name(c['left_site'])})는 {fmt_delta(c['value'])} cells/mL이며, 차이의 절댓값은 {fmt_delta(c['absolute_difference'])} cells/mL입니다. [{cid}]")
        elif op=='prediction_difference':
            lines.append(f"{site_name(c['site'])}의 조건별 예측값 차이({c['right_case']} − {c['left_case']})는 {fmt_delta(c['value'])} cells/mL입니다. [{cid}]")
        sources.append((cid,'검증된 도구 결과의 파생 비교',str(c)))
    return lines,sources
