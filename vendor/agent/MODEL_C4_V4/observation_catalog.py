"""Explicit observation catalog and content/schema checks, independent of TFT availability."""
import argparse,csv,hashlib,io,json,math
from functools import lru_cache
from pathlib import Path
import config
from request_types import VARIABLES

CATALOG=config.MODEL_DIR/'specs/observation_catalog.json'
OBS_VARS=[v for v in VARIABLES if v!='Forecast_Temp']
class CatalogError(ValueError):
    def __init__(self,code,message):super().__init__(message);self.code=code

def registry():
    data=json.loads(CATALOG.read_text())
    if data.get('version')!=1:raise CatalogError('CATALOG_VERSION','조회 자료 목록의 버전을 확인해 주세요.')
    return data['sites']

def site_name(site):return registry().get(site,{}).get('name',site)

def load_site(site):
    meta=registry().get(site)
    if not meta:raise CatalogError('UNKNOWN_SITE','등록되지 않은 관측 지점입니다.')
    path=(config.ROOT/meta['path']).resolve()
    if not path.is_relative_to(config.DATA_DIR.resolve()):raise CatalogError('INVALID_RESOURCE','등록 관측 경로가 DATA 밖에 있습니다.')
    try:blob=path.read_bytes()
    except OSError as exc:raise CatalogError('DATA_UNAVAILABLE',f'{site}: 등록된 관측 파일을 읽을 수 없습니다.') from exc
    digest=hashlib.sha256(blob).hexdigest()
    return _decode(site,str(path),blob,digest,json.dumps(meta,sort_keys=True))

@lru_cache(maxsize=48)
def _decode(site,path,blob,digest,serialized):
    from datetime import date
    meta=json.loads(serialized)
    try:
        reader=csv.DictReader(io.StringIO(blob.decode(meta['encoding'])))
        header=reader.fieldnames or []
        if len(header)!=len(set(header)) or sorted(header)!=sorted(meta['header']):
            raise CatalogError('SCHEMA_CHANGED',f'{site}: CSV 열 구성이 등록 명세와 다릅니다. 자료 목록을 점검해 주세요.')
        for var,column in meta['columns'].items():
            if var not in OBS_VARS or column not in header or column!=f'{var}_{site}' or meta.get('units',{}).get(var)!=VARIABLES[var][1]:
                raise CatalogError('MAPPING_MISMATCH',f'{site}: 지점·변수·열·단위의 등록 매핑이 일치하지 않습니다.')
        rows={};invalid={}
        for raw in reader:
            if None in raw or any(v is None for v in raw.values()):raise CatalogError('MALFORMED_ROW',f'{site}: 열 개수가 다른 CSV 행이 있습니다.')
            try:d=date.fromisoformat(raw['Date']).isoformat()
            except (ValueError,KeyError):raise CatalogError('INVALID_SOURCE_DATE',f'{site}: 해석할 수 없는 관측 날짜가 있습니다.')
            if d in rows:raise CatalogError('DUPLICATE_DATES',f'{site}: 관측 날짜 {d}가 중복되어 값을 선택할 수 없습니다.')
            values={}
            for var,column in meta['columns'].items():
                if column!=f'{var}_{site}':raise CatalogError('MAPPING_MISMATCH',f'{site}: 변수와 지점의 열 매핑이 일치하지 않습니다.')
                value=raw[column].strip()
                if value.lower() in ('','nan','na','null','none'):values[var]=None;continue
                try:number=float(value)
                except ValueError:number=math.nan
                if not math.isfinite(number) or (number<0 and var not in ('WT','Temp','WL')):
                    values[var]=None;invalid[(d,var)]='INVALID_OBSERVATION';continue
                values[var]=number
            rows[d]=values
    except UnicodeError as exc:raise CatalogError('DATA_ENCODING',f'{site}: 등록 인코딩으로 읽을 수 없습니다.') from exc
    return {'site':site,'name':meta['name'],'source':path,'version':digest,'rows':rows,'invalid':invalid,
            'columns':meta['columns'],'units':meta['units'],'catalog_version':hashlib.sha256(serialized.encode()).hexdigest()}

def build():
    sites={}
    for path in sorted(config.DATA_DIR.glob('*/*_total.csv')):
        code=path.name.rsplit('_',2)[0]
        with path.open(encoding='cp949',newline='') as f:header=next(csv.reader(f))
        old=config.SITE_META.get(code,{})
        columns={v:f'{v}_{code}' for v in OBS_VARS if f'{v}_{code}' in header}
        sites[code]={'name':old.get('name',f'{config.RIVER_NAMES.get(path.parent.name,path.parent.name)} {code}'),
                     'aliases':old.get('aliases',[]),'path':str(path.relative_to(config.ROOT)),'encoding':'cp949',
                     'header':header,'columns':columns,'units':{v:VARIABLES[v][1] for v in columns},
                     'mapping_basis':'exact column suffix and filename code; human-readable aliases inherited from existing catalog',
                     'unit_basis':'project variable specification; source CSV has no per-row unit metadata'}
    return {'version':1,'sites':sites}

def audit():
    result=[]
    for s,m in registry().items():
        try:
            d=load_site(s)
            result.append({'site':s,'status':'ok','rows':len(d['rows']),'version':d['version'],'missing_own_variables':[v for v in OBS_VARS if v not in d['columns']], 'invalid_cells':len(d['invalid'])})
        except CatalogError as e:result.append({'site':s,'status':'error','code':e.code,'message':str(e)})
    known={str((config.ROOT/m['path']).resolve()) for m in registry().values()}
    return {'sites':result,'unregistered_files':[str(p) for p in config.DATA_DIR.glob('*/*_total.csv') if str(p.resolve()) not in known]}

if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('action',choices=['register','audit']);args=ap.parse_args()
    if args.action=='register':CATALOG.write_text(json.dumps(build(),ensure_ascii=False,indent=2)+'\n')
    else:print(json.dumps(audit(),ensure_ascii=False,indent=2))
