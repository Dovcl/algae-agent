"""Task-level answer obligations and provenance from verified tool artifacts.

Supporting inputs remain available for checking claims, without becoming a
mandatory transcript of every intermediate computation. No question IDs or
expected answers are consulted here.
"""
import re
from decimal import Decimal, ROUND_HALF_UP


def displayed_scalar(value, unit, source_id, facts, default):
    """Reuse the verified source's precision; never choose a new display policy.

    Only a literal with the right unit and a decimal rounding of this exact
    tool value can match. Signs are retained even when prose uses a magnitude.
    """
    from claim_guard import quantity_pairs
    from answer_generation import fmt_delta
    raw=Decimal(str(value));matches=[]
    for fact in facts:
        if source_id not in fact['source_ids']:continue
        for literal, found_unit in quantity_pairs(fact['text']):
            if found_unit!=unit:continue
            rounded=raw.quantize(Decimal(1).scaleb(literal.as_tuple().exponent),rounding=ROUND_HALF_UP)
            if abs(literal)==abs(rounded) or abs(literal)==abs(Decimal(fmt_delta(value).replace(',',''))):
                matches.append(abs(literal))
    if not matches:return default
    selected=min(matches,key=lambda v:abs(abs(raw)-v))
    return format((-selected if raw<0 else selected).normalize(),'f')


def provenance(evidence):
    edges = {}
    def visit(value):
        if isinstance(value, dict):
            key = value.get('id')
            parents = value.get('parents', value.get('source_ids', []))
            if isinstance(key, str) and re.fullmatch(r'[OFCARUH]\d+', key):
                edges.setdefault(key, set()).update(p for p in parents if isinstance(p, str) and p != key)
            for k, child in value.items():
                if k not in ('documents', 'reference', 'ground_truth'):
                    visit(child)
        elif isinstance(value, list):
            for child in value:visit(child)
    visit(evidence)
    return {key: sorted(parents) for key, parents in edges.items()}


def ancestors(keys, edges):
    found=set(keys);pending=list(keys)
    while pending:
        for parent in edges.get(pending.pop(), []):
            if parent not in found:found.add(parent);pending.append(parent)
    return found


def expand_sources(sources, edges):
    """Only ancestors, never siblings/descendants or another site's results."""
    return {key:'\n'.join(sources[p] for p in sorted(ancestors([key], edges)) if p in sources)
            for key in sources}


def required_results(request, evidence, facts):
    from answer_generation import fmt, fmt_delta
    tasks=request['tasks'];out=[];covered=set()
    def add(key, text='', **extra):
        out.append(dict(text=text,source_ids=[key],**extra))
    def scalar(key,value,unit='cells/mL',default=None):
        return displayed_scalar(value,unit,key,facts,default if default is not None else fmt_delta(value))+' '+unit
    def calculation(c):
        key=c['id'];op=c.get('operation')
        if c.get('status')=='unavailable':add(key);return
        if op=='ratio_observation':
            add(key,fmt(c['ratio'],4)+'배' if c.get('ratio') is not None else '')
        elif op=='threshold':
            add(key,fmt(c['value'])+' cells/mL '+fmt(c['threshold'],2)+' cells/mL')
        elif op in ('case_argmin','case_argmax','prediction_difference','delta_difference'):
            add(key,scalar(key,c['value'],c.get('unit','cells/mL')))
        elif op in ('site_difference','compare_dates','forecast_vs_observation'):
            add(key,scalar(key,c['delta']))
        else:
            # Unknown operations retain their existing full result contract.
            out.extend(f for f in facts if key in f['source_ids'])

    if 'scenario' in tasks:
        result=evidence.get('scenario_result') or {}
        derived=result.get('derived_calculations',[])
        fs=result.get('forecasts') or evidence.get('forecasts',[])
        changed=[f for f in fs if f.get('case_id','baseline')!='baseline']
        if evidence.get('scenario_forecast'):changed.append(evidence['scenario_forecast'])
        from request_types import context_text
        question=context_text(request) if 'provenance' in request else request.get('original_text','')
        rate=bool(re.search(r'변화율|증감률|증가율|감소율|몇\s*(?:%|퍼센트|프로)',question))
        difference=bool(re.search(r'차이|변화량|증감량|얼마나\s*(?:달라|변하|증가|감소)',question))
        cs=result.get('comparisons',[]) or ([evidence['comparison']] if evidence.get('comparison') else [])
        if derived:
            for c in derived:calculation(c)
            covered.add('scenario')
        elif (rate or difference) and cs:
            if re.search(r'(?:예측값|예측치|예측 결과)(?!\s*(?:차이|변화량|증감량|변화율))',question):
                for f in changed:add(f['id'],scalar(f['id'],f['q_cells']['q0.5'],default=fmt(f['q_cells']['q0.5'])))
            for c in cs:
                value=c.get('relative_percent',c.get('percent')) if rate else c.get('delta')
                add(c['id'],scalar(c['id'],value,'%' if rate else 'cells/mL') if value is not None else '')
            covered.add('scenario')
        elif changed:
            for f in changed:add(f['id'],scalar(f['id'],f['q_cells']['q0.5'],default=fmt(f['q_cells']['q0.5'])))
            covered.add('scenario')
    if 'forecast' in tasks:
        result=evidence.get('forecast_result') or {}
        ops=evidence.get('result_operations',[]) or result.get('result_operations',[])
        if not ops:
            ops=evidence.get('forecast_analysis',[]) or evidence.get('forecast_calculations',[])
        fs=evidence.get('forecasts',[]) or ([evidence['forecast']] if evidence.get('forecast') else [])
        if ops:
            for c in ops:calculation(c)
            covered.add('forecast')
        elif fs:
            for f in fs:add(f['id'],fmt(f['q_cells']['q0.5'])+' cells/mL')
            covered.add('forecast')
    if 'management' in tasks:
        batch=evidence.get('management_result') or {}
        rules=[item['rule'] for item in batch.get('items',[])]
        if evidence.get('rule'):rules.append(evidence['rule'])
        for rule in rules:
            key=rule.get('id')
            if key and (rule.get('reason') or rule.get('band')):
                statement=rule.get('reason') or rule['band']
                if not any(key in f['source_ids'] for f in facts):
                    facts.append({'text':statement+' ['+key+']','source_ids':[key]})
                add(key,statement)
        # The semantic reviewer verifies conditions, actors and actual actions;
        # numeric recitation of user-supplied inputs cannot prove those things.
        docs=[d['id'] for d in evidence.get('documents',[])]
        if docs:out.append(dict(text='',source_ids=docs,any_source=True))
        if rules or docs:covered.add('management')
    # Observation tables and unrecognized result types keep strict coverage.
    prefixes=set()
    if 'observation' in tasks:prefixes.update('OAC')
    if set(tasks)-covered-{'observation'}:prefixes.update('OFCARU')
    for fact in facts:
        if any(key[0] in prefixes for key in fact['source_ids']):out.append(fact)
    return out
