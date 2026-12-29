"""Exact observations and preflighted TFT inference. Never modify source files."""
from functools import lru_cache
import math
import numpy as np
import pandas as pd
import config
import forecast_service as fs
from request_types import VARIABLES, today
from resource_registry import site_paths, version

class ServiceError(ValueError):
    def __init__(self,code,message):super().__init__(message);self.code=code

@lru_cache(maxsize=32)
def _frame(path,digest):
    df=pd.read_csv(path,encoding='cp949',index_col='Date')
    df.index=pd.to_datetime(df.index).normalize()
    if df.index.has_duplicates:raise ServiceError('DUPLICATE_DATES','관측 날짜가 중복되어 자료 확인이 필요합니다.')
    return df.sort_index()

def frame(site):
    path,_=site_paths(site)
    return _frame(str(path),version(path)).copy()

FORECAST_COLUMN_ALIASES={'JSCG':{'Prec_JSCG\\':'Prec_JSCG'}}

def forecast_frame(site):
    """Only a registered same-site header typo is normalized, on a copy."""
    df=frame(site);aliases=FORECAST_COLUMN_ALIASES.get(site,{})
    applied={old:new for old,new in aliases.items() if old in df and new not in df}
    return df.rename(columns=applied),applied

def column(df,var,site=None):
    if site is not None:
        expected=f'{var}_{site}'
        if expected in df.columns:return expected
        raise ServiceError('OBSERVATION_COLUMN_MISSING',f'요청 지점 {site} 자체의 {var} 관측 열({expected})이 없습니다. 다른 지점이나 상류의 모델 입력값을 대신 사용하지 않습니다.')
    cols=[c for c in df.columns if c.startswith(var+'_')]
    if len(cols)!=1:raise ServiceError('AMBIGUOUS_COLUMN','요청 변수의 단일 관측 열을 결정할 수 없습니다.')
    return cols[0]

def observation(request):
    site=request['site'];var=request['target_variable'];df=frame(site);col=column(df,var,site)
    path,_=site_paths(site);t=request['time']
    cutoff=min(pd.Timestamp(t['observation_date'] or today()),pd.Timestamp(today()))
    valid=df.loc[df.index<=cutoff,col].dropna()
    meta={'id':'O1','kind':'observation','site':site,'variable':var,'unit':VARIABLES[var][1],
          'source':str(path),'version':version(path),'column':col}
    if t['lookup_mode']=='latest_available':
        if valid.empty:return dict(meta,status='empty',code='OBSERVATION_MISSING',date=None,value=None)
        d=valid.index[-1]
    else:d=pd.Timestamp(t['observation_date'])
    if d>pd.Timestamp(today()):return dict(meta,status='empty',code='FUTURE_OBSERVATION',date=str(d.date()),value=None)
    if d not in df.index:
        adjacent=sorted(df.index,key=lambda x:abs((x-d).days))[:2]
        return dict(meta,status='empty',code='DATE_ABSENT',date=str(d.date()),value=None,adjacent_dates=[str(x.date()) for x in sorted(adjacent)])
    value=df.loc[d,col]
    if pd.isna(value):return dict(meta,status='empty',code='OBSERVATION_MISSING',date=str(d.date()),value=None)
    if not math.isfinite(value):raise ServiceError('NONFINITE_VALUE','관측값이 유한한 수가 아닙니다.')
    if value<0 and var not in ('WT','Temp'):raise ServiceError('INVALID_OBSERVATION','음수 관측값을 사용하지 않습니다.')
    return dict(meta,status='ok',date=str(d.date()),value=float(value))

@lru_cache(maxsize=24)
def _model(site,digest):
    fs.load_model.cache_clear()
    return fs.load_model(site)

