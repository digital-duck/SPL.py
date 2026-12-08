"""Bridge to the SPL recipe RAG store (~/.spl/rag/recipes).

Uses dd_embed (Ollama, nomic-embed-text) + dd_vectordb (ChromaDB).
Powers recipe retrieval for splc (.spl -> target) few-shot context.

Storage: spl.config.recipe_store_dir()  (~/.spl/rag/recipes, override $SPL_RAG_HOME)
Index:   built by `python -m spl3.rag.index_recipes` from this repo's cookbook
"""

from __future__ import annotations

import sys
from pathlib import Path

# ── Paths ──────────────────────────────────────────────────────────────────────
# streamlit/ -> ui/ -> spl/ -> repo root
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from spl.config import recipe_store_dir as _recipe_store_dir

_CHROMA_DIR = _recipe_store_dir()

# ── Optional import ────────────────────────────────────────────────────────────
_AVAILABLE    = False
_IMPORT_ERROR = ""

try:
    from spl3.rag.search import search_recipes as _search
    _AVAILABLE = True
except ImportError as _e:
    _IMPORT_ERROR = str(_e)


# ── Public API ─────────────────────────────────────────────────────────────────

def is_available() -> bool:
    return _AVAILABLE and _CHROMA_DIR.exists()


def import_error() -> str:
    if not _AVAILABLE:
        return _IMPORT_ERROR
    if not _CHROMA_DIR.exists():
        return f"RAG store not indexed yet: {_CHROMA_DIR}"
    return ""


def count() -> int:
    """Number of indexed recipes. Returns -1 on error."""
    if not is_available():
        return -1
    try:
        from dd_vectordb import ChromaVectorDB
        db = ChromaVectorDB(collection_name="spl_recipes",
                            persist_directory=str(_CHROMA_DIR), metric="cosine")
        return db.count()
    except Exception:
        return -1


def query(description: str, top_k: int = 5) -> list[dict]:
    """Retrieve top-k similar SPL recipes for a description.

    Returns list of dicts: {name, description, category, spl_source, score}
    """
    if not is_available():
        return []
    try:
        hits = _search(description, k=top_k)
        return [
            {
                "name":        h.name,
                "description": h.description,
                "category":    h.category,
                "spl_source":  h.spl_source,
                "score":       h.score,
                "source":      "spl_cookbook",
            }
            for h in hits
        ]
    except Exception:
        return []


def seed_cookbook() -> tuple[int, str]:
    """(Re-)index this repo's cookbook recipes into the recipe RAG store.

    Runs `python -m spl3.rag.index_recipes --reset` to rebuild from scratch.
    Returns (count_indexed, message).
    """
    import subprocess
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "spl3.rag.index_recipes", "--reset"],
            capture_output=True, text=True, timeout=300, cwd=str(_REPO_ROOT),
        )
        c = count()
        if proc.returncode == 0:
            return c, f"Indexed {c} recipes into SPL RAG store."
        return -1, proc.stderr or proc.stdout or "Indexing failed."
    except Exception as e:
        return -1, str(e)


def spl3_root() -> Path:
    """Return this repository's root (name kept for callers)."""
    return _REPO_ROOT


def chroma_dir() -> Path:
    return _CHROMA_DIR
