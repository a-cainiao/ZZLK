"""Capture only numerical usage and public tool labels, scoped to one task."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter

from workflow_labels import purpose_label
from services.studio_runtime import current_operation

_calls: ContextVar[list | None] = ContextVar("studio_calls", default=None)


def token_usage(usage: dict | None) -> dict[str, int]:
    if not usage:
        return {}
    result = {}
    for key, alias in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens"),
                       ("total_tokens", "total_tokens")):
        value = usage.get(key, usage.get(alias))
        if type(value) is int and 0 <= value < 10**12:
            result[key] = value
    if "total_tokens" not in result and {"input_tokens", "output_tokens"} <= result.keys():
        result["total_tokens"] = result["input_tokens"] + result["output_tokens"]
    return result


@contextmanager
def capture_calls(records: list):
    token = _calls.set(records)
    try:
        yield
    finally:
        _calls.reset(token)


@contextmanager
def measure_call(purpose: str, provider: str):
    records = _calls.get()
    record = {}
    if provider != "mock" and (operation := current_operation()):
        operation.before_text()
    if records is None or provider == "mock":
        yield record
        return
    started = perf_counter()
    try:
        yield record
    except Exception:
        record["failed"] = True
        raise
    finally:
        records.append(dict(purpose=purpose_label(purpose), elapsed_ms=round((perf_counter() - started) * 1000),
                            **record))
