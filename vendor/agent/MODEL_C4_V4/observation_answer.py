"""Observation tables and coverage disclosures rendered only from execution artifacts."""
from request_types import VARIABLES
from observation_catalog import site_name

def render(result):
    from answer_generation import quantity
    q=result['query'];
    from observation_filters import selected_rows,describe
    rows=selected_rows(result,include_empty=True);summaries=result['summaries'];lines=[];sources=[]
    if result.get('selection'):lines.append(describe(result))
    names=', '.join(site_name(s) for s in q['sites']);variables=', '.join(VARIABLES[v][0] for v in q['variables'])
    if len(q['sites'])>8:names=f'등록 관측 {len(q["sites"])}개 지점 (실제 지점은 결과 표·CSV에 표시)'
    if q['mode'] in ('next_available','previous_available'):
        when=q['dates'][0]+' 기준 '+('다음' if q['mode']=='next_available' else '이전')+' 원본 관측 시점 (실제 날짜는 결과에 표시)'
    elif q['mode']=='last_n':when=f'{q["end"]} 기준 최근 원본 관측 {q["analysis"]["last_n"]}회'
    else:when=' ~ '.join([q['start'],q['end']]) if q['mode']=='range' else ', '.join(q['dates']) if q['mode']=='exact' else ('최신 유효 관측'+(f' ({q["end"]} 이전)' if q['end'] else ''))
    if (q.get('analysis') or {}).get('comparison_periods'):when=' / '.join(p['start']+'~'+p['end'] for p in q['analysis']['comparison_periods'])
    simple=len(rows)==1 and len(q['sites'])==len(q['variables'])==1 and not summaries and rows[0]['status']=='ok'
    if simple:lines.append('[조회 결과]')
    lines.append(f'조회 조건: {names} · {variables} · {when}')
    if summaries:
        op={'mean':'평균','min':'최솟값','max':'최댓값','sum':'단순 합계','count':'유효 관측 개수'}[q['aggregate']]
        lines.append(f'집계: {op}. '+result['aggregation_basis'])
        table=['| 지점 | 변수 | 구간 | 결과 | 유효 / 결측 / 비정상 |','|---|---|---|---:|---|']
        for s in summaries[:50]:
            value='자료 없음' if s['value'] is None else f"{quantity(s['value'],s['variable'])} {s['unit']}"
            table.append(f"| {s['name']} | {VARIABLES[s['variable']][0]} | {s['period']} ({s['start']}~{s['end']}) | {value} [{s['id']}] | {s['n_valid']} / {s['n_missing']} / {s['n_invalid']} |")
        lines.append('\n'.join(table))
    elif len(rows)==1 and len(q['sites'])==len(q['variables'])==1:
        r=rows[0]
        if r['status']=='ok':lines.append(f"{r['name']}의 {r['date']} {VARIABLES[r['variable']][0]} 관측값은 **{quantity(r['value'],r['variable'])} {r['unit']}**입니다. [{r['id']}]")
        elif r['code']=='DATE_ABSENT':lines.append(f"{r['date']}에는 관측 행이 없습니다. 인접 관측일: {', '.join(r.get('adjacent_dates',[]))}. 다른 날짜 값으로 대체하지 않았습니다.")
        else:lines.append(f"{r['name']} · {r['date'] or '해당 기간'} · {VARIABLES[r['variable']][0]}: "+{'OBSERVATION_MISSING':'관측값 결측 또는 유효 관측 없음','ADJACENT_OBSERVATION_ABSENT':'요청한 방향의 관측 시점이 없습니다. 이전 값을 대신 반환하지 않았습니다.','FUTURE_OBSERVATION':'미래 관측값은 조회할 수 없음','INVALID_OBSERVATION':'비정상 원본값으로 조회에서 제외'}.get(r['code'],r['code']))
    elif rows:
        table=['| 지점 | 날짜 | 변수 | 관측값 | 상태 |','|---|---|---|---:|---|']
        for r in rows[:50]:
            value=f"{quantity(r['value'],r['variable'])} {r['unit']}" if r['status']=='ok' else '—'
            table.append(f"| {r['name']} | {r['date'] or '—'} | {VARIABLES[r['variable']][0]} | {value} [{r['id']}] | {r['code']} |")
        lines.append('\n'.join(table))
    for r in rows:
        if r['status']=='ok':sources.append((r['id'],f"{r['site']} · {r['date']} · {r['column']} · CSV {r['version'][:12]}",str(r['value'])))
    for s in summaries:sources.append((s['id'],f"원본 관측행 집계 · {s['aggregate']} · {s['site']} · {s['period']}",str(s['value'])))
    for f in result['failures']:lines.append('확인하지 못한 자료: '+f['message'])
    lines.extend(result['warnings'])
    if q['mode']=='range':lines.append('기간 조회는 원본에 존재하는 날짜의 행을 반환합니다. 없는 날짜를 보간하거나 결측을 0으로 채우지 않습니다.')
    if len(summaries if summaries else rows)>50:lines.append('화면에는 앞의 50행을 표시했습니다. 전체 결과는 CSV에 저장했습니다.')
    if result.get('export'):lines.append('전체 관측값·집계·출처 CSV: '+result['export'])
    if not simple or result['failures'] or result['warnings']:
        lines.append(f"유효값 {result['n_valid']}건 · 결측/비정상/날짜 없음 {result['n_empty']}건 · 자료 오류 {len(result['failures'])}건")
    if simple and result['versions']:
        from pathlib import Path
        lines.append('[출처]\n'+'; '.join(Path(v['source']).name for v in result['versions'].values()))
    return lines,sources
