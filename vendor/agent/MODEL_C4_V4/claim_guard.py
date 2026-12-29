"""Conservative checks for source-bound quantities and unknown official status."""
import re
from decimal import Decimal

def quantity_pairs(text):
    number=r'[-+−]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?'
    unit=r'(?:cells|세포)\s*/\s*(?:mL|L)|mg\s*/\s*(?:L|m3)|%|℃|°\s*C|mm|m³/s|m(?![A-Za-z])'
    def value(x):return Decimal(x.replace(',','').replace('−','-'))
    def canonical(x):return re.sub(r'\s+','',x).replace('세포','cells').replace('℃','°C')
    pairs={(value(m[1]),canonical(m[2])) for m in re.finditer('('+number+r')\s*('+unit+')',text)}
    # One unit following a list or range applies to its literal values, not to
    # unrelated temporal counts or other quantities earlier in the sentence.
    chain='('+number+r'(?:\s*(?:→|~|–|,|와|및|and)\s*'+number+r')+)\s*('+unit+')'
    for m in re.finditer(chain,text):
        pairs.update((value(n),canonical(m[2])) for n in re.findall(number,m[1]))
    return pairs

def unsupported_issuance(text):
    # Conditions and an explicit statement of unknown status are permitted.
    for sentence in re.split(r'(?<=[.!?])\s+',text):
        if not re.search(r'발령|해제',sentence):continue
        if re.search(r'여부.*(?:확인|알 수|불명)|이력.*(?:확인|검증)|단정할 수 없|판단할 수 없|확인되지 않',sentence):continue
        if re.search(r'(?:발령|해제)(?:이|가|은|는)?\s*(?:이루어지|진행되)|미발령|미해제',sentence):
            if not re.search(r'경우|다면|되면|조건부|가정|질문.*제시',sentence):return True
        if re.search(r'발령(?:되|했|하였|된|되지|하지)|해제(?:되|했|된)',sentence):
            if re.search(r'되면|된다면|했을 때|된 경우|된다는 가정|되지 않았다면|하지 않았다면|조건부',sentence):continue
            if re.search(r'현재|이미|아직|실제|되지 않았|하지 않았|되지 않|되지 않은|되어 있|되었습니다|됐습니다|되었으나|되지 않았지만|발령된 상태|해제된 상태',sentence):return True
    return False


def normalize_verified_approximations(text, supporting):
    """Accept explicitly approximate ratios/percentages at >=2 decimal places.

    This is decimal rounding of a cited result, never a tolerance for wrong
    measurements, a new calculation, or an implicit change in units.
    """
    from decimal import ROUND_HALF_UP
    number=r'[-+−]?\d+(?:,\d{3})*(?:\.\d+)?'
    refs=[(Decimal(m[1].replace(',','').replace('−','-')),m[2])
          for m in re.finditer('('+number+r')\s*(배|%)',supporting)]
    def replace(m):
        value=Decimal(m[2]);precision=Decimal('1').scaleb(value.as_tuple().exponent)
        for original,unit in refs:
            if unit==m[3] and original.quantize(precision,rounding=ROUND_HALF_UP)==value:
                return m[1]+str(original)+m[3]
        return m[0]
    return re.sub(r'(약\s*|대략\s*)([-+]?\d+\.\d{2,})\s*(배|%)',replace,text)


def complete_dates(text,allowed):
    # Expand only a unique month/day in the cited evidence, never invent a year.
    def resolve(m):
        if m[1]:return m[0]
        suffix=f'-{int(m[2]):02d}-{int(m[3]):02d}'
        dates=[d for d in allowed if len(d)==10 and d.endswith(suffix)]
        return dates[0] if len(dates)==1 else m[0]
    return re.sub(r'(?<!\d)(?:(\d{4})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일',resolve,text)


def role_errors(text,refs,context):
    from grounded_response import DATE
    from measurement_contract import site_spans
    from grounding_contract import ancestors
    parents=set(ancestors(refs,context.get('source_parents',{})))
    tools=context.get('tool_results',{})
    forecasts=[f for f in tools.get('forecasts',[]) if f['source_id'] in parents]
    changes=[c for c in tools.get('comparisons',[]) if c['source_id'] in refs]
    errors=[]
    def num(value):return Decimal(str(value).replace(',','').replace('−','-'))
    for sentence in re.split(r'(?<=[.!?])\s+|\n',text):
        local=[f for f in forecasts if '['+f['source_id']+']' in sentence] or forecasts
        if local:
            for m in DATE.finditer(sentence):
                y,mo,d=map(int,m.groups());day=f'{y:04d}-{mo:02d}-{d:02d}'
                label=re.search(r'(기준일|대상일|예측일|목표일)(?:은|는|이|인|:)?\s*$',sentence[:m.start()])
                label=label or re.match(r'\s*(기준|대상일|예측일)',sentence[m.end():])
                if label:
                    field='asof' if '기준' in label[1] else 'target_date'
                    if day not in {f[field] for f in local}:errors.append('DATE_ROLE_MISMATCH')
            if re.search('예측|전망',sentence) and all(f.get('site') for f in local):
                allowed={f['site'] for f in local}
                for f in local:
                    for change in f.get('applied_changes',[]):
                        allowed.update(c.rsplit('_',1)[-1] for c in change.get('columns',[]))
                if any(s not in allowed for a,b,s in site_spans(sentence)) and not re.search('상류|배경|관측',sentence):
                    errors.append('FORECAST_SITE_MISMATCH')
        if len(tools.get('comparisons',[]))==1 and (changes or len(local)>1):
            comparison=tools['comparisons'][0]
            if num(comparison['delta'])!=0 and re.search(r'변(?:화|동)(?:가|이)?\s*없|(?:예측값|예측치)[^.]{0,18}(?:동일|같습니다)',sentence):
                errors.append('NONZERO_DELTA_AS_ZERO')
        pattern=r'((?:(?:기준|기본|기존|변경 후|변경 전)\s*)?예측(?:값|치)|변화량|증감량|차이)(?:은|는|이|가|:)?\s*(?:약\s*)?([-+−]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:cells|세포)\s*/\s*mL'
        for m in re.finditer(pattern,sentence):
            if not re.search(r'\d',m[2]):continue
            n=num(m[2])
            if '예측' in m[1]:
                selected=local
                if m[1].startswith(('기본','기준','기존','변경 전')):selected=[f for f in local if f.get('role')=='baseline']
                if m[1].startswith('변경 후'):selected=[f for f in local if f.get('role')=='scenario']
                values={num(f['prediction']) for f in selected if f.get('prediction') is not None}
                if values and n not in values:errors.append('PREDICTION_ROLE_MISMATCH')
            elif changes and not any(n==num(c['delta']) or
                    (n==abs(num(c['delta'])) and re.search('감소|줄|낮|하락',sentence[m.end():m.end()+16])) for c in changes):
                errors.append('DELTA_ROLE_MISMATCH')
        if re.search(r'조사기관|물환경연구소',sentence) and '정수장' not in sentence and re.search('정수(?:를|의|에서| 시료)',sentence):
            if any('원수의 남조류 독소' in d['text'] for d in context.get('documents',[])):errors.append('SAMPLE_ROLE_MISMATCH')
        if '정수장' in sentence and '조사기관' not in sentence and re.search('원수(?:를|의|에서| 시료)',sentence):
            if any('정수의 독소' in d['text'] for d in context.get('documents',[])):errors.append('SAMPLE_ROLE_MISMATCH')
    return errors
