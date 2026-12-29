"""Conversational C4 V4 coordinator: retain requests, clarify, route, and record."""
from dataclasses import dataclass,field
from datetime import datetime
from zoneinfo import ZoneInfo
import json
import time
import config
import query_runtime as runtime
import c4_pipeline as c4
from conversation_state import ConversationState
from question_understanding import Understanding,sites_in,DATE_RE,parse_changes
from scenario_conditions import describe_change,review_conditions
from llm_client import structured
from request_types import today

HELP_TEXT='''관측값 조회, 다음 주 농도 예측, 관리문서 안내, 조건 변경 예측을 도와드립니다.
예: “칠서의 가장 최근 유해남조류 관측값은?”
    “칠서 2023-06-12 기준 다음 주 농도는?”
    “칠서 유해남조류가 15000 cells/mL일 때 조치는?”
    “칠서 2023-06-12 기준 최근 2주 수온이 모두 2℃ 높았다면 다음 주 농도는?”
    “칠서와 해평의 2023년 6월 수온과 총인 월별 평균은?”
    “그럼 7월은?” → “총질소도 추가해줘” → “해평은 빼고”
    “칠서 2023-06-05와 2023-06-12 수온과 총인 관측값”
지점이나 날짜를 나누어 말씀하셔도 이어서 처리합니다.
예측 뒤 “그럼 TN이 10% 감소하면?”으로 조건을 바꾸고, 적용 기간 질문에 “2주 입력 모두”로 답할 수 있습니다.
시나리오 뒤 “TP도 20% 감소로 추가해줘”, “TN 조건 빼줘”, “변경 없이 기본 예측”으로 수정할 수 있습니다.
관리 질문 뒤 “관리문서는 현재 기준으로”라고 하면 농도 시점은 유지하고 문서 조회 기준일만 바꿉니다.
녹조·남조류·영양염류의 개념도 등록 문서 근거로 안내합니다. 정치 뉴스·스포츠·일반 상식은 지원 범위 밖입니다.
/근거 또는 /evidence 상세 관측·계산·문서 원문, /debug [on|off] 개발 정보,
/sites 지점 목록, /state 현재 요청, /packet 원본 근거 패킷, /truth on|off 사후 평가,
/excel on [경로]|off 기록, /reset 초기화, /quit 종료'''

@dataclass
class Response:
    text:str
    intent:str
    data:dict=field(default_factory=dict)

    @property
    def answer_text(self):return self.data.get('presentation',{}).get('answer_text',self.text)
    @property
    def screen_text(self):return self.data.get('presentation',{}).get('text',self.text)

