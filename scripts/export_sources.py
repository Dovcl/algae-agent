#!/usr/bin/env python3
"""Export an allowlisted, portable deployment snapshot without changing sources."""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


DEPLOY_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_FILES = (
    "package.json", "package-lock.json", "index.html", "tsconfig.json",
    "tsconfig.app.json", "tsconfig.node.json", "vite.config.ts", "eslint.config.js",
)
TEST_FIXTURE = "QUESTIONS/C4_v2/C4_V2_유형별질문_20261028.json"
EXCLUDED = {
    "secrets_and_machine_configuration": ".env, .git, SSH/server configuration and original operating manuals",
    "generated_files": ".venv, node_modules, dist, __pycache__, logs, run and evaluation output",
    "unneeded_research_assets": "INTEGRATED_DB, CODE, old model versions/indices, plots and unreferenced PDFs",
    "model_runtime": "Ollama binaries and language/embedding model weights are installed separately",
}

CONFIG_OVERRIDES = '''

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
'''

ENSURE_SERVER = '''def ensure_server():
    """Ollama is managed by the deployment launcher, never by an engine worker."""
    if not server_ready():
        raise SystemExit(
            f"Ollama is unavailable at {config.OLLAMA_URL}. "
            "Run the deployment launcher and check the Ollama service logs."
        )
'''


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def within(root: Path, relative: str) -> Path:
    """Reject symlinks or metadata that refer outside the declared source tree."""
    candidate = root / relative
    # A renamed document may keep its old name as an alias to a file beside it.
    alias = candidate.is_symlink() and candidate.resolve().parent == candidate.parent.resolve()
    if (candidate.is_symlink() and not alias) or not candidate.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Unsafe source path: {relative}")
    if not candidate.is_file():
        raise FileNotFoundError(f"Required source is missing: {relative}")
    return candidate


def files_in(directory: Path):
    if not directory.is_dir() or directory.is_symlink():
        raise FileNotFoundError(f"Required source directory is missing: {directory.name}")
    for path in sorted(directory.rglob("*")):
        parts = path.relative_to(directory).parts
        if any(p.startswith(".") or p in {"__pycache__", "node_modules"} for p in parts):
            continue
        if path.is_symlink():
            raise ValueError(f"Unexpected source symlink: {path.name}")
        if path.is_file() and path.suffix.lower() not in {".pyc", ".pyo", ".pem", ".key", ".p12", ".pfx"}:
            yield path


def patch_chat(source: str) -> str:
    """Replace only lifecycle/docstring nodes, preserving agent request behavior."""
    tree = ast.parse(source)
    replacements = []
    first = tree.body[0]
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
        replacements.append((first.lineno, first.end_lineno,
                             '"""Terminal interface; deployment launcher owns the Ollama lifecycle."""\n'))
    matches = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "ensure_server"]
    if len(matches) != 1:
        raise ValueError("Expected exactly one chat.ensure_server function; review exporter compatibility.")
    n = matches[0]
    replacements.append((n.lineno, n.end_lineno, ENSURE_SERVER))
    for n in tree.body:
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "START_SCRIPT" for t in n.targets):
            replacements.append((n.lineno, n.end_lineno, "# Service lifecycle is managed outside this process.\n"))
    lines = source.splitlines(keepends=True)
    for start, end, replacement in sorted(replacements, reverse=True):
        lines[start - 1:end] = [replacement]
    result = "".join(lines)
    ast.parse(result)
    return result


def git_revision(root: Path) -> str | None:
    try:
        p = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                           capture_output=True, text=True, check=True)
        return p.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def check_release(engine: Path, version: str) -> str:
    """The engine folder must be exactly the build its own release manifest describes."""
    release = read_json(within(engine, "release_manifest.json"))
    if release["version"] != version:
        raise ValueError(f"Engine version {version} differs from its release manifest {release['version']}.")
    for relative, expected in release["source_sha256"].items():
        if sha256(within(engine, relative).read_bytes()) != expected:
            raise ValueError(f"Engine source differs from its release manifest: {relative}")
    return release["bundle_sha256"]


