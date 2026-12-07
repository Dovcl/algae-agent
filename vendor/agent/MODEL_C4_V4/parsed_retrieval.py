"""Question-scoped use of treatment guidelines, with parsed-source disclosures."""
import re
import json
from functools import lru_cache
import config
from request_types import context_text

def source_label(document):
    end=document.get('page_end',document['page'])
    pages=str(document['page'])+(f"–{end}" if end!=document['page'] else '')
    return f"{document['title']} · PDF p.{pages}"+(f" · {document['doc']}" if document.get('source_kind')=='parsed_json' else '')

def treatment_only(request):
    text=context_text(request)
    return (bool(re.search(r'정수장|정수\s*처리|활성탄|전염소|중염소|오존|여과|응집|지오스민|2-MIB',text,re.I)) and
            not re.search(r'경보|발령|해제|관심|경계|조류대발생|기관별|단계별',text))

def treatment_sections(request,index,manifest):
    text=context_text(request)
    if not re.search(r'정수장|정수\s*처리|활성탄|전염소|중염소|오존|여과|응집|지오스민|2-MIB',text,re.I):
        return []
    # Do not insert treatment thresholds into alert issuance/release answers.
    if re.search(r'발령\s*기준|해제\s*기준',text):return []
    pages=set()
    choices=[(r'평상시',{5}),(r'대량\s*발생|초기\s*대응',{6}),
             (r'활성탄|전염소|중염소',{9,10,11}),(r'오존',{11,12}),
             (r'여과|폐색',{15,16}),(r'지오스민|2-MIB|냄새',{9,10}),
             (r'독소',{9,10,13}),(r'슬러지|역세척|회수|겨울|동절기|누출',{11}),(r'F/A|이중여재|단일여재|입상활성탄',{11})]
    for pattern,matched in choices:
        if re.search(pattern,text,re.I):pages.update(matched)
    if not pages:pages={5,6}
    scores=index.bm25(text);selected=[]
    for i,row in enumerate(index.rows):
        if row.get('document_id')!='DOC03' or row['page'] not in pages:continue
        if row['published']>request['time']['policy_asof']:continue
        selected.append((scores[i],i,row))
    selected=sorted(selected,key=lambda x:(-x[0],x[1]))[:6]
    return [dict(row,selection_strategy='verified_section',section_topics=['actions'],
                 section_segment='treatment',section_stage='all') for _,_,row in selected]

def notices(documents):
    result=[]
    missing=list(dict.fromkeys(d['title'] for d in documents if d.get('source_kind')=='parsed_json' and not d.get('original_pdf_verified')))
    if missing:result.append('다음 문서는 제공된 JSON을 근거로 사용하며 원본 PDF 대조는 완료되지 않았습니다: '+', '.join(missing)+'.')
    if any(d.get('source_kind')=='parsed_json' for d in documents):
        result.append('파싱 검토에서 미해결·미확정인 내용은 제외했습니다. 발행일은 월 단위로 확인되어 해당 월말부터 검색에 사용합니다.')
    if any(d.get('section_review_incomplete') for d in documents):
        result.append('인용 절에 검토가 끝나지 않아 제외한 내용이 있습니다. 확인 가능한 부분만 제시합니다.')
    return result

@lru_cache(maxsize=4)
def _indexed_rows(path, fingerprint):
    from pathlib import Path
    return {(r['doc'],r['page'],r['part']):r for r in map(json.loads,Path(path).read_text().splitlines())}

def valid_evidence(document):
    from resource_registry import version
    path=config.INDEX_DIR/'chunks.jsonl'
    rows=_indexed_rows(str(path),version(path))
    row=rows.get((document.get('doc'),document.get('page'),document.get('part')))
    if not row or not document.get('text') or document['text'] not in row['text']:return False
    keys=('block_ids','review_statuses','source_sha256','parsed_sha256','original_pdf_verified',
          'section_review_incomplete','published','published_month','title')
    return (all(document.get(k)==row.get(k) for k in keys) and
            document.get('version')==row['parsed_sha256'] and
            document.get('source')==str(config.PARSED_DOCS_DIR/row['doc']))
