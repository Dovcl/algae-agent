"""Terminal views of already validated artifacts; never query or call an LLM here."""
import json,re
from pathlib import Path
from request_types import VARIABLES,context_text
from observation_catalog import site_name
import query_runtime as runtime

RULE='─'*40
EVIDENCE_LINK = '상세 근거' if runtime.web_interface() else '/근거'

def plain(text):
    text=re.sub(r'\*\*(.*?)\*\*',r'\1',str(text))
    return re.sub(r'^\[([^]\n]+)\]\s*$',r'\1:',text,flags=re.M).strip()

def unique(lines):return list(dict.fromkeys(str(x).strip() for x in lines if str(x).strip()))

def number(value):
    from answer_generation import quantity
    return quantity(value,None)

def forecast_line(f,label='',peers=()):
    from answer_generation import fmt,scenario_value
    q=f['q_cells']
    if peers:fmt=lambda n:scenario_value(n,peers)
    return f"{site_name(f['site'])}의 {f['target_date']} {label}예측값은 {fmt(q['q0.5'])} cells/mL입니다. [{f['id']}]"

def observation_lines(request,ev):
    result=ev['observation_result'];q=result['query'];analysis=ev.get('observation_analysis') or {};lines=[]
    from observation_filters import selected_rows,describe
    selected=selected_rows(result)
    if result.get('selection'):lines.append(describe(result))
    items=analysis.get('items',[])
    # Both extrema remain in the evidence; the screen follows the user's requested statistic.
    extremum=q['aggregate'] if q['aggregate'] in ('min','max') else None
    if not extremum:
        high=bool(re.search('가장.*높|최댓|최대|최고',context_text(request)));low=bool(re.search('가장.*낮|최솟|최소|최저',context_text(request)))
        if high!=low:extremum='max' if high else 'min'
    trend_keys={(c.get('site'),c.get('variable'),c.get('start'),c.get('end')) for c in items if c['operation']=='trend'}
    for c in items:
        if c['operation']=='change' and (c.get('site'),c.get('variable'),c.get('start'),c.get('end')) in trend_keys:continue
        if c['operation']=='extrema' and c['status']=='ok' and extremum:
            value=c['maximum' if extremum=='max' else 'minimum'];dates=c['max_dates' if extremum=='max' else 'min_dates']
            label='가장 높은' if extremum=='max' else '가장 낮은'
            lines.append(f"조회 기간 중 {label} {VARIABLES[c['variable']][0]} 관측값은 {number(value)} {VARIABLES[c['variable']][1]}이며, 관측일은 {', '.join(dates)}입니다. [{c['id']}]")
        else:lines.append(c['message']+f" [{c['id']}]")
    if items:return lines
    if result['summaries']:
        from observation_analysis import number as calculated_number
        labels={'mean':'평균','max':'최댓값','min':'최솟값','sum':'합계','count':'유효 관측 개수'}
        table=['| 지점 | 항목 | 기간 | 통계 | 결과 | 유효 관측 | 근거 |','|---|---|---|---|---:|---:|---|']
        for stat in result['summaries'][:40]:
            value='유효값 없음' if stat['value'] is None else calculated_number(stat['value'])+' '+stat['unit']
            table.append(f"| {stat['name']} | {VARIABLES[stat['variable']][0]} | {stat['period']} | {labels[stat['aggregate']]} | {value} | {stat['n_valid']} | [{stat['id']}] |")
        lines.append('\n'.join(table))
        if any(x['aggregate']=='mean' for x in result['summaries']):lines.append('평균은 소수점 여섯째 자리까지 반올림해 표시했습니다. 계산은 반올림 전 원본값을 사용했습니다.')
        if len(result['summaries'])>40:lines.append(f'집계 결과 앞의 40건입니다. 전체 집계는 {EVIDENCE_LINK}에서 확인하세요.')
    else:
        valid=[o for o in selected if o['status']=='ok']
        if len(valid)>1:
            shown=valid[:40]
            lines.append('| 지점 | 관측일 | 항목 | 관측값 | 근거 |\n|---|---|---|---:|---|\n'+'\n'.join(f"| {site_name(o['site'])} | {o['date']} | {VARIABLES[o['variable']][0]} | {number(o['value'])} {o['unit']} | [{o['id']}] |" for o in shown))
            if len(valid)>40:lines.append(f'유효 관측 {len(valid)}건 중 앞의 40건입니다. 전체 값은 {EVIDENCE_LINK}에서 확인하세요.')
            return lines
        for o in selected:
            if o['status']=='ok':lines.append(f"{site_name(o['site'])}의 {o['date']} {VARIABLES[o['variable']][0]} 관측값은 {number(o['value'])} {o['unit']}입니다. [{o['id']}]")
    for fail in result.get('failures',[]):
        lines.append(fail['message'])
    for row in result["rows"]:
        if row.get('code') in ('DATE_ABSENT','OBSERVATION_MISSING'):
            reason='날짜 행이 없습니다' if row['code']=='DATE_ABSENT' else '측정값이 결측입니다'
            lines.append(f"{site_name(row['site'])} {row['date']} {VARIABLES[row['variable']][0]}의 {reason}. [{row['id']}]")
    return lines or ['요청한 조건의 유효 관측값을 확인하지 못했습니다.']

