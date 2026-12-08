"""Tests for the RAG store locations and the retrieval paths built on them.

No LLM and no embedding model: ``dd_embed.get_adapter`` is replaced by a tiny
deterministic bag-of-words embedder, and every store lives under a temp
SPL_RAG_HOME.
"""

import importlib.metadata
import json
import re
import zlib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("chromadb")
pytest.importorskip("dd_vectordb")
dd_embed = pytest.importorskip("dd_embed")

import spl.config as spl_config


# ── fixtures ──────────────────────────────────────────────────────────────────

class _FakeEmbedder:
    DIM = 64

    def embed(self, texts):
        vecs = []
        for t in texts:
            v = np.zeros(self.DIM, dtype=float)
            for w in re.findall(r"[a-z]+", t.lower()):
                v[zlib.crc32(w.encode()) % self.DIM] += 1.0
            n = np.linalg.norm(v)
            vecs.append(v / n if n else v)
        return SimpleNamespace(success=True, embeddings=vecs, error=None)


class _Cfg:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


@pytest.fixture
def rag_env(tmp_path, monkeypatch):
    """Isolated SPL_RAG_HOME, empty config, fake embedder."""
    home = tmp_path / "ragroot"
    monkeypatch.setenv("SPL_RAG_HOME", str(home))
    cfg = _Cfg()
    monkeypatch.setattr(spl_config, "load_config", lambda: cfg)
    monkeypatch.setattr(dd_embed, "get_adapter", lambda *a, **k: _FakeEmbedder())
    return SimpleNamespace(home=home, cfg=cfg)


def _make_catalog(root: Path) -> Path:
    recipes = [
        ("001", "Summarize", "summarize a long document into bullet points", "basics"),
        ("002", "Self Refine", "iterative self improvement loop with critique", "reasoning"),
        ("003", "Sentiment", "classify customer sentiment of support tickets", "application"),
    ]
    entries = []
    for rid, name, desc, cat in recipes:
        d = root / f"{rid}_{name.lower().replace(' ', '_')}"
        d.mkdir(parents=True)
        (d / "main.spl").write_text(f"-- {desc}\nWORKFLOW {name.split()[0].lower()} DO RETURN 1 END\n")
        entries.append({"id": rid, "name": name, "description": desc, "dir": d.name,
                        "category": cat, "is_active": True, "approval_status": "approved"})
    cat_path = root / "cookbook_catalog.json"
    cat_path.write_text(json.dumps({"recipes": entries}))
    return cat_path


# ── location resolver ─────────────────────────────────────────────────────────

class TestResolver:
    def test_defaults_under_spl_home(self, monkeypatch):
        monkeypatch.delenv("SPL_RAG_HOME", raising=False)
        monkeypatch.setattr(spl_config, "load_config", lambda: _Cfg())
        assert spl_config.recipe_store_dir() == spl_config.SPL_HOME / "rag" / "recipes"
        assert spl_config.code_store_dir() == spl_config.SPL_HOME / "rag" / "code"

    def test_env_override(self, rag_env):
        assert spl_config.recipe_store_dir() == rag_env.home / "recipes"
        assert spl_config.code_store_dir() == rag_env.home / "code"

    def test_option_beats_config_beats_env(self, rag_env, tmp_path):
        rag_env.cfg.values["code_rag.storage_dir"] = str(tmp_path / "from_config")
        assert spl_config.code_store_dir() == tmp_path / "from_config"
        assert spl_config.code_store_dir(tmp_path / "opt") == tmp_path / "opt"

    def test_legacy_relative_default_in_config_is_ignored(self, rag_env):
        rag_env.cfg.values["code_rag.storage_dir"] = ".spl/code_rag"
        assert spl_config.code_store_dir() == rag_env.home / "code"

    def test_tilde_is_expanded(self, rag_env):
        rag_env.cfg.values["code_rag.storage_dir"] = "~/.spl/code_rag"
        assert spl_config.code_store_dir() == Path.home() / ".spl" / "code_rag"

    def test_independent_of_working_directory(self, rag_env, tmp_path, monkeypatch):
        a, b = tmp_path / "a", tmp_path / "b"
        a.mkdir(); b.mkdir()
        monkeypatch.chdir(a)
        first = (spl_config.recipe_store_dir(), spl_config.code_store_dir())
        monkeypatch.chdir(b)
        assert (spl_config.recipe_store_dir(), spl_config.code_store_dir()) == first
        assert all(p.is_absolute() for p in first)


# ── recipe store: indexer, search, splc ───────────────────────────────────────

