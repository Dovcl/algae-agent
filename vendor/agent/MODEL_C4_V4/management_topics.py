"""Curated source locations are retrieval metadata, never executable regulatory rules."""
import hashlib,json,re
import config
from data_services import ServiceError

def sections(request,index,manifest,refinement=""):
    from task_planning import document_topics
    if not request.get('work_plan'):return []
    from request_types import context_text
    text=context_text(request)+((' '+refinement) if refinement else '')
    topics=document_topics(text)
    # Version precedence/effectivity is deliberately not inferred from a newer publication.
    locations=json.loads((config.MODEL_DIR/'specs/management_topic_locations.json').read_text())
    wanted={}
    stage=request['management'].get('requested_stage');segment=request['management'].get('segment')
    if 'release' in topics:stage=None
    site=request['site'];sites=(request.get('forecast_query') or {}).get('sites',[])
    allowed_segments={segment} if segment else set()
    if not segment:
        kinds={config.SITE_META.get(s,{}).get('kind') for s in sites or ([site] if site else [])}
        allowed_segments={name for kind,name in [(config.ALERT_SITE,'water_intake'),(config.WEIR_SITE,'observation')] if kind in kinds}
    for topic in topics:
        for location in locations['topics'].get(topic,[]):
            if allowed_segments and location['segment']!='all' and location['segment'] not in allowed_segments:continue
            if topic in ('actions','roles','frequency','flow') and 'stage_compare' not in topics and stage and location['stage'] not in (stage,'all'):continue
            key=(location['doc'],location['page'],location['part'],location['start'],location['end'])
            entry=wanted.setdefault(key,dict(location,topics=[]));entry['topics'].append(topic)
    found=[]
    for key,entry in wanted.items():
        row=next((x for x in index.rows if (x['doc'],x['page'],x['part'])==key[:3]),None)
        if not row or hashlib.sha256(row['text'].encode()).hexdigest()!=entry['sha256']:raise ServiceError('SECTION_STALE','주제별 관리문서의 원문 해시가 달라 인용을 중지했습니다.')
        if row['published']>request['time']['policy_asof']:continue
        if row['doc'] not in manifest['documents']:raise ServiceError('SECTION_UNREGISTERED','등록되지 않은 관리문서입니다.')
        span=row['text'][entry['start']:entry['end']].strip()
        if not span:raise ServiceError('EMPTY_SOURCE_SPAN','관리문서 근거 범위가 비었습니다.')
        found.append(dict(row,text=span,selection_strategy='verified_section',section_topics=entry['topics'],section_segment=entry['segment'],section_stage=entry['stage']))
    # Read complete indexed sections for technical subtopics, including sections
    # omitted by the older page/"2." prefix registry. Source hashes remain checked.
    patterns=[]
    if 'sampling' in topics or 'frequency' in topics:
        if re.search(r'현미경|계수|시험기준|분석\s*방법',text):patterns.append(r'^3\.1(?:\s|\.)')
        if re.search(r'운반|보관|보존|24\s*시간',text):patterns.append(r'^2\.6(?:\s|\.)')
        if re.search(r'채취일|채수\s*시간|주\s*2회.*간격',text):patterns.extend([r'^2\.3(?:\s|\.)',r'^2\.4(?:\s|\.)'])
        if re.search(r'호소|최저수심',text):patterns.append(r'^2\.5\.1\.1\.3(?:\s|$)')
        if re.search(r'관찰지점',text):patterns.append(r'^2\.5\.1\.3(?:\s|$)')
    if patterns:
        specific=[]
        for row in index.rows:
            if row.get('document_id')!='DOC02' or row['published']>request['time']['policy_asof']:continue
            if not any(re.search(p,row.get('section','')) for p in patterns):continue
            specific.append(dict(row,selection_strategy='verified_section',section_topics=[t for t in topics if t in ('sampling','frequency')],section_segment='all',section_stage='all'))
        if specific:
            combined=bool(re.search('채수|채취',text) and re.search('분석',text) and not re.search('운반|보관|채취일',text))
            found=([d for d in found if not any((d['doc'],d['page'],d['part'])==(x['doc'],x['page'],x['part']) for x in specific)] if combined else [d for d in found if not set(d.get('section_topics',[]))<= {'sampling','frequency'}])+specific
    # Observation stations have their own sampling/data procedures, not alert-stage actions.
    if 'observation' in allowed_segments and set(topics)&{'actions','criteria','roles','general'}:
        for row in index.rows:
            if row.get('document_id')!='DOC02' or row['published']>request['time']['policy_asof']:continue
            if re.search(r'^2\.5\.1\.3(?:\s|$)',row.get('section','')) or row['page']==110 and '조류관찰지점' in row['text'] or row['page']==33 and '조류관찰지점' in row['text'] or row['page']==112 and row.get('section','').startswith(('3) 조류발생 상황','4) 수질 관찰')):
                found.append(dict(row,selection_strategy='verified_section',section_topics=[t for t in topics if t in ('actions','criteria','roles','general')],section_segment='observation',section_stage='all'))
    if 'release' in topics:
        for row in index.rows:
            if row.get('document_id')=='DOC02' and row['published']<=request['time']['policy_asof'] and row.get('section','').startswith('1.4.1.4'):
                if not any(x['text']==row['text'] for x in found):found.append(dict(row,selection_strategy='verified_section',section_topics=['release'],section_segment='water_intake',section_stage='all'))
    return found
