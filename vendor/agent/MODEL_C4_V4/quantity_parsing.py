"""Ground numerical tokens in text, bind the complete unit, normalize once."""
import math
import re

NUMBER=r'[-+]?(?:\d{1,3}(?:,\d{3})+|\d+|\.\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?'
UNIT=r'cells\s*/\s*(?:m[lL]|[lL])|세포\s*/\s*(?:m[lL]|[lL])|mg\s*/\s*m[³3]|[µμu]g\s*/\s*[lL]|mg\s*/\s*[lL]|m[³3]\s*/\s*s|°\s*C|℃|도|mm|m(?![A-Za-z])|%|％|퍼센트|배'
TOKEN=re.compile(rf'(?<![\d.A-Za-z_])({NUMBER})\s*([만천억])?\s*({UNIT})?',re.I)

def numbers(text):
    rows=[]
    for m in TOKEN.finditer(text):
        # Duration digits and unit exponents are not concentrations or deltas.
        tail=text[m.end():]
        if not m[3] and not re.match(r'\s*일\s*때',tail) and re.match(r'\s*(?:주|일|개월|년|회|번째|개)(?:\b|동안|간|입력|관측|후|뒤|전|모두|전체|$)',tail):continue
        try:value=float(m[1].replace(',',''))*({'만':10000,'천':1000,'억':100000000}.get(m[2],1))
        except ValueError:continue
        unit=canonical_unit(m[3])
        if not m[3]:
            unknown=re.match(r'([A-Za-zµμ][A-Za-z0-9/³^]*)',text[m.end():])
            if unknown:unit=unknown[1]
        rows.append((m,value,unit))
    return rows

def canonical_unit(text):
    if text is None:return None
    s=re.sub(r'\s+','',text).lower().replace('³','3')
    if s in ('%','％','퍼센트'):return 'percent'
    if s=='배':return 'ratio'
    if s in ('℃','°c','도'):return '°C'
    if s in ('cells/ml','세포/ml'):return 'cells/mL'
    if s in ('cells/l','세포/l'):return 'cells/L'
    if s in ('µg/l','μg/l','ug/l'):return 'µg/L'
    return {'mg/l':'mg/L','mg/m3':'mg/m³','m3/s':'m³/s','mm':'mm','m':'m'}.get(s)

def normalize(value,unit,variable):
    if unit=='cells/L':return value/1000,'cells/mL'
    if unit=='µg/L' and variable=='Chla':return value,'mg/m³'
    if unit=='µg/L' and variable in ('TP','TN'):return value/1000,'mg/L'
    return value,unit