def export(ui: Path, agent: Path, engine: Path, replace: bool = False) -> dict:
    outputs = [DEPLOY_ROOT / name for name in ("vendor", "resources", "SOURCE_MANIFEST.json")]
    if any(p.exists() for p in outputs) and not replace:
        raise ValueError("Snapshot already exists. Use --replace to refresh generated vendor/resources files.")
    if any(p.is_symlink() for p in outputs):
        raise ValueError("Generated output paths must not be symlinks.")
    committed_manifest = DEPLOY_ROOT / "config/resources-manifest.json"
    if committed_manifest.is_symlink():
        raise ValueError("The committed resource manifest must not be a symlink.")
    model_rel = "MODEL_C4_V4"
    model = engine
    active = read_json(within(model, "active_document_index.json"))["directory"]
    if Path(active).name != active or active in {".", ".."}:
        raise ValueError("The active index must be one local directory name.")
    index_meta = read_json(within(model, f"{active}/v2_manifest.json"))
    if index_meta.get("embedding_model") != "bge-m3":
        raise ValueError("This deployment requires the verified bge-m3 index.")
    pipeline = ast.parse(within(model, "c4_pipeline.py").read_text(encoding="utf-8"))
    versions = {value.value for node in ast.walk(pipeline) if isinstance(node, ast.Dict)
                for key, value in zip(node.keys, node.values)
                if isinstance(key, ast.Constant) and key.value == "engine_version"
                and isinstance(value, ast.Constant) and isinstance(value.value, str)}
    if len(versions) != 1:
        raise ValueError("Cannot identify a unique agent runtime version; review source before export.")
    bundle = check_release(engine, next(iter(versions)))
    timestamp = datetime.now(timezone.utc).isoformat()
    entries = []
    resources = []
    with tempfile.TemporaryDirectory(prefix=".export-", dir=DEPLOY_ROOT) as tmp:
        stage = Path(tmp)

        def copy(root: Path, relative: str, dest: str, origin: str, patch: str | None = None):
            src = within(root, relative)
            data = src.read_bytes()
            original_hash = sha256(data)
            if patch == "config_environment":
                data = (data.decode("utf-8") + CONFIG_OVERRIDES).encode("utf-8")
            elif patch == "external_ollama_lifecycle":
                data = patch_chat(data.decode("utf-8")).encode("utf-8")
            elif patch == "portable_test_fixture":
                source = data.decode("utf-8")
                original = f"config.ROOT/'{TEST_FIXTURE}'"
                replacement = f"Path(__file__).resolve().parent/'fixtures/{Path(TEST_FIXTURE).name}'"
                if source.count(original) != 1:
                    raise ValueError("Historical test fixture reference changed; review exporter compatibility.")
                data = source.replace(original, replacement).encode("utf-8")
            target = stage / dest
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            entry = {"source": origin, "source_path": relative, "destination": dest,
                     "source_sha256": original_hash, "deployed_sha256": sha256(data), "size": len(data)}
            if patch:
                entry["patch"] = patch
            entries.append(entry)
            if dest.startswith("resources/"):
                resources.append({"path": dest.removeprefix("resources/"), "size": len(data), "sha256": sha256(data)})

        for subdir in ("backend/app", "frontend/src", "frontend/public"):
            for src in files_in(ui / subdir):
                rel = src.relative_to(ui).as_posix()
                copy(ui, rel, "vendor/ui/" + rel, "ui")
        copy(ui, "backend/requirements.txt", "vendor/ui/backend/requirements.txt", "ui")
        for name in FRONTEND_FILES:
            copy(ui, f"frontend/{name}", f"vendor/ui/frontend/{name}", "ui")
        for src in sorted(model.glob("*.py")):
            patch = {"config.py": "config_environment", "chat.py": "external_ollama_lifecycle"}.get(src.name)
            copy(engine, src.name, f"vendor/agent/{model_rel}/{src.name}", "engine", patch)
        # This patch is also reviewed as ordinary Python in the vendor tree.
        # Applying it to the staged copy keeps deployment changes out of research runs.
        applied = subprocess.run(
            ["git", "apply", "--no-index", "--whitespace=nowarn", str(DEPLOY_ROOT / "scripts/engine/feedback.patch")],
            cwd=stage, capture_output=True, text=True,
            env={**os.environ, "GIT_CEILING_DIRECTORIES": str(stage.parent)},
        )
        if applied.returncode:
            raise ValueError(f"Deployment engine patch no longer applies: {applied.stderr.strip()}")
        for entry in entries:
            if entry["source"] != "engine":
                continue
            deployed = (stage / entry["destination"]).read_bytes()
            if sha256(deployed) != entry["deployed_sha256"]:
                entry.update(patch="deployment_question_runtime", deployed_sha256=sha256(deployed), size=len(deployed))
        copy(DEPLOY_ROOT, "scripts/engine/query_runtime.py",
             f"vendor/agent/{model_rel}/query_runtime.py", "deployment")
        for subdir in ("specs", "tests"):
            for src in files_in(model / subdir):
                rel = src.relative_to(engine).as_posix()
                patch = "portable_test_fixture" if subdir == "tests" and src.name == "test_runtime.py" else None
                copy(engine, rel, f"vendor/agent/{model_rel}/" + rel, "engine", patch)
        copy(agent, TEST_FIXTURE,
             f"vendor/agent/{model_rel}/tests/fixtures/{Path(TEST_FIXTURE).name}", "agent")
        copy(engine, "active_document_index.json",
             f"vendor/agent/{model_rel}/active_document_index.json", "engine")

        catalog = read_json(within(model, "specs/observation_catalog.json"))["sites"]
        for rel in sorted({x["path"] for x in catalog.values()}):
            if not rel.startswith("DATA/"):
                raise ValueError("Registered observations must be inside DATA/.")
            copy(agent, rel, "resources/" + rel, "agent")
        # Register exactly the site's checkpoint expected by the original engine.
        config_tree = ast.parse((model / "config.py").read_text(encoding="utf-8"))
        sites = next(ast.literal_eval(n.value) for n in config_tree.body if isinstance(n, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == "SITES" for t in n.targets))
        for river, codes in sites.items():
            for code in codes:
                checkpoints = sorted((agent / "selected pickle" / river / f"{code}_final").glob("*.pt"))
                if len(checkpoints) != 1:
                    raise ValueError(f"Expected exactly one trained checkpoint for {code}.")
                rel = checkpoints[0].relative_to(agent).as_posix()
                copy(agent, rel, "resources/" + rel, "agent")
        rel = "selected pickle/MODEL3_LOC_final_results.csv"
        copy(agent, rel, "resources/" + rel, "agent")
        for name in index_meta["documents"]:
            rel = "PARSED_DATA/" + name
            copy(agent, rel, "resources/" + rel, "agent")
        for name in index_meta.get("original_pdfs", {}):
            rel = "관리문서/" + name
            copy(agent, rel, "resources/" + rel, "agent")
        for src in files_in(model / active):
            copy(engine, src.relative_to(engine).as_posix(),
                 "resources/index/" + src.relative_to(model / active).as_posix(), "engine")
        # The engine withholds every alert decision unless it finds this exact manual.
        # The verified index ships it under an older file name, so point at that one.
        sections = stage / "vendor/agent" / model_rel / "specs/manual_sections.json"
        manual = read_json(sections)
        shipped = [name for name, digest in index_meta.get("original_pdfs", {}).items() if digest == manual["pdf_sha256"]]
        if len(shipped) != 1 or index_meta["documents"].get(manual["document"]) != manual["parsed_sha256"]:
            raise ValueError("The alert manual used by the engine is not the one in the verified index.")
        if manual["pdf"] != shipped[0]:
            data = sections.read_text(encoding="utf-8").replace(json.dumps(manual["pdf"]), json.dumps(shipped[0], ensure_ascii=False))
            sections.write_text(data, encoding="utf-8")
            deployed = sections.read_bytes()
            entry = next(e for e in entries if e["destination"] == sections.relative_to(stage).as_posix())
            entry.update(patch="shipped_manual_name", deployed_sha256=sha256(deployed), size=len(deployed))
        # Fail before publishing if any source has changed during this export.
        for entry in entries:
            root = {"ui": ui, "agent": agent, "engine": engine, "deployment": DEPLOY_ROOT}[entry["source"]]
            if sha256(within(root, entry["source_path"]).read_bytes()) != entry["source_sha256"]:
                raise ValueError("Source changed during export; retry with a stable working tree.")
        for group, folder in (("documents", "PARSED_DATA"), ("original_pdfs", "관리문서"), ("index", "index")):
            for name, expected in index_meta.get(group, {}).items():
                if sha256((stage / "resources" / folder / name).read_bytes()) != expected:
                    raise ValueError(f"Verified index resource does not match its manifest: {folder}/{name}")
        for name, expected in index_meta.get("specs", {}).items():
            if sha256((stage / "vendor/agent" / model_rel / "specs" / name).read_bytes()) != expected:
                raise ValueError(f"Index and runtime specs differ: {name}")
        resource_manifest = {"schema_version": 1, "created_at": timestamp,
                             "files": sorted(resources, key=lambda e: e["path"]),
                             "total_bytes": sum(x["size"] for x in resources)}
        # Code-only updates should keep the resource archive byte-for-byte reusable.
        if committed_manifest.is_file():
            previous = read_json(committed_manifest)
            if all(previous.get(key) == resource_manifest[key] for key in ("schema_version", "files", "total_bytes")):
                resource_manifest = previous
        write_json(stage / "resources/manifest.json", resource_manifest)
        (stage / "resources/.gitkeep").write_text("", encoding="utf-8")
        manifest = {"schema_version": 1, "created_at": timestamp, "agent_implementation": model_rel,
                    "agent_runtime_version": versions.pop(), "engine_bundle_sha256": bundle, "active_index": active,
                    "ui_git_revision": git_revision(ui),
                    "source_policy": "Current working-tree files; source_sha256 is authoritative, including uncommitted changes.",
                    "excluded": EXCLUDED, "files": sorted(entries, key=lambda e: e["destination"]),
                    "resources_manifest_sha256": sha256((stage / "resources/manifest.json").read_bytes())}
        write_json(stage / "SOURCE_MANIFEST.json", manifest)
        # Only generated paths owned by this exporter are refreshed.
        for output in outputs:
            if output.is_dir():
                shutil.rmtree(output)
            elif output.exists():
                output.unlink()
            shutil.move(str(stage / output.name), str(output))
        committed_manifest.parent.mkdir(parents=True, exist_ok=True)
        committed_manifest.write_bytes((DEPLOY_ROOT / "resources/manifest.json").read_bytes())
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ui-root", type=Path, default=DEPLOY_ROOT.parent.parent / "Algae_Agent_App")
    parser.add_argument("--agent-root", type=Path, default=DEPLOY_ROOT.parent)
    parser.add_argument("--engine-root", type=Path, default=DEPLOY_ROOT.parent / "최종에이전트/ALGent",
                        help="ALGent release folder containing release_manifest.json")
    parser.add_argument("--replace", action="store_true", help="Refresh only generated vendor/, resources/ and source manifest")
    args = parser.parse_args()
    try:
        manifest = export(args.ui_root.resolve(), args.agent_root.resolve(), args.engine_root.resolve(), args.replace)
    except (OSError, ValueError, KeyError, StopIteration) as exc:
        parser.exit(1, f"Snapshot export failed: {exc}\n")
    resources = read_json(DEPLOY_ROOT / "resources/manifest.json")
    print(f"Exported {len(manifest['files'])} files; runtime assets {resources['total_bytes'] / 1024**2:.1f} MiB.")
    print("Original UI/agent sources were not modified. Review SOURCE_MANIFEST.json before publication.")


if __name__ == "__main__":
    main()
