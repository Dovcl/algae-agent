"""Normalized requests. The checked-in design schema is the runtime contract."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo
import jsonschema

VARIABLES = {
    'Cyanocell': ('유해남조류 세포수', 'cells/mL'), 'WT': ('수온', '°C'),
    'Chla': ('클로로필-a', 'mg/m³'), 'TP': ('총인', 'mg/L'), 'TN': ('총질소', 'mg/L'),
    'Temp': ('기온', '°C'), 'Forecast_Temp': ('예보 최고기온', '°C'),
    'Prec': ('강수량', 'mm'), 'Discharge': ('방류량', 'm³/s'), 'WL': ('수위', 'm'),
}
SCHEMA = json.loads((Path(__file__).parent/'specs/question_request.schema.json').read_text())

def today():
    return datetime.now(ZoneInfo('Asia/Seoul')).date()

def new_request(text):
    return {'schema_version':'1.0', 'request_id':uuid4().hex, 'original_text':text,
            'intent':'unknown', 'tasks':[], 'status':'clarify', 'site':None, 'target_variable':None,'observation_query':None,'forecast_query':None,
            'time':dict.fromkeys(['observation_date','asof','horizon_days','requested_target_date','lookup_mode','policy_asof']),
            'management':{'scope':None,'concentration_source':'none','decision_support':False},
            'supplied_values':[], 'scenario_changes':[], 'scenario_context':None, 'service_scope':None, 'provenance':[], 'notices':[],
            'issues':[], 'clarification_questions':[]}

def issue(r, code, field, message, status='clarify'):
    if code not in [x['code'] for x in r['issues']]:
        r['issues'].append({'code':code,'fields':[field],'message':message,'blocking':True})
    if status=='unsupported' or r['status'] not in ('unsupported','error'):
        r['status']=status
    if status=='clarify' and message not in r['clarification_questions']:
        r['clarification_questions'].append(message)

def provenance(r, field, quote, source='user_text', source_ref=None, transformation='normalize'):
    r['provenance'].append({'field':field,'source':source,'source_ref':source_ref or r['request_id'],
                            'quote':quote,'transformation':transformation})

def validate_contract(r):
    jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker()).validate(r)

def context_text(r):
    texts=[p['quote'] for p in r['provenance'] if p['source']=='prior_user_turn' and p['quote']]
    return '\n'.join(dict.fromkeys([*texts,r['original_text']]))