def observation_criteria(result):
    q=result['query'];rows=result['rows'];names=', '.join(site_name(s) for s in q['sites']) if len(q['sites'])<=5 else f"등록 관측 {len(q['sites'])}개 지점"
    lines=['지점: '+names,'항목: '+', '.join(VARIABLES[v][0] for v in q['variables'])]
    from site_classification import criteria as site_criteria
    lines[1:1]=site_criteria(q['sites'])
    if q['mode']=='range':lines.append(f"기간: {q['start']} ~ {q['end']}")
    elif q['mode']=='last_n':lines.append(f"기준일: {q['end']} · 최근 원본 관측 {q['analysis']['last_n']}회")
    elif q['mode']=='latest':lines.append('선택: 최신 유효 관측'+(f" ({q['end']}까지)" if q['end'] else ''))
    elif q['mode'] in ('next_available','previous_available'):lines.append(f"선택: {q['dates'][0]} 기준 "+('다음' if q['mode']=='next_available' else '이전')+' 원본 관측일')
    else:lines.append('요청일: '+', '.join(q['dates']))
    periods=(q.get('analysis') or {}).get('comparison_periods')
    if periods:lines.append('비교 기간: '+' / '.join(p['start']+' ~ '+p['end'] for p in periods))
    seen={(r['site'],r['date']) for r in rows if r.get('date') and r.get('row_present',r['code'] not in ('DATE_ABSENT','FUTURE_OBSERVATION'))}
    seen.update((f['site'],d) for f in result.get('failures',[]) for d,ok in f.get('dates_present',{}).items() if ok)
    lines.append(f"원자료 날짜 {len({d for s,d in seen})}일 · 지점별 원자료 행 합계 {len(seen)}개 · 유효 관측값 {result['n_valid']}건")
    if q['aggregate']!='rows':lines.append('집계: 유효 원본 관측행 기준이며 날짜를 보간하지 않았습니다.')
    return lines

