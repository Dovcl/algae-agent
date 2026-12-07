"""Pure cross-site comparisons from successful forecasts; never rank unavailable values."""
from collections import defaultdict

def calculate(result):
    ops=result['query'].get('analysis',[]);items=[];groups=defaultdict(list)
    for f in result['forecasts']:groups[f['asof']].append(f)
    for operation in ops:
        if operation not in ('rank_median','rank_change','compare_sites'):continue
        for asof,forecasts in groups.items():
            if operation=='rank_change':
                values=[{'site':c['site'],'value':c['delta'],'source_ids':c['source_ids']} for c in result.get('calculations',[]) if c['asof']==asof]
            else:values=[{'site':f['site'],'value':f['q_cells']['q0.5'],'source_ids':[f['id']]} for f in forecasts]
            evaluated=len(values)
            screen=result['query'].get('screen')
            if screen:
                paired={c['site']:c for c in result.get('calculations',[]) if c['asof']==asof}
                def eligible(v):
                    c=paired.get(v['site'])
                    if not c:return False
                    if 'observed_max' in screen and (c['before']>screen['observed_max'] or c['before']==screen['observed_max'] and not screen.get('observed_max_inclusive',True)):return False
                    if 'observed_min' in screen and (c['before']<screen['observed_min'] or c['before']==screen['observed_min'] and not screen.get('observed_min_inclusive',True)):return False
                    delta=c['delta'] if screen['direction']=='increase' else -c['delta']
                    return delta>0 and (delta>screen.get('delta_min',0) or delta==screen.get('delta_min',0) and screen.get('delta_min_inclusive',True))
                values=[v for v in values if eligible(v)]
            values.sort(key=lambda v:((-v['value'] if not screen or screen['direction']=='increase' else v['value']),v['site']))
            items.append({'id':f'C{len(result.get("calculations",[]))+len(items)+1}','kind':'forecast_analysis','operation':operation,'asof':asof,'entries':values,'evaluated_count':evaluated,'registered_sites':len(result['query']['sites']),'failures':sum(f['asof']==asof for f in result['failures'])})
    return items

def render(result):
    from answer_generation import fmt
    from observation_catalog import site_name
    lines=[];sources=[]
    for item in result.get('analysis',[]):
        if not item['entries']:
            if item['evaluated_count']:lines.append(f"지정한 조건을 충족하는 지점이 없습니다. 비교 가능한 {item['evaluated_count']}개 지점에서 검사했습니다. [{item['id']}]");sources.append((item['id'],'조건별 예측 지점 검사','조건 충족 없음'))
            continue
        decreasing=(result['query'].get('screen') or {}).get('direction')=='decrease'
        label='관측 대비 예측값 변화량' if item['operation']=='rank_change' else '예측값'
        entries=item['entries'];first=entries[0]
        summary=f"{item['asof']} 기준 {label}이 가장 큰 지점은 {site_name(first['site'])}입니다."
        if item['operation']=='rank_change' and first['value']<=0 and not decreasing:summary='비교 가능한 지점에서 예측값의 관측 대비 증가는 없습니다. 감소량이 가장 작은 순서로 표시했습니다.'
        if decreasing:summary=f"{item['asof']} 기준 조건을 충족하며 관측 대비 예측값이 가장 많이 감소한 지점은 {site_name(first['site'])}입니다."
        tied=[site_name(v['site']) for v in entries if v['value']==first['value']]
        if len(tied)>1:summary=f"{item['asof']} 기준 {label}의 공동 순위 지점: {', '.join(tied)}."
        if item['evaluated_count']<item['registered_sites']:
            summary='요청한 지점 중 비교 자료가 빠져 전체 순위와 최상위 지점을 확정할 수 없습니다. 아래는 확인된 자료만의 정렬입니다.'
        lines.append('[예측 비교]\n'+summary+'\n'+'\n'.join(f"{i}. {site_name(v['site'])}: {fmt(v['value'])} cells/mL" for i,v in enumerate(entries[:5],1))+f" [{item['id']}]\n대상 {item['registered_sites']}개 · 비교 가능 {len(entries)}개 · 실행/관측 실패 {item['failures']}건. 순위는 성공한 자료에서만 계산했습니다.")
        sources.append((item['id'],'지점별 예측 근거의 정렬',str(entries)))
    if 'uncertainty' in result['query'].get('analysis',[]):lines.append('[예측 해석]\n예측값만으로 미래 실측 농도를 확정할 수 없으며, 기준 초과 확률이나 공식 발령 여부로 바로 환산할 수 없습니다.')
    if result['query'].get('screen'):
        screen=result['query']['screen'];conditions=[]
        for key,label,inclusive,exclusive in [('observed_max','현재 관측값','이하','미만'),('observed_min','현재 관측값','이상','초과'),('delta_min','관측 대비 예측값 '+('증가량' if screen['direction']=='increase' else '감소량'),'이상','초과')]:
            if key in screen:conditions.append(label+' '+fmt(screen[key],2)+' cells/mL '+(inclusive if screen.get(key+'_inclusive',True) else exclusive))
        lines.append('선별 조건: '+', '.join(conditions))
    if result['query'].get('scope_note'):lines.append('비교 범위: '+result['query']['scope_note'])
    return lines,sources
