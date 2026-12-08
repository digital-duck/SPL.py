"""SPL 3.0 — extension layer over the SPL 2.0 core (spl/).

New in 3.0 over SPL 2.0:
  - WorkflowRegistry: name → WorkflowDef mapping (local + Hub-backed)
  - WorkflowComposer: CALL workflow_name(@args) INTO @var
  - COMMIT status → EXCEPTION channel mapping
  - IMPORT directive for multi-file workflow loading
  - CALL PARALLEL for concurrent sub-workflow dispatch
  - Hub-to-Hub peering for WAN workflow routing
"""

try:                                      # one source of truth: the installed spl-llm version
    from importlib.metadata import PackageNotFoundError, version as _dist_version
    __version__ = _dist_version("spl-llm")
except Exception:                         # not installed (e.g. running from a bare checkout)
    __version__ = "unknown"

# spl3 resolves code only from this repository's packages. (Earlier versions
# extended __path__ into a sibling SPL20/ checkout; nothing resolved through it
# and it could silently pick up a stale module.) Base adapter types come from
# spl/adapters via the explicit extension in spl3/adapters/__init__.py.
