"""Paths and settings for the C4 (Forecast-informed RAG) prototype."""
from pathlib import Path
import json as _json

MODEL_DIR = Path(__file__).resolve().parent
ROOT = MODEL_DIR.parent.parent

DATA_DIR = ROOT / "DATA"                      # weekly site CSVs ({river}/{site}_{river.lower()}_total.csv)
PICKLE_DIR = ROOT / "selected pickle"         # {river}/{site}_final/*.pt
TFT_RESULTS_CSV = PICKLE_DIR / "MODEL3_LOC_final_results.csv"
DOCS_DIR = ROOT / "관리문서"                   # management documents (RAG corpus)
PARSED_DOCS_DIR = ROOT / "PARSED_DATA"

INDEX_DIR = MODEL_DIR / "index"
_active_index = MODEL_DIR / 'active_document_index.json'
if _active_index.exists():
    _index_name = _json.loads(_active_index.read_text())['directory']
    if Path(_index_name).name != _index_name:
        raise ValueError('Active document index must be a local directory name')
    INDEX_DIR = MODEL_DIR / _index_name
LOG_DIR = MODEL_DIR / "logs"

# Sites with a final TFT model, by river (from the handover document)
SITES = {
    "HAN": ["GDDG", "GJG", "JSCG", "MSDG"],
    "NAK": ["CGB", "CHB", "CS", "DSB", "GJGR", "GJGRB", "GMB", "HCB", "HP", "MGMR", "NDB", "SJB"],
    "YOUNG": ["JSB", "SCB"],
    "GUM": ["BJB", "GJB", "SaJB"],
}
RIVER_NAMES = {"HAN": "한강", "NAK": "낙동강", "YOUNG": "영산강", "GUM": "금강"}

# Site names: each site's weekly Cyanocell series matched to one station of
# INTEGRATED_DB/조류측정망_통합.csv (68-100% identical values, next-best station <= 2%).
# Kinds: 조류경보제 운영지점 (상수원 구간) and 조류관찰지점 (보) from 조류경보제 운영 매뉴얼 2025 (표3, 표4).
# Aliases are what a user may type; "칠곡" alone is not an alias because the manual renamed the
# old alert site 낙동강(칠곡) to 낙동강(해평).
ALERT_SITE = "조류경보제 운영지점 (상수원 구간)"
WEIR_SITE = "조류관찰지점 (보, 조류경보 발령 지점 아님)"
SITE_META = {
    "MSDG": {"name": "한강 미사대교", "aliases": ["미사대교"], "kind": ALERT_SITE},
    "GDDG": {"name": "한강 강동대교", "aliases": ["강동대교"], "kind": ALERT_SITE},
    "GJG": {"name": "한강 광진교", "aliases": ["광진교"], "kind": ALERT_SITE},
    "JSCG": {"name": "한강 잠실철교", "aliases": ["잠실철교"], "kind": ALERT_SITE},
    "SJB": {"name": "상주보", "aliases": ["상주보"], "kind": WEIR_SITE},
    "NDB": {"name": "낙단보", "aliases": ["낙단보"], "kind": WEIR_SITE},
    "GMB": {"name": "구미보", "aliases": ["구미보"], "kind": WEIR_SITE},
    "HP": {"name": "낙동강 해평", "aliases": ["해평"], "kind": ALERT_SITE},
    "CGB": {"name": "칠곡보", "aliases": ["칠곡보"], "kind": WEIR_SITE},
    "GJGRB": {"name": "강정고령보", "aliases": ["강정고령보"], "kind": WEIR_SITE},
    "GJGR": {"name": "낙동강 강정·고령", "aliases": ["강정·고령", "강정고령"], "kind": ALERT_SITE},
    "DSB": {"name": "달성보", "aliases": ["달성보"], "kind": WEIR_SITE},
    "HCB": {"name": "합천창녕보", "aliases": ["합천창녕보"], "kind": WEIR_SITE},
    "CHB": {"name": "창녕함안보", "aliases": ["창녕함안보", "함안보"], "kind": WEIR_SITE},
    "CS": {"name": "낙동강 칠서", "aliases": ["칠서"], "kind": ALERT_SITE},
    "MGMR": {"name": "낙동강 물금·매리", "aliases": ["물금·매리", "물금매리", "물금", "매리"], "kind": ALERT_SITE},
    "SCB": {"name": "승촌보", "aliases": ["승촌보"], "kind": WEIR_SITE},
    "JSB": {"name": "죽산보", "aliases": ["죽산보"], "kind": WEIR_SITE},
    "SaJB": {"name": "세종보", "aliases": ["세종보"], "kind": WEIR_SITE},
    "GJB": {"name": "공주보", "aliases": ["공주보"], "kind": WEIR_SITE},
    "BJB": {"name": "백제보", "aliases": ["백제보"], "kind": WEIR_SITE},
}

# TFT settings (same as CODE/TFT_TL_PLOT.py)
INPUT_VARIABLES = ["Cyanocell", "WT", "Chla", "TN", "TP", "WL", "Discharge", "Temp", "Prec", "Forecast"]
INPUT_SEQUENCE = 2
OUTPUT_SEQUENCE = 1
QUANTILES = [0.2, 0.5, 0.8]
TRAIN_END = "2021-12-31"
STAGE_BOUNDS_LOG10 = [3, 4, 5, 6]             # log10(1+cells): Stage 0..4
# 상수원 구간 alert thresholds (cells/mL, two consecutive samples), 조류경보제 운영 매뉴얼 2025.
# Used only to check the LLM's alert_level against the forecast median.
ALERT_THRESHOLDS = [(1_000, "관심"), (10_000, "경계"), (1_000_000, "조류대발생")]
# "reordered" = Cyanocell column first, as CODE/ does; "csv" = the order of the model's col_to_idx.
# Neither reproduces MODEL3_LOC_final_results.csv (see README), so this stays switchable.
TFT_COLUMN_ORDER = "reordered"
TFT_CPU_THREADS = 1  # Tiny 3-row inference batches otherwise oversubscribe this 64-thread host.

