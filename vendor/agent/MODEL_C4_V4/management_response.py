"""Question-specific explanation, with factual source text kept in the document renderer."""
import re

def notes(request,evidence):
    from request_types import context_text
    lines=[];text=context_text(request);ops=(request.get('work_plan') or {}).get('operations',[])
    if evidence.get('management_result'):
        from management_batch import notes as batch_notes
        lines.extend(batch_notes(evidence['management_result']))
    supplied=evidence.get('supplied_value') or {}
    if supplied.get('sequence'):
        from answer_generation import quantity
        values=' → '.join(quantity(v['value'],v['variable']) for v in supplied['sequence'])
        lines.append(f"제시한 관측 순서: {values} {supplied['unit']}. 마지막 값으로 수치 구간을 비교하며, 연속 측정 조건의 실제 충족 여부는 별도 확인해야 합니다. [{supplied['id']}]")
    rule=evidence.get('rule') or {}
    from rule_engine import sequence_explanation
    lines.extend(sequence_explanation(rule))
    comparison=[] if evidence.get('management_result') else request['management'].get('comparison_sites',[])
    if comparison:
        from site_classification import classify
        from observation_catalog import site_name
        types=[classify(s) for s in comparison]
        lines.append('적용 대상 비교: '+', '.join(site_name(s['site'])+' — '+s['label'] for s in types)+'. 등록된 지점 유형을 기준으로 비교했으며, 한 지점에 제시한 농도를 다른 지점의 관측값으로 사용하지 않았습니다.')
        if len({s['category'] for s in types})>1:lines.append('지점 유형이 다르므로 같은 경보 발령 기준과 단계별 조치를 일괄 적용할 수 없습니다. 관찰지점에는 관찰지점의 조사·자료 관리 절차를 확인해야 합니다.')
    if rule.get('id') and rule.get('reason') and not rule.get('band'):
        lines.append(rule['reason']+' ['+rule['id']+']')
    if request['management'].get('reported_predictions') and rule.get('id'):
        lines.append('다음 주 예측은 실측으로 셀 수 없습니다. 다음 공식 조사에서 같은 기준에 연속으로 해당하는지 확인해야 합니다. ['+rule['id']+']')
    if 'missing_forecast' in ops:
        lines.append('[판단 범위]\n예측 결과가 없는 상황으로 해석했습니다. 현재 관측값은 측정 당시 상태를 설명할 수 있지만, 그것만으로 7일 후 농도나 일별 최고일을 정량적으로 확정할 수 없습니다. 새로운 예측을 대신 실행하지 않았습니다.')
    if re.search(r'낮지만|높지만|발령된\s*상태|예상된다|예측된다',text):
        lines.append('[질문에 제시한 상황]\n질문의 급증·고농도·발령·독소 상황은 사용자 제공 정보 또는 가정으로 구분했습니다. 아래 관측·기본 예측은 원자료와 모델의 계산 결과이며, 질문의 전제가 실측이나 공식 발령 이력으로 검증됐다는 뜻은 아닙니다.')
    if 'integrated_report_3' in ops:
        from answer_generation import fmt
        from observation_catalog import site_name
        observations=[o for o in evidence.get('observations',[]) if o.get('status')=='ok' and o.get('variable')=='Cyanocell']
        forecasts=evidence.get('forecasts',[]);changes=evidence.get('forecast_calculations',[]);items=[]
        if observations:
            o=max(observations,key=lambda x:x['value']);items.append(f"1. 현재 고농도 자료 확인: 관측·예측 비교 가능한 대상 중 {site_name(o['site'])}의 {o['date']} 관측값이 {fmt(o['value'])} cells/mL로 가장 높습니다. [{o['id']}]")
        else:items.append('1. 현재 상태 확인: 비교할 유효 관측값이 없어 고농도 지점을 정하지 않았습니다.')
        if forecasts:
            f=max(forecasts,key=lambda x:x['q_cells']['q0.5']);items.append(f"2. 향후 고농도 전망 검토: 실행 가능한 대상 중 {site_name(f['site'])}의 {f['target_date']} 예측값이 {fmt(f['q_cells']['q0.5'])} cells/mL로 가장 높습니다. [{f['id']}]")
        else:items.append('2. 향후 전망 확인: 유효 예측이 없어 미래 위험 순위를 정하지 않았습니다.')
        if changes:
            c=max(changes,key=lambda x:abs(x['delta']));items.append(f"3. 관측·예측 차이와 불확실성 확인: 비교 가능한 대상 중 {site_name(c['site'])}의 관측 대비 예측값 차이가 {fmt(c['delta'])} cells/mL입니다. 이는 실제 미래 변화가 아닌 전망과 관측의 차이입니다. [{c['id']}]")
        else:items.append('3. 변화·불확실성 확인: 관측과 예측의 짝이 없어 증감량을 계산하지 않았습니다.')
        lines.append('[자료 기반 검토과제 3가지]\n'+'\n'.join(items)+'\n이는 자료 확인을 위한 검토 항목입니다. 구체적인 기관별 현장 조치는 아래 적격 관리문서가 뒷받침하는 범위에서만 제시합니다.')
    if re.search(r'주민|대국민.*안내',text):
        forecasts=evidence.get('forecasts') or ([evidence['forecast']] if evidence.get('forecast') else [])
        observed=evidence.get('observations',[])
        from answer_generation import fmt
        for f in forecasts:
            o=next((o for o in observed if o.get('site')==f['site'] and o.get('date')==f['asof'] and o.get('variable')=='Cyanocell' and o.get('status')=='ok'),None)
            current=f"{o['date']} 관측값은 {fmt(o['value'])} cells/mL입니다. [{o['id']}] " if o else '현재 관측값은 이번 응답에서 확인하지 못했습니다. '
            lines.append('[주민 안내 예시]\n'+current+f"{f['target_date']} 예측값은 {fmt(f['q_cells']['q0.5'])} cells/mL인 연구용 잠정 전망입니다. [{f['id']}] 미래 실측값이나 공식 경보 발령을 뜻하지 않으며, 현재 발령 여부는 별도의 공식 이력 확인이 필요합니다.")
    if re.search(r'우선|인력|장비|대응계획',text):lines.append('[대응계획의 범위]\n기관별 조치는 아래 적용 가능한 문서에서 확인한 범위만 제시합니다. 취수 영향·실제 발령·인력과 장비 정보가 없어 현장의 자원 배분까지 확정하지 않았습니다.')
    if re.search(r'버전|서로\s*다른\s*연도|어느\s*기준',text):lines.append('[버전 적용 판단]\n발행연도가 최신이라는 이유만으로 적용 규정을 확정하지 않습니다. 요청 시점·대상 구간·개정/폐지·효력 정보를 확인해야 하며, 현재 색인에는 효력 이력이 검증되지 않아 버전 충돌의 최종 적용 기준을 확정할 수 없습니다.')
    if re.search(r'독소.*(?:검출|낮)',text):lines.append('[확인할 근거]\n질문에 제시한 독소 결과와 세포수 조건을 구분해 검토합니다. 독소 미검출만으로 안전이나 공식 경보 해제를 확정하지 않으며, 관련 관리 판단은 아래 문서 근거와 적용 조건을 확인해야 합니다.')
    return lines


