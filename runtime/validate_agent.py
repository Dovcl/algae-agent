"""Read-only checks of real observations, RAG fingerprints and TFT checkpoints."""
import os
import sys

sys.path.insert(0, os.environ["C4_MODEL_DIR"])
from retrieval_service import check_index
from observation_catalog import audit
from rag_index import Index
from forecast_service import load_model
import config

check_index()
index = Index()
result = audit()
failures = [row for row in result["sites"] if row["status"] != "ok"]
if failures:
    raise RuntimeError(f"Observation catalog failed: {failures}")
for codes in config.SITES.values():
    for code in codes:
        load_model(code)
print(f"Agent resources ready: {len(result['sites'])} observation sites; all TFT checkpoints loaded; RAG index validated.", flush=True)
