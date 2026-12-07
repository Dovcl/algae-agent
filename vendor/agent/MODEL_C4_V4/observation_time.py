"""Time-edit semantics and guardrails, separate from retrieval and calendar arithmetic."""
import re

POINT=r'(?:시점|관측(?:일|시점|자료|기록)?|측정(?:일|시점|자료|기록)?|기록|자료|데이터)'
NEXT=re.compile(rf'(?:다음|직후|이후|뒤(?:의)?)\s*(?:번(?:의)?\s*)?{POINT}|한\s*칸\s*(?:다음|뒤)')
PREVIOUS=re.compile(rf'(?:이전|직전|전(?:의)?|앞(?:의)?)\s*(?:번(?:의)?\s*)?{POINT}|한\s*칸\s*(?:이전|앞)')
SHORT_MOVE=re.compile(r'\s*(?:그럼\s*)?(?:그\s*)?(이전|직전|전|앞|다음|직후|이후|뒤)(?:\s*(?:은|는|도|으로|을|로))?\s*[?.!~]*\s*')


def short_navigation(text):
    m=SHORT_MOVE.fullmatch(text)
    if not m:return None
    return 'previous_available' if m[1] in ('이전','직전','전','앞') else 'next_available'


def calendar_fragment(text):
    """Recognize a calendar-only slot, never a topic merely containing a year."""
    if not re.search(r'20\d{2}\s*년|\d{1,2}\s*월|\d{1,2}\s*일',text):return False
    rest=re.sub(r'20\d{2}\s*년도?|\d{1,2}\s*[월일]|(?:1|일|한)\s*(?:년|해|달)(?:치|간|동안)?',' ',text)
    rest=re.sub(r'그럼|한\s*해|연간|동안|전체|전부|모두|기간|보여\s*줘|보여\s*주세요|알려\s*줘|조회\s*해\s*줘|기준으로|기준|부터|까지|에서|으로|일로|이야|입니다|이라니까|으로요|년도|을|를|은|는|에|의|도|다|치|요|[\s?.!~,:/\-]','',rest)
    return not rest


def contextual_reference(query,record):
    """An omitted unit refers to the single returned observation, not a range."""
    if query['mode']=='range' or query['aggregate']!='rows' or len(query['dates'])>1:return None
    rows=(record or {}).get('evidence',{}).get('observations',[])
    if not rows or any(not r.get('date') or r.get('code') not in ('OK','OBSERVATION_MISSING','INVALID_OBSERVATION') for r in rows):return None
    days={r['date'] for r in rows}
    if len(days)!=1:return None
    day=next(iter(days))
    if query['mode']=='exact' and query['dates']!=[day]:return None
    return day

def record_navigation(text):
    forward=bool(NEXT.search(text));backward=bool(PREVIOUS.search(text))
    if forward and backward:return 'ambiguous'
    return 'next_available' if forward else 'previous_available' if backward else None

def time_change_requested(text):
    return bool(record_navigation(text) or short_navigation(text) or calendar_fragment(text) or re.search(
        r'(?:다음|이전|직전|직후|그\s*뒤|그\s*전|그\s*앞).*?(?:시점|타이밍|시간|일자|날짜|때|기간|주|달|월|년|연도)|그\s*(?:다음|이전|직전|전|뒤|앞)(?:은|는|으로|을|거|꺼|것|도)?\s*[?.!]*\s*$|(?:다른|변경|바꿔|옮겨).*?(?:시점|시간|일자|날짜|기간)|(?:시점|시간|일자|날짜|기간).*?(?:변경|바꿔|옮겨)',text))

def explicit_navigation_anchor(text):
    """A date before the direction is its reference; a date after it is an explicit target."""
    from question_understanding import DATE_RE
    nav=NEXT.search(text) or PREVIOUS.search(text)
    return bool(nav and any(m.end()<=nav.start() for m in DATE_RE.finditer(text)))

def resolved_reference(query,record):
    """Return a single verified time after a prior navigation/latest read; never its input anchor."""
    if query['mode']=='range':return query['end']
    if query['mode']=='exact':return query['dates'][0] if len(query['dates'])==1 else None
    days={x['date'] for x in (record or {}).get('evidence',{}).get('observations',[]) if x.get('date')}
    return next(iter(days)) if len(days)==1 else None
