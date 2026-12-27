"""Typed provider-limit errors: bridge mapping, CLI exit code/message."""
import asyncio
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from spl.adapters.dd_llm_bridge import DDLLMBridge
from spl.executor import ModelOverloaded, ModelUnavailable
from spl3.cli import main
from spl3.cli.run_cmd import EXIT_TEMPFAIL, _limit_message


def _bridge(entry):
    b = DDLLMBridge.__new__(DDLLMBridge)
    b._provider_name, b._default_model = "fake", ""
    b._impl = SimpleNamespace(call=lambda *a, **k: SimpleNamespace(success=False, error_history=[entry] if entry else []))
    return b


def _gen(entry):
    return asyncio.run(_bridge(entry).generate("hi"))


def test_limit_maps_to_model_overloaded():
    with pytest.raises(ModelOverloaded) as ei:
        _gen({"error": "hit 5-hour limit", "error_type": "ModelOverloaded",
              "limit_score": 1.0, "retry_after": 60.0, "reset_at": "8:50am (America/New_York)"})
    assert ei.value.retry_after == 60.0 and "8:50am" in ei.value.reset_at
    assert "hit 5-hour limit" in str(ei.value)


def test_unavailable_maps():
    with pytest.raises(ModelUnavailable):
        _gen({"error": "cli missing", "error_type": "FileNotFoundError"})


@pytest.mark.parametrize("entry", [{"error": "boom", "error_type": "RuntimeError"}, {"error": "x"}, None])
def test_other_errors_stay_runtime_error(entry):
    with pytest.raises(RuntimeError) as ei:
        _gen(entry)
    assert not isinstance(ei.value, (ModelOverloaded, ModelUnavailable))


def test_message_is_one_line_with_reset():
    exc = ModelOverloaded("dd-llm [claude_cli] failed: limit", reset_at="8:50am (America/New_York)")
    msg = _limit_message(exc)
    assert "usage limit reached" in msg and "8:50am" in msg and "Traceback" not in msg


SPL = '''WORKFLOW limit_demo
  INPUT: @x TEXT
  OUTPUT: @r TEXT
DO
  GENERATE hello(@x) INTO @r
  COMMIT @r WITH status = 'complete'
END
'''


@pytest.fixture
def limit_adapter(monkeypatch, tmp_path):
    import spl3.cli.run_cmd as rc
    async def boom(*a, **k):
        raise ModelOverloaded("dd-llm [claude_cli] failed: limit", reset_at="9pm")
    monkeypatch.setattr(rc, "_run_workflow", boom)
    f = tmp_path / "limit_demo.spl"; f.write_text(SPL)
    return str(f)


def test_cli_exit_75_no_traceback(limit_adapter):
    r = CliRunner().invoke(main, ["run", limit_adapter, "--adapter", "echo", "--persistence", "none"])
    assert r.exit_code == EXIT_TEMPFAIL == 75
    assert "usage limit reached" in r.stderr and "Traceback" not in r.stderr


def test_cli_verbose_keeps_traceback(limit_adapter):
    r = CliRunner().invoke(main, ["-v", "run", limit_adapter, "--adapter", "echo", "--persistence", "none"])
    assert r.exit_code != 75 and isinstance(r.exception, ModelOverloaded)


# ── EXCEPTION WHEN ModelOverloaded catches a bridged limit (task 2.4) ────────

HANDLED = '''WORKFLOW limited
    INPUT @x TEXT
    OUTPUT @result TEXT
DO
    DO
        GENERATE hello(@x) INTO @result
    EXCEPTION
        WHEN ModelOverloaded THEN
            @result := 'rate limited'
    END
    COMMIT @result
END
'''


def _run_with_bridge(source, entry):
    from spl.analyzer import Analyzer
    from spl.lexer import Lexer
    from spl3.executor import SPL3Executor
    from spl3.parser import SPL3Parser

    program = SPL3Parser(Lexer(source).tokenize()).parse()
    executor = SPL3Executor(adapter=_bridge(entry))
    return asyncio.run(executor.execute_program(Analyzer().analyze(program), params={"x": "hi"}))


def test_workflow_handler_catches_a_bridged_limit():
    results = _run_with_bridge(HANDLED, {"error": "hit your 5-hour limit", "error_type": "ModelOverloaded",
                                        "reset_at": "8:50am (America/New_York)"})
    assert results[0].committed_value == "rate limited"


def test_workflow_handler_does_not_catch_other_errors():
    with pytest.raises(RuntimeError, match="boom"):
        _run_with_bridge(HANDLED, {"error": "boom", "error_type": "RuntimeError"})
