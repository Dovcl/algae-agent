"""RAG index over the management documents: page-level chunks, BM25 + bge-m3 hybrid search,
and a leak filter that hides outcome records from the test year onward.

Build:  python rag_index.py --build
Search: python rag_index.py --query "관심 단계 조치사항" --asof 2023-08-07
"""
import argparse
import hashlib
import json
import math
import re
import subprocess
import urllib.request
import query_runtime as runtime
from collections import Counter

import numpy as np
import pandas as pd

import config

CHUNKS_FILE = config.INDEX_DIR / "chunks.jsonl"
EMB_FILE = config.INDEX_DIR / "embeddings.npy"

# Outcome words: a chunk that pairs these with a year >= the as-of year reports what happened.
OUTCOME_TERMS = ["발령", "해제", "세포수", "cells/mL", "세포/mL", "발생일수", "조류대발생", "최대", "관심", "경계"]
YEAR_PATTERNS = [
    re.compile(r"(20[0-3]\d)\s*년"),                              # 2023년
    re.compile(r"(20[0-3]\d)\s*[.\-/]\s*\d{1,2}\s*[.\-/]"),       # 2023.6.5 / 2023-06-05
    re.compile(r"(?:^|[\s(\[~])[’'‘]([12]\d)(?![\d°’'\"])"),      # '23 (two-digit years 10-29)
]


def detect_years(text):
    years = set()
    for i, pat in enumerate(YEAR_PATTERNS):
        for m in pat.finditer(text):
            y = int(m.group(1))
            years.add(2000 + y if i == 2 else y)
    return sorted(years)


# ---- text extraction and chunking ----

def pdf_pages(path):
    out = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, check=True)
    return out.stdout.decode("utf-8", errors="ignore").split("\f")


def strip_running_lines(pages):
    """Drop header/footer lines that recur on many pages (they would tag every page with a year)."""
    norm = lambda s: re.sub(r"\s+", " ", s).strip()
    counts = Counter(l for p in pages for l in {norm(x) for x in p.splitlines() if norm(x)})
    running = {l for l, c in counts.items() if c >= max(5, 0.15 * len(pages)) and len(l) < 60}
    cleaned = []
    for p in pages:
        lines = [norm(x) for x in p.splitlines()]
        lines = [l for l in lines if l and l not in running and not re.fullmatch(r"-?\s*\d{1,3}\s*-?", l)]
        cleaned.append("\n".join(lines))
    return cleaned


def chunk_page(text):
    if text.count("·") > 40:                     # table-of-contents page (dot leaders)
        return []
    if len(text) <= config.CHUNK_CHARS:
        return [text] if len(text) > 40 else []
    chunks, start = [], 0
    while start < len(text):
        end = min(start + config.CHUNK_CHARS, len(text))
        cut = text.rfind("\n", start + config.CHUNK_CHARS // 2, end)
        end = cut if cut > 0 and end < len(text) else end
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - config.CHUNK_OVERLAP, start + 1)
    return [c for c in chunks if len(c) > 40]


def build_chunks():
    from parsed_documents import load_corpus
    return load_corpus()[0]


# ---- embeddings (bge-m3 via Ollama) ----

