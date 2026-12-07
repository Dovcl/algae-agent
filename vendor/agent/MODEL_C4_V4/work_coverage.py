"""Completion checks are separate from tool success and never approved by the LLM."""
LABELS={'forecast':'예측','observed_comparison':'관측 대비 증감','rank_median':'예측 지점 비교','rank_change':'예측 증가량 순위','compare_sites':'지점 예측 비교','uncertainty':'예측 해석','scenario_conditions':'조건 적용','scenario_pair':'기본·변경 예측 비교','integrated_report_3':'현재 상태·전망 기반 검토과제3가지','missing_forecast':'예측 부재 상황 설명'}

LABELS['context_observations']='배경 지점·수질 관측'
LABELS.update(case_argmin='조건별 예측 최솟값',case_argmax='조건별 예측 최댓값',delta_difference='지점별 변화량 차이',prediction_difference='조건별 예측값 차이',threshold='예측 기준값 비교',ratio_observation='관측 대비 예측 배수',compare_dates='기준일별 예측 비교')

def calculate(request,evidence):
    rows=[]
    for op in (request.get('work_plan') or {}).get('operations',[]):
        ok=False
        if op=='forecast':ok=bool(evidence.get('forecasts') or evidence.get('forecast'))
        elif op in ('threshold','ratio_observation','compare_dates'):
            items=[c for c in evidence.get('result_operations',[]) if c['operation']==op]
            q=request.get('forecast_query') or {};n=len(q.get('sites',[]))*len(q.get('asof_dates',[]))
            expected=n*len(q.get('thresholds',[])) if op=='threshold' else n if op=='ratio_observation' else len(q.get('sites',[]))*len(q.get('asof_dates',[]))*(len(q.get('asof_dates',[]))-1)//2
            ok=bool(expected) and len(items)==expected
        elif op=='observed_comparison':
            q=request.get('forecast_query') or {};expected=len(q.get('sites',[]))*len(q.get('asof_dates',[]))
            ok=bool(expected) and len(evidence.get('forecast_calculations',[]))==expected
        elif op=='context_observations':
            from forecast_context import required
            wanted=required(request['forecast_query'])
            ok=bool(wanted) and all(any(o.get('site')==s and o.get('variable')==v and o.get('date')==d and o.get('status')=='ok' for o in evidence.get('observations',[])) for s,v,d in wanted)
        elif op in ('rank_median','rank_change','compare_sites'):
            items=[c for c in evidence.get('forecast_analysis',[]) if c['operation']==op]
            ok=bool(items) and len(items)==len((request.get('forecast_query') or {}).get('asof_dates',[])) and all(c['evaluated_count']==c['registered_sites'] for c in items)
        elif op=='uncertainty':ok=bool(evidence.get('forecasts'))
        elif op=='scenario_conditions':
            if evidence.get('scenario_result'):
                batch=evidence['scenario_result'];wanted=request['scenario_query'];ok=True
                for site in wanted['sites']:
                    for case in wanted['cases']:
                        f=next((f for f in batch['forecasts'] if f['site']==site and f['case_id']==case['id']),None)
                        ok=ok and bool(f) and all(any(all(a.get(k)==c.get(k) for k in ('variable','operation','value','period','column_scope')) for a in f.get('applied_changes',[])) for c in case['changes'])
                rows.append({'operation':op,'status':'supported' if ok else 'unavailable'});continue
            applied=(evidence.get('scenario_forecast') or {}).get('applied_changes',[])
            wanted=request['scenario_changes'];ok=bool(wanted) and all(any(all(c.get(k)==x.get(k) for k in ('variable','operation','value','period','column_scope')) for c in applied) for x in wanted)
        elif op=='scenario_pair':ok=bool(evidence.get('comparison')) or bool(evidence.get('scenario_result') and evidence['scenario_result']['result_status']=='complete')
        elif op=='integrated_report_3':ok=bool(evidence.get('observations') and evidence.get('forecasts') and evidence.get('forecast_calculations'))
        elif op=='missing_forecast':ok=True
        elif op in ('case_argmin','case_argmax','delta_difference','prediction_difference'):
            items=[c for c in (evidence.get('scenario_result') or {}).get('derived_calculations',[]) if c['operation']==op]
            ok=bool(items) and all(c.get('status')=='ok' for c in items)
        elif op.startswith('document_'):
            topic=op.removeprefix('document_')
            ok=any(topic in d.get('section_topics',[]) and not d.get('section_review_incomplete') for d in evidence.get('documents',[]))
            if topic=='general':ok=bool(evidence.get('documents'))
            if request['management'].get('site_contexts'):
                ok=ok and all(any(c['site'] in d.get('applies_to_sites',[]) and (topic=='general' or topic in d.get('section_topics',[])) and not d.get('section_review_incomplete') for d in evidence.get('documents',[])) for c in request['management']['site_contexts'])
        rows.append({'operation':op,'status':'supported' if ok else 'unavailable'})
    return rows

def missing_text(coverage):
    labels=[LABELS.get(x['operation'],{'document_versions':'규정 버전·효력 확인','document_actions':'관리 조치','document_criteria':'발령 기준','document_roles':'기관별 역할','document_sampling':'채수·분석 절차','document_frequency':'측정 주기·항목','document_release':'하향·해제 조건','document_flow':'방류 담당·고려사항','document_toxin':'독소 관련 판단','document_stage_compare':'단계별 조치 비교'}.get(x['operation'],x['operation'])) for x in coverage if x['status']!='supported']
    return '[답변하지 못한 부분]\n'+', '.join(labels)+' — 필요한 자료나 실행 근거가 없어 완료한 것으로 처리하지 않았습니다.' if labels else None
