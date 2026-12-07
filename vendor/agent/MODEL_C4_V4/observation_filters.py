"""Grounded value predicates, separate from dates and sample aggregation."""
import math,re
from request_types import VARIABLES,issue
from quantity_parsing import canonical_unit,normalize

NUMBER=r'-?\d[\d,]*(?:\.\d+)?'
UNIT=r'(?:cells\s*/\s*[mM]?[lL]|세포\s*/\s*m[lL]|mg\s*/\s*[lL]|[uµμ]g\s*/\s*[lL]|℃|°C|도|mm|m³/s|m3/s|m)'
COMPARISON=r'이상|이하|미만|초과|넘지\s*않|넘는|넘은|넘을|넘|못\s*미치'

def attach(q,text,request):
    if re.search(r'조건\s*(?:없이|제거)|필터\s*(?:없이|제거)|전체\s*값',text):q.pop('value_filter',None)
    matches=list(re.finditer(rf'({NUMBER})\s*({UNIT})?\s*(?:을|를|보다)?\s*({COMPARISON})',text,re.I))
    if not matches:return
    if len(q['variables'])!=1:
        issue(request,'AMBIGUOUS_FILTER_VARIABLE','/observation_query/value_filter','농도 조건을 적용할 변수 하나를 지정해 주세요. 여러 변수의 조건을 임의로 결합하지 않았습니다.');return
    variable=q['variables'][0];unit=VARIABLES[variable][1];tests=[]
    for m in matches:
        input_unit=canonical_unit(m[2]) if m[2] else unit
        if m[2] and m[2].lower() in ('℃','°c','도'):input_unit='°C'
        if m[2] and m[2].startswith('세포'):input_unit='cells/mL'
        value,outunit=normalize(float(m[1].replace(',','')),input_unit,variable)
        if outunit!=unit or not math.isfinite(value):
            issue(request,'INVALID_FILTER_UNIT','/observation_query/value_filter','조회 변수와 수치 조건의 단위를 확인해 주세요.');return
        op='le' if m[3].startswith('넘지') else 'lt' if m[3].startswith('못') else {'이상':'ge','이하':'le','미만':'lt','초과':'gt'}.get(m[3],'gt')
        tests.append({'operator':op,'value':value,'quote':m[0]})
    logic='any' if re.search(r'또는|혹은|이거나',text) else 'all'
    if logic=='any' and re.search(r'동시에|이면서|그리고',text):
        issue(request,'AMBIGUOUS_FILTER_LOGIC','/observation_query/value_filter','AND와 OR 조건이 섞여 있습니다. 조건을 나누어 알려주세요.');return
    if len(tests)>4:
        issue(request,'FILTER_TOO_LARGE','/observation_query/value_filter','한 변수에 최대 4개의 비교 조건을 적용합니다.');return
    q['value_filter']={'variable':variable,'unit':unit,'logic':logic,'tests':tests}

def matches(row,predicate):
    if row['status']!='ok' or row['variable']!=predicate['variable']:return False
    value=row['value'];values=[]
    for t in predicate['tests']:
        n=t['value'];values.append({'ge':value>=n,'gt':value>n,'le':value<=n,'lt':value<n}[t['operator']])
    return any(values) if predicate['logic']=='any' else all(values)

def selection(result):
    p=result['query'].get('value_filter')
    if not p:return None
    rows=result['rows'];valid=[r for r in rows if r['status']=='ok'];ids=[r['id'] for r in valid if matches(r,p)]
    return {'selected_ids':ids,'evaluated':len(valid),'matched':len(ids),'excluded':len(valid)-len(ids),'unknown':len(rows)-len(valid)}

def selected_rows(result,include_empty=False):
    s=result.get('selection')
    if s is None:return result['rows']
    ids=set(s['selected_ids']);return [r for r in result['rows'] if r['id'] in ids or include_empty and r['status']!='ok']

def describe(result):
    p=result['query'].get('value_filter');s=result.get('selection')
    if not p or s is None:return ''
    from answer_generation import quantity
    labels={'ge':'이상','gt':'초과','le':'이하','lt':'미만'}
    condition=(' 또는 ' if p['logic']=='any' else ' 그리고 ').join(quantity(t['value'],None)+' '+p['unit']+' '+labels[t['operator']] for t in p['tests'])
    return f"수치 조건: {VARIABLES[p['variable']][0]} {condition}. 유효 관측 {s['evaluated']}건 중 조건 충족 {s['matched']}건, 조건 밖 {s['excluded']}건, 결측 등 판단 불가 {s['unknown']}건입니다."
