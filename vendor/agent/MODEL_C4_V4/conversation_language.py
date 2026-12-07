"""Whole-utterance social intent, before domain classification; no state or IO."""
import re
import unicodedata

GREETING=re.compile(r'(?:안녕(?:하세요|하십니까)?|안뇽|반가워(?:요)?|좋은\s*(?:아침|저녁)|하이|하잉|헬로(?:우)?|ㅎㅇ|hello|hi|hey)',re.I)
THANKS=re.compile(r'(?:고마워(?:요)?|감사(?:합니다|해요)|수고했(?:어|어요)|thanks|thank\s+you)',re.I)
SMALLTALK=re.compile(r'(?:뭐\s*해|뭐\s*하니|뭐\s*하고\s*있어)(?:요)?')


def social_notice(text):
    normalized=unicodedata.normalize('NFKC',text).translate(str.maketrans({'ᄒ':'ㅎ','ᄏ':'ㅋ','ᄋ':'ㅇ'})).strip().rstrip('!.?~。！？ ')
    normalized=re.sub(r'[ㅋㅎ]{2,}$','',normalized).rstrip('!.?~ ')
    for name,pattern in [('greeting',GREETING),('thanks',THANKS),('smalltalk',SMALLTALK)]:
        if pattern.fullmatch(normalized):return name
    return None
