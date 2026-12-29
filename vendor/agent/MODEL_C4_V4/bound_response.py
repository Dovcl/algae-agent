"""A finite realization grammar over live tool facts and pinned document rows."""
import json,re,time,hashlib
from copy import deepcopy
import jsonschema
import config
import query_runtime as runtime
from result_contract import goals
from fact_plan import obs_fact,forecast_fact,scenario_fact
from manual_actions import management_fact,M

def norm(x):
    return json.loads(json.dumps(x,ensure_ascii=False,allow_nan=False,default=str))
def digest(x):
    return hashlib.sha256(json.dumps(norm(x),sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def supported_form(goal,proof,line):
    """Reject placeholders even inside a writer whitelist. Check both role and rendered value."""
    if not isinstance(line,str) or not line.endswith(('.','?')) or re.search(r'[{}]|\[(?:Q|O|F|D|R|C|U|H|A)\d+\]',line):
        return False
    if goal.get('kind')=='observation' and proof.get('code')=='OK':
        from fact_plan import literal
        from observation_catalog import site_name
        day=goal['day']
        if (goal['site'],day,goal['variable'],goal['unit'])!=(proof['site'],proof['date'],proof['variable'],proof['unit']):return False
        if proof.get('value') is None:return False
        value=literal(proof['value'])+' '+goal['unit']
        if not all(x in line for x in (day,site_name(goal['site']),value)):return False
        # A full observation must appear in the first sentence, even for multiple rows.
        if re.search(r'[.!?](?:\s|$)',line[:line.index(value)]):return False
    if goal.get('kind') in ('forecast','scenario') and not proof.get('binding_error'):
        from fact_plan import num
        from observation_catalog import site_name
        if 'q' in proof:
            value=num(proof['q']['q0.5'])
        elif 'comparison' in proof:
            pair=proof['comparison']
            value=num(pair['changed'],peers=[pair['baseline']])
        else:
            return bool(proof.get('code'))
        if (proof.get('site'),proof.get('asof'),proof.get('target'))!=(goal['site'],goal['asof'],goal['target']):return False
        if not all(x in line for x in (site_name(goal['site']),goal['asof'],goal['target'],'유해남조류 세포수')):return False
        if line.index(goal['asof'])>=line.index(goal['target']):return False
        if not re.search(r'(?<![\d,.-])'+re.escape(value)+r' cells/mL',line):return False
    return True

def bind(r,e,requirements):
    claims=[]
    for g in requirements:
        k=g['kind']
        try:
            if k=='analysis':
                items=[i for i in e['observation_analysis']['items'] if i['operation']==g['operation']]
                if not items:raise ValueError('analysis not returned')
                p=dict(items=items,versions=e['observation_result']['versions'])
                # The trend tool also reports the endpoints. Emit that complete common fact once.
                changes={(v.get('site'),v.get('variable')):v['message'] for v in e['observation_analysis']['items'] if v['operation']=='change'} if any(x.get('operation')=='change' for x in requirements) else {}
                words=[]
                for i in items:
                    phrase=i['message'].rstrip().rstrip('.')+'.'
                    if g['operation']=='trend':
                        head=changes.get((i.get('site'),i.get('variable')))
                        if head and phrase.startswith(head+' '):phrase=phrase[len(head):].lstrip()
                    words.append(phrase)
                texts=[' '.join(words)]
            elif r['tasks']==['observation']:texts,p=obs_fact(g,e)
            elif r['tasks']==['scenario']:texts,p=scenario_fact(g,e)
            elif r['tasks']==['management']:texts,p=management_fact(g,r,e)
            else:texts,p=forecast_fact(g,e)
        except (IndexError,KeyError,ValueError,StopIteration,TypeError,ArithmeticError) as exc:
            # Do not silently classify a computation/contract error as missing data.
            p={'binding_error':type(exc).__name__,'field':str(exc)[:120]}
            labels={'scenario':'조건 변경 예측값','forecast':'예측값','observation':'관측값','decision':'경보 판단','changed_input':'변경 입력값','difference':'관측값 차이','actual_difference':'실측 대비 차이','actions':'기관별 조치','delta':'예측값 차이','percent':'변화율'}
            texts=[f"{g.get('target') or g.get('day') or ''} {labels.get(k,'요청 결과')}의 실행 자료와 요청 조건을 연결하지 못해 이 항목을 확인하지 못했습니다.".strip()]
        if p.get('binding_error'):p['cause']='tool_result_binding'
        accepted=[text for text in texts if supported_form(g,p,text)]
        if len(accepted)!=len(texts):
            p=dict(p,discarded_forms=len(texts)-len(accepted))
            if not accepted:
                p.update(binding_error='unsupported_form',cause='rendering')
                accepted=[f"{g.get('target') or g.get('day') or ''} 요청 결과를 원래 수치와 조건에 맞게 표시할 수 없어 이 항목의 공개를 보류했습니다.".strip()]
            texts=accepted
        claims.append(dict(goal=g,options=texts,proof=p))
    if r['tasks']==['management']:
        claims.sort(key=lambda x:0 if x['goal']['kind']=='decision' and 'weir' not in x['proof'].get('sections',{}) else 1)
        if not r['supplied_values'] and all('sites' in c['proof'].get('sections',{}) for c in claims):
            claims.sort(key=lambda c:c['goal']['kind']=='scope')
        if any(c['proof'].get('sections') for c in claims):
            for c in claims:
                if c['goal']['kind']=='scope':
                    conditional=bool(r['supplied_values']) and 'weir' not in c['proof']['sections']
                    if conditional:
                        c['options']=[M['edition']+'의 상수원 구간 기준을 적용했습니다.']
                    else:c['options']=[x+' 기준 문서는 '+M['edition']+'입니다.' for x in c['options']]
    return norm(claims)

def joined(lines):
    return '\n'.join(dict.fromkeys(lines))

def check(claims,lines):
    if not isinstance(lines,list) or len(lines)!=len(claims):return ['MISSING_OR_EXTRA_RESULT']
    issues=[]
    for c,line in zip(claims,lines):
        if line not in c['options'] or not supported_form(c['goal'],c['proof'],line):issues.append('UNBOUND_CLAIM_'+c['goal']['key'])
    return issues

def realize(claims,writer,question,audit):
    from grounded_response import review_candidate
    # EXAONE composes the conclusion within the wording space of each signed claim.
    props={};context=[]
    for i,x in enumerate(claims):
        if len(x['options'])>1:props['s'+str(i)]={'type':'string','enum':x['options']}
        context.append(dict(key='s'+str(i),result=x['options'][0],role=x['goal']['kind']))
    default=[x['options'][0] for x in claims]
    if len(json.dumps(claims,ensure_ascii=False))>config.ANSWER_CONTEXT_MAX_CHARS:
        audit['reason']='CONTEXT_LIMIT';return default,'verified_structured'
    if not writer or all(c['proof'].get('code') and c['proof']['code']!='OK' for c in claims) or any('binding_error' in c['proof'] for c in claims):
        audit['direct_basis']='NO_WRITER' if not writer else 'UNRESOLVED_BINDING' if any('binding_error' in c['proof'] for c in claims) else 'SOURCE_STATUS'
        return default,'verified_structured'
    if len(claims)==1 and claims[0]['goal']['kind']=='observation' and claims[0]['proof'].get('code')=='OK':
        return single_observation(claims,writer,question,audit)
    schema=dict(type='object',properties=props,required=list(props),additionalProperties=False)
    a=dict(errors=[],review_attempts=[]);audit['attempts'].append(a)
    try:
        lines=default.copy()
        if props:
            prompt='검증된 근거를 바탕으로 사용자에게 전달할 결론을 한국어로 구성하세요. 문장별 허용된 동의 표현 중 문맥상 자연스러운 문장을 완성하고 다른 필수 항목은 유지합니다.'
            payload=dict(question=question,results=context,expressions={k:v['enum'] for k,v in props.items()})
            runtime.stage('답변을 작성하고 있습니다')
            draft,meta=writer(prompt,json.dumps(payload,ensure_ascii=False),schema,config.ANSWER_MAX_TOKENS)
            a.update(raw_candidate=draft,writer_metadata=meta);jsonschema.validate(draft,schema)
            for key,line in draft.items():lines[int(key[1:])]=line
        a.update(candidate=lines,postprocessing=[],validation_details=check(claims,lines))
        if a['validation_details']:raise ValueError('UNBOUND_CLAIM')
        runtime.stage('답변 문장과 원문을 대조하고 있습니다')
        payload=dict(question=question,claims=[dict(text=line,source_ids=[c['goal']['key']]) for line,c in zip(lines,claims)],
                     sources={c['goal']['key']:dict(fact=c['options'][0],role=c['goal'],evidence=c['proof']) for c in claims})
        review,meta,_,errors=review_candidate(writer,payload,a['review_attempts'])
        a.update(review=review,errors=errors)
        if not errors:return lines,'constrained_generation' if props else 'reviewed_structured'
    except (ValueError,KeyError,TypeError,OSError,TimeoutError,jsonschema.ValidationError) as exc:
        a['errors']=[type(exc).__name__+' '+str(exc)[:300]]
        if hasattr(exc,'raw_output'):a['raw_output']=exc.raw_output
    audit['reason']='GENERATION_OR_VALIDATION_FAILED'
    return default,'verified_structured'

def apply_bound(record,writer):
    start=time.monotonic();r=record['request'];e=record['evidence'];requirements=record['requirements']
    data=bind(r,e,requirements)
    audit=dict(mode='bound_claims',context=data,attempts=[],model=config.LLM_MODEL)
    lines,path=realize(data,writer,r['original_text'],audit)
    if check(data,lines):raise ValueError('invalid fallback')
    errors=[x['goal']['key'] for x in data if 'binding_error' in x['proof']]
    text=joined(lines)
    record['template_answer']={k:deepcopy(record[k]) for k in ('answer','display_text','citations','final_validation','answer_method')}
    validation=dict(data_and_calculation=not errors,claim_binding=True,requirements_complete=not errors,
                    unresolved=errors,publication=not errors,semantic_review=path!='verified_structured')
    audit.update(status=path if not errors else 'binding_incomplete',validation=validation,seconds=round(time.monotonic()-start,2))
    if path=='generated':
        record.update(grounded_answer=text,generated_citations=[(c['proof']['id'],'주간 관측자료',line) for c,line in zip(data,lines)])
    record.update(answer_generation=audit,answer_method='exaone_grounded_generation' if path=='generated' else audit['status'],display_text=text,answer_text=text,
                  claim_lines=lines,claim_map=[dict(key=c['goal']['key'],text=line,proof=c['proof']) for c,line in zip(data,lines)])
    record['answer'].update(answer=text,recommendations=[],evidence=[])
    record['final_validation']['publication']=validation
    for a in audit['attempts']:
        for meta in [a.get('writer_metadata',{})]+[x.get('metadata',{}) for x in a['review_attempts']]:
            for k,v in meta.get('tokens',{}).items():record['tokens'][k]=record['tokens'].get(k,0)+v
    return record

def recheck(record):
    issues=[];audit=record['answer_generation'];lines=record['claim_lines'];r=record['request']
    if not record['final_validation']['passed']:issues.append('BASE_EVIDENCE_NOT_VALIDATED')
    packet=json.loads(record['packet'])['evidence']
    if digest(packet)!=digest(record['evidence']):issues.append('EVIDENCE_CHANGED')
    required=goals(r)
    if required!=record['requirements']:issues.append('REQUIREMENTS_CHANGED')
    expected=bind(r,packet,required)
    if expected!=audit['context']:issues.append('CONTEXT_CHANGED')
    if record['claim_map']!=[dict(key=c['goal']['key'],text=line,proof=c['proof']) for c,line in zip(expected,lines)]:issues.append('SOURCE_LINK_CHANGED')
    issues+=check(expected,lines)
    unresolved=[c['goal']['key'] for c in expected if 'binding_error' in c['proof']]
    state=audit['status']
    if state not in ('generated','constrained_generation','reviewed_structured','verified_structured','binding_incomplete'):issues.append('PUBLICATION_STATUS_UNKNOWN')
    expected_validation=dict(data_and_calculation=not unresolved,claim_binding=True,requirements_complete=not unresolved,
                             unresolved=unresolved,publication=not unresolved,semantic_review=state not in ('verified_structured','binding_incomplete'))
    if bool(unresolved)!=(state=='binding_incomplete') or audit['validation']!=expected_validation or record['final_validation'].get('publication')!=expected_validation:issues.append('VALIDATION_STATE_CHANGED')
    if state in ('verified_structured','binding_incomplete') and lines!=[c['options'][0] for c in expected]:issues.append('FALLBACK_CHANGED')
    if audit['status']=='generated' and record.get('grounded_answer')!=joined(lines):issues.append('GENERATED_TEXT_CHANGED')
    if audit['status'] in ('generated','constrained_generation','reviewed_structured'):
        a=audit['attempts'][-1]
        if a.get('errors') or a.get('realization',a.get('candidate'))!=lines or a.get('review')!={'supported':True,'issues':[]}:issues.append('SEMANTIC_REVIEW_NOT_PASSED')
    if not lines or not required:issues.append('EMPTY_RESULT')
    if any(x!=joined(lines) for x in [record['answer_text'],record['answer']['answer'],record['display_text']]):issues.append('PUBLISHED_TEXT_MISMATCH')
    return dict(passed=not issues,issues=issues)

def single_observation(claims,writer,question,audit):
    """Compatible paragraph writer; both the reference and complete proposition must match."""
    from grounded_response import SCHEMA,review_candidate
    c=claims[0];oid=c['proof']['id'];schema=deepcopy(SCHEMA)
    paragraphs=schema['properties']['paragraphs'];paragraphs['maxItems']=1
    fields=paragraphs['items']['properties'];fields.pop('supports',None)
    fields['citations']['items']['enum']=[oid]
    # A legacy paragraph producer may include the source as a separate lead-in.
    # Bind the entire draft before separating that label. Never trim free text.
    label='등록 관측자료에서 확인한 결과입니다. '
    forms={prefix+line:line for prefix in ('',label) for line in c['options']}
    fields['text']['enum']=list(forms)
    fact=dict(text=c['options'][0],source_ids=[oid]);feedback=''
    for i in range(min(2,config.ANSWER_MAX_ATTEMPTS)):
        a=dict(errors=[],review_attempts=[],attempt=i+1);audit['attempts'].append(a)
        payload=dict(question=question,facts=[fact],wordings=c['options'],validation_feedback=feedback)
        try:
            runtime.stage('답변을 작성하고 있습니다' if not i else '검증 결과를 반영해 답변을 다시 작성하고 있습니다')
            value,meta=writer('질문에 간결하게 답하세요. 제시된 근거와 일치하는 문장과 인용 ID를 JSON으로 반환하세요.',json.dumps(payload,ensure_ascii=False),schema,config.ANSWER_MAX_TOKENS)
            a.update(raw_candidate=value,candidate=value,writer_metadata=meta,postprocessing=[])
            jsonschema.validate(value,schema)
            raw=value['paragraphs'][0]['text']
            lines=[forms[raw]];a['realization']=lines
            if raw!=lines[0]:
                a['postprocessing'].append(dict(kind='separate_source_label',source=oid,label=label))
            a['validation_details']=check(claims,lines)
            if a['validation_details']:raise ValueError('UNBOUND_CLAIM')
            runtime.stage('답변 문장과 원문을 대조하고 있습니다')
            payload=dict(question=question,claims=[dict(text=raw,source_ids=[oid])],sources={oid:c['proof']})
            review,_,_,errors=review_candidate(writer,payload,a['review_attempts']);a.update(review=review,errors=errors)
            if not errors:return lines,'generated'
            if any(e.startswith('INVALID_SEMANTIC_REVIEW') for e in errors):break
            feedback=' '.join(errors)
        except (ValueError,TypeError,KeyError,OSError,TimeoutError,jsonschema.ValidationError) as exc:
            a['errors']=[type(exc).__name__+' '+str(exc)[:200]]
            if hasattr(exc,'raw_output'):a['raw_output']=exc.raw_output
            if isinstance(exc,OSError) or hasattr(exc,'raw_output'):break
            feedback='관측자료의 모든 조건과 단위를 보존하세요.'
    audit['reason']='GENERATION_OR_VALIDATION_FAILED'
    return [c['options'][0]],'verified_structured'
