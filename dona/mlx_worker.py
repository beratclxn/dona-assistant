"""Single-thread executor for Apple Silicon MLX inference.

MLX >= 0.31.2 binds Metal GPU streams thread-locally. Running model loading,
warmup, STT, LLM generation, or Kokoro TTS across different ``asyncio.to_thread``
worker threads raises ``RuntimeError: There is no Stream(gpu, 0) in current thread.``.
This module pins every MLX operation onto one dedicated worker thread.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import queue
import threading
from typing import Any, Callable, Iterator, TypeVar

T = TypeVar("T")

_LOCK = threading.Lock()
_EXECUTOR: ThreadPoolExecutor | None = None
_WORKER_THREAD_ID: int | None = None


def _capture_thread_id() -> None:
    global _WORKER_THREAD_ID
    _WORKER_THREAD_ID = threading.get_ident()


def _get_executor() -> ThreadPoolExecutor:
    global _EXECUTOR
    with _LOCK:
        if _EXECUTOR is None:
            _EXECUTOR = ThreadPoolExecutor(
                max_workers=1,
                thread_name_prefix="dona-mlx",
                initializer=_capture_thread_id,
            )
        return _EXECUTOR


def is_mlx_thread() -> bool:
    """Return True if the current thread is the dedicated MLX worker thread."""
    return threading.get_ident() == _WORKER_THREAD_ID


def run_in_mlx_thread(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Run ``fn(*args, **kwargs)`` on the dedicated MLX thread (re-entrant safe)."""
    if is_mlx_thread():
        return fn(*args, **kwargs)
    future = _get_executor().submit(fn, *args, **kwargs)
    return future.result()


def stream_in_mlx_thread(gen_fn: Callable[..., Iterator[T]], *args: Any, **kwargs: Any) -> Iterator[T]:
    """Stream items from ``gen_fn(*args, **kwargs)`` executed on the MLX thread."""
    if is_mlx_thread():
        yield from gen_fn(*args, **kwargs)
        return

    q: queue.Queue[tuple[bool, Any] | object] = queue.Queue()
    sentinel = object()
    cancel = threading.Event()

    def _driver() -> None:
        it = gen_fn(*args, **kwargs)
        try:
            for item in it:
                if cancel.is_set():
                    break
                q.put((True, item))
        except BaseException as exc:
            q.put((False, exc))
        finally:
            close = getattr(it, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
            q.put(sentinel)

    future = _get_executor().submit(_driver)
    try:
        while True:
            msg = q.get()
            if msg is sentinel:
                break
            ok, payload = msg  # type: ignore[misc]
            if not ok:
                raise payload
            yield payload
    finally:
        cancel.set()
        future.result()
