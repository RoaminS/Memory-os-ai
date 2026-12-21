"""Memory OS ai: a local-first long-term memory engine for LLM agents."""


def _single_threaded_blas() -> None:
    """On macOS, faiss (its own bundled OpenMP) and torch/sentence-transformers
    (Accelerate/MKL) each spin up a multi-threaded BLAS pool; running both
    multi-threaded in one process reliably segfaults during faiss search once
    torch has also run. Forcing single-threaded BLAS everywhere avoids the
    conflict entirely; set before either library is ever imported (see also the
    defensive per-library calls in embed.py and vector_index.py).

    4.3.0 (W1): ``import os`` inside a function, used only as ``os.<attribute>`` (the E2 guard's whitelist), and
    nothing added to the package namespace (formerly ``import os as _os``)."""
    import os

    for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ.setdefault(name, "1")
    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")


_single_threaded_blas()
del _single_threaded_blas

from .config import Config  # noqa: E402


def __getattr__(name):
    """4.5.0 (Lot 2): the engine (numpy and all its modules, a third of the start of ``memory-os-relay``, which never
    opens one) is imported by the first use of its names, ``from memory_os_v4 import MemoryV4`` included."""
    if name == "MemoryV4":
        from .memory import MemoryV4 as value
    elif name == "SearchHit":
        from .retrieval import SearchHit as value
    elif name == "MemoryItem":
        from .store import MemoryItem as value
    else:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    globals()[name] = value
    return value


__all__ = ["MemoryV4", "Config", "MemoryItem", "SearchHit"]

__version__ = "4.5.0"
