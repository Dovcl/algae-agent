"""Route to complete, hash-checked source sections before semantic reranking."""
import hashlib,json,re
import config
from data_services import ServiceError


def requested_scope(text):
    stage='조류대발생' if re.search(r'조류\s*대발생',text) else '경계' if re.search(r'경계',text) else '관심' if re.search(r'관심',text) else 'normal' if re.search(r'평상시|평시|발령\s*전|정상',text) else None
    segment='recreation' if re.search(r'친수\s*활동|친수\s*구간',text) else 'water_intake' if re.search(r'상수원|취수|정수',text) else None
    topic='criteria' if re.search(r'(?:발령|해제|수치)\s*기준|조건|몇\s*(?:세포|회)|임계|기준.*(?:뭐|알려|어떻)',text) and not re.search(r'조치|대응|점검|준비',text) else 'actions' if re.search(r'조치|대응|점검|준비|관리',text) else 'general'
    return stage,segment,topic


def verified_sections(request,values,index,manifest):
    m=request['management'];stage=m.get('requested_stage');segment=m.get('segment')
    site=None if len((request.get('forecast_query') or {}).get('sites',[]))>1 else request['site'];is_alert=site and config.SITE_META[site]['kind']==config.ALERT_SITE
    if not segment and is_alert:segment='water_intake'
    if m.get('topic')=='criteria':segment='all';stage='criteria'
    if not segment:return []
    if not stage and is_alert and segment=='water_intake':
        value=next((v for v in reversed(values) if v.get('variable')=='Cyanocell' and v.get('unit')=='cells/mL'),None)
        if value:
            n=value.get('value',value.get('q_cells',{}).get('q0.5'))
            if n is not None:
                registry=json.loads((config.MODEL_DIR/'specs/runtime_rule_registry.json').read_text())
                stage=next((b['name'] for b in registry['bands'] if n>=b['lower'] and (b['upper'] is None or n<b['upper'])),None)
                if stage=='관심 기준 미만':stage='normal'
    spec=json.loads((config.MODEL_DIR/'specs/management_sections.json').read_text())
    sections=[]
    for section in spec['sections']:
        if (section['stage'],section['segment'])!=(stage,segment):continue
        original=next((x for x in index.rows if x['doc']==section['doc'] and x['page']==section['page'] and x['part']==section['part']),None)
        if not original or hashlib.sha256(original['text'].encode()).hexdigest()!=section['source_chunk_sha256'] or section['text'] not in original['text']:
            raise ServiceError('SECTION_STALE','단계별 원문 구절이 검증한 색인과 달라 인용을 중지했습니다.')
        if original['published']>request['time']['policy_asof']:continue
        if original['doc'] not in manifest['documents']:raise ServiceError('SECTION_UNREGISTERED','등록되지 않은 문서의 구절은 사용할 수 없습니다.')
        sections.append(dict(original,text=section['text'],selection_strategy='verified_section',section_stage=stage,section_segment=segment))
    from request_types import context_text
    if re.search('조사\\s*기관|물환경연구소|시료|독소',context_text(request)) and segment=='water_intake':
        ref=json.loads((config.MODEL_DIR/'specs/actor_section.json').read_text())
        row=next((x for x in index.rows if all(x[k]==ref[k] for k in ('doc','page','part'))),None)
        if row and row['doc'] in manifest['documents'] and row['published']<=request['time']['policy_asof']:
            if hashlib.sha256(row['text'].encode()).hexdigest()!=ref['sha256']:
                raise ServiceError('SECTION_STALE','조사기관 업무 원문 해시 불일치')
            sections.append(dict(row,selection_strategy='verified_section',section_stage='all',section_segment=segment,section_topics=['roles']))
    return sections