def forecast_preflight(request):
    site=request['site'];asof=pd.Timestamp(request['time']['asof']);df,aliases=forecast_frame(site)
    if asof>pd.Timestamp(today()):raise ServiceError('FUTURE_ASOF','미래 기준일의 실제 입력 관측값은 아직 확인할 수 없습니다.')
    target=asof+pd.Timedelta(days=7)
    if asof not in df.index:
        candidates=df.index[(df.index<df.index[-1]) & (df.index>=df.index[1])]
        nearby=sorted(candidates,key=lambda x:abs((x-asof).days))[:2]
        raise ServiceError('DATE_ALIGNMENT','기준일에 주간 관측 행이 없어 날짜를 자동 변경하지 않았습니다. 가능한 인접 기준일: '+', '.join(str(x.date()) for x in sorted(nearby)))
    past=df.loc[:asof]
    if target not in df.index or len(past)<config.INPUT_SEQUENCE:
        raise ServiceError('FORECAST_RANGE',f'예측 입력 2주와 정확히 7일 뒤의 예보 행이 필요합니다. 자료 범위: {df.index[0].date()} ~ {df.index[-1].date()}')
    if list(past.index[-2:]) != [asof-pd.Timedelta(days=7),asof]:raise ServiceError('INPUT_GAP','모델 입력 2주의 간격이 7일이 아닙니다.')
    policy=(request.get('forecast_query') or request.get('scenario_context') or {}).get('history_policy','independent')
    if asof<=pd.Timestamp(config.TRAIN_END) and policy!='training_replay':
        examples=[d for d in df.index if d>pd.Timestamp(config.TRAIN_END)
                  and d-pd.Timedelta(days=7) in df.index and d+pd.Timedelta(days=7) in df.index]
        suggestion=(' 학습 기간 이후의 관측 기준일로 바꿀 수 있습니다. 예: '+str(examples[0].date())+'.') if examples else ''
        raise ServiceError('BEFORE_TRAIN_END',
            f"{config.SITE_META[site]['name']}의 {asof.date()} 기준 → {target.date()} 예측 요청으로 이해했습니다. "
            f"다만 기준일이 현재 모델의 학습 기간(종료일 {config.TRAIN_END})에 포함됩니다. "
            '학습에 포함된 시점을 독립적인 과거 예측으로 제공하지 않는 현재 실행 정책에 따라 계산을 멈췄습니다.'+suggestion+' 학습 기간 내 출력을 실험하려면 “학습 기간 내 재현 실험으로”라고 명시해 주세요.')
    path,folder=site_paths(site);models=sorted(folder.glob('*.pt'))
    if len(models)!=1:raise ServiceError('MODEL_UNAVAILABLE','해당 지점의 단일 모델 파일이 없습니다.')
    model,file=_model(site,version(models[0]))
    trained=[c for c in model.col_to_idx if c!='season']
    actual=list(fs.filter_columns(df,config.INPUT_VARIABLES).columns)
    if trained!=actual:
        mismatch=[f'{i}: 모델 {a} / CSV {b}' for i,(a,b) in enumerate(zip(trained,actual)) if a!=b]
        raise ServiceError('INPUT_SCHEMA_MISMATCH','학습 모델과 현재 CSV의 입력 열 또는 순서가 달라 예측을 차단했습니다. '+('; '.join(mismatch) or f'열 개수: 모델 {len(trained)}, CSV {len(actual)}'))
    if getattr(model,'encoder_steps',2)!=2:raise ServiceError('MODEL_SEQUENCE_MISMATCH','모델의 입력 주 수가 현재 2주 전처리와 다릅니다.')
    history=df.loc[:asof,actual]
    for col in actual:
        try:v=history[col].astype(float)
        except (ValueError,TypeError):raise ServiceError('INVALID_SOURCE_VALUE',f'{col}: 숫자가 아닌 과거 입력이 있습니다.')
        if np.isinf(v).any():raise ServiceError('INVALID_SOURCE_VALUE',f'{col}: 무한대 과거 입력이 있습니다.')
        if v.isna().all() and not col.startswith('Forecast_'):raise ServiceError('MISSING_HISTORY',f'{col}: 결측을 보완할 과거 관측값이 없습니다.')
        if not col.startswith(('WT_','Temp_','Forecast_Temp_','WL_')) and (v.dropna()<0).any():raise ServiceError('INVALID_SOURCE_VALUE',f'{col}: 허용하지 않는 음수 과거 입력이 있습니다.')
    future_cols=[c for c in df.columns if c.startswith('Forecast_')]
    if not future_cols or not np.isfinite(df.loc[target,future_cols].astype(float)).all():raise ServiceError('FORECAST_INPUT_MISSING','대상 주의 예보 입력이 없거나 결측입니다.')
    return {'site':site,'asof':str(asof.date()),'target_date':str(target.date()),'data_version':version(path),
            'model_version':version(models[0]),'model_file':file,'model_path':str(models[0]),'source':str(path),
            'model_validation_status':'provisional_unreproduced','forecast_issue_time_status':'unverified',
            'history_policy':policy,'training_period_included':asof<=pd.Timestamp(config.TRAIN_END),
            'column_aliases':aliases,'known_future_inputs':{c:float(df.loc[target,c]) for c in future_cols},
            'training_schema_columns':trained,'preprocessing_version':'legacy-asof-masked-kalman-v3',
            'input_column_order_mode':config.TFT_COLUMN_ORDER}