# Management documents. `published` is used by the strict leak policy. `covers_year` marks a
# report of one season's outcomes: the redact policy hides it until that year is over, because its
# tables give dates as month.day without the year and cannot be filtered chunk by chunk.
DOCUMENTS = {
    "2023년_조류(녹조)발생과_대응_연차보고서.pdf": {
        "title": "2023년 조류(녹조) 발생과 대응 연차보고서", "published": "2024-01-01", "covers_year": 2023},
    "조류경보제 운영 메뉴얼2025.pdf": {
        "title": "조류경보제 운영 매뉴얼 2025", "published": "2025-08-01", "covers_year": None},
}

# Active retrieval sources are the reviewed parsed JSON corpus. Original PDFs
# remain available for provenance verification, never as an implicit fallback.
DOCUMENTS = _json.loads((MODEL_DIR / 'specs/parsed_document_registry.json').read_text())['documents']

# Local LLM (Ollama; start with ~/ollama/start_ollama.sh)
OLLAMA_URL = "http://127.0.0.1:11500"
LLM_MODEL = "exaone3.5:7.8b"
EMBED_MODEL = "bge-m3"
# num_predict caps the output: with JSON-constrained decoding EXAONE once looped past 36,000 tokens.
LLM_OPTIONS = {"temperature": 0, "seed": 42, "num_ctx": 32768, "num_predict": 3000}

# Retrieval
CHUNK_CHARS = 900
CHUNK_OVERLAP = 150
TOP_K = 5
OBS_WEEKS = 4                                 # weeks of observations shown to the LLM

# V4 adds bounded EXAONE tool control to V3 grounded answer generation.
ANSWER_CONTEXT_MAX_CHARS = 28000
ANSWER_MAX_TOKENS = 2400
ANSWER_MAX_ATTEMPTS = 2
MANAGEMENT_ANSWER_MAX_ATTEMPTS = ANSWER_MAX_ATTEMPTS  # same bounded repair policy for every task

# Bounded EXAONE tool-control loop. No model weights are updated.
AGENT_MAX_STEPS = 12
AGENT_MAX_SEARCHES = 3
AGENT_MAX_CONTEXT_CHARS = 26000
AGENT_DEADLINE_SECONDS = 420
AGENT_MAX_DECISION_TOKENS = 500

# Bounded local inference timeout; long document reviews can exceed 90 seconds.
LLM_CALL_TIMEOUT_SECONDS = 180


# Deployment-only path/service overrides. Original source is preserved upstream.
import os as _deploy_os
ROOT = Path(_deploy_os.environ.get("ALGAE_RESOURCE_ROOT", str(ROOT))).resolve()
DATA_DIR = ROOT / "DATA"
PICKLE_DIR = ROOT / "selected pickle"
TFT_RESULTS_CSV = PICKLE_DIR / "MODEL3_LOC_final_results.csv"
DOCS_DIR = ROOT / "관리문서"
PARSED_DOCS_DIR = ROOT / "PARSED_DATA"
INDEX_DIR = ROOT / "index"
LOG_DIR = Path(_deploy_os.environ.get("AGENT_LOG_DIR", str(LOG_DIR))).resolve()
OLLAMA_URL = _deploy_os.environ.get("OLLAMA_URL", "http://ollama:11434").rstrip("/")
LLM_MODEL = _deploy_os.environ.get("LLM_MODEL", "exaone3.5:7.8b")
if _deploy_os.environ.get("EMBED_MODEL", "bge-m3") not in {"bge-m3", "bge-m3:latest"}:
    raise ValueError("This verified index requires bge-m3; rebuild the index before changing embeddings.")
EMBED_MODEL = _deploy_os.environ.get("EMBED_MODEL", "bge-m3")

# Keep the original context by default. The 16K comparison profile is opt-in.
def _deploy_int(name, default, low, high):
    value = int(_deploy_os.environ.get(name, default))
    if not low <= value <= high:
        raise ValueError(f"{name} must be in {low}..{high}")
    return value

_deploy_ctx = _deploy_int("ALGENT_NUM_CTX", 32768, 16384, 32768)
if _deploy_ctx not in (16384, 32768):
    raise ValueError("ALGENT_NUM_CTX must be 16384 or 32768")
LLM_OPTIONS = dict(LLM_OPTIONS, num_ctx=_deploy_ctx)
_deploy_threads = _deploy_os.environ.get("ALGENT_CPU_THREADS", "auto")
if _deploy_os.environ.get("ACCELERATOR", "cpu") == "cpu" and _deploy_threads != "auto":
    if not _deploy_threads.isdecimal() or not 1 <= int(_deploy_threads) <= 1024:
        raise ValueError("ALGENT_CPU_THREADS에는 auto 또는 1~1024의 정수를 입력하세요.")
    LLM_OPTIONS["num_thread"] = int(_deploy_threads)
LLM_CALL_TIMEOUT_SECONDS = _deploy_int("ALGENT_LLM_CALL_TIMEOUT_SECONDS", 180, 1, 7200)
QUERY_TIMEOUT_SECONDS = _deploy_int("ALGENT_QUERY_TIMEOUT_SECONDS", 420, 1, 7200)
