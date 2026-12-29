"""Data-bound clauses. Variants can change wording, never operands or roles."""
from decimal import Decimal
from request_types import VARIABLES
from observation_catalog import site_name
from result_contract import shift

def num(v,digits=6,peers=()):
    for n in range(digits,17):
        x=f'{v:,.{n}f}'
        if (not v or float(x.replace(',',''))) and all(v==w or x!=f'{w:,.{n}f}' for w in peers):
            return x.rstrip('0').rstrip('.') if n else x
    return str(v)

def literal(v):
    return format(Decimal(str(v)).normalize(),',f')

def subject(s):
    return s+('은' if 0xAC00<=ord(s[-1])<=0xD7A3 and (ord(s[-1])-0xAC00)%28 else '는')

def delta_text(v,unit='cells/mL'):
    return ('변화가 없습니다.' if not v else f'약 {num(abs(v),2)}{unit if unit=="%" else " "+unit} '+('증가했습니다.' if v>0 else '감소했습니다.'))

def obs_fact(g,e):
    res=e['observation_result'];var=g['variable'];label,u=VARIABLES[var]
    def cell(site,day):
        x=next((x for x in res['rows'] if (x['site'],x['date'],x['variable'])==(site,day,var)),None)
        if x:return x
        f=next((f for f in res['failures'] if f['site']==site and f.get('variable',var)==var),None)
        if not f:raise ValueError('missing observation tool return')
        return dict(f,date=day,unit=u,row_present=f.get('dates_present',{}).get(day),value=None,source=res['versions'].get(site))
    if g['kind']=='observation':
        x=cell(g['site'],g['day']);site=site_name(g['site']);day=g['day'];v=x['value']
        prefix=f"{site}의 {day} 주간 관측자료"
        if x['code']=='OK':
            if x['unit']!=u or v is None:raise ValueError('observation value/unit')
            amount=f'{literal(v)} {u}'
            a=f"{prefix}에 기록된 {subject(label)} {amount}입니다."
            b=f"주간 관측자료에 따르면 {day} {site}의 {subject(label)} {amount}입니다."
            return [a,b],x
        reason={'DATE_ABSENT':f'{prefix}에 해당하는 날짜 행이 없어 {label} 관측값을 확인할 수 없습니다.',
                'OBSERVATION_MISSING':f'{prefix}에는 해당 날짜의 기록이 있지만 {label} 값은 결측입니다.',
                'INVALID_OBSERVATION':f'{prefix}의 {label} 값은 품질 이상으로 사용할 수 없습니다.',
                'OBSERVATION_COLUMN_MISSING':f'{site}의 주간 자료에는 이 지점 자체의 {label} 열이 없어 {day} 측정값을 확인할 수 없습니다.'+(' 해당 날짜 행은 있지만 연계 지점의 값으로 대신하지 않았습니다.' if x.get('row_present') else ''),
                'FUTURE_OBSERVATION':f'{day}은 미래이므로 {site}의 {label} 실측을 확인할 수 없습니다.'}
        return [reason.get(x['code'],f'{prefix}에서 {label} 자료를 읽을 수 없어 확인하지 못했습니다.')],x
    a=cell(*g['left']);b=cell(*g['right']);proof=dict(left=a,right=b,formula='right - left')
    if a['unit']!=b['unit'] or a['unit']!=u:return ['단위가 달라 두 값의 차이를 계산할 수 없습니다.'],proof
    if a['code']!='OK' or b['code']!='OK':return [f'두 값이 모두 유효해야 하므로 {label} 차이와 어느 쪽이 높은지는 판단할 수 없습니다.'],proof
    diff=Decimal(str(b['value']))-Decimal(str(a['value']));proof['delta']=str(diff)
    if not diff:return [f'두 {label} 관측값은 같으며 차이는 0 {u}입니다.'],proof
    if g['axis']=='site':
        high,low=(b,a) if diff>0 else (a,b)
        return [f"{high['date']} 기준 {subject(high['name'])} {low['name']}보다 {literal(abs(diff))} {u} 더 높았습니다."],proof
    return [f"{a['date']}에서 {b['date']} 사이 {label} 변화량은 {literal(abs(diff))} {u} {'증가' if diff>0 else '감소'}입니다."],proof