def material_notices(request,record):
    """These disclosures must survive collapsing the evidence and technical details."""
    ev=record['evidence'];lines=[];obs=ev.get('observation_result') or {}
    if record.get('agent_control',{}).get('status')=='workflow_fallback':
        from agent_controller import fallback_notice
        lines.append(fallback_notice(record['agent_control']))
    from parsed_retrieval import notices as parsed_notices
    lines.extend(parsed_notices(ev.get('documents',[])))
    lines.extend(obs.get('warnings',[]));lines.extend(f['message'] for f in obs.get('failures',[]))
    if obs.get('n_empty'):
        lines.append(f"결측·비정상·날짜 없음 {obs['n_empty']}건은 유효값으로 사용하지 않았습니다.")
        for o in obs.get('rows',[]):
            if o['status']=='ok':continue
            label=f"{site_name(o['site'])} · {o.get('date') or '해당 기간'} · {VARIABLES[o['variable']][0]}"
            reason={'DATE_ABSENT':'요청일에 관측 행이 없습니다.','OBSERVATION_MISSING':'관측값이 결측입니다.','INVALID_OBSERVATION':'비정상 원본값입니다.','FUTURE_OBSERVATION':'미래 관측값은 조회할 수 없습니다.','ADJACENT_OBSERVATION_ABSENT':'요청 방향에 관측 시점이 없습니다.'}.get(o['code'],'유효 관측값이 없습니다.')
            adjacent=o.get('adjacent_dates',[])
            lines.append(label+': '+reason+(' 인접 관측일: '+', '.join(adjacent)+'.' if adjacent else ''))
    batch=ev.get('forecast_result') or {}
    lines.extend(f['message'] for f in batch.get('failures',[]));lines.extend(f['message'] for f in batch.get('context_failures',[]))
    lines.extend(f['message'] for f in (ev.get('scenario_result') or {}).get('failures',[]))
    forecasts=ev.get('forecasts',[]) or ([ev['forecast']] if ev.get('forecast') else [])
    if ev.get('scenario_forecast'):forecasts=[*forecasts,ev['scenario_forecast']]
    if forecasts:
        lines.append('연구용 잠정 예측입니다. 예보 발행시각은 자료에서 확인되지 않았습니다.')
    for f in forecasts:
        if f.get('history_policy')=='training_replay':lines.append('학습 기간 재현 실험 모드입니다. 독립적인 과거 예측·성능 평가로 사용하지 않습니다.')
        if f.get('imputed_input_cells'):lines.append(f"{site_name(f['site'])}: 입력 결측 {len(f['imputed_input_cells'])}개 셀을 보완했습니다. 위치와 값은 {EVIDENCE_LINK}에서 확인하세요.")
        if f.get('input_out_of_range') or f.get('scenario_out_of_range'):lines.append(f"{site_name(f['site'])}: 입력 일부가 학습 범위 밖입니다.")
        if f.get('column_aliases'):lines.append(f"{site_name(f['site'])}: 등록된 동일 지점 열 이름 보정을 사용했습니다. 보정 내역은 {EVIDENCE_LINK}에서 확인하세요.")
    if ev.get('scenario_forecast') or ev.get('scenario_result'):
        lines.append('조건 변경 결과는 모델 민감도 실험이며 실제 환경의 인과효과를 뜻하지 않습니다.')
        lines.append('차이·변화율은 반올림 전 예측값으로 계산합니다. 표시값은 각각 반올림하므로 화면의 예측값끼리 뺀 값과 다를 수 있습니다.')
    if 'management' in request['tasks'] and (request.get('service_scope') or {}).get('category')!='concept':
        if ev.get('documents'):lines.append('관리문서의 규정 효력·공식 측정 절차·실제 발령 여부는 확인되지 않았습니다.')
        else:lines.append('해당 기준일에 사용할 적격 관리문서가 없어 관리 조치를 확정하지 않았습니다.')
        if (ev.get('retrieval') or {}).get('degraded_retrieval'):lines.append('임베딩 검색 연결이 실패하여 같은 문서 필터의 키워드 검색을 사용했습니다.')
        if record.get('llm_selection_fallback'):lines.append('관리 근거의 질문 관련성 확인이 충분하지 않아 참고 자료로 표시합니다.')
    if record.get('work_coverage'):
        from work_coverage import missing_text
        missing=missing_text(record['work_coverage'])
        if missing:lines.append(plain(missing).replace('document_general','관련 관리문서'))
    for fail in json.loads(record['packet']).get('failures',[]):lines.append(fail.get('message') or fail['code'])
    for c in (ev.get('observation_analysis') or {}).get('coverage',[]):
        if c['status']!='complete':lines.append(f'일부 관측 계산에 필요한 자료가 부족합니다. 완료하지 못한 계산은 {EVIDENCE_LINK}에서 확인하세요.');break
    lines.extend(request.get('notices',[]))
    if any(s!='complete' for s in record.get('task_status',{}).values()):
        labels={'observation':'조회','forecast':'예측','scenario':'시나리오','management':'관리·문서'}
        statuses={'complete':'완료','partial':'부분 완료','unavailable':'자료 없음 또는 실행 불가'}
        lines.append('요청별 처리: '+', '.join(labels.get(k,k)+' '+statuses.get(v,v) for k,v in record['task_status'].items()))
    return unique(lines)

