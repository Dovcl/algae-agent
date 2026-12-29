"""Per-site/date forecasts with independent failures, exact provenance and bounded batches."""
from copy import deepcopy
import re
import time
import config
from forecast_understanding import validate_query
from observation_catalog import site_name
import data_services as ds
from request_types import context_text


def run_query(request,deadline_seconds=300):
    q=request['forecast_query'];errors=validate_query(q)
    if errors:raise ds.ServiceError(*errors[0])
    start=time.monotonic();forecasts=[];failures=[];observations=[];calculations=[]
    from forecast_context import read as read_context
    observations,context_failures=read_context(request)
    for site in q['sites']:
        for asof in q['asof_dates']:
            try:
                if time.monotonic()-start>deadline_seconds:raise ds.ServiceError('DEADLINE_EXCEEDED','요청 처리 시간 한도를 초과했습니다.')
                if site not in config.SITE_META:raise ds.ServiceError('MODEL_UNAVAILABLE','이 지점은 관측 자료만 등록되어 있고 TFT 모델이 없습니다.')
                r=deepcopy(request);r.update(site=site);r['time'].update(asof=asof)
                pre=ds.forecast_preflight(r);prepared=ds.prepare_forecast(r,pre);forecast=ds.predict(prepared)
                forecast['id']=f'F{len(forecasts)+1}';forecasts.append(forecast)
                if q.get('compare_observation'):
                    from request_types import new_request
                    from observation_understanding import blank_query
                    from observation_service import run_query as read_observation
                    from forecast_context import comparison_day
                    day=comparison_day(q,asof,forecast['target_date'])
                    obs_request=new_request(request['original_text']);query=blank_query();query.update(sites=[site],variables=['Cyanocell'],mode='exact',dates=[day]);obs_request['observation_query']=query
                    actual=read_observation(obs_request)
                    if len(actual['rows'])!=1 or actual['rows'][0]['status']!='ok':raise ds.ServiceError('COMPARISON_OBSERVATION_UNAVAILABLE',f'예측은 산출했지만 {day}의 원본 관측값이 없어 증감량을 계산하지 않았습니다.')
                    o=actual['rows'][0];o['id']=f'O{len(observations)+1}';observations.append(o)
                    before=o['value'];after=forecast['q_cells']['q0.5'];delta=after-before
                    calculations.append({'id':f'C{len(calculations)+1}','kind':'forecast_calculation','operation':'forecast_vs_observation','site':site,'asof':asof,'target_date':forecast['target_date'],'observation_date':day,'before':before,'after':after,'delta':delta,'percent':100*delta/before if before else None,'source_ids':[o['id'],forecast['id']]})
            except Exception as exc:
                from datetime import date,timedelta
                failed=dict(site=site,asof=asof,code=getattr(exc,'code','FORECAST_ERROR'),message=str(exc))
                if failed['code'] in ('FORECAST_RANGE','FORECAST_INPUT_MISSING'):
                    df,_=ds.forecast_frame(site);target=(date.fromisoformat(asof)+timedelta(days=7)).isoformat()
                    path,_=ds.site_paths(site)
                    failed.update(target_date=target,row_present=target in df.index,end=str(df.index[-1].date()),
                                  source=str(path),version=ds.version(path),columns=[c for c in df if c.startswith('Forecast_')])
                failures.append(failed)
    status='complete' if forecasts and not failures else 'partial' if forecasts else 'unavailable'
    result={'kind':'forecast_result','status':'ok','result_status':status,'forecasts':forecasts,'failures':failures,'query':q,
            'observations':observations,'context_failures':context_failures,'calculations':calculations,'show_stage':bool(re.search(r'단계|Stage',context_text(request),re.I))}
    from forecast_analysis import calculate
    result['analysis']=calculate(result)
    from result_operations import calculate as calculate_operations
    result['result_operations']=calculate_operations(result)
    return result


