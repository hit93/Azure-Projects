"""
LangSmith observability helpers for Resolve.

Provides a single, safe import surface for tracing so agents and orchestrator
stages do not duplicate optional-dependency fallbacks. When LangSmith is not
installed or tracing is disabled, every helper degrades to a no-op.
"""

from typing import Any, Callable, TypeVar

F = TypeVar("F", bound=Callable[..., Any])

try:
    from langsmith import traceable  # type: ignore
    from langsmith.run_helpers import get_current_run_tree  # type: ignore

    LANGSMITH_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only in minimal installs
    LANGSMITH_AVAILABLE = False

    def traceable(*args: Any, **kwargs: Any) -> Any:
        """No-op replacement supporting both @traceable and @traceable(...)."""
        if len(args) == 1 and callable(args[0]) and not kwargs:
            return args[0]

        def decorator(func: F) -> F:
            return func

        return decorator

    def get_current_run_tree() -> None:
        return None


def add_trace_metadata(**metadata: Any) -> None:
    """Attach metadata to the active LangSmith run, ignoring empty values."""
    run_tree = get_current_run_tree()
    if run_tree is None or not hasattr(run_tree, "add_metadata"):
        return

    clean = {key: value for key, value in metadata.items() if value is not None}
    if clean:
        run_tree.add_metadata(clean)


def add_trace_tags(*tags: str) -> None:
    """Attach tags to the active LangSmith run, ignoring empty values."""
    run_tree = get_current_run_tree()
    if run_tree is None or not hasattr(run_tree, "add_tags"):
        return

    clean = [tag for tag in tags if tag]
    if clean:
        run_tree.add_tags(clean)