def sections(request,record,*,use_generated=True):
    from answer_generation import fmt,fmt_delta
    ev=record['evidence'];answer=[];criteria=[];sources=[]
    obs=ev.get('observation_result')
    if obs:
        answer+=observation_lines(request,ev);criteria+=observation_criteria(obs)
        sources += [Path(v['source']).name for v in obs['versions'].values()]
    batch=ev.get('forecast_result');base=ev.get('forecast');changed=ev.get('scenario_forecast')
    forecasts=ev.get('forecasts',[]) or ([base] if base else [])
    peers=[x['q_cells']['q0.5'] for x in [*forecasts,changed]] if changed else []
    if batch and batch.get('analysis'):
        from forecast_analysis import render
        answer.extend(plain(x) for x in render(batch)[0])
    else:answer.extend(forecast_line(f,peers=peers) for f in forecasts)
    from result_operations import render as render_operations
    answer[0:0]=render_operations(ev.get('result_operations',[]))[0]
    if ev.get('scenario_result'):
        from scenario_batch import render as render_cases
        answer=render_cases(ev['scenario_result'])[0]
    if batch and 'uncertainty' in batch['query'].get('analysis',[]) and not batch.get('analysis'):
        from forecast_analysis import render
        answer.extend(plain(x) for x in render(batch)[0])
    if changed:
        answer.append(forecast_line(changed,'조건 변경 후 ',peers))
        compare=ev.get('comparison')
        if compare:
            from answer_generation import scenario_percent
            ratio=f" ({scenario_percent(compare['relative_percent'])}%)" if compare['relative_percent'] is not None else ' (기준값이 0이므로 변화율은 정의하지 않음)'
            answer.append(f"기준 대비 예측값 차이: {fmt_delta(compare['delta'])} cells/mL{ratio}. [{compare['id']}]")
        from scenario_conditions import describe_change
        for c in changed.get('applied_changes',[]):
            period='최근 2주 입력 전체' if c['period']=='historical_window' else '대상 주 예보 입력'
            scope={'site':'해당 지점','upstream':'명시된 상류','all_matching':'모든 관련 열'}[c['column_scope']]
            criteria.append(describe_change(c)+' · '+period+' · '+scope+' · '+', '.join(c.get('dates',[])))
        if '단계' in context_text(request) or 'Stage' in context_text(request):answer.append(f"모델 Stage: {base['stage'] if base else '기준 없음'} → {changed['stage']}. 공식 경보 발령 단계가 아닙니다.")
    for c in ev.get('forecast_calculations',[]):
        ratio=f" ({fmt(c['percent'],2)}%)" if c['percent'] is not None else ' (기준값 0: 변화율 정의 불가)'
        answer.append(f"{site_name(c['site'])}: {c.get('observation_date',c['asof'])} 관측 {fmt(c['before'])} → {c['target_date']} 예측값 {fmt(c['after'])} cells/mL. 관측 대비 예측 차이 {fmt(c['delta'])} cells/mL{ratio}. [{c['id']}]")
    q=request.get('forecast_query') or {}
    if q.get('context_sites') or q.get('context_variables'):
        from forecast_context import render
        answer.extend(plain(x) for x in render(batch)[1:] if x)
    for f in [*forecasts,*([changed] if changed else [])]:
        if not changed and ('단계' in context_text(request) or 'Stage' in context_text(request)) and f.get('stage') is not None:
            answer.append(f"{site_name(f['site'])} 모델 Stage: {f['stage']}. 공식 조류경보 발령 단계가 아닙니다. [{f['id']}]")
        criteria.append(f"지점: {site_name(f['site'])} · 기준일: {f['asof']} · 예측 대상일: {f['target_date']}")
        if f.get('encoder_weeks'):criteria.append('입력 관측일: '+', '.join(x['date'] for x in f['encoder_weeks']))
        if re.search(r'기온\s*예보|예보\s*(?:최고\s*)?기온|입력자료|예보값',context_text(request)):
            for col,value in f.get('known_future_inputs',{}).items():
                answer.append(f"대상 주 {f['target_date']}의 기온 예보 입력은 {value:g} °C ({col})입니다. [{f['id']}]")
            if re.search('실측|관측일',context_text(request)):
                answer.append('입력 관측일은 '+', '.join(x['date'] for x in f['encoder_weeks'])+f"입니다. 대상 주의 실측값은 예측 입력에서 제외했습니다. [{f['id']}]")
        if re.search('변경값|변경한 지점|어떤 열|변경 전후|기존값',context_text(request)):
            for change in f.get('applied_changes',[]):
                for x in change['values']:
                    code=x['column'].rsplit('_',1)[-1]
                    from observation_catalog import registry
                    answer.append(f"{x['date']} {site_name(code) if code in registry() else code} {x['column']} 입력은 {x['before']:g} → {x['after']:g} {VARIABLES[change['variable']][1]}입니다. [{f['id']}]")
        sources.append(f"{f['id']}: {site_name(f['site'])} TFT · "+f.get('model_file','등록 체크포인트'))
    for o in ev.get('observations',[]):
        if o.get('source'):sources.append(Path(o['source']).name)
    if 'management' in request['tasks']:
        from management_response import notes,grounded_summary
        explanation=notes(request,ev)+grounded_summary(request,ev);answer.extend(plain(x) for x in explanation)
        rule=ev.get('rule') or {}
        if rule.get('band'):answer.append(f"매뉴얼 수치 구간 비교: {rule['band']}. 공식 경보 발령 판단은 아닙니다. [R1]")
        supplied=ev.get('supplied_value')
        if supplied:criteria.append(f"{'가정값' if supplied['kind']=='hypothesis' else '사용자 제공값'}: {number(supplied['value'])} {supplied['unit']} (DB 실측으로 검증된 값이 아닙니다.) [{supplied['id']}]")
        criteria.append('문서 조회 기준일: '+str(request['time']['policy_asof']))
        docs=ev.get('documents',[])
        if docs and not explanation:
            # Keep complete source conditions if a safe question-specific summary is unavailable.
            selected={i for i,_,_ in record.get('citations',[]) if i.startswith('D')}
            answer.extend(f"문서 근거 [{d['id']}]:\n"+d['text'] if any(b['type']=='table' for b in d.get('blocks',[]))
                          else f"문서 근거 [{d['id']}]: "+re.sub(r'\s+',' ',d['text']).strip()
                          for d in docs if d['id'] in selected)
        from parsed_retrieval import source_label
        sources.extend(f"[{d['id']}] "+source_label(d) for d in docs)
    from site_classification import criteria as site_criteria,source as site_source
    targets=(obs or {}).get('query',{}).get('sites') or (request.get('forecast_query') or {}).get('sites') or request.get('management',{}).get('comparison_sites') or ([request['site']] if request.get('site') else [])
    criteria.extend(site_criteria(targets));sources.extend(site_source(targets))
    if not answer:answer=['요청한 조건에 답할 유효 근거를 확보하지 못했습니다.']
    notices=material_notices(request,record)
    if len(answer)>12 and request['tasks']==['observation'] and not record.get('claim_map'):
        notices.append(f'답변 항목 {len(answer)}개 중 앞의 12개를 표시했습니다. 전체 항목과 근거는 {EVIDENCE_LINK}에서 확인하세요.');answer=answer[:12]
    sources=unique(sources)
    if len(sources)>8:sources=sources[:8]+[f'전체 출처는 {EVIDENCE_LINK}에서 확인하세요. (총 {len(sources)}개)']
    if use_generated and record.get('answer_generation',{}).get('status')=='generated':
        answer=[record['grounded_answer']]
    if use_generated and record.get('answer_generation',{}).get('status') in ('unverified','partial_response','evidence_only'):
        raise ValueError('검증되지 않은 종전 공개 경로 차단')
    if use_generated and record.get('answer_generation',{}).get('status')=='failed':
        from grounded_response import FAILURE_NOTICE
        answer=[FAILURE_NOTICE]
    if record.get('claim_map') and use_generated:
        answer=[record['answer_text']]
        proofs=[x['proof'] for x in record['claim_map']]
        if any(p.get('sections') for p in proofs):
            from manual_actions import M
            labels=list(dict.fromkeys(f"{x['locator']} p.{','.join(map(str,x['printed']))}" for p in proofs for x in p.get('sections',{}).values()))
            sources=[M['edition']+' · '+', '.join(labels)]
            criteria=site_criteria(targets)+['관리문서 기준일: '+str(request['time']['policy_asof'])]
            if request['supplied_values']:criteria.append('제시 순서: '+' → '.join(str(v['value']) for v in request['supplied_values'])+' cells/mL')
        if record['answer_generation'].get('status')=='binding_incomplete':
            notices.append('실행 근거와 연결되지 않은 요청이 있어 일부 항목은 확인할 수 없습니다.')
        if record['answer_generation'].get('reason'):notices.append('확보한 근거 직접 표시 · 생성문 검증을 완료하지 못해 대조한 실행 결과로 답변을 구성했습니다.')
    return {'answer':unique(answer),'criteria':unique(criteria),'notices':unique(notices),'sources':sources}