def prepare_forecast(request,preflight):
    if preflight.get('source') and version(preflight['source'])!=preflight['data_version']:raise ServiceError('INPUT_CHANGED','사전 검사 이후 관측 자료가 변경되어 예측을 중지했습니다.')
    if preflight.get('model_path') and version(preflight['model_path'])!=preflight['model_version']:raise ServiceError('MODEL_CHANGED','사전 검사 이후 모델 파일이 변경되어 예측을 중지했습니다.')
    site=request['site'];df,_=forecast_frame(site);asof=pd.Timestamp(preflight['asof']);target=pd.Timestamp(preflight['target_date'])
    # Build decoder data from known future columns only. Reindex creates fresh
    # float NaN columns, even when an observed source column has integer dtype.
    future=df.loc[[target],[c for c in df if c.startswith('Forecast_')]].copy().reindex(columns=df.columns)
    # No future observed value reaches interpolation, scaler fitting or either prediction.
    feat=fs.prepare_features(pd.concat([df.loc[:asof],future]))
    X=feat['X'].iloc[-3:].copy()
    model,_=_model(site,preflight['model_version'])
    return {'preflight':preflight,'features':feat,'X':X,'model':model}

def apply_scenario(prepared,changes):
    X=prepared['X'].copy();changed=[];applied=[]
    for c in changes:
        var=c['variable'];prefix=fs.SCENARIO_VARIABLES[var][2]
        cols=[x for x in X if x.startswith(prefix)]
        if not cols:raise ServiceError('SCENARIO_VARIABLE_MISSING',f'{var} 입력 열이 해당 지점에 없습니다.')
        expected='target_week' if var=='Forecast_Temp' else 'historical_window'
        if c['period']!=expected or c['column_scope'] not in ('site','upstream','all_matching'):raise ServiceError('SCENARIO_SCOPE','지원하지 않는 적용 기간 또는 열 범위입니다.')
        if c['column_scope']!='all_matching':
            site=prepared['preflight']['site'];own=prefix+site
            cols=[col for col in cols if col==own] if c['column_scope']=='site' else [col for col in cols if col.startswith(prefix+'UP_')]
            if c['column_scope']=='upstream':
                from scenario_language import spatial_sources
                sources={s for a,b,s in spatial_sources(c.get('raw_text',''))}
                if sources:cols=[k for k in cols if k.rsplit('_',1)[-1] in sources]
            if not cols:raise ServiceError('SCENARIO_VARIABLE_MISSING','요청한 지점/상류 범위의 입력 열이 없습니다.')
        if c['operation']!='mul' and c['unit']!=VARIABLES[var][1]:raise ServiceError('SCENARIO_UNIT','시나리오 변수와 단위가 맞지 않습니다.')
        idx=X.index[2:] if expected=='target_week' else X.index[:2]
        old=X.loc[idx,cols].astype(float);v=c['value']
        new=old*v if c['operation']=='mul' else old+v if c['operation']=='add' else old*0+v
        if not np.isfinite(new.values).all():raise ServiceError('INVALID_SCENARIO_VALUE','시나리오 입력은 유한한 수여야 합니다.')
        if var not in ('WT','Temp','Forecast_Temp') and (new.values<0).any():raise ServiceError('NEGATIVE_SCENARIO','입력 변경으로 음수가 발생합니다. 0으로 자동 보정하지 않습니다.')
        X.loc[idx,cols]=new;changed.extend(cols)
        applied.append(dict(c,dates=[str(d.date()) for d in idx],columns=cols,
            values=[{'date':str(d.date()),'column':col,'before':float(old.loc[d,col]),'after':float(new.loc[d,col])}
                    for d in idx for col in cols]))
    return {'X':X,'changed_columns':list(dict.fromkeys(changed)),'changes':changes,'applied_changes':applied}