def grounded_summary(request,evidence):
    """A readable answer made of exact source sentences, including their conditions."""
    from request_types import context_text
    from task_planning import document_topics
    text=context_text(request);topics=document_topics(text);docs=evidence.get('documents',[])
    lines=[]
    treatment_docs=[d for d in docs if d.get('section_segment')=='treatment']
    if treatment_docs:
        lines.append('[정수장 대응 문서 근거]\n'+'\n\n'.join(d['text']+f" [{d['id']}]" for d in treatment_docs))
    criteria=next((d for d in docs if '2회 연속' in d['text'] and d['page']==34),None)
    if criteria and re.search(r'한\s*(?:번|차례)|단회',text):
        lines.append(f"[관리 판단]\n인용한 매뉴얼은 2회 연속 측정 조건을 요구합니다. 제시한 한 차례의 관측만으로 그 조건이 충족됐다고 판단할 수 없습니다. [{criteria['id']}] 실제 발령 여부와 규정의 적용 효력은 별도 확인이 필요합니다.")
    release=next((d for d in docs if re.search(r'2번\s*이상\s*연속하여\s*하위단계',d['text'])),None)
    if release and 'release' in topics:
        lines.append(f"[하향·해제 판단]\n인용한 매뉴얼의 하향·해제는 연속 실측 조건으로 판단합니다. 예측 감소만으로 현재의 공식 경보가 하향·해제됐다고 볼 수 없습니다. [{release['id']}]")
    # Preserve complete table rows and conditional source paragraphs in the basic answer.
    # A sentence-count cap must not turn a criteria/analysis question into an action summary.
    verified=[d for d in docs if d.get('selection_strategy','').startswith('verified') and d.get('section_segment')!='treatment']
    relevant=[d for d in verified if set(d.get('section_topics',[])) & set(topics)]
    rule=evidence.get('rule') or {};stage=rule.get('band');current=request['management'].get('current_stage')
    allowed={stage,current,request['management'].get('requested_stage'),'all','criteria','normal' if stage=='관심 기준 미만' else None}
    if stage and 'stage_compare' not in topics:relevant=[d for d in relevant if d.get('section_stage') in allowed]
    if relevant:
        selected=[];seen=set()
        for d in relevant:
            if d['text'] in seen:continue
            seen.add(d['text']);selected.append(d)
        lines.append('[질문에 대한 관리 근거 요약]\n'+'\n\n'.join(d['text']+f" [{d['id']}]" for d in selected))
        return lines
    if not (set(topics)&{'roles','flow','frequency','stage_compare','actions','sampling'}):return lines
    selected=[];seen=set()
    for d in docs:
        if not d.get('selection_strategy','').startswith('verified'):continue
        # Tables remain intact in the full evidence below. Summaries use prose
        # sentences, so line order cannot assign an action to a wrong institution.
        body=re.split(r'표\s*\d+\s*(?:상수원|친수활동|단계별)',d['text'],maxsplit=1)[0]
        if d.get('section_segment')=='treatment':continue
        if d.get('section') and body.startswith(d['section']+'\n'):body=body[len(d['section'])+1:]
        if re.match(r'\s*표\s*\d+',body):continue
        matches=list(re.finditer(r'(?:^|(?<=\.))\s*(.*?다(?:\([^)]*\))?\.)',body,re.S))
        for match in matches:
            quote=match[1]
            if 'sampling' in topics:
                if d['page'] not in (43,45,47,48,49,50,52):continue
                if not re.search(r'채수|채취|수심|분석|시험기준',quote):continue
                label='채수·분석 방법'
            else:
                if not re.search(r'관리자|조사기관|환경청장|시·도지사|수자원|홍수통제|모니터링|주\s*[12]회',quote):continue
                label=' / '.join(x for x,p in [('조사기관',r'조사기관|모니터링'),('수면관리자',r'수면관리자'),('취·정수장',r'취.?정수장|정수\s*처리'),('발령기관',r'환경청장|시·도지사|발령권자'),('방류 담당',r'수자원|홍수통제')] if re.search(p,quote)) or '기관 역할'
            stage=d.get('section_stage');segment=d.get('section_segment');scope=[]
            if segment in ('water_intake','recreation','observation'):scope.append({'water_intake':'상수원','recreation':'친수활동','observation':'관찰지점'}[segment])
            if stage and stage not in ('all','criteria'):scope.append(stage)
            normalized=re.sub(r'\s+',' ',quote).strip();key=(tuple(scope),normalized)
            if key in seen:continue
            seen.add(key);selected.append(((' · '.join(scope)+' / ' if scope else '')+label,normalized,d['id']))
    if selected:
        lines.append('[질문에 대한 관리 근거 요약]\n'+'\n'.join(f"- {label}: {quote} [{id}]" for label,quote,id in selected[:12]))
        if len(selected)>12:lines.append('요약에는 일부를 표시했습니다. 아래 원문 근거에 전체 조건과 기관별 조치가 있습니다.')
    return lines