def embed(texts, batch=16):
    vecs = []
    for i in range(0, len(texts), batch):
        payload = {"model": config.EMBED_MODEL, "input": texts[i:i + batch]}
        if "num_thread" in config.LLM_OPTIONS:
            payload["options"] = {"num_thread": config.LLM_OPTIONS["num_thread"]}
        body = json.dumps(payload).encode()
        req = urllib.request.Request(f"{config.OLLAMA_URL}/api/embed", data=body,
                                     headers={"Content-Type": "application/json"})
        with runtime.model_call("embed", 45) as (timeout, metrics):
            with urllib.request.urlopen(req, timeout=timeout) as response:
                data = json.load(response)
                vecs.extend(data["embeddings"])
                metrics.update({key: data[key] for key in ("load_duration", "total_duration") if key in data})
    v = np.asarray(vecs, dtype=np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def build(with_embeddings=True):
    raise RuntimeError('JSON 교체 후에는 build_parsed_index.py --output 새폴더 로 색인·검토 설정을 함께 생성하세요.')


# ---- search ----

def tokenize(text):
    """Hangul character bigrams plus alphanumeric words (no Korean morphological analyzer needed)."""
    text = text.lower()
    toks = re.findall(r"[a-z0-9][a-z0-9./%-]*", text)
    for run in re.findall(r"[가-힣]+", text):
        toks += [run] if len(run) == 1 else [run[i:i + 2] for i in range(len(run) - 1)]
    return toks


class Index:
    def __init__(self):
        self.source_digest = hashlib.sha256(CHUNKS_FILE.read_bytes()).hexdigest()
        with open(CHUNKS_FILE, encoding="utf-8") as f:
            self.rows = [json.loads(l) for l in f]
        self.emb = np.load(EMB_FILE) if EMB_FILE.exists() else None
        if self.emb is not None and (self.emb.ndim != 2 or self.emb.shape[0] != len(self.rows)):
            raise ValueError('Embedding rows do not match the JSON index')
        self.docs = [Counter(tokenize(r["text"])) for r in self.rows]
        self.lens = np.array([sum(d.values()) for d in self.docs], dtype=float)
        df = Counter(t for d in self.docs for t in d)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def bm25(self, query, k1=1.5, b=0.75):
        q = tokenize(query)
        avg = self.lens.mean()
        scores = np.zeros(len(self.docs))
        for i, d in enumerate(self.docs):
            for t in q:
                if t in d:
                    tf = d[t]
                    scores[i] += self.idf[t] * tf * (k1 + 1) / (tf + k1 * (1 - b + b * self.lens[i] / avg))
        return scores

    def allowed(self, row, asof, policy):
        """Leak policy: 'redact' hides season reports for the as-of year or later and any chunk that
        pairs outcome words with such a year, 'strict' hides documents published after the as-of
        date, 'off' keeps everything."""
        if policy == "off" or asof is None:
            return True
        asof = pd.Timestamp(asof)
        if policy == "strict":
            return pd.Timestamp(row["published"]) <= asof
        if policy == "redact":
            if row["covers_year"] is not None and row["covers_year"] >= asof.year:
                return False
            return not (row["has_outcome"] and row["years"] and max(row["years"]) >= asof.year)
        raise ValueError(policy)

    def search(self, query, k=config.TOP_K, asof=None, policy="redact", eligible=None):
        keep = np.array([self.allowed(r, asof, policy) and (eligible(r) if eligible else True) for r in self.rows])
        if not keep.any():
            return [], {"policy":policy,"asof":str(asof),"filtered_out":len(keep),"searchable":0,"degraded_retrieval":False}
        rankings = [self.bm25(query)]
        degraded = False
        if self.emb is not None:
            try:
                rankings.append(self.emb @ embed([query])[0])
            except (OSError, ValueError, TimeoutError):
                degraded = True
        rrf = np.zeros(len(self.rows))
        for scores in rankings:                  # reciprocal rank fusion over the allowed chunks
            order = [i for i in np.argsort(-scores) if keep[i]]
            for rank, i in enumerate(order):
                rrf[i] += 1 / (60 + rank)
        top = [i for i in np.argsort(-rrf) if keep[i]][:k]
        hits = [dict(self.rows[i], score=round(float(rrf[i]), 4)) for i in top]
        return hits, {"policy": policy, "asof": str(asof) if asof else None,
                      "filtered_out": int((~keep).sum()), "searchable": int(keep.sum()),
                      "degraded_retrieval": degraded}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--no-embed", action="store_true", help="build BM25 only")
    ap.add_argument("--query")
    ap.add_argument("--asof")
    ap.add_argument("--policy", default="redact", choices=["redact", "strict", "off"])
    args = ap.parse_args()
    if args.build:
        build(with_embeddings=not args.no_embed)
    if args.query:
        hits, info = Index().search(args.query, asof=args.asof, policy=args.policy)
        print(info)
        for h in hits:
            print(f"- [{h['title']} p.{h['page']}] years={h['years']} score={h['score']}\n  {h['text'][:160]!r}")
