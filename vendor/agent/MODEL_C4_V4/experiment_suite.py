"""Collect real C4 V4 responses with requests, plans, task outcomes and source versions.

Natural rows use conversational interpretation. Structured scenario rows explicitly
select the Python scenario API and are labelled separately.
"""
from __future__ import annotations
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import html
import json
import math
import os
from pathlib import Path
import sys
import time
import traceback
import urllib.request
from zoneinfo import ZoneInfo

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import config

KST = ZoneInfo('Asia/Seoul')
DEFAULT_QUESTIONS = config.ROOT / 'QUESTIONS/C4_v2/C4_V2_최종검증_질문_20261028.json'
TYPE_NAMES = ('조회', '예측', '관리', '시나리오')
QCOLS = [('id','질문 ID'),('type','유형'),('question','질문'),('mode','실행 방식'),
         ('site','지점 코드'),('asof','기준일'),('variable','관측 변수'),('lookup','관측 기준'),
         ('changes','가정 입력(JSON)'),('expected_route','기대 경로'),
         ('expected_status','기대 동작'),('note','설계 평가 메모')]
RCOLS = ['질문 ID','유형','질문','실행 방식','실행 상태','실제 의도','해석된 지점','해석된 기준일',
         '기대 동작','LLM 답변','권고','근거 출처','화면 답변','기준 TFT 예측값','변경 TFT 예측값',
         '예측 대상일','시나리오 변화율 (%)',
         '관측 참조값(사후 조회)','사용자 제공값 처리 등 검토 사항','자동검사','자동검사 상세',
         '실제값(사후 평가)','소요 시간 (초)','입력 토큰','출력 토큰','오류',
         '평가: 질문 충족 (1-5)','평가: 근거 적절성 (1-5)','평가 메모']
EVAL = RCOLS[-3:]
BANNER = ('실행 엔진: C4 V4 4.0. 대화 상태·네 유형 라우터·서비스·검증 출력 연결. '
          '문서 발행일 필터는 strict이며 규정 유효기간과 공식 연속 측정 절차는 미확인. '
          '공식 경보 발령을 확정하지 않음. TFT는 성능 재현 확인 전 잠정값. '
          'structured_scenario는 명시적 API 실험이며 자연어 해석 시험이 아님. '
          'answered는 정답 판정이 아니며 partial/unavailable/unsupported를 별도로 기록.')