def limits(f):
    parts=[]
    if f.get('imputed_input_cells'):parts.append(f"과거 입력의 결측 {len(f['imputed_input_cells'])}개를 보완했습니다.")
    if f.get('input_out_of_range') or f.get('scenario_out_of_range'):parts.append('일부 입력은 학습 범위를 벗어납니다.')
    if f.get('training_period_included') or f.get('history_policy')=='training_replay':parts.append('학습 기간 내 재현 결과입니다.')
    return ' '.join(parts)

def verify(f,g):
    if f['unit']!='cells/mL' or f['variable']!='Cyanocell' or f['target_date']!=g['target'] or f['asof']!=g['asof'] or f['site']!=g['site']:raise ValueError('role mismatch')
    if f.get('raw_q_log10'):
        import numpy as np
        raw=np.array(f['raw_q_log10'],dtype=np.float32)
        if (10**np.clip(np.sort(np.maximum(raw,0)),None,8)-1).tolist()!=[f['q_cells'][k] for k in ('q0.2','q0.5','q0.8')]:raise ValueError('quantile mismatch')
    return f['q_cells']['q0.5']

def forecast_fact(g,e):
    k=g['kind'];s=g['site'];name=site_name(s);t=g['asof'];b=g['target'];key=(s,t)
    batch=e['forecast_result'];f=next((x for x in batch['forecasts'] if (x['site'],x['asof'])==key),None)
    if k=='issuance':
        text='예측값만으로 실제 조류경보 발령 여부를 보고할 수 없습니다. 예측은 연속 실측을 대신할 수 없으며, 실제 발령은 해당 시점의 공식 발령 이력으로 확인해야 합니다.'
        from manual_actions import M
        if g['cutoff']<M['available']:
            text+=f" {g['cutoff']} 당시 사용 가능하다고 확인되지 않은 {M['edition']}과 그 지점 분류는 당시 판단 근거로 적용하지 않았습니다."
        return [text],dict(retrieval=e.get('retrieval'),cutoff=g['cutoff'],history_verified=False)
    if not f:
        h=next(x for x in batch['failures'] if (x['site'],x['asof'])==key)
        reason=h['message'].strip().rstrip('.')+'.' if h['code']!='FORECAST_ERROR' else '모델 실행 과정에서 오류가 발생했습니다.'
        if h.get('row_present') is False and b>h['end']:
            reason=f"주간 입력자료가 {h['end']}에 끝나 {b} 대상 주의 최고기온 예보 행이 없습니다."
        return [f'{name}의 {t} 기준 {b} 유해남조류 세포수는 예측할 수 없습니다. '+reason],h
    v=verify(f,g);p=dict(id=f['id'],site=s,asof=t,target=b,model=f['model_version'],source=f.get('source'),data_version=f['data_version'],q=f['q_cells'],imputed=f.get('imputed_input_cells',[]),outside=f.get('input_out_of_range',[]))
    if k=='forecast':
        amt=('약 ' if v else '')+num(v)+' cells/mL';tail=limits(f)
        return [x+(' '+tail if tail else '') for x in [f"{name}의 {t} 기준 {b} 유해남조류 세포수 예측값은 {amt}입니다(지점별 TFT).",f"{name}의 지점별 TFT로 {t} 기준 7일 뒤인 {b}의 유해남조류 세포수를 예측한 결과는 {amt}입니다."]],p
    if k=='model_stage':
        stage=f.get('stage');p['stage']=stage
        suffix='자료에 없습니다' if stage is None else str(stage)+'입니다'
        return [f'{name}의 {b} 모델 Stage: {suffix}. 공식 조류경보 발령 단계와 구분해야 합니다.'],p
    if k=='history':
        rows=f['encoder_input_values'];p['inputs']=rows
        if [x['date'] for x in rows]!=g['dates']:raise ValueError('encoder dates')
        wt='WT_'+s
        if g['water'] and all(wt in row['values'] for row in rows):
            values=[x['values'][wt] for x in rows]
            pairs=[x['date']+' '+num(x['values'][wt],peers=values)+' °C'+(' (보완값)' if any(y['column']==wt and y['date']==x['date'] for y in p['imputed']) else '') for x in rows]
            return ['예측에 사용한 수온은 '+', '.join(pairs)+'입니다.'],p
        if g['water']:return ['입력 관측일은 '+' 및 '.join(g['dates'])+'입니다. 이 모델의 입력 열에서 해당 지점 수온을 확인할 수 없습니다.'],p
        return ['입력 관측일은 '+' 및 '.join(g['dates'])+'입니다.'],p
    if k=='weather':
        p['forecast']=f['known_future_inputs'];v=p['forecast']['Forecast_Temp_'+s]
        return [f'{b} 대상 주의 최고기온 예보값은 약 {num(v)} °C입니다. 예보 발행 시각은 자료에서 확인되지 않습니다.'],p
    if k=='future_mask':
        p.update(policy=f['preprocessing_version'],future=f['known_future_inputs'])
        return [f'{b} 수온 실측값은 기준일 이후에야 알 수 있어 예측에 사용할 수 없습니다. 미래 행에는 예보만 읽고 실측은 제외했습니다.'],p
    day=g['day'];a=next((x for x in batch['observations'] if x['site']==s and x['date']==day and x['variable']=='Cyanocell' and x['status']=='ok'),None)
    if not a:
        h=next(x for x in batch['failures'] if (x['site'],x['asof'])==key)
        return [h['message'].strip().rstrip('.')+'.'],h
    calc=next(c for c in batch['calculations'] if c['after']==v and c['site']==s and c['asof']==t and c['observation_date']==day)
    diff=v-a['value']
    if a['unit']!=f['unit'] or calc['delta']!=diff or calc['before']!=a['value']:raise ValueError('post hoc pair')
    out=f"예측값이 약 {num(abs(diff),2)} cells/mL {'높습니다' if diff>0 else '낮습니다'}." if diff else '두 값은 같습니다.'
    return [f"{name}의 연구용 주간 관측자료에서 {day} 주의 유해남조류 세포수는 {literal(a['value'])} cells/mL입니다. "+out+(' 이 관측값은 예측 후 비교에만 사용한 주간값으로 개별 채수 결과와 다를 수 있습니다.' if day==b else '')],dict(observation=a,calculation=calc,forecast=p)

