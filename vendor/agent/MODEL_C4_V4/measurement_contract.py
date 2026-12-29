"""Grounded, ordered measurements and explicit binding to named sites."""
from copy import deepcopy
import re
from quantity_parsing import numbers,normalize

COUNT=r'(\d+|한|두|세|네)\s*(?:회|번|차례)'
WORD_COUNT={'한':1,'두':2,'세':3,'네':4}
def count_info(text):
    matches=list(re.finditer(COUNT,text));count=None
    for m in matches:
        around=text[max(0,m.start()-12):m.end()+12]
        if re.search(r'연속|연달|최근|지난|한\s*(?:차례|번)|단\s*한',around):
            count=WORD_COUNT[m[1]] if m[1] in WORD_COUNT else int(m[1]);break
    if re.search(r'단회',text):count=1
    ordered=bool(re.search(r'연속|연달|차례로|순서대로|순으로|지난.*이번|이전.*이번',text) or count and count>1)
    rounds=list(dict.fromkeys(int(n) for n in re.findall(r'(\d+)\s*차(?!례)',text)))
    if len(rounds)>1 and rounds==list(range(1,len(rounds)+1)):ordered=True
    return count,ordered

def concentration_numbers(text):
    from question_understanding import DATE_RE
    masked=DATE_RE.sub(lambda m:' '*len(m[0]),text)
    masked=re.sub(COUNT,lambda m:' '*len(m[0]),masked)
    masked=re.sub(r'\d+\s*차(?!례)',lambda m:' '*len(m[0]),masked)
    return numbers(masked)

def site_spans(text):
    from observation_catalog import registry
    found=[]
    for site,m in registry().items():
        for alias in [site,*m['aliases']]:
            pat=r'(?<![A-Za-z])'+re.escape(alias)+r'(?![A-Za-z])' if alias==site else r'\s*'.join(map(re.escape,alias))
            found.extend((x.start(),x.end(),site) for x in re.finditer(pat,text,re.I))
    selected=[]
    for x in sorted(found,key=lambda x:-(x[1]-x[0])):
        if not any(x[0]<y[1] and y[0]<x[1] for y in selected):selected.append(x)
    return sorted(selected)

def values_from(quantities,text,target,common_unit=None):
    out=[]
    common_unit=common_unit or next((u for _,_,u in quantities if u),None)
    for _,raw,unit in quantities:
        unit=unit or common_unit
        variable='Cyanocell' if unit in ('cells/mL','cells/L') else target
        value,canonical=normalize(raw,unit,variable)
        out.append({'variable':variable,'value':value,'unit':canonical,'input_value':raw,'input_unit':unit,'date':None,'source':'user','raw_text':text})
    return out

def bind_sites(request,text,sites):
    """No implicit broadcasting of a value to other sites.

    Supports explicitly shared sequences, ordered 'respectively' values, and
    locally named values. Ambiguous assignments remain clarification requests.
    """
    from request_types import issue
    m=request['management']
    if len(sites)<2:
        m.pop('site_contexts',None);return
    count,ordered=count_info(text);q=concentration_numbers(text)
    # Only quantities explicitly compatible with the concentration context.
    target=request['target_variable'] or 'Cyanocell'
    common=next((unit for _,_,unit in q if unit),None) or next((v.get('input_unit') or v.get('unit') for v in request['supplied_values'] if v.get('input_unit') or v.get('unit')),None)
    contexts=[];spans=site_spans(text);local={}
    for i,(_,end,site) in enumerate(spans):
        segment=text[end:spans[i+1][0] if i+1<len(spans) else len(text)]
        vals=concentration_numbers(segment)
        if vals:local[site]=(segment,vals)
    shared=bool(re.search(r'모두|둘\s*다|두\s*지점\s*다|각\s*지점|동일한\s*(?:농도|값)|같은\s*(?:농도|값)',text))
    if len(q)==1 and '각각' in text:shared=True
    for pos,site in enumerate(sites):
        binding='unspecified';values=[];site_count=None;stage=None
        if all(s in local for s in sites):
            segment,qs=local[site];values=values_from(qs,segment,target,common);site_count,seq=count_info(segment)
            binding='site_specific'
            if len(values)>1 and not seq:issue(request,'AMBIGUOUS_SITE_SEQUENCE','/management/site_contexts','지점별 여러 측정값의 관측 순서와 연속 측정 여부를 알려주세요.')
            found=re.search(r'(관심|경계|조류\s*대발생)(?:\s*경보)?(?:가|이)?\s*발령',segment)
            stage=found[1].replace(' ','') if found else None
        elif shared:
            values=values_from(q,text,target,common);site_count=count;stage=m.get('current_stage');binding='shared_explicit'
        elif '각각' in text and len(q)==len(sites) and not (ordered and count and count>1):
            values=values_from([q[pos]],text,target,common);site_count=count;binding='respective'
        elif pos==0 and q and sites[0] in local and not re.search(r'각각|모두|각\s*지점',text):
            values=deepcopy(request['supplied_values']);site_count=count;stage=m.get('current_stage');binding='first_site_only'
        contexts.append({'site':site,'supplied_values':values,'reported_consecutive_count':site_count,'current_stage':stage,'binding':binding})
    unresolved=any(not x['supplied_values'] for x in contexts)
    if unresolved and (re.search(r'각각|모두|각\s*지점',text) or q and not any(x['binding']=='first_site_only' for x in contexts)):issue(request,'AMBIGUOUS_SITE_VALUES','/management/site_contexts','각 지점의 농도와 관측 순서를 연결해 알려주세요. 어느 지점의 값인지 임의로 배분하지 않았습니다.')
    if any(len(x['supplied_values'])>1 for x in contexts) and not ordered and not all(s in local for s in sites):
        issue(request,'AMBIGUOUS_SITE_SEQUENCE','/management/site_contexts','제시한 값이 연속 관측인지 서로 다른 조건인지 알려주세요.')
    if all(x['binding'] in ('site_specific','shared_explicit','respective') for x in contexts):
        removable={'MULTI_SITE_MANAGEMENT','CONFLICTING_VALUES'}
        request['issues']=[x for x in request['issues'] if x['code'] not in removable]
        request['clarification_questions']=[x['message'] for x in request['issues'] if x['blocking']][:3]
        if not request['issues']:request['status']='ready'
    m['site_contexts']=contexts;m['comparison_sites']=sites
    request['supplied_values']=deepcopy(contexts[0]['supplied_values'])
    m['concentration_source']='user' if request['supplied_values'] else 'none'

def child_request(request,context):
    child=deepcopy(request);child['site']=context['site'];child['supplied_values']=deepcopy(context['supplied_values'])
    m=child['management'];m.pop('site_contexts',None);m.pop('comparison_sites',None)
    import config
    # Site metadata, rather than another site's phrase, bounds document applicability.
    if context['site'] in config.SITE_META:
        m['segment']='water_intake' if config.SITE_META[context['site']]['kind']==config.ALERT_SITE else None
    if context['binding']=='site_specific':m['requested_stage']=context.get('current_stage')
    for key in ('reported_consecutive_count','current_stage'):
        m.pop(key,None)
        if context.get(key) is not None:m[key]=context[key]
    m['concentration_source']='user' if child['supplied_values'] else 'none'
    return child

def supplied_artifact(context,index):
    if not context['supplied_values']:return None
    value=deepcopy(context['supplied_values'][-1]);value.update(id=f'U{101+index}',kind='user',site=context['site'],status='ok')
    if len(context['supplied_values'])>1:value['sequence']=deepcopy(context['supplied_values'])
    return value
