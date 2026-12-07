"""Publish available content with an explicit status, never a false validation pass."""
from copy import deepcopy
import json
import re

STATUSES=('unverified','partial_response','evidence_only')

def recover_paragraphs(raw):
    """Recover complete paragraph objects; never publish an unfinished sentence."""
    decoder=json.JSONDecoder();paragraphs=[]
    for match in re.finditer(r'\{\s*"(?:text|citations|supports)"\s*:',raw):
        try:
            obj,_=decoder.raw_decode(raw[match.start():])
        except ValueError:continue
        if isinstance(obj,dict) and isinstance(obj.get('text'),str) and obj['text'].strip():
            if obj not in paragraphs:paragraphs.append(obj)
    # A complete JSON text string may precede citations in an interrupted object.
    if not paragraphs:
        for match in re.finditer(r'"text"\s*:\s*',raw):
            fragment=raw[match.end():]
            try:text,_=decoder.raw_decode(fragment)
            except ValueError:
                text=None
                # Close only an unfinished JSON string, trimming a trailing
                # incomplete escape. This does not complete its last sentence.
                if fragment.startswith('"'):
                    for trim in range(min(8,len(fragment))):
                        try:text=json.loads((fragment[:-trim] if trim else fragment)+'"');break
                        except ValueError:pass
            if not isinstance(text,str):continue
            sentences=re.findall(r'.+?[.!?。](?=\s|$)',text,re.S)
            if sentences:paragraphs.append({'text':' '.join(sentences),'citations':[]})
    return {'paragraphs':paragraphs}

def available_publication(context, attempts):
    from grounded_response import check_and_render,CITE,quantities
    known={d['id'] for d in context['documents']}|{i for f in context['facts'] for i in f['source_ids']}
    local=deepcopy(context);local['required_results']=[]
    options=[]
    for index,attempt in enumerate(attempts):
        candidate=attempt.get('candidate') or attempt.get('recovered_candidate') or {}
        kept=[];removed=[]
        for pindex,p in enumerate(candidate.get('paragraphs',[])):
            if not isinstance(p,dict) or not isinstance(p.get('text'),str):continue
            p=deepcopy(p);ids=p.get('citations',[])
            if not isinstance(ids,list) or not all(isinstance(i,str) for i in ids):continue
            p['citations']=list(dict.fromkeys(ids))
            if p['citations']:
                rendered,errors,_=check_and_render({'paragraphs':[p]},local)
            else:
                # An uncited partial sentence is publishable only if it contains
                # no quantities or citation claims. Numbers require source binding.
                errors=['UNBOUND_PARTIAL_QUANTITY'] if any(quantities(p['text'])) or CITE.search(p['text']) else []
                rendered=p['text']
            hard=[e for e in errors if not e.startswith('REQUIRED_RESULT_MISSING')]
            if hard or not set(CITE.findall(p['text']))<=known:
                removed.append({'paragraph':pindex+1,'errors':hard or ['UNKNOWN_CITATION']});continue
            kept.append(rendered or p['text']+' '+ ' '.join('['+i+']' for i in p['citations']))
        if kept:
            # Prefer a preserved, complete, numerically sound draft over a broken repair.
            rank=(bool(removed),bool(attempt.get('incomplete')),len(attempt.get('errors',[])),index)
            options.append((rank,index,kept,removed))
    facts=list(dict.fromkeys(f['text'] for f in context['facts'] if f.get('text')))
    if options:
        _,index,kept,removed=min(options,key=lambda item:item[0]);attempt=attempts[index]
        status='partial_response' if attempt.get('incomplete') or removed else 'unverified'
        notice=('확인 필요 · 부분 응답: 생성 또는 검증이 끝나지 않아 확보한 문장만 제공합니다.'
                if status=='partial_response' else '확인 필요 · 미검증 초안: 자동 근거 검증을 통과하지 못한 답변입니다.')
        text=notice+'\n\n'+'\n\n'.join(kept)
        if removed:text+='\n\n수치·날짜·단위 또는 인용을 확인하지 못한 문단은 제외했습니다.'
        # Expose actual tool facts beside an uncertain draft, without inventing corrections.
        if facts:text+='\n\n확보한 실행 근거:\n'+'\n\n'.join(facts)
        return {'status':status,'text':text,'selected_attempt':index+1,'excluded_paragraphs':removed,
                'validation_passed':False}
    pieces=facts[:]
    for d in context['documents'][:2]:
        pieces.append('문서 원문 발췌 ['+d['id']+']:\n'+d['text'])
    text='확보한 근거 직접 표시: EXAONE 답변 생성·검증을 완료하지 못해 실행 결과와 문서 원문을 제공합니다.'
    text+='\n\n'+'\n\n'.join(pieces or ['요청 조건에 대한 유효 자료를 확보하지 못했습니다.'])
    return {'status':'evidence_only','text':text,'selected_attempt':None,'excluded_paragraphs':[],
            'validation_passed':False}

def publish(record,base_check):
    generation=record['answer_generation']
    publication=available_publication(generation['context'],generation['attempts'])
    generation['status']=publication['status'];generation['publication']=publication
    generation['validation']={'passed':False,'published':True,'status':publication['status']}
    record['status']='partial'
    record['answer_method']={'unverified':'exaone_unverified_draft','partial_response':'exaone_partial_response',
                             'evidence_only':'evidence_direct_display'}[publication['status']]
    record['available_answer']=publication['text']
    record['display_text']=publication['text'];record['answer']['answer']=publication['text']
    record['answer']['recommendations']=[];record['answer']['evidence']=[]
    record.pop('grounded_answer',None);record.pop('generated_citations',None);record.pop('generated_citation_ids',None)
    record['final_validation']=dict(base_check,grounded_generation=generation['validation'])
