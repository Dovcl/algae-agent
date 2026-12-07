"""Only registered sites/documents resolve to resources; version every read."""
from functools import lru_cache
import hashlib
from pathlib import Path
import config

@lru_cache(maxsize=256)
def _hash(path,mtime,size):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for part in iter(lambda:f.read(1024*1024),b''):h.update(part)
    return h.hexdigest()

def version(path):
    p=Path(path);s=p.stat()
    return _hash(str(p.resolve()),s.st_mtime_ns,s.st_size)

def site_paths(site):
    if site not in config.SITE_META:raise ValueError('UNKNOWN_SITE')
    river=next(k for k,v in config.SITES.items() if site in v)
    return config.DATA_DIR/river/f'{site}_{river.lower()}_total.csv', config.PICKLE_DIR/river/f'{site}_final'

def snapshot(site=None):
    if not site:return {'registry':'sites-v2','documents':{n:version(config.PARSED_DOCS_DIR/n) for n in config.DOCUMENTS}}
    csv,folder=site_paths(site)
    return {'site':site,'data':version(csv),'models':{p.name:version(p) for p in folder.glob('*.pt')}}

