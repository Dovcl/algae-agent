"""Replay the reported dialogue with real EXAONE/TFT (requires local Ollama).

Run from MODEL_C4_V2: .venv/bin/python -B tests/replay_conversation.py
Separate from offline unittest discovery because this loads the live models.
"""
import hashlib
import html
import json
from datetime import date
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import config
from assistant import Assistant


def main():
    destination=config.LOG_DIR/'v2_conversation_fix_20261028.jsonl'
    report=config.ROOT/'QUESTIONS/C4_v2/C4_V2_대화수정검증_20261028.html'
    bot=Assistant(clock=lambda:date(2026,10,28))
    rows=[]
    def turn(message,intent,status,asof=None,task_status=None):
        response=bot.ask(message)
        request=response.data['request'];record=response.data.get('record',{})
        row={'message':message,'response':response.text,'request':request,
             'parse':response.data['llm_parse'],'task_status':record.get('task_status'),
             'evidence':record.get('evidence'),
             'expected':{'intent':intent,'status':status,'asof':asof,'task_status':task_status}}
        checks=[request['intent']==intent,request['status']==status]
        if asof:checks.extend([request['site']=='CS',request['time']['asof']==asof])
        if task_status:checks.append(record.get('task_status',{}).get(intent)==task_status)
        if intent=='scenario':
            checks.extend([request['target_variable']=='Cyanocell',len(request['scenario_changes'])==1,
                           request['scenario_changes'][0]['variable']=='TN',request['scenario_changes'][0]['value']==0.9])
        row['passed']=all(checks);rows.append(row)
        with destination.open('a',encoding='utf-8') as f:f.write(json.dumps(row,ensure_ascii=False,default=str)+'\n')
        print(json.dumps({'turn':len(rows),'message':message,'passed':row['passed'],
                          'intent':request['intent'],'status':request['status'],
                          'task_status':record.get('task_status'),'response':response.text},ensure_ascii=False),flush=True)
        assert row['passed'],row

    destination.parent.mkdir(parents=True,exist_ok=True);destination.write_text('',encoding='utf-8')
    turn('안녕','control','ready')
    turn('지금 칠서 조류 농도','observation','ready',task_status='unavailable')
    turn('그럼 다음주 조류 농도','forecast','clarify')
    turn('2023-06-08','forecast','ready','2023-06-08','unavailable')
    turn('2023-06-05','forecast','ready','2023-06-05','complete')
    turn('그럼 tn이 10% 감소하면?','scenario','clarify','2023-06-05')
    turn('모두 바꾸자','scenario','ready','2023-06-05','complete')
    turn('2023-06-08일 기준 tn이 10% 감소하면 다음주 조류 농도는?','scenario','clarify','2023-06-08')
    turn('칠서','scenario','clarify','2023-06-08')
    turn('2주 입력 모두','scenario','ready','2023-06-08','unavailable')
    turn('2023-06-05','scenario','ready','2023-06-05','complete')
    # New question and interrupted slot completion, including the user's typo.
    turn('/reset','control','ready')
    turn('칠서 2023-06-05 TN이 10% 감소하면 다음주 조류 농도는?','scenario','clarify','2023-06-05')
    turn('모두 바꾸지 마','scenario','clarify','2023-06-05')
    turn('다음 주 예측\\','scenario','clarify','2023-06-05')
    turn('ㄱ다음주 예측','scenario','clarify','2023-06-05')
    # This phrasing deliberately needs the semantic completion call.
    turn('두 번의 입력 시점 전부에 적용해 주세요','scenario','ready','2023-06-05','complete')
    assert rows[-1]['parse'].get('completion'), 'Semantic completion was not exercised'
    source={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in config.MODEL_DIR.glob('*.py')}
    destination.with_suffix('.manifest.json').write_text(json.dumps({'source_sha256':source,'turns':len(rows),'passed':True},indent=2),encoding='utf-8')
    body='\n'.join(f"<article><h2>{i}. {html.escape(row['message'])}</h2><p>통과 · {row['request']['intent']} / {row['request']['status']}</p><pre>{html.escape(row['response'])}</pre></article>" for i,row in enumerate(rows,1))
    report.write_text('<!doctype html><html lang="ko"><meta charset="utf-8"><title>C4 V2 대화 수정 검증</title>'
        '<style>body{font-family:sans-serif;max-width:1000px;margin:40px auto;padding:20px;line-height:1.7;background:#f5f7fa}article{background:white;padding:24px;margin:20px 0;border-radius:12px}pre{white-space:pre-wrap}h2{font-size:18px}</style>'
        f'<h1>C4 V2 대화 수정 검증 · 2026-10-28</h1><p>실제 EXAONE/TFT 연결 · {len(rows)}턴 통과. 오늘은 2026-10-28로 고정. 예측값은 연구용 잠정값.</p>'+body+'</html>',encoding='utf-8')
    print('Report: '+str(report),flush=True)


if __name__=='__main__':main()
