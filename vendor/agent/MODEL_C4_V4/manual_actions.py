"""Edition-specific, row-bound guidance. No current official state is inferred."""
import json
from pathlib import Path
import config
from resource_registry import version
from rule_engine import REGISTRY
from fact_plan import literal
M=json.loads((config.MODEL_DIR/'specs/manual_sections.json').read_text())
B=json.loads(REGISTRY.read_text())['bands']

def band(v):
    return next(i for i,b in enumerate(B) if b['lower']<=v and (b['upper'] is None or v<b['upper']))

def interval(i):
    b=B[i];lo,hi=b['lower'],b['upper']
    return (literal(lo)+' 이상'+(' ' if hi else '') if lo else '')+(literal(hi)+' 미만' if hi else '')+'(cells/mL)'

def transition(pair,state):
    if len(pair)<2:return '단회',state
    i,j=map(band,pair)
    if i!=j:return '불연속',state
    if not i:return ('해제' if state and state!='없음' else '평시' if state=='없음' else '기준미만'),'없음'
    target=B[i]['name']
    return ('신규' if state=='없음' else '동일' if state==target else '단계변경' if state else '충족'),target

def management_fact(g,r,e):
    s=g['site'];meta=config.SITE_META[s];name=meta['name'];k=g['kind'];m=r['management']
    stage=g['stage'];v=[x['value'] for x in r['supplied_values']]
    municipal=s in M['municipal'];rapid=s in M['rapid'];weir=meta['kind']==config.WEIR_SITE
    p=dict(site=s,stage=stage,measurements=v,role=g.get('role'),manual=M['edition'],effective_from=None,cutoff=g['cutoff'],pdf_sha256=M['pdf_sha256'],parsed_sha256=M['parsed_sha256'],sections={})
    def cite(*keys):
        for key in keys:p['sections'][key]=M['sections'][key]
    def done(*words):
        return list(words),p
    if not g['cutoff'] or g['cutoff']<M['available']:
        return done(f"{name}의 요청 기준일에는 {M['edition']}을 소급 적용할 수 없어 이 판본으로 경보 요건이나 조치를 판단하지 않았습니다.")
    for path,digest in [(config.DOCS_DIR/M['pdf'],M['pdf_sha256']),(config.PARSED_DOCS_DIR/M['document'],M['parsed_sha256'])]:
        if not path.is_file() or version(path)!=digest:return done(f"{name}의 관리기준을 대조할 매뉴얼 원본 또는 검증본의 판본을 확인할 수 없어 판정을 보류합니다.")
    cite('weir' if weir else 'sites')
    p['retrieved']=[d['id'] for d in e.get('documents',[]) if d['doc']==M['document'] and d.get('parsed_sha256')==M['parsed_sha256']]
    if k=='scope':
        if weir:
            return done(f"{name}는 조류관찰지점으로 경보를 발령하지 않습니다(표 5).",f"{name}는 조류관찰지점으로 분류돼 경보 발령 대상에서 제외됩니다(표 5).")
        if not v:
            return done(f"{name}의 상수원 구간 분류는 표 4에 근거합니다.")
        return done(f"{name} 지점은 상수원 구간의 조류경보지점입니다(표 4).")
    if k=='exclude_prediction':
        cite('bands');p['excluded_forecast']=g['values']
        return done('다음 주 예측값('+', '.join(g['values'])+')은 실제로 측정한 값이 아니므로 두 번째 실측으로 셀 수 없습니다.')
    readings=' → '.join(literal(x) for x in v)+' cells/mL'
    if weir:
        if k=='decision':return done(f'제시한 {readings}에는 상수원 경보 발령 기준을 적용하지 않습니다.')
        cite('mix','normal','timing','notice','fields','report')
        return done('평시 주 1회, 시행계획에 따라 조사합니다. 가장 깊은 지점을 중심으로 좌·중·우 세 곳의 수심 50 cm 이내에서 채수해 혼합합니다(§2.5.1.3). 유해남조류 세포수와 클로로필 a 등을 분석하며 냄새물질과 조류독소는 권고 항목입니다. 확정 결과는 해당 주 수요일까지 물환경정보시스템에 입력하고 관리기관 등 관계기관에 공문으로 보고합니다(§4.1~4.3).')
    if v:
        cite('bands');state=stage
        for i in range(max(1,len(v)-1)):
            pair=v[i:i+2];action,new=transition(pair,state)
            if k=='decision' and i+1==g['index']:break
            if i<len(v)-2:state=new
        p['decision']=dict(initial=stage,prior=state,assumed=new,action=action,pair=pair,intervals=[B[band(x)] for x in pair])
        j=band(pair[-1]);interval_text=interval(j)
        if k=='decision':
            prefix=(f"{name} {i+1}차 조사 직후 " if len(v)>2 else name+'에서 ')+' → '.join(literal(x) for x in pair)+' cells/mL'
            if action=='단회':
                label=B[j]['name']
                return done(prefix+f'는 {label} 구간이지만 실측이 한 번뿐이므로 연속 2회 요건을 충족하지 않습니다(표 6).')
            if action=='불연속':
                tail=' 미발령 상태에서 신규 경보를 발령할 요건을 충족하지 않습니다.' if state=='없음' else f" 기존 {state} 경보의 해제 요건인 2회 연속 {interval(0)}도 충족하지 않습니다." if state else ''
                return done(prefix+f'는 각각 {interval(band(pair[0]))}, {interval_text}에 해당해 같은 구간의 연속 2회가 아닙니다(표 6).'+tail+(f' 다음 조사에서도 {interval_text} 구간에 해당하는지 확인합니다.' if len(v)>2 and i<len(v)-2 else ''))
            if not j:
                outcome={'해제':f'기존 {state} 경보의 해제 요건을 충족합니다','평시':'발령 중인 경보가 없어 해제할 대상도, 신규 발령 사유도 없습니다','기준미만':'이미 발령 중일 때에만 해제 요건에 해당합니다'}[action]
                return done(prefix+f'는 연속 두 번 모두 {interval_text}입니다. '+outcome+'(표 6).')
            verb={'신규':'신규 발령','동일':'동일 단계','단계변경':'단계 변경','충족':'발령'}[action]
            summary=f'{new} {verb}의 수치 요건을 충족합니다(표 6).'
            return done(prefix+f'는 2회 연속 {interval_text} 구간에 해당하므로 '+summary,
                        prefix+f'는 두 차례 모두 {interval_text}이므로 '+summary)
    else:action='기발령';new=stage
    if v and not weir:cite('bands')
    role=g['role'];parts=[]
    if action in ('단회','불연속','평시','기준미만'):
        cite('normal','timing','notice','report')
        if state in ('없음',None):parts.append('조사 결과를 발령기관에 보고하고 평시 주 1회 감시를 계속합니다.')
        if j:parts.append(f"다음 공식 조사에서 유해남조류 세포수가 다시 {interval(j)} 구간에 해당하는지 확인합니다.")
        else:parts.append('다음 조사에서도 유해남조류 세포수의 변화를 확인합니다.')
        if state not in ('없음',None):parts.append('공식 변경 전까지 기존 단계의 조치를 계속합니다.')
    elif action=='해제':
        cite('release','normal');parts.append('조사기관은 결과를 발령기관에 신속히 통보합니다. 발령권자가 해제를 결정하면 대중매체 등을 통해 알리고 평시 주 1회 감시로 돌아갑니다(표 10).')
    elif new=='관심':
        cite('watch')
        if action=='신규':parts.append('조사 결과를 발령권자에게 통보해 관심 단계 발령을 검토하도록 합니다.')
        if rapid:
            cite('fast','notice','publish')
            parts.append('신속 분석 지점이므로 채수 당일 현장 항목과 유해남조류 세포수를 발령기관과 관계기관에 메모로 먼저 보고합니다(§4.1).')
        if role in ('general','survey'):parts.append('관심 발령 시 조사기관은 주 1회 이상 채수해 남조류 세포수와 클로로필 a를 분석하고 발령기관에 신속히 통보합니다(표 7).')
        if role in ('general','surface'):parts.append('수면관리자는 취수구와 조류가 심한 곳에 차단막 설치 등 제거 조치를 합니다.')
        if role in ('general','plant'):parts.append('취·정수장 관리자는 활성탄·오존 처리 등 정수처리를 강화합니다.')
        if role in ('general','issuer'):parts.append('발령기관은 관심 경보를 발령하고 주변 오염원을 지도·단속합니다.')
        if role=='general':parts.append('홍수통제소와 한국수자원공사는 댐·보 여유량을 확인해 알리고, 한국환경공단은 자동측정자료 모니터링과 조류 예방·제거 지원을 맡습니다.')
    elif new=='경계':
        if action=='신규':parts.append('조사기관은 결과를 발령권자에게 보고하며 발령권자는 경계 발령을 검토합니다. 발령 시 다음 조치를 적용합니다.')
        if role in ('general','survey'):
            cite('owner','sample','timing','notice','report','agency')
            if municipal:parts.append('조사기관의 분석 시료는 하천에서 채취한 물로, 정수와 구분하면 원수에 해당합니다. 다만 §1.1이 ‘원수’로 명시한 범위는 환경부 관리 대상이며 서울시 관할은 표 2의 조사기관과 표 8의 업무를 함께 해석했습니다.')
            else:parts.append('조사기관은 원수의 남조류 독소를 분석합니다(§1.1).')
            parts.append('채취일 간격을 일정하게 유지하면서 시료를 주 2회 이상 채취·분석하고, 남조류 세포수·클로로필 a·냄새물질·독소를 확인합니다(표 8). 표에는 항목별로 별도의 분석 주기가 명시되지 않습니다.')
            if municipal:parts.append('이 지점의 조사기관인 서울물연구원은 발령기관인 서울시와 관계기관(환경부·국립환경과학원)에 결과를 신속히 보고합니다.')
            else:parts.append('조사기관은 시험 결과를 발령기관에 신속히 통보하고 환경부와 국립환경과학원 한강통합물환경센터에도 보고합니다.')
            if rapid:
                cite('fast','intake','publish')
                parts.append('신속 분석 지점이므로 발령 단계와 관계없이 취수구가 있는 쪽에서 취수구로부터 약 50 m 떨어진 곳의 상층(표면 포함 50 cm 이내)과 수심의 1/3·2/3에서 채수해 혼합합니다. 수심 2 m 미만이면 상층과 1/3만 혼합합니다(§2.5.1.1.2). 채수 당일 현장 항목과 유해남조류 세포수를 발령기관과 환경부·국립환경과학원 한강통합물환경센터에 메모로 먼저 보고합니다. 유해남조류 세포수와 발령 현황은 당일 물환경정보시스템에 공개됩니다(§4.1~4.2).')
            elif g['procedure']:
                cite('river');parts.append('일반 하천은 경계 이상에서 최심부를 중심으로 좌·중·우의 상·중·하층 시료를 혼합합니다(§2.5.1.1.1).')
            parts.append('확정 자료는 해당 주 수요일까지 물환경정보시스템에 입력하고 관계기관에 공문으로 보고합니다(§4.1~4.3).')
        if role in ('plant','general'):
            cite('plant')
            parts.append('취·정수장 관리자의 독소 분석 대상은 정수입니다. 취수구를 조류 증식 수심 이하로 옮기고 활성탄·오존 처리 등 정수처리를 강화합니다(표 8).')
        if role in ('surface','general'):
            cite('surface');parts.append('수면관리자는 취수구와 조류가 심한 지역에 차단막 설치 등 제거 조치를 합니다.')
        if role in ('issuer','general'):
            cite('issuer');parts.append('발령기관은 경계 발령·홍보, 오염원 단속 강화와 친수활동 등 자제 권고를 담당합니다(표 8 계속).')
        if role=='general':
            cite('issuer')
            parts.append('홍수통제소와 한국수자원공사는 기상·수문 상황에 따라 방류량을 산정하며 한국환경공단은 시설 점검과 하천의 조류 제거 등을 지원합니다(표 8 계속).')
    else:parts.append('해당 단계의 기관별 상세 조치는 이 근거 범위에서 확인하지 못했습니다.')
    if v:parts.append('실제 발령·해제는 기상상황을 고려한 발령권자의 판단에 따릅니다. 여기서는 제시한 조건만 검토했습니다.')
    text=' '.join(parts)
    if not v:
        return done(f'{name}에 {stage} 경보가 발령된 경우 {text}',
                    f'{name}에서 {stage} 경보가 발령되면 {text}')
    return done(text)
