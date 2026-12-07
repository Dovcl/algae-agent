"""Document-only explanations from complete, hash-verified background sections."""
import hashlib,json,re
import config
from data_services import ServiceError


def topic(text):
    if re.search(r'질소|총인|영양염류|(?i:(?<![A-Za-z])(?:TN|TP)(?![A-Za-z]))',text):return 'nutrients'
    if re.search(r'독소|독성|마이크로시스틴',text):return 'toxicity'
    if re.search(r'수온|기온|빛|일사|체류|부영양|원인|이유|원리|왜',text):return 'drivers'
    if re.search(r'녹조|남조류|조류',text):return 'overview'
    return None


def sections(request,index,manifest):
    selected=topic(request['original_text']);spec=json.loads((config.MODEL_DIR/'specs/concept_sections.json').read_text());found=[]
    if selected is None:return found
    for s in spec['sections']:
        if selected not in s['topics']:continue
        row=next((x for x in index.rows if x['doc']==s['doc'] and x['page']==s['page'] and x['part']==s['part']),None)
        if not row or hashlib.sha256(row['text'].encode()).hexdigest()!=s['source_chunk_sha256'] or s['text'] not in row['text']:
            raise ServiceError('CONCEPT_SECTION_STALE','개념 설명의 원문 구절이 검증된 색인과 달라 인용을 중지했습니다.')
        if row['doc'] not in manifest['documents']:raise ServiceError('CONCEPT_SECTION_UNREGISTERED','등록되지 않은 개념 문서는 사용할 수 없습니다.')
        if row['published']>request['time']['policy_asof']:continue
        found.append(dict(row,text=s['text'],selection_strategy='verified_concept_section',concept_topic=selected))
    return found
