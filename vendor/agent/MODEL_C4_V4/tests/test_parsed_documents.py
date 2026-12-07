import hashlib
import json
import unittest
from copy import deepcopy
from datetime import date
from unittest.mock import patch

import config
from assistant import Assistant
from data_services import ServiceError
from parsed_documents import load_corpus, validate_document, table_parts
from parsed_retrieval import valid_evidence
from rag_index import Index
from retrieval_service import check_index


class ParsedDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.report = load_corpus()

    def bot(self):
        index=Index();index.emb=None
        from execution import Executor
        return Assistant(classifier=None,selector=None,clock=lambda:date(2026,11,9),executor=Executor(index))

    def test_pending_blocks_and_explicitly_broken_page_never_enter_index(self):
        ids={i for r in self.rows for i in r['block_ids']}
        self.assertFalse(any(r['doc']=='DOC01.json' and r['page']==7 for r in self.rows))
        for name in config.DOCUMENTS:
            data=json.loads((config.PARSED_DOCS_DIR/name).read_text())
            for b in data['blocks']:
                if b['review']['status'] in ('unresolved','human','visual','added') and b['block_id'] not in self.report['accepted_overrides']:
                    self.assertNotIn(b['block_id'],ids)

    def test_no_original_pdf_match_is_falsely_claimed(self):
        self.assertTrue(all(r['original_pdf_verified'] == (r['doc']=='DOC02.json') for r in self.rows))
        self.assertEqual({r['doc'] for r in self.rows},{'DOC01.json','DOC02.json','DOC03.json'})

    def test_criteria_table_retains_scope_stage_and_full_conditions(self):
        row=next(r for r in self.rows if 'DOC02-p034-b08' in r['block_ids'])
        table=next(b for b in row['blocks'] if b['type']=='table')
        self.assertEqual([(r[0],r[1]) for r in table['rows']],
                         [('상수원구간','관심'),('상수원구간','경계'),('상수원구간','조류 대발생'),('상수원구간','해제'),
                          ('친수활동구간','관심'),('친수활동구간','경계'),('친수활동구간','해제')])
        self.assertIn('1,000 세포/mL 이상 10,000 세포/mL 미만',table['rows'][0][2])
        self.assertTrue(all('2회 연속' in r[2] for r in table['rows']))

    def test_table_splitting_does_not_drop_or_reorder_cells(self):
        b={'type':'table','columns':['기관','조치'],'rows':[[str(i),'긴 조건 '+str(i)*30] for i in range(20)]}
        parts=table_parts(b,limit=100)
        self.assertGreater(len(parts),1)
        self.assertEqual([r for p in parts for r in p['rows']],b['rows'])
        self.assertTrue(all(p['columns']==b['columns'] for p in parts))

    def test_reviewed_page_continuation_preserves_both_sources(self):
        row=next(r for r in self.rows if 'DOC02-p021-b09' in r['block_ids'])
        self.assertIn('DOC02-p022-b02',row['block_ids'])
        self.assertEqual((row['page'],row['page_end']),(21,22))
        self.assertIn('기상상황, 하천수문',row['text'])

    def test_treatment_exception_is_not_cut_off_at_page_boundary(self):
        row=next(r for r in self.rows if 'DOC03-p010-b11' in r['block_ids'])
        self.assertIn('DOC03-p011-b01',row['block_ids'])
        self.assertIn('전염소를 중단할 경우',row['text'])
        self.assertIn('염소소비량을 고려하여',row['text'])
        self.assertFalse(row['original_pdf_verified'])

    def test_criteria_screen_keeps_table_rows_readable(self):
        a=self.bot().ask('상수원 구간의 조류경보 발령 기준을 알려줘')
        self.assertIn('\n| 상수원구간 | 관심 |',a.screen_text)

    def test_schema_rejects_duplicate_id_and_broken_table(self):
        name='DOC02.json';original=json.loads((config.PARSED_DOCS_DIR/name).read_text())
        duplicate=deepcopy(original);duplicate['blocks'][1]['block_id']=duplicate['blocks'][0]['block_id']
        with self.assertRaises(ValueError):validate_document(duplicate,config.DOCUMENTS[name])
        broken=deepcopy(original);next(b for b in broken['blocks'] if b['type']=='table')['rows'][0].pop()
        with self.assertRaises(ValueError):validate_document(broken,config.DOCUMENTS[name])

    def test_month_only_publication_never_backdates_to_first_day(self):
        index=Index();row=next(r for r in index.rows if r['doc']=='DOC02.json')
        self.assertFalse(index.allowed(row,'2025-08-30','strict'))
        self.assertTrue(index.allowed(row,'2025-08-31','strict'))
        row=next(r for r in index.rows if r['doc']=='DOC01.json')
        self.assertFalse(index.allowed(row,'2024-12-31','strict'))

    def test_2023_search_only_uses_eligible_2017_guideline(self):
        index=Index();index.emb=None
        hits,_=index.search('정수장 활성탄 처리 조치',asof='2023-06-12',policy='strict')
        self.assertTrue(hits)
        self.assertEqual({r['doc'] for r in hits},{'DOC03.json'})

    def test_changed_source_requires_rebuild(self):
        from retrieval_service import version
        def changed(path):
            return 'changed' if path==config.PARSED_DOCS_DIR/'DOC02.json' else version(path)
        with patch('retrieval_service.version',side_effect=changed):
            with self.assertRaises(ServiceError):check_index()

    def test_management_keeps_stage_boundary_on_shared_page(self):
        response=self.bot().ask('현재 칠서 경계 단계에서 기관별 조치를 알려줘')
        docs=response.data['record']['evidence']['documents']
        self.assertTrue(any('DOC02-p038-b02' in d['block_ids'] for d in docs))
        self.assertFalse(any('DOC02-p038-b05' in d['block_ids'] for d in docs))
        self.assertTrue(response.data['record']['final_validation']['passed'])

    def test_source_identity_and_quote_tampering_rejected(self):
        response=self.bot().ask('현재 칠서 경계 단계에서 기관별 조치를 알려줘')
        d=response.data['record']['evidence']['documents'][0]
        self.assertTrue(valid_evidence(d))
        tampered=deepcopy(d);tampered['block_ids']=['DOC01-p007-b01']
        self.assertFalse(valid_evidence(tampered))
        tampered=deepcopy(d);tampered['text']+=' 근거 없는 내용'
        self.assertFalse(valid_evidence(tampered))

    def test_treatment_document_is_used_with_original_pdf_limit(self):
        response=self.bot().ask('정수장 조류 대량 발생시 초기 대응 조치 알려줘')
        docs=response.data['record']['evidence']['documents']
        self.assertTrue(any(d['doc']=='DOC03.json' for d in docs))
        self.assertFalse(any(d['doc']=='DOC02.json' for d in docs))
        self.assertIn('[정수장 대응 문서 근거]',response.text)
        self.assertIn('원본 PDF 대조는 완료되지 않았습니다',response.screen_text)
        self.assertTrue(response.data['record']['final_validation']['passed'])

if __name__=='__main__':unittest.main()
