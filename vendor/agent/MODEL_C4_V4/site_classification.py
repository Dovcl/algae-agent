"""Display the registered site classification without inferring unknown station identities."""
from collections import Counter
import config

LABELS={'alert':'조류경보지점 (상수원 구간)','observation':'조류관찰지점 (경보 발령 미실시)','unknown':'유형 미확인'}
ORDER=('alert','observation','unknown')
SOURCE='조류경보제 운영 매뉴얼 2025'

def classify(site):
    kind=config.SITE_META.get(site,{}).get('kind')
    category='alert' if kind==config.ALERT_SITE else 'observation' if kind==config.WEIR_SITE else 'unknown'
    return {'site':site,'category':category,'label':LABELS[category],'source':SOURCE if category!='unknown' else None,
            'page':32 if category=='alert' else 33 if category=='observation' else None,
            'basis':'현재 등록된 지점 매핑과 2025 매뉴얼 표4·표5의 대조. 과거 운영변경 이력은 별도 확인이 필요합니다.'}

def criteria(sites):
    sites=list(dict.fromkeys(sites))
    if not sites:return []
    if len(sites)==1:return ['등록 지점유형: '+classify(sites[0])['label']]
    counts=Counter(classify(s)['category'] for s in sites)
    return ['등록 지점유형: '+' · '.join(LABELS[c]+f' {counts[c]}개' for c in ORDER if counts[c])]

def source(sites):
    pages=sorted({classify(s)['page'] for s in sites if classify(s)['page'] is not None})
    return ['지점 유형: '+SOURCE+' p.'+', '.join(map(str,pages))+' (등록 지점 분류 기준)'] if pages else []

