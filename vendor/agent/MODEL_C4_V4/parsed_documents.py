"""Strict import of the supplied parsed-v1 corpus; source files are never rewritten."""
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
import re
import config

ACCEPTED = {'ok', 'fixed', 'ocr'}
SPEC_NAMES = ('parsed_document_registry.json', 'parsed_review_overrides.json',
              'management_sections.json', 'management_topic_locations.json',
              'concept_sections.json', 'runtime_rule_registry.json')

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def block_digest(block):
    return hashlib.sha256(json.dumps(block, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

def render_block(block):
    if block['type'] != 'table':
        return block.get('text', '').strip()
    def cell(value):
        return str(value).strip().replace('|', '\\|').replace('\n', '<br>')
    columns = block['columns']
    lines = [block.get('caption') or block.get('table_id') or '표',
             '| ' + ' | '.join(map(cell, columns)) + ' |',
             '| ' + ' | '.join('---' for _ in columns) + ' |']
    lines += ['| ' + ' | '.join(map(cell, row)) + ' |' for row in block['rows']]
    return '\n'.join(lines)

def validate_document(data, meta):
    if data['format_version'] != 'parsed-v1' or data['document_id'] != meta['document_id']:
        raise ValueError('Unsupported parsed schema/document identity')
    if data['source_sha256'] != meta['expected_source_sha256']:
        raise ValueError('Original document fingerprint changed; review registry first')
    counts = Counter(b['review']['status'] for b in data['blocks'])
    if dict(counts) != data['counts']:
        raise ValueError('Review totals disagree with blocks')
    ids = set()
    for b in data['blocks']:
        if b['block_id'] in ids or not b['block_id'].startswith(data['document_id'] + '-'):
            raise ValueError('Duplicate or foreign block ID')
        ids.add(b['block_id'])
        if not 1 <= b['pdf_page_start'] <= b['pdf_page_end'] <= data['pages']:
            raise ValueError('Invalid page range')
        if b['type'] == 'table':
            if not b['columns'] or any(len(row) != len(b['columns']) for row in b['rows']):
                raise ValueError('Table row/header width mismatch')
        elif not isinstance(b.get('text'), str):
            raise ValueError('Missing block text')

def table_parts(block, limit=5000):
    """Split only between complete rows, repeating headers and captions."""
    if block['type'] != 'table' or len(render_block(block)) <= limit:
        return [block]
    parts = []; current = []; size = 0
    # Multilevel header rows are retained as context in each part.
    header = block['rows'][:1] if len(set(block['columns'])) < len(block['columns']) else []
    for row in block['rows'][len(header):]:
        n = sum(len(str(c)) for c in row)
        if current and size + n > limit:
            parts.append(dict(block, rows=header + current)); current = []; size = 0
        current.append(row); size += n
    if current: parts.append(dict(block, rows=header + current))
    return parts or [block]

def load_corpus():
    from rag_index import detect_years, OUTCOME_TERMS
    review_config = json.loads((config.MODEL_DIR / 'specs/parsed_review_overrides.json').read_text())
    overrides = review_config['reviews']
    rows = []; report = {'documents': {}, 'excluded': [], 'accepted_overrides': []}
    for name, meta in config.DOCUMENTS.items():
        path = config.PARSED_DOCS_DIR / name
        data = json.loads(path.read_text()); validate_document(data, meta)
        pdf = config.DOCS_DIR / meta['original_pdf'] if meta.get('original_pdf') else None
        original_verified = bool(pdf and pdf.exists() and digest(pdf) == data['source_sha256'])
        if pdf and not original_verified:
            raise ValueError(f'{name}: registered original PDF missing or changed')
        accepted = []; excluded = []
        for block in data['blocks']:
            reason = None; status = block['review']['status']; override = overrides.get(block['block_id'])
            if set(range(block['pdf_page_start'], block['pdf_page_end'] + 1)) & set(meta['blocked_pages']):
                reason = 'page_explicitly_blocked'
            elif override:
                if (override['decision'] != 'accept' or not original_verified or
                    override['source_sha256'] != data['source_sha256'] or
                    override['block_sha256'] != block_digest(block)):
                    raise ValueError('Stale/unverifiable review override: ' + block['block_id'])
                report['accepted_overrides'].append(block['block_id'])
            elif status not in ACCEPTED:
                reason = 'review_' + status
            # Do not index image placeholders, empty tables, or bare headings.
            if not reason and (not render_block(block) or block['type'] == 'table' and
                               not any(str(c).strip() for r in block['rows'] for c in r)):
                reason = 'empty_content'
            if reason:
                item = {'document': name, 'block_id': block['block_id'], 'page': block['pdf_page_start'], 'reason': reason}
                excluded.append(item); report['excluded'].append(item)
            else:
                accepted.append(block)
        # Page + section boundaries preserve stages on pages shared by two sections.
        groups = defaultdict(list)
        by_id = {b['block_id']: b for b in accepted}; relocated = {}; joins = {}
        for continuation in review_config.get('continuations', []):
            first, second = continuation['blocks']
            if not first.startswith(data['document_id']+'-'): continue
            if (continuation.get('requires_pdf',True) and not original_verified) or continuation['source_sha256'] != data['source_sha256']:
                raise ValueError('Unverified paragraph continuation')
            if any(i not in by_id or block_digest(by_id[i]) != h for i,h in zip(continuation['blocks'],continuation['block_sha256'])):
                raise ValueError('Stale paragraph continuation')
            if by_id[first]['section'] != by_id[second]['section']:
                raise ValueError('Continuation crosses sections')
            if by_id[first]['pdf_page_end'] + 1 != by_id[second]['pdf_page_start']:
                raise ValueError('Continuation does not join adjacent pages')
            relocated[second] = by_id[first]['pdf_page_start']
            joins[(first,second)] = continuation['joiner']
        excluded_ids = {item['block_id'] for item in excluded if item['reason'] != 'empty_content'}
        incomplete_sections = {(b['pdf_page_start'], b.get('section') or '') for b in data['blocks'] if b['block_id'] in excluded_ids}
        for block in accepted:
            groups[(relocated.get(block['block_id'],block['pdf_page_start']), block.get('section') or '')].append(block)
        page_parts = Counter()
        for (page, section), blocks in groups.items():
            pending = []
            def emit(items):
                if not items: return
                text = section + '\n' if section else ''
                for i,b in enumerate(items):
                    if i: text += joins.get((items[i-1]['block_id'],b['block_id']),'\n')
                    text += render_block(b)
                rows.append({'id': f'{len(rows):05d}', 'doc': name, 'document_id': data['document_id'],
                    'title': meta['title'], 'published': meta['published'], 'published_month': meta['published_month'],
                    'publication_precision': 'month', 'covers_year': meta['covers_year'],
                    'page': page, 'page_end': max(b['pdf_page_end'] for b in items), 'part': page_parts[page],
                    'section': section, 'years': detect_years(text),
                    'section_review_incomplete': (page, section) in incomplete_sections,
                    'has_outcome': any(t in text for t in OUTCOME_TERMS), 'text': text,
                    'block_ids': list(dict.fromkeys(b['block_id'] for b in items)),
                    'blocks': deepcopy(items), 'review_statuses': sorted({b['review']['status'] for b in items}),
                    'source_sha256': data['source_sha256'], 'parsed_sha256': digest(path),
                    'original_pdf_verified': original_verified,
                    'source_kind': 'parsed_json', 'parse_run_id': data['parse_run_id']})
                page_parts[page] += 1
            for block in blocks:
                if block['type'] == 'table':
                    emit(pending); pending = []
                    for part in table_parts(block): emit([part])
                else:
                    if pending and sum(len(render_block(b)) for b in pending) + len(render_block(block)) > 2500:
                        emit(pending); pending = []
                    pending.append(block)
            emit(pending)
        report['documents'][name] = {'source_sha256': data['source_sha256'], 'parsed_sha256': digest(path),
            'original_pdf_verified': original_verified, 'pages': data['pages'], 'input_blocks': len(data['blocks']),
            'accepted_blocks': len(accepted), 'excluded_blocks': len(excluded),
            'input_reviews': data['counts'], 'excluded_reasons': dict(Counter(x['reason'] for x in excluded))}
    report['chunks'] = len(rows)
    return rows, report
