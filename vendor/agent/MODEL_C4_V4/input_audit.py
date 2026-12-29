"""Independent check of the frame consumed by the scaler."""
def changes_at_scale(origin,actual,changes,site):
    from data_services import ServiceError
    from scenario_language import spatial_sources
    import forecast_service as fs
    if not origin.index.equals(actual.index) or not origin.columns.equals(actual.columns):
        raise ServiceError('SCENARIO_FRAME','변경 전후 날짜 또는 열 순서가 다릅니다.')
    expected={};diff=[]
    for change in changes:
        prefix=fs.SCENARIO_VARIABLES[change['variable']][2];scope=change['column_scope']
        sources={s for _,_,s in spatial_sources(change.get('raw_text',''))} if scope=='upstream' else set()
        for col in origin:
            if not col.startswith(prefix):continue
            if scope=='site' and col!=prefix+site:continue
            if scope=='upstream' and (not col.startswith(prefix+'UP_') or sources and col.split('_')[-1] not in sources):continue
            for d in origin.index:
                if (d==origin.index[-1])!=(change['period']=='target_week'):continue
                v=float(origin.at[d,col]);k=change['value']
                expected[d,col]={'add':v+k,'mul':v*k,'set':k}.get(change['operation'],k)
    for day in origin.index:
        for col in origin.columns:
            a=float(origin.at[day,col]);b=float(actual.at[day,col])
            if b!=expected.get((day,col),a):
                raise ServiceError('SCENARIO_FRAME',f'{day.date()} {col}의 실제 입력과 요청 연산이 다릅니다.')
            if a!=b:diff.append(dict(date=str(day.date()),column=col,before=a,after=b))
    return diff