def validate(view,record):
    issues=[]
    if record.get('claim_map'):
        from grounded_response import validate_published
        issues+=validate_published(record)['issues']
        if view['answer']!=[record['answer_text']]:issues.append('ANSWER_CHANGED')
    if record.get('answer_generation',{}).get('status') in ('generated','failed','unverified','partial_response','evidence_only'):
        from grounded_response import validate_published
        issues.extend(validate_published(record)['issues'])
        if record['answer_generation']['status']=='generated' and view['answer']!=[record.get('grounded_answer')]:issues.append('GENERATED_SCREEN_MISMATCH')
        if record['answer_generation']['status'] in ('unverified','partial_response','evidence_only') and view['answer']!=[record.get('available_answer')]:issues.append('AVAILABLE_SCREEN_MISMATCH')
        if record['answer_generation']['status']=='failed':
            from grounded_response import FAILURE_NOTICE
            if view['answer']!=[FAILURE_NOTICE]:issues.append('FAILED_ANSWER_SCREEN_LEAK')
    if not record.get('final_validation',{}).get('passed'):issues.append('UNVALIDATED_RECORD')
    packet=json.loads(record['packet']);ids={x['id'] for x in packet.get('artifacts',[]) if x.get('id')}
    ids.update(i for i,_,_ in record.get('citations',[]))
    text='\n'.join(x for key in ('answer','criteria','notices','sources') for x in view[key])
    if not set(re.findall(r'\[((?:D|F|C|R|U|H|O|A)\d+)\]',text))<=ids:issues.append('UNKNOWN_SCREEN_CITATION')
    if any(x not in view['notices'] for x in material_notices(record['request'],record)):issues.append('MATERIAL_DISCLOSURE_MISSING')
    if not view['answer']:issues.append('ANSWER_MISSING')
    return {'passed':not issues,'issues':issues,'scope':'Validated artifact view, citation identity and preservation of material disclosures.'}

