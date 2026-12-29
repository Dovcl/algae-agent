"""Deterministic observation calculations, with operands and completion per operation."""
from collections import defaultdict
from datetime import date
import itertools,math
from request_types import VARIABLES

def number(value):
    if value is None:return '계산 불가'
    s=format(float(value),',.6f').rstrip('0').rstrip('.')
    return '0' if s=='-0' else s

def percentage(value):return format(value,',.2f').rstrip('0').rstrip('.')

def calculate(request,result):
    q=request['observation_query'];plan=q['analysis'];
    from observation_filters import selected_rows
    rows=selected_rows(result,include_empty=True);items=[];coverage=[]
    groups=defaultdict(list)
    for row in rows:groups[(row['site'],row['variable'])].append(row)
    for cells in groups.values():cells.sort(key=lambda c:c['date'] or '')
    def add(op,status,message,refs=(),**facts):
        items.append({'id':f'C{len(items)+1}','kind':'observation_calculation','operation':op,'status':status,'message':message,'source_ids':list(dict.fromkeys(refs)),**facts})
    for op in plan['operations']:
        before=len(items)
        if op in ('change','trend','extrema','cadence','freshness','quality','summary'):
            for (site,var),cells in groups.items():
                if not cells:continue
                valid=[c for c in cells if c['status']=='ok'];label=f'{cells[0]["name"]} {VARIABLES[var][0]}';unit=VARIABLES[var][1]
                if op in ('change','trend'):
                    if len(cells)<2 or cells[0]['status']!='ok' or cells[-1]['status']!='ok':
                        add(op,'empty',label+': 시작·끝 관측이 부족하거나 결측이어서 증감·추세를 확정하지 않았습니다.',[c['id'] for c in cells],site=site,variable=var);continue
                    first,last=cells[0],cells[-1];delta=last['value']-first['value'];percent=100*delta/first['value'] if first['value'] else None
                    direction='증가' if delta>0 else '감소' if delta<0 else '변화 없음'
                    adjacent=[b['value']-a['value'] for a,b in zip(cells,cells[1:]) if a['status']==b['status']=='ok']
                    sequence='유효한 인접 관측쌍이 없어 중간 변동을 판단하지 않았습니다' if not adjacent else '증감이 섞여 있습니다' if any(x>0 for x in adjacent) and any(x<0 for x in adjacent) else '확인된 인접 관측에서는 증가했습니다' if any(x>0 for x in adjacent) else '확인된 인접 관측에서는 감소했습니다' if any(x<0 for x in adjacent) else '확인된 인접 관측값은 같습니다'
                    ratio=f' ({percentage(abs(percent))}%)' if percent is not None else ' (시작값이 0이므로 변화율은 정의하지 않음)'
                    message=f'{label} 관측값은 {first["date"]} {number(first["value"])} → {last["date"]} {number(last["value"])} {unit}로, {number(abs(delta))} {unit} {direction}{ratio}입니다.' if delta else f'{label} 관측값은 {first["date"]}와 {last["date"]}에 {number(first["value"])} {unit}로 같습니다.'
                    if op=='trend':message+=f' 조회 {len(cells)}건 중 유효 {len(valid)}건이며, 관측 순서를 보면 {sequence}. 이는 관측상 변화이며 원인을 추정한 결과는 아닙니다.'
                    add(op,'partial' if op=='trend' and len(valid)<len(cells) else 'ok',message,[c['id'] for c in cells],site=site,variable=var,start=first['date'],end=last['date'],before=first['value'],after=last['value'],delta=delta,percent=percent,sequence=sequence)
                elif op=='extrema' and valid:
                    minimum=min(c['value'] for c in valid);maximum=max(c['value'] for c in valid);low=[c['date'] for c in valid if c['value']==minimum];high=[c['date'] for c in valid if c['value']==maximum]
                    add(op,'ok',f'{label}의 조회 기간 최댓값은 {number(maximum)} {unit} ({", ".join(high)}), 최솟값은 {number(minimum)} {unit} ({", ".join(low)})입니다. 동률 날짜는 함께 표시했습니다.',[c['id'] for c in valid],site=site,variable=var,minimum=minimum,maximum=maximum,min_dates=low,max_dates=high)
                elif op=='cadence':
                    dates=sorted({c['date'] for c in cells if c['date'] and c['code'] in ('OK','OBSERVATION_MISSING','INVALID_OBSERVATION')});intervals=[(date.fromisoformat(b)-date.fromisoformat(a)).days for a,b in zip(dates,dates[1:])]
                    interval='인접 간격 '+', '.join(str(n)+'일' for n in intervals) if intervals else '간격을 계산할 날짜가 부족함'
                    add(op,'ok' if dates else 'empty',f'{label}: 원본 관측 행 {len(dates)}회, 유효값 {len(valid)}회입니다. {interval}. 주간 DB 행의 간격이며 공식 시료 채취 절차의 연속 측정 확인과는 다릅니다.',[c['id'] for c in cells],site=site,variable=var,count=len(dates),valid_count=len(valid),dates=dates,interval_days=intervals)
                elif op=='freshness' and valid:
                    last=valid[-1];elapsed=(date.fromisoformat(plan['reference_date'])-date.fromisoformat(last['date'])).days
                    add(op,'ok',f'{label}의 최신 유효 관측은 {last["date"]}이며 기준일 {plan["reference_date"]}보다 {elapsed}일 전 자료입니다. 이후 상태를 실시간으로 확인한 값은 아닙니다.',[last['id']],site=site,variable=var,observation_date=last['date'],reference_date=plan['reference_date'],age_days=elapsed)
                elif op=='quality':
                    missing=[c['date'] for c in cells if c['code']=='OBSERVATION_MISSING'];invalid=[c['date'] for c in cells if c['code']=='INVALID_OBSERVATION'];absent=[c['date'] for c in cells if c['code']=='DATE_ABSENT']
                    message=f'{label}: 조회 요청 {len(cells)}건 중 유효 {len(valid)}, 결측 {len(missing)}, 비정상 {len(invalid)}, 요청 날짜의 행 없음 {len(absent)}건입니다.'
                    if missing:message+=' 결측 날짜: '+', '.join(missing)+'.'
                    if invalid:message+=' 비정상 날짜: '+', '.join(invalid)+'.'
                    if absent:message+=' 행 없는 날짜: '+', '.join(absent)+'.'
                    add(op,'ok',message,[c['id'] for c in cells],site=site,variable=var,valid_count=len(valid),missing_dates=missing,invalid_dates=invalid,absent_dates=absent)
                elif op=='summary' and valid:
                    last=valid[-1];add(op,'ok',f'{label}: {number(last["value"])} {unit} ({last["date"]}).',[last['id']],site=site,variable=var,date=last['date'],value=last['value'])
        elif op=='site_difference':
            estimate=sum(len({c['date'] for c in groups[(a,v)] if c['status']=='ok'} & {c['date'] for c in groups[(b,v)] if c['status']=='ok'}) for v in q['variables'] for a,b in itertools.combinations(q['sites'],2))
            if estimate>2000:
                add(op,'empty','동일 날짜의 지점 쌍 비교가 2,000건을 초과합니다. 지점이나 기간을 나누어 요청해 주세요. 일부 날짜만 계산한 뒤 전체 비교로 표시하지 않았습니다.')
                coverage.append({'operation':op,'status':'unavailable','calculation_ids':[items[-1]['id']]});continue
            for var in q['variables']:
                for a,b in itertools.combinations(q['sites'],2):
                    left={c['date']:c for c in groups[(a,var)] if c['status']=='ok'};right={c['date']:c for c in groups[(b,var)] if c['status']=='ok'};common=sorted(set(left)&set(right))
                    if not common:add(op,'empty',f'{a}와 {b}의 {VARIABLES[var][0]}를 비교할 동일 날짜의 유효 관측이 없습니다.');continue
                    for day in common:
                        x,y=left[day],right[day]
                        if x['unit']!=y['unit']:
                            add(op,'empty',f"{day} 단위가 달라 두 관측값의 차이를 계산하지 않았습니다.",[x['id'],y['id']]);continue
                        delta=x['value']-y['value'];add(op,'ok',f'{day} {x["name"]} {number(x["value"])} − {y["name"]} {number(y["value"])} = {number(delta)} {x["unit"]}입니다. '+((x if delta>0 else y)['name']+'의 값이 더 높습니다.' if delta else '두 값이 같습니다.'),[x['id'],y['id']],variable=var,date=day,site_a=a,site_b=b,delta=delta)
        elif op=='rank':
            if len(q['variables'])!=1:add(op,'empty','순위에 사용할 변수 하나를 지정해 주세요.')
            else:
                var=q['variables'][0];candidates=[]
                for site in q['sites']:
                    cells=groups[(site,var)];valid=[c for c in cells if c['status']=='ok']
                    if not valid:continue
                    if plan['rank_by']=='change':
                        if len(cells)<2 or cells[0]['status']!='ok' or cells[-1]['status']!='ok':continue
                        value=cells[-1]['value']-cells[0]['value'];refs=[cells[0]['id'],cells[-1]['id']]
                    else:value=valid[-1]['value'];refs=[valid[-1]['id']]
                    candidates.append({'site':site,'date':valid[-1]['date'],'name':valid[-1]['name'],'value':value,'source_ids':refs})
                candidates.sort(key=lambda c:((-c['value'] if plan['rank_order']=='desc' else c['value']),c['site']))
                k=plan['top_k'] or 1;selected=candidates[:k]
                if not plan['top_k'] and selected:selected=[c for c in candidates if c['value']==selected[0]['value']]
                metric='시작·끝 증가폭' if plan['rank_by']=='change' else '기준일까지 최신 유효값'
                text='; '.join(f'{i+1}. {x["name"]} {number(x["value"])} {VARIABLES[var][1]} ({x["date"]})' for i,x in enumerate(selected))
                omitted=[s for s in q['sites'] if s not in {c['site'] for c in candidates}]
                add(op,'ok' if candidates and not omitted else 'partial' if candidates else 'empty',f'등록 대상 {len(q["sites"])}개 중 유효 계산 {len(candidates)}개 지점의 {metric} 순위: {text or "자료 없음"}. 각 값의 실제 날짜를 함께 확인하세요.'+(f' 제외 지점: {", ".join(omitted)}.' if omitted else ''),[id for c in candidates for id in c['source_ids']],variable=var,rank_by=plan['rank_by'],entries=selected,eligible_sites=len(candidates),requested_sites=q['sites'],omitted_sites=omitted)
        elif op=='seasonal':
            periods=plan.get('comparison_periods',[])
            for (site,var),cells in groups.items():
                if len(periods)!=2 or not cells:continue
                stats=[];refs=[]
                for period in periods:
                    valid=[c for c in cells if c['status']=='ok' and period['start']<=c['date']<=period['end']]
                    refs.extend(c['id'] for c in valid)
                    stats.append({**period,'count':len(valid),'mean':math.fsum(c['value'] for c in valid)/len(valid) if valid else None,'maximum':max((c['value'] for c in valid),default=None)})
                if not all(s['count'] for s in stats):add(op,'empty',f'{site} {VARIABLES[var][0]}의 두 비교 기간 중 유효 관측이 없는 기간이 있습니다.',refs,site=site,variable=var,periods=stats);continue
                a,b=stats;delta=a['mean']-b['mean'];unit=VARIABLES[var][1]
                message=f'{site} {VARIABLES[var][0]}: {a["start"]}~{a["end"]} 유효 {a["count"]}회 평균 {number(a["mean"])}·최대 {number(a["maximum"])} {unit}, {b["start"]}~{b["end"]} 유효 {b["count"]}회 평균 {number(b["mean"])}·최대 {number(b["maximum"])} {unit}입니다. 앞 기간 평균 − 뒤 기간 평균은 {number(delta)} {unit}입니다. 유효 관측행의 단순 통계이며 공식 경보 발령일수는 계산하지 않았습니다.'
                add(op,'ok',message,refs,site=site,variable=var,periods=stats,mean_delta=delta)
        elif op=='co_trend':
            for site in q['sites']:
                for va,vb in itertools.combinations(q['variables'],2):
                    left={c['date']:c for c in groups[(site,va)] if c['status']=='ok'};right={c['date']:c for c in groups[(site,vb)] if c['status']=='ok'};common=sorted(set(left)&set(right))
                    if len(common)<3:add(op,'empty',f'{site} {VARIABLES[va][0]}·{VARIABLES[vb][0]}의 변화 비교에는 동일 날짜의 유효 관측이 최소 3쌍 필요합니다.');continue
                    xs=[left[d]['value'] for d in common];ys=[right[d]['value'] for d in common];mx=math.fsum(xs)/len(xs);my=math.fsum(ys)/len(ys)
                    cov=math.fsum((x-mx)*(y-my) for x,y in zip(xs,ys));den=math.sqrt(math.fsum((x-mx)**2 for x in xs)*math.fsum((y-my)**2 for y in ys));corr=cov/den if den else None
                    message=f'{site} {VARIABLES[va][0]}·{VARIABLES[vb][0]}: 동일 날짜 {len(common)}쌍({common[0]}~{common[-1]})의 Pearson 상관계수는 {number(corr)}입니다.' if corr is not None else f'{site} {VARIABLES[va][0]}·{VARIABLES[vb][0]}: 한 변수가 일정해 상관계수를 정의하지 않았습니다.'
                    product=(xs[-1]-xs[0])*(ys[-1]-ys[0]);direction='같습니다' if product>0 else '반대입니다' if product<0 else '한 변수 이상이 첫값과 끝값에서 같습니다'
                    message+=f' 첫 관측과 마지막 관측을 비교한 변화 방향은 {direction}.'
                    add(op,'ok',message+' 표본 수·선택 기간에 따라 달라지며 인과관계를 뜻하지 않습니다.',[id for d in common for id in (left[d]['id'],right[d]['id'])],site=site,variables=[va,vb],paired_dates=common,count=len(common),pearson=corr)
        produced=items[before:]
        status='complete' if produced and all(x['status']=='ok' for x in produced) else 'partial' if any(x['status'] in ('ok','partial') for x in produced) else 'unavailable'
        if not produced:add(op,'empty',f'{op} 작업을 완료할 유효한 관측 근거가 없습니다.')
        coverage.append({'operation':op,'status':status,'calculation_ids':[x['id'] for x in items[before:]]})
    complete=coverage and all(c['status']=='complete' for c in coverage)
    state='complete' if complete else 'partial' if any(c['status'] in ('complete','partial') for c in coverage) else 'unavailable'
    return {'kind':'observation_analysis','status':'ok','result_status':state,'items':items,'coverage':coverage,'plan':plan}
