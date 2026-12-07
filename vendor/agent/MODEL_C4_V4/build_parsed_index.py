"""Rebuild JSON retrieval and its exact-source selectors together in a fresh directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import numpy as np
import config
from parsed_documents import load_corpus, digest, SPEC_NAMES

def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')

def selectors(rows):
    management = []; concepts = []; topics = {}
    def add_topic(name, row, segment='all', stage='all'):
        item = {'doc': row['doc'], 'page': row['page'], 'part': row['part'], 'start': 0,
                'end': len(row['text']), 'sha256': hashlib.sha256(row['text'].encode()).hexdigest(),
                'segment': segment, 'stage': stage}
        topics.setdefault(name, []).append(item)
    for row in rows:
        section = row['section']; page = row['page']; text = row['text']
        entry = {'doc': row['doc'], 'page': page, 'part': row['part'], 'text': text,
                 'source_chunk_sha256': hashlib.sha256(text.encode()).hexdigest()}
        if row['document_id'] == 'DOC01' and page in (2, 3):
            for block in row['blocks']:
                body = block.get('text', '')
                if page == 2 and ('엽록소' in body or '영양염류가 풍부' in body):
                    concepts.append(dict(entry, text=body, topics=['nutrients', 'drivers']))
                if page == 3 and '남조류 중 일부 종은' in body:
                    concepts.append(dict(entry, text=body, topics=['overview', 'toxicity']))
        if row['document_id'] != 'DOC02': continue
        if page == 5 and '녹조현상은 부영양화' in text:
            concepts.append(dict(entry, topics=['drivers', 'overview']))
        segment = 'water_intake' if section.startswith('1.4.1.') else 'recreation' if section.startswith('1.4.2.') else 'all'
        stage = next((s for s in ('조류대발생', '경계', '관심') if s in section), None)
        if section.startswith('1.4.') and stage:
            management.append(dict(entry, segment=segment, stage=stage))
            for topic in ('actions', 'roles', 'frequency', 'stage_compare', 'toxin'):
                add_topic(topic, row, segment, stage)
            if '홍수통제' in text or '방류' in text: add_topic('flow', row, segment, stage)
        if section.startswith('1.3') and page in (34, 35):
            management.append(dict(entry, segment='all', stage='criteria'))
            for topic in ('criteria', 'release', 'toxin'): add_topic(topic, row)
        if section == '1.4 경보단계별 조치사항' and '평상시에는' in text:
            body=next(b['text'] for b in row['blocks'] if '평상시에는' in b.get('text',''))
            management.append(dict(entry, text=body, segment='water_intake', stage='normal'))
        if section.startswith('1.4.') and '해제' in section:
            add_topic('release', row, segment)
        if page in (21, 22):
            add_topic('roles', row); add_topic('flow', row)
        if section.startswith('2.3 '): add_topic('frequency', row)
        if page in (42, 43, 45, 47, 48, 49, 50, 52) and section.startswith('2.'):
            seg = 'water_intake' if section.startswith('2.5.1.1') else 'recreation' if section.startswith('2.5.1.2') else 'observation' if section.startswith('2.5.1.3') else 'all'
            add_topic('sampling', row, seg)
    return {'management_sections.json': {'version': 'parsed-v1', 'sections': management},
            'concept_sections.json': {'version': 'parsed-v1', 'sections': concepts},
            'management_topic_locations.json': {'description': 'Exact parsed block groups; generated with the JSON index', 'topics': topics}}

def build(output, with_embeddings=True, reuse_index=None):
    if output.exists(): raise FileExistsError('Use a fresh output directory to preserve earlier indexes')
    output.mkdir(parents=True)
    rows, report = load_corpus()
    (output / 'chunks.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
    write(output / 'import_report.json', report)
    generated = selectors(rows)
    registry = json.loads((config.MODEL_DIR / 'specs/runtime_rule_registry.json').read_text())
    proof = next(r for r in rows if 'DOC02-p034-b08' in r['block_ids'])
    # Keep the reviewed numerical code registry; bind its source to the new table.
    registry.update(document='DOC02.json', document_sha256=digest(config.PARSED_DOCS_DIR / 'DOC02.json'),
                    text=proof['text'], source_block_ids=proof['block_ids'], version='2.0-parsed',
                    content_review='Table 6 rows compared with the matching original PDF; JSON block and PDF hashes pinned')
    generated['runtime_rule_registry.json'] = registry
    spec_dir = output / 'specs'; spec_dir.mkdir()
    for name in SPEC_NAMES:
        if name in generated: write(spec_dir / name, generated[name])
        else: (spec_dir / name).write_bytes((config.MODEL_DIR / 'specs' / name).read_bytes())
    if with_embeddings:
        from rag_index import embed
        key=lambda r:f"{r['title']} p.{r['page']}\n{r['text'][:6000]}"
        cache={}
        if reuse_index:
            old_meta=json.loads((reuse_index/'v2_manifest.json').read_text())
            if old_meta['embedding_model']!=config.EMBED_MODEL:raise ValueError('Embedding model differs')
            for name in ('chunks.jsonl','embeddings.npy'):
                if digest(reuse_index/name)!=old_meta['index'][name]:raise ValueError('Reuse index checksum mismatch')
            old_rows=[json.loads(line) for line in (reuse_index/'chunks.jsonl').read_text().splitlines()]
            old_vectors=np.load(reuse_index/'embeddings.npy')
            if len(old_rows)!=len(old_vectors):raise ValueError('Reuse embedding row mismatch')
            cache={key(r):v for r,v in zip(old_rows,old_vectors)}
        missing=list(dict.fromkeys(key(r) for r in rows if key(r) not in cache))
        for start in range(0,len(missing),16):
            batch=missing[start:start+16];cache.update(zip(batch,embed(batch)))
            if start % 160 == 0:print(f'new embeddings {min(start+16,len(missing))}/{len(missing)}',flush=True)
        np.save(output/'embeddings.npy',np.asarray([cache[key(r)] for r in rows],dtype=np.float32))
    meta = {'version': 'parsed-v1', 'source_kind': 'parsed_json',
            'documents': {name: digest(config.PARSED_DOCS_DIR / name) for name in config.DOCUMENTS},
            'original_pdfs': {m['original_pdf']: m['expected_source_sha256'] for m in config.DOCUMENTS.values() if m.get('original_pdf')},
            'specs': {name: digest(spec_dir / name) for name in SPEC_NAMES},
            'index': {p.name: digest(p) for p in output.iterdir() if p.is_file()},
            'retrieval_mode': 'hybrid' if with_embeddings else 'bm25',
            'embedding_model': config.EMBED_MODEL if with_embeddings else None,
            'verification': 'JSON schema, table shape, review filtering, pinned source overrides and regenerated selectors; not full PDF accuracy validation'}
    write(output / 'v2_manifest.json', meta)
    print(json.dumps({'output': str(output), 'chunks': len(rows), 'excluded': len(report['excluded'])}, ensure_ascii=False), flush=True)

def activate(output):
    output=output.resolve()
    if output.parent!=config.MODEL_DIR:raise ValueError('Active index must be directly inside MODEL_C4_V2')
    meta=json.loads((output/'v2_manifest.json').read_text())
    for name,expected in meta['documents'].items():
        if digest(config.PARSED_DOCS_DIR/name)!=expected:raise ValueError('Source changed during build')
    for name,expected in meta['index'].items():
        if digest(output/name)!=expected:raise ValueError('Index checksum mismatch')
    for name,expected in meta['specs'].items():
        if digest(output/'specs'/name)!=expected:raise ValueError('Selector checksum mismatch')
    # Completed index and source-bound selectors are installed before switching.
    # Existing sessions fail closed if their cached index predates this version.
    for name in meta['specs']:
        target=config.MODEL_DIR/'specs'/name;temp=target.with_suffix('.json.tmp')
        temp.write_bytes((output/'specs'/name).read_bytes());os.replace(temp,target)
    temp=config.MODEL_DIR/'active_document_index.json.tmp'
    write(temp,{'directory':output.name,'manifest_sha256':digest(output/'v2_manifest.json')})
    os.replace(temp,config.MODEL_DIR/'active_document_index.json')
    print('Activated '+output.name,flush=True)

if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--activate',action='store_true')
    parser.add_argument('--reuse-index',type=Path)
    parser.add_argument('--no-embed', action='store_true'); args = parser.parse_args()
    build(args.output, not args.no_embed,args.reuse_index)
    if args.activate:activate(args.output)