def now(): return datetime.now(KST).isoformat(timespec='seconds')
def dumps(value): return json.dumps(value, ensure_ascii=False, default=str, allow_nan=False)
def safe(value):
    if isinstance(value, dict): return {k:safe(v) for k,v in value.items()}
    if isinstance(value, (list,tuple)): return [safe(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value): return None
    return value

def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()


def load_questions(path):
    path=Path(path)
    if path.suffix.lower()=='.json':
        questions=json.loads(path.read_text(encoding='utf-8'))['questions']
    elif path.suffix.lower()=='.xlsx':
        wb=load_workbook(path,read_only=True,data_only=False)
        try:
            ws=wb['질문지']; rows=ws.iter_rows(values_only=True); header=next(rows)
            mapping={name:i for i,name in enumerate(header) if name}
            missing=[name for _,name in QCOLS if name not in mapping]
            if missing: raise ValueError('질문지 열 누락: '+', '.join(missing))
            questions=[]
            for values in rows:
                if not values or not values[mapping['질문 ID']]: continue
                q={key:values[mapping[name]] for key,name in QCOLS}
                q['changes']=json.loads(q['changes'] or '[]')
                for key in ('note','expected_route'): q[key]=q[key] or ''
                questions.append(q)
        finally: wb.close()
    else: raise ValueError('질문 파일은 JSON 또는 이 실행기가 만든 XLSX 형식이어야 합니다.')
    ids=set()
    supported={'TP','TN','WT','Chla','Cyanocell','Temp','Forecast_Temp','Prec','Discharge','WL'}
    for q in questions:
        if not q.get('id') or q['id'] in ids: raise ValueError('질문 ID 누락/중복')
        ids.add(q['id'])
        if q.get('type') not in TYPE_NAMES: raise ValueError(f"{q['id']}: 잘못된 유형")
        if not isinstance(q.get('question'),str) or not q['question'].strip(): raise ValueError('빈 질문')
        if q.get('mode') not in ('natural','structured_scenario'): raise ValueError('지원하지 않는 실행 방식')
        if q.get('site') and q['site'] not in config.SITE_META: raise ValueError('알 수 없는 지점')
        if q.get('asof'): datetime.strptime(str(q['asof']), '%Y-%m-%d')
        if q['mode']=='structured_scenario':
            if not q.get('site') or not q.get('asof') or not q.get('changes'): raise ValueError('시나리오 입력 누락')
            for c in q['changes']:
                if set(c)!={'var','op','value'} or c['var'] not in supported or c['op'] not in ('set','add','mul'):
                    raise ValueError('지원하지 않는 시나리오 변경')
                if isinstance(c['value'],bool) or not isinstance(c['value'],(int,float)) or not math.isfinite(c['value']):
                    raise ValueError('시나리오 값 오류')
    if not questions: raise ValueError('질문이 없습니다.')
    return questions


def cell_value(value):
    if isinstance(value,(dict,list)): value=dumps(safe(value))
    if isinstance(value,str) and len(value)>32000: value=value[:31920]+' … [전체 내용은 실행 JSONL 참조]'
    return value


def append(ws,values):
    ws.append([cell_value(v) for v in values])
    for cell in ws[ws.max_row]:
        if isinstance(cell.value,str): cell.data_type='s'
        cell.alignment=Alignment(vertical='top',wrap_text=True)


def style_sheet(ws,widths=None):
    ws.freeze_panes='D2'; ws.auto_filter.ref=ws.dimensions
    for c in ws[1]:
        c.font=Font(name='맑은 고딕',bold=True,color='FFFFFF')
        c.fill=PatternFill('solid',fgColor='193650')
        ws.column_dimensions[c.column_letter].width=(widths or {}).get(c.value,18)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.font=Font(name='맑은 고딕',size=10)
            if ws.cell(1,c.column).value in EVAL:c.fill=PatternFill('solid',fgColor='FFF0CB')


def atomic_save(wb,path):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name('.'+path.stem+'.tmp.xlsx')
    try:
        wb.save(tmp);os.replace(tmp,path)
    finally:
        if tmp.exists():tmp.unlink()


def question_sheet(wb,questions):
    ws=wb.create_sheet('질문지');append(ws,[name for _,name in QCOLS])
    for q in questions:append(ws,[q.get(key) for key,_ in QCOLS])
    style_sheet(ws,{'질문':72,'가정 입력(JSON)':45,'설계 평가 메모':50,'기대 경로':25})


def prepare(path,questions):
    if path.exists(): raise FileExistsError(f'기존 질문지를 덮어쓰지 않습니다: {path}')
    wb=Workbook();wb.remove(wb.active);question_sheet(wb,questions)
    ws=wb.create_sheet('안내');append(ws,['항목','내용'])
    for k,v in [('목적','조회·예측·관리·시나리오 각 10개, 총 40문항'),('실행 엔진',BANNER),
                ('수정 방법','질문지의 질문·참조 메타데이터를 수정할 수 있습니다. natural 모드는 지점·날짜 메타데이터를 LLM 파서에 강제하지 않습니다.'),
                ('실행','./run_c4_v4.sh experiment --questions QUESTIONS/C4_v2/C4_V2_유형별질문_20261028.xlsx'),
                ('시나리오','가정 입력(JSON)의 var/op/value를 명시합니다. structured_scenario는 입력 변경을 직접 실행합니다.'),
                ('평가','사람 평가 열은 자동으로 채우지 않습니다. 지원 불가·되묻기 질문은 그 동작이 기대 결과입니다.')]:append(ws,[k,v])
    style_sheet(ws,{'항목':20,'내용':110});atomic_save(wb,path)


def observation_reference(q,fs):
    if q['type']!='조회' or not q.get('site') or not q.get('variable'):return None
    df=fs.load_site_csv(q['site']); cols=[c for c in df.columns if c.startswith(q['variable']+'_')]
    if len(cols)!=1:return {'status':'ambiguous_column','columns':cols}
    col=cols[0]
    if q.get('lookup')=='latest':
        rows=df[df.index <= now()[:10]][col].dropna()
        if rows.empty:return {'status':'missing'}
        d,v=rows.index[-1],rows.iloc[-1]
    else:
        import pandas as pd
        d=pd.Timestamp(q['asof'])
        if d not in df.index:return {'status':'date_absent','date':q['asof'],'column':col}
        v=df.loc[d,col]
    return safe({'status':'observed' if not fs.pd.isna(v) else 'missing','date':str(d.date()),'column':col,'value':float(v)})


def execute_question(q,bot,c4,fs,format_answer,cited_sources):
    start=time.monotonic();record={'id':q['id'],'type':q['type'],'question':q['question'],'mode':q['mode'],'started_at':now(),'status':'error'}
    try:
        if q['mode']=='structured_scenario':
            result=c4.run(q['site'],q['asof'],q['question'],policy=bot.policy,index=bot.index,scenario=q['changes'],truth=False)
            ans=result.get('answer')
            # Do not use the legacy site formatter: it labels F1 as the headline even for F2.
            screen=(ans or {}).get('answer') or result.get('raw_output','')
            actual='scenario';site=q['site'];asof=q['asof'];data={'record':result}
        else:
            bot.reset();bot.default_asof=None
            response=bot.ask(q['question'],progress=lambda _:None)
            data=response.data; result=data.get('record');actual=response.intent
            site=data.get('site');asof=data.get('asof');screen=response.text
            ans=result.get('answer') if result else data.get('answer')
        record.update(actual_intent=actual,parsed_site=site,parsed_asof=asof,display_text=screen,
                      llm_answer=(ans or {}).get('answer'),recommendations=(ans or {}).get('recommendations',[]),
                      parsed_request={k:v for k,v in data.items() if k in ('intent','site','asof','question','llm_parse','request')})
        if result:
            record.update(backend_record=result,packet=result.get('packet',''),checks=result.get('checks',{}),
                          citations=cited_sources(result),tokens=result.get('tokens',{}))
            record['status']=result.get('status', 'answered' if ans is not None else 'invalid_output')
        else:
            record.update(packet=data.get('packet',''),citations=data.get('sources',[]),checks={},
                          document_warnings=data.get('warnings',[]),tokens=data.get('tokens',{}),document_answer=ans)
            record['status']=actual if actual in ('clarify','error','unsupported') else 'answered'
        # Reference is collected after all model calls and is never inserted into their packet.
        record['observation_reference']=observation_reference(q,fs)
    except Exception as e:
        record.update(error=f'{type(e).__name__}: {e}',traceback=traceback.format_exc())
    record['seconds']=round(time.monotonic()-start,2);record['finished_at']=now()
    return safe(record)


def row_for(q,r):
    backend=r.get('backend_record') or {};ev=backend.get('evidence',{})
    base=ev.get('forecast') or {};scn=ev.get('scenario_forecast') or {};used=scn or base
    b=base.get('q_cells',{}).get('q0.5');s=scn.get('q_cells',{}).get('q0.5')
    checks=r.get('checks') or {};bools=[v for v in checks.values() if isinstance(v,bool)]
    result=('통과(수치 렌더링·원문 인용 범위)' if all(bools) else '주의') if bools else '해당 없음'
    warnings=[q.get('note','')]
    if q['type']=='조회' and r.get('actual_intent')=='site_risk':warnings.append('조회 질문에도 TFT·문서가 포함되는 기존 경로 사용')
    if q['type']=='관리' and r.get('actual_intent')=='site_risk':warnings.append('지점 관리 질문에 기존 TFT 기반 경로 사용; 사용자값 반영 여부 수동 확인')
    if base.get('input_mismatch'):warnings.append('모델 입력 열 불일치: '+str(base['input_mismatch']))
    if q['expected_status']!='실행 가능':warnings.append('기대 동작: '+q['expected_status']+'; 실제 처리와 대조 필요')
    if scn:warnings.append('자연어 해석 우회: 지정 changes를 TFT에 직접 적용. 모델 민감도이며 인과효과 아님.')
    vals=[q['id'],q['type'],q['question'],q['mode'],r['status'],r.get('actual_intent'),r.get('parsed_site'),r.get('parsed_asof'),
          q['expected_status'],r.get('llm_answer'), '\n'.join(r.get('recommendations',[])),r.get('citations'),r.get('display_text'),
          b,s,used.get('target_date'),
          None if b in (None,0) or s is None else round(100*(s-b)/b,2),r.get('observation_reference'),
          '\n'.join(w for w in warnings if w),result,checks,backend.get('ground_truth'),r.get('seconds'),
          r.get('tokens',{}).get('prompt'),r.get('tokens',{}).get('output'),r.get('error'),'','','']
    assert len(vals)==len(RCOLS)
    return dict(zip(RCOLS,vals))


def export(output,questions,records,meta):
    prior={}
    if output.exists():
        old=load_workbook(output,read_only=True,data_only=False)
        try:
            if '답변' in old:
                it=old['답변'].iter_rows(values_only=True); headers=next(it)
                for row in it:
                    values=dict(zip(headers,row));prior[values.get('질문 ID')]={k:values.get(k) for k in EVAL}
        finally:old.close()
    wb=Workbook();wb.remove(wb.active);question_sheet(wb,questions)
    ws=wb.create_sheet('답변');append(ws,RCOLS)
    evidence=wb.create_sheet('근거');append(evidence,['질문 ID','분할 번호','근거 패킷 (실제 LLM 입력)'])
    for q in questions:
        if q['id'] not in records:continue
        r=records[q['id']];v=row_for(q,r);v.update(prior.get(q['id'],{}));append(ws,[v.get(k) for k in RCOLS])
        packet=r.get('packet','')
        for i in range(0,len(packet),30000):append(evidence,[q['id'],i//30000+1,packet[i:i+30000]])
    style_sheet(ws,{'질문':65,'LLM 답변':90,'화면 답변':90,'권고':65,'근거 출처':65,'자동검사 상세':65,
                    '사용자 제공값 처리 등 검토 사항':70,'오류':65,'관측 참조값(사후 조회)':40,'평가 메모':40})
    style_sheet(evidence,{'질문 ID':14,'분할 번호':12,'근거 패킷 (실제 LLM 입력)':130})
    summary=wb.create_sheet('요약',0);append(summary,['유형','질문 수','처리 수','답변 생성','되묻기','오류/형식 실패','부분 완료','자료/실행 불가','지원 불가','검사 주의','평균 시간(초)'])
    for kind in TYPE_NAMES:
        qs=[q for q in questions if q['type']==kind];rs=[records[q['id']] for q in qs if q['id'] in records]
        statuses=Counter(r['status'] for r in rs)
        bad=sum(any(v is False for v in (r.get('checks') or {}).values()) for r in rs)
        append(summary,[kind,len(qs),len(rs),statuses['answered'],statuses['clarify'],statuses['error']+statuses['invalid_output']+statuses['answer_failed'],statuses['partial'],statuses['unavailable'],statuses['unsupported'],bad,
                        round(sum(r['seconds'] for r in rs)/len(rs),2) if rs else None])
    style_sheet(summary);summary.freeze_panes='B2'
    settings=wb.create_sheet('실험설정');append(settings,['항목','내용']);append(settings,['해석 주의',BANNER])
    for k,v in meta.items():append(settings,[k,v])
    style_sheet(settings,{'항목':28,'내용':130});atomic_save(wb,output)


def export_html(path,questions,records,meta):
    esc=lambda v:html.escape(str(v if v is not None else ''))
    parts=['<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
           '<title>C4 V4 유형별 실험 결과</title><style>body{font:15px/1.8 sans-serif;max-width:1080px;margin:40px auto;padding:0 22px;color:#173048;background:#f6f8fa}h1{font-size:30px}article,section{background:white;padding:22px;margin:18px 0;border:1px solid #dce4ea;border-radius:12px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}small{color:#546779}table{width:100%;border-collapse:collapse}td,th{border:1px solid #dce4ea;padding:9px;text-align:left}.note{background:#fff3db;padding:18px}a{color:#215b9a}summary{cursor:pointer}nav{display:flex;gap:20px}</style>',
           '<h1>C4 V4 유형별 실험 결과</h1><p class="note">'+esc(BANNER)+'</p>',
           '<p>실행 ID: '+esc(meta['run_id'])+' · 처리 '+str(len(records))+'/'+str(len(questions))+'문항</p>',
           '<nav>'+''.join('<a href="#'+str(i)+'">'+k+'</a>' for i,k in enumerate(TYPE_NAMES))+'</nav>']
    for i,kind in enumerate(TYPE_NAMES):
        parts.append('<h2 id="'+str(i)+'">'+kind+'</h2>')
        for q in questions:
            if q['type']!=kind or q['id'] not in records:continue
            r=records[q['id']];v=row_for(q,r)
            parts.extend(['<article><h3>'+esc(q['id'])+' · '+esc(q['question'])+'</h3>',
                          '<p><small>실행: '+esc(q['mode'])+' / 상태: '+esc(r['status'])+' / 실제 의도: '+esc(r.get('actual_intent'))+' / '+esc(r['seconds'])+'초</small></p>',
                          '<pre>'+esc(r.get('llm_answer') or r.get('display_text') or r.get('error'))+'</pre>',
                          '<pre>'+esc('\n'.join(r.get('recommendations',[])))+'</pre>',
                          '<p><strong>평가 메모</strong><br>'+esc(v['사용자 제공값 처리 등 검토 사항'])+'</p>',
                          '<details><summary>근거·자동검사·참조값 확인</summary><pre>'+esc(dumps({'citations':r.get('citations'),'checks':r.get('checks'),'reference_after_call':r.get('observation_reference')}))+'</pre></details></article>'])
    parts.append('<footer>이 보고서는 실제 모델 출력 기록입니다. 자동 검사 통과는 전체 답변의 정확성을 보장하지 않습니다. 원출력·전체 패킷은 실행 JSONL을 참조하세요.</footer></html>')
    tmp=path.with_suffix('.tmp.html');tmp.write_text('\n'.join(parts),encoding='utf-8');os.replace(tmp,path)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--questions',type=Path,default=DEFAULT_QUESTIONS)
    ap.add_argument('--output',type=Path,help='답변 XLSX 경로. 새 파일을 사용하세요.')
    ap.add_argument('--prepare-only',action='store_true',help='질문 XLSX만 생성; LLM 호출 없음')
    ap.add_argument('--ids',nargs='+');ap.add_argument('--resume',action='store_true')
    ap.add_argument('--retry-failed',action='store_true',help='--resume과 함께 오류/JSON 형식/답변 생성 실패 문항만 다시 실행')
    ap.add_argument('--policy',choices=['strict'],default='strict')
    ap.add_argument('--no-autostart',action='store_true')
    args=ap.parse_args();questions=load_questions(args.questions)
    if args.retry_failed and not args.resume:ap.error('--retry-failed는 --resume과 함께 사용하세요.')
    if args.ids:
        unknown=set(args.ids)-{q['id'] for q in questions}
        if unknown:ap.error('없는 질문 ID: '+str(sorted(unknown)))
        questions=[q for q in questions if q['id'] in args.ids]
    if args.prepare_only:
        output=args.output or args.questions.with_suffix('.xlsx');prepare(output,questions);print(output);return
    output=(args.output or config.ROOT/'QUESTIONS'/'C4_v4'/f'C4_V4_유형별실험_{datetime.now(KST):%Y%m%d_%H%M%S}.xlsx').resolve()
    if output==args.questions.resolve():ap.error('질문 원본을 결과 파일로 덮어쓸 수 없습니다.')
    if output.suffix.lower()!='.xlsx':ap.error('--output은 .xlsx여야 합니다.')
    run_dir=config.LOG_DIR/'experiments'/output.stem;run_dir.mkdir(parents=True,exist_ok=True)
    journal=run_dir/'responses.jsonl';meta_path=run_dir/'manifest.json'
    fingerprint=hashlib.sha256(dumps({'questions':questions,'policy':args.policy,'code':{str(p.relative_to(config.MODEL_DIR)):digest(p) for p in [*config.MODEL_DIR.glob('*.py'), *config.MODEL_DIR.glob('specs/*schema.json'), config.MODEL_DIR/'specs/runtime_rule_registry.json']}}).encode()).hexdigest()
    if (output.exists() or meta_path.exists() or journal.exists()) and not args.resume:ap.error('결과가 이미 있습니다. 새 경로 또는 --resume을 사용하세요.')
    records={}
    if args.resume:
        if not meta_path.exists():ap.error('재개할 manifest가 없습니다.')
        meta=json.loads(meta_path.read_text())
        if meta['fingerprint']!=fingerprint:ap.error('질문/설정/코드가 변경되었습니다. 새 결과 경로를 사용하세요.')
        if journal.exists():
            for line in journal.read_text().splitlines():
                if line.strip():
                    r=json.loads(line);records[r['id']]=r
    else:
        resources={}
        for site in sorted({q['site'] for q in questions if q.get('site')}):
            river=next(r for r,sites in config.SITES.items() if site in sites)
            paths=[config.DATA_DIR/river/f'{site}_{river.lower()}_total.csv',*(config.PICKLE_DIR/river/f'{site}_final').glob('*.pt')]
            resources.update({str(p.relative_to(config.ROOT)):digest(p) for p in paths})
        resources.update({str(p.relative_to(config.ROOT)):digest(p) for p in config.INDEX_DIR.iterdir() if p.is_file()})
        resources.update({str((config.DOCS_DIR/name).relative_to(config.ROOT)):digest(config.DOCS_DIR/name)
                          for name in config.DOCUMENTS})
        meta={'run_id':output.stem,'created_at':now(),'fingerprint':fingerprint,'backend':'C4 V4 4.0 runtime',
              'question_file':str(args.questions.resolve()),'question_count':len(questions),'policy':args.policy,
              'llm':config.LLM_MODEL,'embedding':config.EMBED_MODEL,'options':config.LLM_OPTIONS,
              'resource_hashes':resources,'responses_jsonl':str(journal),'output':str(output),
              'truth':'forecast answers: read after LLM call; structured scenarios: not compared to counterfactual truth',
              'default_asof':None,'state_reset_per_question':True,'limitations':BANNER}
        meta_path.write_text(dumps(meta)+'\n',encoding='utf-8')
    for resource,expected in meta['resource_hashes'].items():
        if digest(config.ROOT/resource)!=expected:ap.error('자료/색인 버전 변경. 새 실행 경로를 사용하세요: '+resource)
    export(output,questions,records,meta)
    if len(records)<len(questions) or (args.retry_failed and any(r['status'] in ('error','invalid_output','answer_failed') for r in records.values())):
        import warnings
        warnings.filterwarnings('ignore')
        import c4_pipeline as c4
        import forecast_service as fs
        from assistant import Assistant,format_site_answer,cited_sources
        if args.no_autostart:
            if not c4.server_ready():ap.error('Ollama 서버가 꺼져 있습니다.')
        else:
            from chat import ensure_server
            ensure_server()
        with urllib.request.urlopen(config.OLLAMA_URL+'/api/tags',timeout=10) as f:
            installed=json.load(f)['models']
        selected={}
        for wanted in (config.LLM_MODEL,config.EMBED_MODEL):
            match=next((m for m in installed if m['name']==wanted or m['name']==wanted+':latest'),None)
            if not match:ap.error('설치되지 않은 Ollama 모델: '+wanted)
            selected[wanted]=match.get('digest')
        if 'ollama_model_digests' in meta and meta['ollama_model_digests']!=selected:
            ap.error('Ollama 모델 버전 변경. 새 결과 경로를 사용하세요.')
        meta['ollama_model_digests']=selected
        meta_path.write_text(dumps(meta)+'\n',encoding='utf-8')
        bot=Assistant(policy=args.policy,show_truth=True)
        for number,q in enumerate(questions,1):
            previous=records.get(q['id'])
            if previous and not (args.retry_failed and previous['status'] in ('error','invalid_output','answer_failed')):continue
            print(f'[{number}/{len(questions)}] {q["id"]} {q["type"]} 시작',flush=True)
            r=execute_question(q,bot,c4,fs,format_site_answer,cited_sources)
            r['attempt']=(previous or {}).get('attempt',0)+1
            with journal.open('a',encoding='utf-8') as f:
                f.write(dumps(r)+'\n');f.flush();os.fsync(f.fileno())
            records[q['id']]=r
            export(output,questions,records,meta)
            print(f'[{number}/{len(questions)}] {q["id"]} {r["status"]} {r["seconds"]}s',flush=True)
    export_html(output.with_suffix('.html'),questions,records,meta)
    statuses=Counter(r['status'] for r in records.values())
    print(dumps({'xlsx':str(output),'html':str(output.with_suffix('.html')),'records':str(journal),'statuses':dict(statuses)}),flush=True)
    if statuses['error'] or statuses['invalid_output'] or statuses['answer_failed']:raise SystemExit(2)

if __name__=='__main__':main()