def predict(prepared,scenario=None):
    p=prepared['preflight'];feat=prepared['features'];X=scenario['X'] if scenario else prepared['X']
    # Compare original and actual pre-transform frame, including unrequested columns.
    from input_audit import changes_at_scale
    audit=changes_at_scale(prepared['X'],X,(scenario or {}).get('changes',[]),p['site'])
    window=fs.scale(feat,X)
    if not np.isfinite(window.values).all():raise ServiceError('INVALID_MODEL_INPUT','전처리한 입력에 결측 또는 무한값이 남았습니다.')
    raw=fs.predict_one(prepared['model'],window.values)
    if np.asarray(raw).shape!=(3,):raise ServiceError('INVALID_MODEL_OUTPUT_SCHEMA','모델 출력 구조가 등록된 명세와 다릅니다.')
    if not np.isfinite(raw).all():raise ServiceError('INVALID_MODEL_OUTPUT','모델이 유효한 수치를 반환하지 않았습니다.')
    q=np.sort(np.maximum(raw,0));cells=fs.inverse_log10_1p(q)
    import hashlib
    imputed=[{'date':str(d.date()),'column':col,'value':float(X.loc[d,col])} for d in X.index[:2] for col in feat['flags'].columns if bool(feat['flags'].loc[d,col])]
    ranges=[col for col in window if col!='season' and ((window[col]<0)|(window[col]>1)).any()]
    out=[]
    for col in (scenario or {}).get('changed_columns',[]):
        values=window[col].iloc[2:] if col.startswith('Forecast_') else window[col].iloc[:2]
        if ((values<0)|(values>1)).any():out.append(col)
    return dict(p,matrix_changes=audit,id='F2' if scenario else 'F1',kind='scenario' if scenario else 'forecast',status='ok',
                river=fs.river_of(p['site']),last_obs_week=p['asof'],unit='cells/mL',variable='Cyanocell',
                q_cells=dict(zip(['q0.2','q0.5','q0.8'],[float(x) for x in cells])),
                q_log10=dict(zip(['q0.2','q0.5','q0.8'],[float(x) for x in q])),stage=fs.classify_stage(q[1]),
                quantiles_crossed=bool((np.diff(raw)<0).any()),input_mismatch=[],
                encoder_weeks=[{'date':str(d.date()),'cyanocell_imputed':bool(feat['flags'].loc[d,feat['out_var']])} for d in X.index[:2]],
                encoder_input_values=[{'date':str(d.date()),'values':{col:float(X.loc[d,col]) for col in X if col!='season'}} for d in X.index[:2]],
                imputed_input_cells=imputed,input_out_of_range=ranges,
                scaled_input_columns=list(window.columns),scaled_input_sha256=hashlib.sha256(window.values.tobytes()+','.join(window.columns).encode()).hexdigest(),
                raw_q_log10=[float(v) for v in raw],postprocessing={'negative_log_clipped':bool((raw<0).any()),'quantiles_sorted':bool((np.diff(raw)<0).any()),'upper_log_clipped':bool((q>8).any())},
                source_future_inputs=p.get('known_future_inputs',{}),
                known_future_inputs={col:float(X.loc[X.index[-1],col]) for col in X if col.startswith('Forecast_')},
                scenario=(scenario or {}).get('changes',[]),applied_changes=(scenario or {}).get('applied_changes',[]),scenario_out_of_range=out)

def compare_forecasts(base,changed):
    for key in ('site','asof','target_date','model_version','data_version','unit'):
        if base[key]!=changed[key]:raise ServiceError('COMPARISON_MISMATCH','서로 다른 조건의 예측값은 비교하지 않습니다.')
    b=base['q_cells']['q0.5'];c=changed['q_cells']['q0.5'];delta=c-b
    return {'id':'C1','kind':'calculation','parents':['F1','F2'],'baseline':b,'changed':c,'delta':delta,
            'relative_percent':100*delta/b if b else None,'reason':None if b else 'ZERO_BASELINE','unit':'cells/mL'}
