"""Bind each stated feature to its own quantity, shared predicate and input scope."""
import math,re

def spatial_sources(text):
    from measurement_contract import site_spans
    return [(a,b,site) for a,b,site in site_spans(text)
            if re.search(r'상류(?:\s*지점)?\s*$',text[:a])
            and re.match(r'\s*(?:지점)?\s*(?:의|에서)?\s*(?:방류량|수위|WL|Discharge)',text[b:],re.I)]


def prediction_sites(text):
    from observation_understanding import site_mentions
    from measurement_contract import site_spans
    sources=spatial_sources(text)
    if not sources:return site_mentions(text)
    return list(dict.fromkeys(site for a,b,site in site_spans(text) if (a,b,site) not in sources))


def parse(text):
    from question_understanding import variable_mentions,change_quantities,ASSUME,HISTORY
    from quantity_parsing import normalize
    mentions=variable_mentions(text);result=[]
    if not re.search(ASSUME+r'|절반|배였다|강수\s*없|강수가\s*없|강수가\s*없었|늘',text):return []
    historical=bool(re.search(HISTORY,text)) and not re.search(r'(?:앞으로|향후|다음)\s*(?:2|두)\s*주',text)
    for i,(start,end,var) in enumerate(mentions):
        stop=mentions[i+1][0] if i+1<len(mentions) else len(text)
        segment=text[end:stop];quantities=change_quantities(segment);shared=False;source_end=stop
        # Coordinated variables share the following amount: "TP·TN 20% 증가".
        if not quantities and i+1<len(mentions) and re.fullmatch(r'[와과및·,()\s]*(?:각각|함께|모두)?[와과및·,()\s]*',segment):
            k=i+1
            while k<len(mentions):
                finish=mentions[k+1][0] if k+1<len(mentions) else len(text)
                candidate=text[mentions[k][1]:finish];quantities=change_quantities(candidate)
                if quantities:segment=candidate;source_end=finish;shared=True;break
                if not re.fullmatch(r'[와과및·,()\s]*',candidate):break
                k+=1
        period='target_week' if var=='Forecast_Temp' else 'historical_window' if historical else 'unknown'
        before=text[max(0,start-15):start]
        if var!='Forecast_Temp' and re.search(r'다음\s*주\s*$',before):period='target_week'
        scope='all_matching' if var not in ('WL','Discharge') or re.search(r'(?:전체|모든).*열|상류와.*지점|상류·지점',text) else 'site' if re.search(r'지점만|지점\s*자체|해당\s*지점',text) else 'upstream' if '상류' in text else 'unknown'
        source_start=start
        if var in ('WL','Discharge') and scope!='all_matching':
            clause=re.split(r'[,;]|하고|시키고|올리고|줄이고|낮추고',text[:start])[-1]
            marker=list(re.finditer(r'자체|상류|지점만|해당\s*지점',clause))
            if marker:scope='upstream' if marker[-1][0]=='상류' else 'site'
            for a,b,site in spatial_sources(text):
                if b<=start and re.fullmatch(r'\s*(?:지점)?\s*(?:의|에서)?\s*',text[b:start]):
                    source_start=text.rfind('상류',0,a);scope='upstream'
        special=None
        if not quantities and var=='Cyanocell' and re.search(r'절반|반\s*수준',segment):special=('mul',.5,'ratio')
        if not quantities and var=='Prec' and re.search(r'(?:이|가|은|는)?\s*(?:없|내리지\s*않)',segment):special=('set',0.,'mm')
        if special:
            op,v,unit=special;entries=[(op,v,unit)]
        else:
            entries=[]
            for j,(number,v,unit) in enumerate(quantities):
                tail=segment[number.end():quantities[j+1][0].start() if j+1<len(quantities) else len(segment)]
                direction=tail
                predicates=r'감소|줄|저감|낮|증가|높|올|상승|늘|설정|고정'
                if not re.search(predicates,direction):
                    direction=segment[number.end():]
                if not re.search(predicates,direction):
                    direction=segment[quantities[j-1][0].end() if j else 0:number.start()]+tail
                # A final predicate governs a coordinated temperature list.
                if not re.search(r'감소|줄|저감|낮|증가|높|올|상승|늘|설정|고정|로\s*(?:설정|바꿔)',direction) and not re.match(r'\s*로',tail):
                    following=text[stop:]
                    shared_tail=re.split(r'[,;?\n]|다면|라면',following,maxsplit=1)[0]
                    if re.search(r'^[·\s]|^(?:관측\s*)?(?:기온|수온|다음\s*주|예보)',following) and re.search(r'높|상승|낮|증가|감소',shared_tail):direction+=' '+shared_tail
                predicate=re.search(r'감소|줄|저감|낮|증가|높|올|상승|늘',direction)
                reduced=bool(predicate and predicate[0] in ('감소','줄','저감','낮'))
                increased=bool(predicate and not reduced)
                if unit=='percent':
                    setting=bool(re.match(r'\s*로',tail));v=v/100 if setting else 1+(-1 if reduced else 1)*v/100
                    op='mul' if setting or reduced or increased else None;unit='ratio'
                elif unit=='ratio':op='mul'
                else:
                    op='add' if reduced or increased else 'set'
                    if op=='add' and reduced:v=-abs(v)
                    v,unit=normalize(v,unit,var)
                entries.append((op,v,unit))
        for op,v,unit in entries:
            result.append({'variable':var,'operation':op,'value':v if math.isfinite(v) else None,'unit':unit,'period':period,'date':None,'column_scope':scope,'raw_text':text[source_start:source_end]})
    return result
