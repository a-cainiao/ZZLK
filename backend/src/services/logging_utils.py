"""Loguru-based project logging setup and helpers."""
from __future__ import annotations

import contextvars
import logging
import sys
from pathlib import Path
from time import perf_counter
from typing import Any

from loguru import logger


_run_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("run_id", default="-")


class InterceptHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        frame, depth = logging.currentframe(), 2
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1

        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def _log_filter(record: dict[str, Any]) -> bool:
    record["extra"]["run_id"] = _run_id_var.get()
    return True


def set_run_id(run_id: str):
    return _run_id_var.set(run_id or "-")


def reset_run_id(token: contextvars.Token[str]) -> None:
    _run_id_var.reset(token)


def current_run_id() -> str:
    return _run_id_var.get()


def configure_logging(
    *,
    level: str = "INFO",
    log_dir: Path | None = None,
    to_file: bool = True,
    max_bytes: int = 10 * 1024 * 1024,
    backup_count: int = 5,
) -> None:
    logger.remove()
    log_format = (
        "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> "
        "<level>{level: <8}</level> "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> "
        "[run_id={extra[run_id]}] "
        "<level>{message}</level>"
    )
    logger.add(
        sys.stdout,
        level=level.upper(),
        format=log_format,
        filter=_log_filter,
        enqueue=True,
        backtrace=False,
        diagnose=False,
    )

    if to_file and log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        logger.add(
            log_dir / "app.log",
            level=level.upper(),
            format="{time:YYYY-MM-DD HH:mm:ss.SSS} {level: <8} {name}:{function}:{line} [run_id={extra[run_id]}] {message}",
            filter=_log_filter,
            rotation=max_bytes,
            retention=backup_count,
            encoding="utf-8",
            enqueue=True,
            backtrace=False,
            diagnose=False,
        )

    logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True)
    for logger_name in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(logger_name).setLevel(logging.WARNING)


def brief_text(value: str | None, *, limit: int = 160) -> str:
    if not value:
        return ""
    normalized = " ".join(value.split())
    if len(normalized) <= limit:
        return normalized
    return f"{normalized[:limit]}..."


def safe_len(value: Any) -> int:
    try:
        return len(value)
    except TypeError:
        return 0


class LogTimer:
    def __init__(self) -> None:
        self.started_at = perf_counter()

    def elapsed_ms(self) -> float:
        return round((perf_counter() - self.started_at) * 1000, 2)
