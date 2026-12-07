"""Live regression for duration/percentage parsing and executed-condition review.

Requires local Ollama: .venv/bin/python -B tests/replay_tp_conditions.py
"""
from pathlib import Path
import hashlib
import html
import json
import math
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import config
from assistant import Assistant


def main():
    bot=Assistant();rows=[]
    log=config.LOG_DIR/'v2_tp_conditions_20261028.jsonl'
    report=config.ROOT/'QUESTIONS/C4_v2/C4_V2_TP조건검증_20261028.html'
    log.parent.mkdir(parents=True,exist_ok=True);log.write_text('',encoding='utf-8')
    def turn(message,intent,status):
        response=bot.ask(message);r=response.data['request']
        row={'message':message,'response':response.text,'data':response.data}
        rows.append(row)
        with log.open('a',encoding='utf-8') as f:f.write(json.dumps(row,ensure_ascii=False,default=str)+'\n')
        print(response.text,flush=True)
        assert (r['intent'],r['status'])==(intent,status)
        return response

    turn('안녕','control','ready')
    turn('칠서 다음주 농도 예측해줘','forecast','clarify')
    base=turn('2023-06-12','forecast','ready').data['record']
    assert base['task_status']['forecast']=='complete'
    result=turn('그럼 이 기간에 tp가 2주동안 10% 증가했으면 예측은 어떻게 돼?','scenario','ready')
    record=result.data['record'];assert record['task_status']['scenario']=='complete'
    assert record['evidence']['forecast']['q_cells']==base['evidence']['forecast']['q_cells']
    change=record['evidence']['scenario_forecast']['applied_changes'][0]
    assert change['variable']=='TP' and change['value']==1.1
    assert change['dates']==['2023-06-05','2023-06-12']
    assert change['columns']==['TP_CS']
    assert all(math.isclose(v['after'],v['before']*1.1) for v in change['values'])
    assert '10% 증가' in result.text and '× 1.1' in result.text
    with patch('assistant.c4.execute',side_effect=AssertionError('review triggered new inference')):
        turn('2주 입력 모두','control','ready')
        answer=turn('TP 10% 증가한게 맞아? 조건을 포함해서 보여줘야지','control','ready')
        assert '네,' in answer.text and '10% 증가' in answer.text
        answer=turn('TP 2% 증가한 게 맞아?','control','ready')
        assert '아닙니다' in answer.text and '10% 증가' in answer.text
        turn('조건을 포함해서 보여줘','control','ready')
    assert bot.state.last_record==record
    manifest={'turns':len(rows),'passed':True,'source_sha256':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in config.MODEL_DIR.glob('*.py')}}
    log.with_suffix('.manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    body=''.join(f'<article><h2>{i}. {html.escape(r["message"])}</h2><pre>{html.escape(r["response"])}</pre></article>' for i,r in enumerate(rows,1))
    report.write_text('<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>C4 V2 TP 조건 검증</title>'
        '<style>body{font-family:sans-serif;max-width:1000px;margin:40px auto;padding:20px;line-height:1.7;background:#f5f7fa}article{background:white;padding:24px;margin:20px 0;border-radius:12px}pre{white-space:pre-wrap}h2{font-size:18px}</style></head><body>'
        f'<h1>C4 V2 TP 조건 검증 · 2026-10-28</h1><p>실제 EXAONE/TFT · {len(rows)}턴 통과. 입력 두 행에 TP × 1.1 적용을 검증했습니다. 조건 확인은 재추론 없이 실행 기록을 사용합니다. 예측 수치는 연구용 잠정값입니다.</p>'+body+'</body></html>',encoding='utf-8')
    print('PASS: '+str(report),flush=True)


if __name__=='__main__':main()