def build(response):
    record=response.data.get('record');request=response.data.get('request') or {}
    if not record:
        label='확인 필요' if response.intent=='clarify' else '지원 범위' if response.intent in ('unsupported','out_of_scope') else '답변'
        return {'answer_text':plain(response.text),'text':f"{RULE}\n[{label}]\n{plain(response.text)}\n{RULE}",'validation':{'passed':True,'scope':'No execution; existing response only.'}}
    view=sections(request,record);check=validate(view,record)
    if not check['passed']:raise ValueError('화면 답변 검증 실패: '+', '.join(check['issues']))
    title='조회 기준' if request['tasks']==['observation'] else '적용 기준'
    label='답변 생성 실패' if record.get('answer_generation',{}).get('status')=='failed' else '답변'
    body=record.get('answer_text')
    if not body:
        from grounded_response import CITE
        body='\n\n'.join(re.sub(r' +([.,])',r'\1',CITE.sub('',plain(x))).strip() for x in view['answer'])
        record['answer_text']=body
    blocks=['['+label+']\n'+body]
    if view['criteria']:blocks.append('['+title+']\n'+'\n'.join(view['criteria']))
    if view['notices']:blocks.append('[주의·자료 한계]\n'+'\n'.join('- '+plain(x) for x in view['notices']))
    blocks.append('[출처]\n'+'\n'.join(view['sources'] or ['사용 가능한 원본 근거 없음']))
    if not runtime.web_interface():
        blocks.append('상세 관측값·계산·문서 원문: "/근거" 입력')
    screen=RULE+'\n'+'\n\n'.join(blocks)+'\n'+RULE
    restored=re.split(r'\n\n\[(?:조회 기준|적용 기준|주의·자료 한계|출처)\]\n',screen.split(']\n',1)[1])[0]
    if not body or restored!=body:raise ValueError('BODY_RENDER_CHANGED')
    check.update(render_preserved=True,publication=record['final_validation'].get('publication'))
    return {'text':screen,'answer_text':body,'sections':view,'validation':check}

