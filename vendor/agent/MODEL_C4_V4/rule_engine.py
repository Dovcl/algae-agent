"""Document-backed numerical comparison, separate from official alert decisions.

The bundled manual's effective period and CSV measurement continuity are not
verified. Thus this registry may explain its numerical bands but never certify
an official issuance decision. No LLM-generated rule is executable.
"""
import json
import config
from resource_registry import version

REGISTRY=config.MODEL_DIR/'specs/runtime_rule_registry.json'

def evaluate(request,value,documents):
    result={'id':'R1','kind':'rule','threshold_result':'unknown','determination':'indeterminate',
            'actual_alert_issued':'unknown','band':None,'reason':None,'source_ids':[],
            'missing_conditions':['규정 유효기간 확인','공식 측정 절차·연속 관측 이력 확인','발령기관의 실제 판단 확인']}
    if (request.get('service_scope') or {}).get('category')=='concept':
        return dict(result,determination='not_applicable',threshold_result='not_applicable',reason=None,missing_conditions=[])
    site=request['site']
    if request['management'].get('segment')=='recreation':
        return dict(result,determination='not_applicable',threshold_result='not_applicable',reason='친수활동 구간 질문에는 상수원 수치 구간을 적용하지 않습니다. 등록 문서의 친수활동 구간 설명만 제공합니다.')
    if site and config.SITE_META[site]['kind']!=config.ALERT_SITE:
        return dict(result,determination='not_applicable',threshold_result='not_applicable',reason='해당 지점은 조류관찰지점으로 등록되어 있어 상수원 경보 발령 기준을 그대로 적용하지 않습니다.')
    if not site and request['management'].get('segment')!='water_intake':
        return dict(result,reason='지점의 적용 구간이 확인되지 않았습니다. 상수원 수치 구간을 자동 적용하지 않고 일반 문서 설명만 제공합니다.')
    if not documents:return dict(result,reason='해당 기준일에 사용할 관리문서가 없습니다.')
    if not value:return dict(result,reason='구체적인 농도와 출처가 없어 일반 문서 안내만 제공합니다.')
    if value.get('variable')!='Cyanocell' or value.get('unit')!='cells/mL':return dict(result,reason='이 규칙은 유해남조류 세포수(cells/mL)에만 해당합니다.')
    registry=json.loads(REGISTRY.read_text())
    doc=config.PARSED_DOCS_DIR/registry['document']
    if version(doc)!=registry['document_sha256']:return dict(result,reason='규칙 근거 문서의 버전이 달라 비교를 중지했습니다.')
    # Include the exact checked passage in the packet even when retrieval ranked another section first.
    proof=next((d for d in documents if d['doc']==registry['document']),None)
    if not proof:return dict(result,reason='규칙의 원문 근거를 확보하지 못했습니다.')
    result['rule_id']=registry['rule_id'];result['rule_version']=registry['version']
    result['reference']={'doc':registry['document'],'page':registry['page'],'text':registry['text'],'version':registry['document_sha256']}
    n=value.get('value')
    if n is None:n=value.get('q_cells',{}).get('q0.5')
    if n is None:return dict(result,reason='비교할 유효한 수치가 없습니다.')
    band=next(b['name'] for b in registry['bands'] if n>=b['lower'] and (b['upper'] is None or n<b['upper']))
    result.update(threshold_result='met' if n>=1000 else 'not_met',band=band,determination='conditional',
                  source_ids=[value['id']],reason='매뉴얼에 기재된 수치 구간과의 조건부 비교입니다. 실제 발령 여부는 판단할 수 없습니다.')
    supplied=request.get('supplied_values',[])
    if supplied and all(v['variable']=='Cyanocell' and v['unit']=='cells/mL' for v in supplied):
        vals=[v['value'] for v in supplied];count=request['management'].get('reported_consecutive_count')
        pair=vals[-2:] if len(vals)>=2 else vals*2 if count and count>=2 else vals
        bands=[next(b['name'] for b in registry['bands'] if v>=b['lower'] and (b['upper'] is None or v<b['upper'])) for v in pair]
        result['reported_sequence']={'values':vals,'consecutive_count':count,'last_bands':bands,'same_band_pair':bool(count and count>=2 and len(bands)==2 and len(set(bands))==1),'current_stage':request['management'].get('current_stage')}
    return result

def sequence_explanation(rule):
    s=rule.get('reported_sequence')
    if not s:return []
    from answer_generation import quantity
    values=' → '.join(quantity(v,None) for v in s['values'])
    prefix=f"제시한 관측값({values} cells/mL)에 대한 조건부 판단: "
    if not s['same_band_pair']:
        conclusion='같은 단계의 연속 2회 조건이 확인되지 않았습니다. 마지막 값 하나의 수치 구간만으로 새 경보 발령·상향·하향·해제를 확정할 수 없습니다.'
    else:
        band=s['last_bands'][-1]
        if band=='관심 기준 미만' and s.get('current_stage')=='없음':
            conclusion='현재 발령된 경보가 없다는 조건이므로 해제할 경보가 없고 제시한 두 값은 모두 관심 기준 미만입니다.'
        elif band=='관심 기준 미만':conclusion='제시한 연속 2회의 값은 모두 해제 수치 조건에 해당합니다. 현재 발령 상태와 공식 측정 조건을 확인한 뒤 해제를 검토할 수 있습니다.'
        else:
            order={'관심':1,'경계':2,'조류대발생':3};old=s.get('current_stage')
            direction='신규 발령' if old=='없음' else '하향' if old and order.get(old,0)>order[band] else '상향' if old and order.get(old,0)<order[band] else '발령 또는 유지'
            conclusion=f"제시한 연속 2회의 값은 모두 ‘{band}’ 수치 구간에 해당하므로, 공식 측정 조건이 충족된다는 가정에서 해당 단계의 {direction}을 검토할 수 있습니다."
    return [(prefix+conclusion+' 실제 발령 이력을 확인하거나 발령을 결정한 답변은 아닙니다. [R1]').replace('[R1]',f"[{rule['id']}]")]

def compare_forecasts(base,changed):
    from data_services import compare_forecasts as compare
    return compare(base,changed)
