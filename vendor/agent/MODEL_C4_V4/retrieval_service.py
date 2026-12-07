"""Version-checked, publication-filtered RAG with explicit applicability limits."""
import json
import re
import config
from resource_registry import version
from data_services import ServiceError
from request_types import context_text

MANIFEST=config.INDEX_DIR/'v2_manifest.json'

def check_index():
    if not MANIFEST.exists():raise ServiceError('INDEX_UNVERIFIED','검색 색인의 원문 버전 검증 정보가 없습니다.')
    meta=json.loads(MANIFEST.read_text())
    for name,digest in meta['documents'].items():
        if version(config.PARSED_DOCS_DIR/name)!=digest:raise ServiceError('INDEX_STALE','파싱 문서가 색인 생성 이후 변경되었습니다. 색인을 다시 생성해야 합니다.')
    for name,digest in meta.get('original_pdfs',{}).items():
        if version(config.DOCS_DIR/name)!=digest:raise ServiceError('INDEX_STALE','대조한 원본 PDF가 변경되었습니다.')
    for name,digest in meta.get('specs',{}).items():
        if version(config.MODEL_DIR/'specs'/name)!=digest:raise ServiceError('INDEX_STALE','문서 검토·검색 설정이 색인과 다릅니다. 함께 다시 생성해야 합니다.')
    for name,digest in meta['index'].items():
        if version(config.INDEX_DIR/name)!=digest:raise ServiceError('INDEX_STALE','검색 색인의 버전이 검증된 버전과 다릅니다.')
    return meta

def search(request,values,index=None,search_terms=''):
    meta=check_index()
    if index is None:
        from rag_index import Index
        index=Index()
    if getattr(index,'source_digest',None)!=meta['index']['chunks.jsonl']:
        raise ServiceError('INDEX_STALE','메모리의 문서 색인이 현재 파일과 다릅니다. 대화를 다시 시작하세요.')
    if request['management'].get('site_contexts'):
        from measurement_contract import child_request,supplied_artifact
        docs=[];lookup={};parts=[]
        for i,context in enumerate(request['management']['site_contexts']):
            value=supplied_artifact(context,i)
            part=search(child_request(request,context),[value] if value else [],index,search_terms)
            parts.append({'site':context['site'],'status':part['status'],'retrieval':part['retrieval']})
            for document in part['documents']:
                key=(document['doc'],document['page'],document['part'],document['text'])
                if key in lookup:
                    lookup[key]['applies_to_sites'].append(context['site'])
                else:
                    doc=dict(document,id=f'D{len(docs)+1}',applies_to_sites=[context['site']]);lookup[key]=doc;docs.append(doc)
        return {'documents':docs,'retrieval':{'per_site':parts,'verified_section_count':len(docs),'degraded_retrieval':any(x['retrieval'].get('degraded_retrieval') for x in parts)},'query':context_text(request),'effective_date_verified':False,'status':'ok' if docs else 'empty','code':'DOCUMENT_FOUND' if docs else 'NO_ELIGIBLE_DOCUMENT'}
    site=request['site'];kind=config.SITE_META[site]['kind'] if site else ''
    original=context_text(request)
    concept=(request.get('service_scope') or {}).get('category')=='concept'
    query=original+' '+kind
    # The controller may refine retrieval, but never changes the request's
    # site, policy date, applicability filters or verified document sections.
    if search_terms:query+=' '+search_terms
    action_question=bool(re.search('조치|대응|점검|준비',original))
    if action_question:query+=' 단계별 조치사항 모니터링'
    for value in values:
        if value.get('q_cells'):query+=' '+str(round(value['q_cells']['q0.5']))+' cells/mL'
        elif value.get('value') is not None:query+=' '+str(value['value'])+' '+value.get('unit','')
        n=value.get('value',value.get('q_cells',{}).get('q0.5'))
        if n is not None and site and config.SITE_META[site]['kind']==config.ALERT_SITE and value.get('variable')=='Cyanocell':
            # Search hint only; applicability/issuance is assessed separately by the rule engine.
            rule=json.loads((config.MODEL_DIR/'specs/runtime_rule_registry.json').read_text())
            band=next((b['name'] for b in rule['bands'] if n>=b['lower'] and (b['upper'] is None or n<b['upper'])),None)
            if band:query+=' '+band
    def eligible(row):
        # Annual outcome reports are not a regulation. Publication is not proof of effectiveness.
        if row.get('covers_year') is not None and not concept:return False
        if action_question and not any(word in row['text'] for word in ('조치사항','모니터링','정수 처리','정수처리','오염원 단속')):return False
        if site and config.SITE_META[site]['kind']==config.ALERT_SITE:
            if '친수활동 구간' in row['text'] and '상수원' not in row['text']:return False
        return True
    from management_evidence import verified_sections
    if concept:
        from concept_evidence import sections as concept_sections
        sections=concept_sections(request,index,meta)
    else:
        sections=verified_sections(request,values,index,meta)
        from management_topics import sections as topic_sections
        # Use the numerically selected band as a retrieval scope, never as proof of issuance.
        from copy import deepcopy
        topic_request=deepcopy(request)
        stages={d.get('section_stage') for d in sections}-{None,'criteria','all'}
        if len(stages)==1 and not topic_request['management'].get('requested_stage'):
            topic_request['management']['requested_stage']=next(iter(stages))
        extra=topic_sections(topic_request,index,meta,refinement=search_terms)
        for row in extra:
            existing=next((x for x in sections if (x['doc'],x['page'],x['part'])==(row['doc'],row['page'],row['part']) and (x['text'] in row['text'] or row['text'] in x['text'])),None)
            if existing:
                existing['section_topics']=list(dict.fromkeys(existing.get('section_topics',[])+row['section_topics']))
                if existing['text'] in row['text']:existing.update(text=row['text'],section_segment=row['section_segment'],section_stage=row['section_stage'])
            else:sections.append(row)
    hits,info=index.search(query,k=5,asof=request['time']['policy_asof'],policy='strict',eligible=eligible)
    # Preserve the complete subsection's conditions and institution roles; a
    # high embedding score cannot replace it with a neighbouring stage.
    if sections:hits=sections+[h for h in hits if not any(h['doc']==s['doc'] and h['page']==s['page'] for s in sections)]
    hits=hits[:max(5,len(sections))]
    if concept:hits=sections
    if request.get('work_plan') and not concept:
        # Only curated topic results count as a complete procedural answer.
        hits=sections
        # New treatment guidelines are selected by the actual question and are
        # independent of the manual's alert-stage criteria.
        from parsed_retrieval import treatment_sections,treatment_only
        treatment=treatment_sections(request,index,meta)
        hits=treatment if treatment_only(request) else hits+treatment
    info['verified_section_count']=len(sections)
    docs=[]
    for h in hits:
        docs.append(dict(h,id=f'D{len(docs)+1}',kind='document',source=str(config.PARSED_DOCS_DIR/h['doc']),
                         version=meta['documents'][h['doc']],applicability='publication_checked_effective_date_unverified'))
    return {'documents':docs,'retrieval':info,'query':query,'effective_date_verified':False,
            'status':'ok' if docs else 'empty','code':'DOCUMENT_FOUND' if docs else 'NO_ELIGIBLE_DOCUMENT'}
