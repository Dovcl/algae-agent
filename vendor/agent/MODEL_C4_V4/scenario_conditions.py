"""Describe conditions from the executed scenario artifact, never from a new claim."""
import math
import config
from request_types import VARIABLES


def describe_change(change):
    var=change['variable'];value=change['value'];op=change['operation']
    name=f'{var}({VARIABLES[var][0]})'
    if value is None or op is None:return name+' 변경 방식 확인 필요'
    if op=='mul':
        percent=(value-1)*100
        return f"{name} {abs(percent):g}% {'감소' if percent<0 else '증가'} (각 입력값 × {value:g})"
    unit=change.get('unit') or '(단위 미확인)'
    if op=='add':return f"{name} {abs(value):g} {unit} {'감소' if value<0 else '증가'}"
    return f'{name} {value:g} {unit}로 설정'


def applied_conditions(forecast):
    lines=[f"[적용 조건]\n실제 적용 조건 [{forecast.get('id','F2')}]",
           f"- 지점: {config.SITE_META[forecast['site']]['name']} · 기준일: {forecast['asof']} · 예측 대상일: {forecast['target_date']}"]
    changes=forecast.get('applied_changes') or forecast.get('scenario',[])
    for c in changes:
        lines.append('- '+describe_change(c))
        lines.append('  변경 열 범위: '+{'site':'지점 코드와 정확히 일치하는 열','upstream':'UP으로 명시된 상류 열','all_matching':'해당 변수의 모든 관련 입력 열'}.get(c['column_scope'],'미확인'))
        dates=c.get('dates') or ([x['date'] for x in forecast.get('encoder_weeks',[])] if c['period']=='historical_window' else [forecast['target_date']])
        period='최근 2주 입력 전체' if c['period']=='historical_window' else '예측 대상 주 예보 입력'
        lines.append(f"  적용 기간: {period}"+(' — '+', '.join(dates) if dates else ''))
        if c.get('columns'):lines.append('  적용 열: '+', '.join(c['columns']))
        for v in c.get('values',[]):
            lines.append(f"  {v['date']} {v['column']}: {v['before']:.8g} → {v['after']:.8g} {VARIABLES[c['variable']][1]}")
    lines.append('그 외 입력은 기준 예측과 동일하게 유지했습니다.')
    return '\n'.join(lines)


def review_conditions(record,claims):
    batch=(record or {}).get('evidence',{}).get('scenario_result')
    if batch:
        cases=[f for f in batch['forecasts'] if f.get('case_id')!='baseline']
        return '직전 조건별 실행 기록입니다. 조건 확인만 했으며 예측을 다시 실행하지 않았습니다.\n\n'+'\n\n'.join(f"{f['case_id']}\n"+applied_conditions(f) for f in cases)
    forecast=(record or {}).get('evidence',{}).get('scenario_forecast')
    if not forecast:return '직전 실행에서 완료된 조건 변경 예측이 없어 실제 적용 조건을 확인할 수 없습니다.'
    actual=forecast.get('scenario',[])
    same=all(any(c['variable']==a['variable'] and c['operation']==a['operation'] and c['unit']==a['unit']
                 and c['value'] is not None and a['value'] is not None and math.isclose(c['value'],a['value'],rel_tol=1e-9,abs_tol=1e-12)
                 and (c['period']=='unknown' or c['period']==a['period']) for a in actual) for c in claims)
    prefix=('네, 말씀하신 변경값과 직전 실행 기록이 일치합니다.' if same else
            '아닙니다. 말씀하신 변경값과 직전 실행 기록이 다릅니다. 아래의 실제 적용 조건을 확인해 주세요.') if claims else '직전 조건 변경 예측의 실행 기록입니다.'
    return prefix+'\n\n'+applied_conditions(forecast)+'\n\n조건 확인만 했으며 예측을 다시 실행하지 않았습니다.'