def scenario_fact(g,e):
    if g['kind']=='causality':
        batch=e.get('scenario_result') or {}
        if batch and not batch.get('comparisons'):
            return ['비교 가능한 변경 결과가 없어 모델의 민감도를 판단할 수 없습니다.'],dict(failures=batch.get('failures'))
        return ['다른 입력을 고정한 TFT 민감도 실험이므로 이 차이만으로 현장의 인과효과를 확인할 수 없습니다.'],dict(method='paired_model_runs',field_validation=False)
    s=g['site'];b=g['target'];k=g['kind'];tag=g['case'];batch=e.get('scenario_result')
    if batch:
        frames={f['case_id']:f for f in batch['forecasts'] if f['site']==s}
        if tag not in frames:
            h=next(x for x in batch['failures'] if x['site']==s and x.get('case_id',tag)==tag)
            return [site_name(s)+' '+tag+' 조건을 실행하지 못했습니다. '+h['message']],h
        base=frames['baseline'];f=frames[tag]
        comp=next(c for c in batch['comparisons'] if c['site']==s and c['case_id']==tag)
    else:base=e['forecast'];f=e['scenario_forecast'];comp=e['comparison']
    a=verify(base,g);v=verify(f,g);delta=v-a;rate=100*delta/a if a else None
    if not (comp['baseline']==a and comp['changed']==v and comp['delta']==delta and comp['relative_percent']==rate and comp['parents']==[base['id'],f['id']] and all(base[x]==f[x] for x in ['model_version','data_version'])):raise ValueError('case pairing')
    proof=dict(case=tag,site=s,model=f['model_version'],source=f['source'],data_version=f['data_version'],target=b,asof=g['asof'],comparison=comp)
    lead=tag+' · ' if batch else ''
    if k=='scenario':
        if f['scenario']!=g['changes']:raise ValueError('scenario changes')
        diff=[x for c in f['applied_changes'] for x in c['values'] if x['before']!=x['after']]
        if f.get('matrix_changes') is None or sorted(diff,key=lambda x:(x['date'],x['column']))!=sorted(f['matrix_changes'],key=lambda x:(x['date'],x['column'])):raise ValueError('frame comparison')
        proof.update(operations=g['changes'],changes=f['matrix_changes'],imputed=f['imputed_input_cells'],outside=f['input_out_of_range'])
        amt=('약 ' if v else '')+num(v,peers=[a]);name=site_name(s)
        date=g['asof']
        return [lead+x for x in [f'{name}의 {date} 기준 {b} 유해남조류 세포수는 조건 변경 후 {amt} cells/mL로 예측됩니다.',f'{name}에서 {date} 기준으로 입력을 변경한 뒤의 {b} 유해남조류 세포수 예측값은 {amt} cells/mL입니다.']],proof
    if k=='delta':
        proof['formula']='changed - baseline'
        effect='변경 후에도 같습니다.' if not delta else '변경 후 '+delta_text(delta)
        return [lead+f'지점별 TFT의 기본 예측값은 {num(a,peers=[v])} cells/mL이며 '+effect+(' '+limits(f) if limits(f) else '')],proof
    if k=='percent':
        proof['formula']='100 * (changed - baseline) / baseline'
        return [lead+('세포수 예측값은 기본 대비 '+delta_text(rate,'%')) if rate is not None else '기본 예측값이 0이므로 상대 변화율은 정의되지 않습니다.'],proof
    c=f['applied_changes'][g['term']];v=c['variable'];day=g['day'];unit=g['unit'];parts=[]
    if any(c[x]!=y for x,y in g['condition'].items()):raise ValueError('scenario role')
    for x in c['values']:
        if x['date']!=day:continue
        col=x['column'];a=x['before'];z=x['after']
        def at(frame):
            if day==b:return frame['known_future_inputs'][col]
            return next(row['values'][col] for row in frame['encoder_input_values'] if row['date']==day)
        if at(base)!=a or at(f)!=z:raise ValueError('encoder binding')
        var='대상 주 최고기온 예보' if v=='Forecast_Temp' else VARIABLES[v][0]
        if '_UP_' in col:var='상류 '+site_name(col.split('_')[-1])+' '+var
        elif v=='Discharge':var=site_name(col.split('_')[-1])+' 자체 '+var
        op=c['operation'];value=c['value'];mag=(value-1)*100 if op=='mul' else value
        change=(num(abs(mag))+('%' if op=='mul' else ' '+unit)+(' 증가' if mag>0 else ' 감소' if mag<0 else ' 유지')) if op!='set' else '지정값 적용'
        parts.append(f"{day} {var}({change}) {num(a,peers=[z])} → {num(z,peers=[a])} {unit}")
    if not parts:raise ValueError('missing input')
    proof.update(input=c,day=day)
    return [lead+' · '.join(parts)+('입니다. 예보 발행 시각은 확인되지 않습니다.' if v=='Forecast_Temp' else '입니다.')],proof
