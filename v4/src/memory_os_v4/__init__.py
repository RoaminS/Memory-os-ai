"""Memory OS v4: a local-first long-term memory engine for LLM agents."""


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
from .memory import MemoryV4  # noqa: E402
from .retrieval import SearchHit  # noqa: E402
from .store import MemoryItem  # noqa: E402

__all__ = ["MemoryV4", "Config", "MemoryItem", "SearchHit"]

__version__ = "4.3.0"