def render(result):
    from answer_generation import fmt
    q=result['query']
    from forecast_analysis import render as render_analysis
    lines,sources=render_analysis(result)
    from result_operations import render as render_operations
    extra,refs=render_operations(result.get('result_operations',[]));lines.extend(extra);sources.extend(refs)
    from forecast_context import render as render_context
    lines.extend(render_context(result))
    for c in result.get('calculations',[]):
        delta=c['delta'];direction='증가' if delta>0 else '감소' if delta<0 else '변화 없음';ratio=f" ({fmt(abs(c['percent']),2)}%)" if c['percent'] is not None else ' (기준값이 0이어서 변화율은 계산하지 않음)'
        lines.append(f"{site_name(c['site'])}의 {c.get('observation_date',c['asof'])} 관측값 {fmt(c['before'])} → {c['target_date']} 예측값 {fmt(c['after'])} cells/mL로, {fmt(abs(delta))} cells/mL {direction}{ratio}입니다. 관측값과 예측값의 비교이며 실제 미래 변화를 확인한 값은 아닙니다. [{c['id']}]")
        sources.append((c['id'],'원본 관측 대비 예측값 계산',str(c['delta'])))
    for o in result.get('observations',[]):sources.append((o['id'],f"원본 관측 CSV · {o['site']} · {o['date']} · {o['column']}",str(o['value'])))
    lines.append('[예측 결과]')
    lines.append('예측 조건: '+', '.join(site_name(s) for s in q['sites'])+' · 기준일 '+', '.join(q['asof_dates'])+' · 7일 뒤 유해남조류 세포수')
    for f in result['forecasts']:
        rows=f['encoder_weeks'];known=f.get('known_future_inputs',{})
        lines.append(f"{site_name(f['site'])} [{f['id']}]\n- 입력 관측일: {', '.join(x['date'] for x in rows)}\n- 기준일: {f['asof']} → 예측 대상일: {f['target_date']}\n- 예측값: **{fmt(f['q_cells']['q0.5'])} cells/mL**")
        if known:lines.append('- 대상 주 예보 입력: '+', '.join(f'{k}={v:g}' for k,v in known.items()))
        if result.get('show_stage') and f.get('stage') is not None:lines.append(f"- 모델 위험 Stage: {f['stage']} (공식 조류경보 발령 단계가 아닙니다.)")
        if f.get('column_aliases'):lines.append('- 등록된 동일 지점 열 이름 보정: '+', '.join(f'{a} → {b}' for a,b in f['column_aliases'].items()))
        imputed=f.get('imputed_input_cells',[])
        if imputed:lines.append(f'- 입력 결측 보완: {len(imputed)}개 셀. 보완 위치와 값은 근거 패킷에 기록했습니다.')
        if f.get('input_out_of_range'):lines.append('- 학습 정규화 범위 밖 입력: '+', '.join(f['input_out_of_range']))
        if any(f.get('postprocessing',{}).values()):
            labels={'negative_log_clipped':'음수 로그 출력의 0 보정','quantiles_sorted':'모델 출력 순서 보정','upper_log_clipped':'변환 상한 적용'}
            lines.append('- 기존 평가 방식의 출력 보정: '+', '.join(labels[k] for k,v in f['postprocessing'].items() if v))
        if f.get('history_policy')=='training_replay':lines.append(('**학습 기간 내 재현 실험**입니다.' if f.get('training_period_included') else '재현 실험 모드입니다.')+' 독립적인 과거 예측·성능 평가로 사용하지 않습니다.')
        lines.append('- 자료 버전: '+f['data_version'][:12]+' · 모델 버전: '+f['model_version'][:12]+' · 전처리: '+f.get('preprocessing_version','legacy-v2'))
        sources.append((f['id'],f"TFT · {f['site']} · {f['target_date']} · {f['model_file']}",str(f['q_cells']['q0.5'])))
    for fail in result['failures']:
        lines.append(f"처리하지 못한 예측: {site_name(fail['site'])} · {fail['asof']} [{fail['code']}]\n{fail['message']}")
    if result['forecasts']:lines.append('예측 수치는 표시할 때 정수로 반올림했습니다. 모델 성능의 기존 보고값 재현은 확인되지 않았습니다. 연구용 잠정 예측입니다. 예보 발행시각도 자료에서 확인되지 않았습니다.')
    return lines,sources
