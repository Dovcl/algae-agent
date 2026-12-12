"""Bounded local Ollama calls; no tool names or filesystem paths from model output."""
import json
import time
import urllib.request
import jsonschema
import config
import query_runtime as runtime

class IncompleteOutput(ValueError):
    """Keep received text when a bounded answer stream/JSON output is incomplete."""
    def __init__(self, message, raw_output='', metadata=None, *, interrupted=True):
        super().__init__(message)
        self.raw_output=raw_output
        self.metadata=metadata or {}
        self.interrupted=interrupted

def chat(messages, schema, max_tokens=900, timeout=90):
    options=dict(config.LLM_OPTIONS, num_predict=max_tokens)
    streaming='paragraphs' in schema.get('properties',{})
    payload={'model':config.LLM_MODEL,'messages':messages,'format':schema,'stream':streaming,'options':options}
    req=urllib.request.Request(config.OLLAMA_URL+'/api/chat',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
    started=time.monotonic();parts=[];last={}
    metrics_keys = ('load_duration', 'prompt_eval_count', 'prompt_eval_duration', 'eval_count', 'eval_duration')
    try:
        with runtime.model_call("chat", timeout) as (limit, metrics):
            with urllib.request.urlopen(req,timeout=limit) as response:
                if not streaming:
                    result = json.load(response)
                    if result.get('error'):
                        raise OSError(str(result['error']))
                    metrics.update({k: result[k] for k in metrics_keys if k in result})
                    return result
                while True:
                    remaining=limit-(time.monotonic()-started)
                    if remaining<=0:raise TimeoutError('answer stream deadline exceeded')
                    sock=getattr(getattr(getattr(response,'fp',None),'raw',None),'_sock',None)
                    if sock is not None:sock.settimeout(remaining)
                    line=response.readline()
                    if not line:raise OSError('answer stream ended before done')
                    event=json.loads(line)
                    if event.get('error'):raise OSError(str(event['error']))
                    parts.append(event.get('message',{}).get('content',''))
                    last=event
                    if event.get('done'):
                        metrics.update({k: event[k] for k in metrics_keys if k in event})
                        return dict(event,message={'role':'assistant','content':''.join(parts)})
    except (OSError,ValueError) as exc:
        if not streaming:raise
        return dict(last,message={'role':'assistant','content':''.join(parts)},
                    incomplete=True,stream_error=type(exc).__name__+': '+str(exc))

def structured(system, text, schema, max_tokens=900, *, max_attempts=2):
    errors=[]
    for attempt in range(max_attempts):
        response=chat([{'role':'system','content':system}, {'role':'user','content':text}],schema,max_tokens,timeout=config.LLM_CALL_TIMEOUT_SECONDS)
        raw=response.get('message',{}).get('content','')
        try:
            result=json.loads(raw)
            jsonschema.validate(result,schema)
            return result, {'raw_output':raw,'attempts':attempt+1,
                            'tokens':{'prompt':response.get('prompt_eval_count',0),'output':response.get('eval_count',0)}}
        except (ValueError, TypeError, jsonschema.ValidationError) as exc:
            errors.append(str(exc)[:200])
            system+='\nJSON 하나만 반환하세요. 설명이나 마크다운을 덧붙이지 마세요.'
    raise ValueError('구조화 출력 검증 실패: '+'; '.join(errors))


def structured_once(system, text, schema, max_tokens=900):
    """Answer generation owns repair; avoid nesting transport-layer JSON retries."""
    if 'paragraphs' not in schema.get('properties',{}):
        return structured(system,text,schema,max_tokens,max_attempts=1)
    response=chat([{'role':'system','content':system},{'role':'user','content':text}],schema,max_tokens,
                  timeout=config.LLM_CALL_TIMEOUT_SECONDS)
    raw=response.get('message',{}).get('content','')
    meta={'raw_output':raw,'attempts':1,'tokens':{'prompt':response.get('prompt_eval_count',0),'output':response.get('eval_count',0)}}
    if response.get('incomplete'):
        raise IncompleteOutput(response.get('stream_error','incomplete stream'),raw,meta)
    try:
        value=json.loads(raw)
        repairs=[]
        # Citation duplication is a mechanical formatting defect, not a fact edit.
        for i,p in enumerate(value.get('paragraphs',[])):
            ids=p.get('citations') if isinstance(p,dict) else None
            if isinstance(ids,list) and all(isinstance(x,str) for x in ids):
                unique=list(dict.fromkeys(ids))
                if unique!=ids:p['citations']=unique;repairs.append({'paragraph':i+1,'repair':'deduplicate_citations'})
        jsonschema.validate(value,schema)
        meta['format_repairs']=repairs
        return value,meta
    except (ValueError,TypeError,AttributeError,jsonschema.ValidationError) as exc:
        raise IncompleteOutput('구조화 출력 검증 실패: '+str(exc)[:400],raw,meta,interrupted=False) from exc
