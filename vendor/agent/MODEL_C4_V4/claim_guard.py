"""Conservative checks for source-bound quantities and unknown official status."""
import re
from decimal import Decimal

def quantity_pairs(text):
    number=r'[-+−]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?'
    unit=r'(?:cells|세포)\s*/\s*(?:mL|L)|mg\s*/\s*(?:L|m3)|%'
    def value(x):return Decimal(x.replace(',','').replace('−','-'))
    def canonical(x):return re.sub(r'\s+','',x).replace('세포','cells')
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