def evidence_text(response):
    if not response:return '아직 답변한 질문이 없습니다.'
    record=response.data.get('record')
    if not record:
        if response.data.get('reference_request_id'):return '[상세 근거]\n직전 실행 기록의 조건 확인입니다. 새 예측을 실행하지 않았습니다.\n\n'+response.text
        return '[상세 근거]\n이 답변은 실행 전 안내입니다. 아직 조회·예측·문서 검색 근거가 없습니다.'
    ev=record['evidence'];lines=['[상세 근거]','질문: '+response.data['question']]
    for c in record.get('claim_map',[]):
        lines.append(c['text']+'\n'+json.dumps(c['proof'],ensure_ascii=False,default=str))
    if ev.get('observation_result'):
        from observation_answer import render
        from copy import deepcopy
        raw=deepcopy(ev['observation_result']);raw['summaries']=[];raw.pop('selection',None);raw['query'].pop('value_filter',None)
        lines.append('[원본 관측값]\n'+'\n\n'.join(render(raw)[0]))
    analysis=ev.get('observation_analysis') or {}
    if analysis.get('items'):lines.append('[계산·해석]\n'+'\n'.join(c['message']+f" [{c['id']}]" for c in analysis['items']))
    calculations=[]
    for c in analysis.get('items',[]):
        if c['operation'] in ('change','trend') and c.get('before') is not None:
            calculations.append(f"[{c['id']}] 변화량 = 끝값 − 시작값 = {number(c['after'])} − {number(c['before'])} = {number(c['delta'])}")
            if c.get('percent') is not None:
                from answer_generation import fmt,fmt_delta
                calculations.append(f"변화율 = (끝값 − 시작값) / 시작값 × 100 = {fmt(c['percent'],2)}%")
            else:calculations.append('시작값이 0이므로 변화율은 정의하지 않았습니다.')
    if calculations:lines.append('[계산식]\n'+'\n'.join(calculations))
    forecasts=ev.get('forecasts',[]) or ([ev['forecast']] if ev.get('forecast') else [])
    if ev.get('scenario_forecast'):forecasts=[*forecasts,ev['scenario_forecast']]
    for f in forecasts:
        inputs=[f"{row['date']} · {column}: {number(value)}" for row in f.get('encoder_input_values',[]) for column,value in row['values'].items()]
        if inputs:lines.append(f"[실제 모델 입력 {f['id']}]\n"+'\n'.join(inputs))
    incomplete = record.get('answer_generation', {}).get('status') in ('partial_response', 'unverified', 'evidence_only', 'failed',
                                                                       'verified_structured', 'binding_incomplete')
    heading = '[전체 답변]' if incomplete else '[전체 검증 답변]'
    lines.append(heading+'\n'+response.text)
    if record.get('template_answer'):
        lines.append('[도구 결과 참고용 · 최종 생성 답변 아님]\n'+record['template_answer']['display_text'])
    if ev.get('documents'):
        from parsed_retrieval import source_label
        lines.append('[검색 문서 원문]\n'+'\n\n'.join(f"[{d['id']}] {source_label(d)}\n{d['text']}" for d in ev['documents']))
    if record.get('generated_citations'):
        lines.append('[생성 답변의 인용 연결]\n'+'\n'.join(f'[{i}] {where}: {claim}' for i,where,claim in record['generated_citations']))
    lines.append('[인용 출처]\n'+'\n'.join(f'[{i}] {where}' for i,where,_ in record.get('citations',[])))
    return RULE+'\n'+'\n\n'.join(lines)+'\n'+RULE

def debug_text(response):
    if not response:return '아직 답변한 질문이 없습니다.'
    record=response.data.get('record') or {};ev=record.get('evidence',{})
    forecasts=ev.get('forecasts',[]) or ([ev['forecast']] if ev.get('forecast') else [])
    if ev.get('scenario_forecast'):forecasts=[*forecasts,ev['scenario_forecast']]
    data={'request':response.data.get('request'),'route':record.get('plan',{}).get('route_key'),'task_status':record.get('task_status'),'final_validation':record.get('final_validation'),'screen_validation':response.data.get('presentation',{}).get('validation'),'llm':record.get('llm'),'tokens':record.get('tokens'),'seconds':record.get('seconds'),'observation_versions':(ev.get('observation_result') or {}).get('versions',{}),'versions':[{'site':f['site'],'model_version':f.get('model_version'),'data_version':f.get('data_version'),'preprocessing':f.get('preprocessing_version')} for f in forecasts]}
    generation=record.get('answer_generation',{})
    data['answer_method']=record.get('answer_method')
    data['agent_control']=record.get('agent_control')
    data['answer_generation']={k:generation.get(k) for k in ('status','reason','model','seconds','validation','validation_scope')}
    return '[개발 정보]\n'+json.dumps(data,ensure_ascii=False,indent=2,default=str)
