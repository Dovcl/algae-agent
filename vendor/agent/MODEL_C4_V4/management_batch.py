"""Per-site conditional rule evaluation with immutable, explicitly bound values."""
from measurement_contract import child_request,supplied_artifact

def evaluate(request,documents):
    from rule_engine import evaluate as evaluate_one
    items=[]
    for index,context in enumerate(request['management']['site_contexts']):
        child=child_request(request,context);value=supplied_artifact(context,index)
        docs=[d for d in documents if not d.get('applies_to_sites') or context['site'] in d['applies_to_sites']]
        rule=evaluate_one(child,value,docs);rule['id']=f'R{101+index}'
        items.append({'site':context['site'],'binding':context['binding'],'value':value,'rule':rule,'document_ids':[d['id'] for d in docs]})
    return {'kind':'management_result','status':'ok','items':items,'actual_alert_issued':'unknown'}

def notes(result):
    from observation_catalog import site_name
    from site_classification import classify
    from answer_generation import quantity
    from rule_engine import sequence_explanation
    lines=[]
    for item in result['items']:
        site=item['site'];value=item['value'];rule=item['rule'];prefix=site_name(site)+' · '+classify(site)['label']
        if value:
            values=value.get('sequence') or [value]
            line=prefix+'의 사용자 제공 관측 상황: '+' → '.join(quantity(v['value'],v['variable']) for v in values)+' '+value['unit']+f". DB 실측 확인값이 아닙니다. [{value['id']}]"
            lines.append(line)
        else:lines.append(prefix+'입니다. 이 지점에 연결된 농도는 제공되지 않았습니다.')
        sequence=sequence_explanation(rule)
        if sequence:lines.extend(site_name(site)+': '+x for x in sequence)
        elif rule.get('reason'):lines.append(site_name(site)+': '+rule['reason']+f" [{rule['id']}]")
        if rule.get('determination')=='not_applicable':
            lines.append(site_name(site)+'에는 상수원 경보지점의 발령 기준을 일괄 적용하지 않습니다. 해당 조사·보고 절차와 적용 가능한 관리 근거를 확인합니다.'+f" [{rule['id']}]")
    lines.append('지점별 값과 적용 구간을 분리해 검토했습니다. 사용자 관측 상황에 대한 조건부 설명이며 실제 경보 발령 이력을 확인한 결과가 아닙니다.')
    return lines

def citations(result):
    out=[]
    for item in result['items']:
        if item['value']:out.append((item['value']['id'],'지점에 명시적으로 연결한 사용자 제공값',str(item['value']['value'])))
        out.append((item['rule']['id'],'지점별 조건부 규정 비교',str(item['rule'])))
    return out