class TestRecipeStore:
    def _index(self, rag_env, tmp_path):
        from spl3.rag.index_recipes import index_recipes
        catalog = _make_catalog(tmp_path / "cookbook")
        index_recipes(catalog_path=catalog, embed_model="fake", reset=True, verbose=False)
        return catalog

    def test_indexer_writes_under_spl_rag_home(self, rag_env, tmp_path):
        self._index(rag_env, tmp_path)
        assert (rag_env.home / "recipes").is_dir()

    def test_default_catalog_is_this_repository(self):
        from spl3.rag.index_recipes import DEFAULT_CATALOG
        repo = Path(__file__).resolve().parents[1]
        assert DEFAULT_CATALOG == repo / "cookbook" / "cookbook_catalog.json"
        assert DEFAULT_CATALOG.exists()

    def test_search_returns_most_similar_recipe(self, rag_env, tmp_path):
        from spl3.rag.search import search_recipes
        self._index(rag_env, tmp_path)
        hits = search_recipes("iterative self improvement with critique", k=1)
        assert [h.name for h in hits] == ["Self Refine"]

    def test_search_without_store_names_path_and_command(self, rag_env):
        from spl3.rag.search import search_recipes
        with pytest.raises(RuntimeError) as exc:
            search_recipes("anything")
        assert str(rag_env.home / "recipes") in str(exc.value)
        assert "spl3.rag.index_recipes" in str(exc.value)

    def test_splc_uses_recipe_store(self, rag_env, tmp_path):
        from spl3.splc.cli import _fetch_rag_examples
        self._index(rag_env, tmp_path)
        out = _fetch_rag_examples("", "python/langgraph", k=2, verbose=False,
                                  query="classify sentiment of support tickets")
        assert "Similar SPL Recipes" in out
        assert "Sentiment" in out

    def test_splc_warns_without_verbose_when_store_missing(self, rag_env, capsys):
        from spl3.splc.cli import _fetch_rag_examples
        out = _fetch_rag_examples("", "python/langgraph", k=2, verbose=False, query="x")
        err = capsys.readouterr().err
        assert out == ""
        assert str(rag_env.home / "recipes") in err
        assert "spl3.rag.index_recipes" in err


# ── Code-RAG store and text2spl ───────────────────────────────────────────────

class TestCodeRag:
    def test_store_defaults_to_spl_rag_home_not_cwd(self, rag_env, tmp_path, monkeypatch):
        from spl3.code_rag import CodeRAGStore
        monkeypatch.chdir(tmp_path)
        store = CodeRAGStore()
        assert Path(store.storage_dir) == rag_env.home / "code"
        assert not (tmp_path / ".spl").exists()

    def test_text2spl_prompt_uses_retrieved_pairs(self, rag_env):
        from spl3.adapters import get_adapter
        from spl3.code_rag import CodeRAGStore
        from spl3.text2spl import Text2SPL
        store = CodeRAGStore()
        store.add_pair("summarize a document into bullets", "WORKFLOW sum_marker_7 DO RETURN 1 END",
                       {"name": "sum"})
        store.add_pair("classify support ticket sentiment", "WORKFLOW cls_marker_9 DO RETURN 2 END",
                       {"name": "cls"})
        compiler = Text2SPL(adapter=get_adapter("echo"), code_rag=store, rag_top_k=1)
        system, _ = compiler.build_prompt("summarize a long document into bullets", mode="workflow")
        assert "sum_marker_7" in system
        assert "cls_marker_9" not in system

    def test_empty_store_is_reported_with_path_and_seed_command(self, rag_env, capsys):
        from spl3.cli import _open_code_rag
        assert _open_code_rag(True) is None
        err = capsys.readouterr().err
        assert str(rag_env.home / "code") in err
        assert "code-rag seed" in err

    def test_disabled_returns_none_silently(self, rag_env, capsys):
        from spl3.cli import _open_code_rag
        assert _open_code_rag(False) is None
        assert capsys.readouterr().err == ""

    def test_seeded_store_is_opened(self, rag_env, capsys):
        from spl3.cli import _open_code_rag
        from spl3.code_rag import CodeRAGStore
        CodeRAGStore().add_pair("classify tickets", "WORKFLOW c DO RETURN 1 END")
        assert _open_code_rag(True) is not None


# ── package layout ────────────────────────────────────────────────────────────

class TestPackageLayout:
    def test_no_sibling_checkout_on_spl3_path(self):
        import spl3
        repo = Path(__file__).resolve().parents[1]
        for p in spl3.__path__:
            assert Path(p).resolve().is_relative_to(repo), p

    def test_adapter_base_types_come_from_this_repo(self):
        import spl3.adapters.base as base
        repo = Path(__file__).resolve().parents[1]
        assert Path(base.__file__).resolve().is_relative_to(repo / "spl" / "adapters")

    def test_version_is_the_installed_version(self):
        import spl3
        assert spl3.__version__ == importlib.metadata.version("spl-llm")