class Assistant:
    def __init__(self,policy='strict',show_truth=False,*,classifier=structured,selector=structured,clock=today,executor=None,answer_writer=c4._DEFAULT_WRITER,controller=c4._DEFAULT_CONTROLLER):
        self.state=ConversationState();self.understanding=Understanding(classifier,clock)
        self.selector=selector;self.executor=executor;self.index=None
        self.answer_writer=answer_writer
        self.controller=controller
        self.policy='strict';self.show_truth=show_truth;self.last_packet=None
        self.default_asof=None;self.recorder=None;self.turn=0
        self.last_response=None
        self.session=datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y%m%d-%H%M%S')

    @property
    def site(self):return (self.state.pending_request or self.state.last_completed_request or {}).get('site')
    @property
    def asof(self):
        t=(self.state.pending_request or self.state.last_completed_request or {}).get('time',{})
        return t.get('asof') or t.get('observation_date')

    def parse(self,message):return self.understanding.parse(message,self.state,self.default_asof)

    def ask(self,message,progress=lambda _:None, *, deadline=None):
        with runtime.question(progress, deadline):
            return self._ask(message, progress)

    def _ask(self, message, progress):
        start=time.monotonic();self.turn+=1;runtime.stage('요청 해석 중...')
        request=self.parse(message)
        blocked = runtime.failure()
        if blocked and request['status'] != 'ready':
            raise blocked
        d={'request':request,'intent':request['intent'],'site':request['site'],
           'asof':request['time']['asof'] or request['time']['observation_date'],
           'question':message,'llm_parse':self.understanding.last_parse}
        if request['intent']=='control':
            if message.strip()=='/reset':self.reset();text='대화 맥락을 초기화했습니다.'
            elif 'scenario_review' in request['notices']:
                text=review_conditions(self.state.last_record,parse_changes(message))
                d['reference_request_id']=(self.state.last_record or {}).get('request_id')
            elif 'greeting' in request['notices']:text='안녕하세요. 어느 지점의 관측값이나 예측이 궁금하신가요? 관리 조치와 조건 변경 예측도 물어보실 수 있습니다.'
            elif 'thanks' in request['notices']:text='천만에요. 물환경 정보가 더 필요하면 이어서 질문해 주세요.'
            elif 'smalltalk' in request['notices']:text='질문을 기다리고 있어요. 궁금한 물환경 관측값이나 예측을 말씀해 주세요. 필요한 지점이나 날짜가 빠지면 이어서 여쭤볼게요.'
            elif '지점' in message or message.strip()=='/sites':text=self.sites_text()
            else:text=HELP_TEXT.split('/근거 또는 /evidence', 1)[0].rstrip() if runtime.web_interface() else HELP_TEXT
            response=Response(text,'control',d)
        elif request['intent']=='out_of_scope':
            self.state.remember(request)
            text='\n'.join(i['message'] for i in request['issues'])
            if self.state.pending_request or self.state.last_completed_request:text+='\n진행 중이던 물환경 질문의 지점·날짜·조건은 유지했습니다.'
            response=Response(text,'out_of_scope',d)
        elif request['status']!='ready':
            self.state.remember(request)
            text='\n'.join(request['clarification_questions']) if request['status']=='clarify' else '\n'.join(i['message'] for i in request['issues'])
            if request['status']=='clarify' and request['intent']=='scenario':
                context=[]
                if request['site']:context.append(config.SITE_META[request['site']]['name'])
                if request['time']['asof']:context.append(request['time']['asof']+' 기준')
                for c in request['scenario_changes']:
                    context.append(describe_change(c))
                if context:text='조건 변경 예측: '+' · '.join(context)+'\n'+text
            response=Response(text,request['status'],d)
        else:
            if runtime.web_interface():
                progress('요청 작업: ' + ','.join(request['tasks']))
            else:
                progress('필요한 작업을 확인했습니다')
            rec=c4.execute(request,self.index,self.state.last_record,self.show_truth,self.selector,self.executor,answer_writer=self.answer_writer,controller=self.controller)
            self.last_packet=rec['packet'];self.state.remember(request,rec)
            d['record']=rec
            # Preserve the explicit no-writer programmatic diagnostics channel.
            diagnostic=rec.get('template_answer',{}).get('display_text') if self.selector is None and self.answer_writer is c4._DEFAULT_WRITER else None
            response=Response(diagnostic or rec['display_text'],request['intent'],d)
        from presentation import build
        response.data['presentation']=build(response)
        self.last_response=response
        config.LOG_DIR.mkdir(parents=True,exist_ok=True)
        log={'session':self.session,'turn':self.turn,'message':message,'request':request,'response_intent':response.intent,
             'response':response.text,'screen_response':response.screen_text,'screen_validation':response.data['presentation']['validation'],
             'parse':self.understanding.last_parse,'seconds':round(time.monotonic()-start,2)}
        with (config.LOG_DIR/'dialogues_v4.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(log,ensure_ascii=False,default=str)+'\n')
        if self.recorder:
            try:progress('엑셀 기록: '+str(self.recorder.record(message,response,self.session,self.turn,self.policy,round(time.monotonic()-start,2))))
            except OSError as exc:progress(f'엑셀 기록 실패: {exc}')
        return response

    def reset(self):self.state.reset();self.last_packet=None;self.last_response=None
    def evidence_text(self):
        from presentation import evidence_text
        return evidence_text(self.last_response)
    def debug_text(self):
        from presentation import debug_text
        return debug_text(self.last_response)
    def start_excel(self,path=None):
        from excel_log import ExcelRecorder
        self.recorder=ExcelRecorder(path);return self.recorder.path
    def stop_excel(self):self.recorder=None
    def sites_text(self):
        from observation_catalog import registry
        return '\n'.join(f"{code}: {m['name']} · 관측 변수: {', '.join(m['columns'])}" for code,m in registry().items())

# Public compatibility helpers for experiment/export tools.
def format_site_answer(record):return record['display_text']
def cited_sources(record):return record.get('generated_citations',record.get('citations',[]))
def site_warnings(record):return [f'{k}: {v}' for k,v in record.get('task_status',{}).items() if v!='complete']
def find_site(text):
    names=sites_in(text);return names[0] if len(names)==1 else None
def find_date(text):
    from datetime import date
    m=DATE_RE.search(text)
    if not m:return None
    try:return date(*map(int,m.groups())).isoformat()
    except ValueError:return None
