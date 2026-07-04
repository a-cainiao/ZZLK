"""MySQL and Redis connection helpers."""
from __future__ import annotations

from typing import Any

from loguru import logger
from settings import get_settings


def get_mysql_connection(database: str | None = None):
    settings = get_settings().storage
    import pymysql

    connect_kwargs = {
        "host": settings.mysql_host,
        "port": settings.mysql_port,
        "user": settings.mysql_user,
        "password": settings.mysql_password or "",
        "charset": "utf8mb4",
        "cursorclass": pymysql.cursors.DictCursor,
        "autocommit": True,
        "connect_timeout": 5,
        "read_timeout": 10,
        "write_timeout": 10,
    }
    if database != "":
        connect_kwargs["database"] = database if database is not None else settings.mysql_database

    return pymysql.connect(**connect_kwargs)


def get_mysql_server_connection():
    return get_mysql_connection(database="")


def get_redis_client():
    settings = get_settings().redis
    import redis

    return redis.Redis.from_url(
        settings.url,
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=10,
    )


def check_mysql() -> dict[str, Any]:
    settings = get_settings().storage
    if settings.provider != "mysql":
        return {"enabled": False, "status": "skipped", "reason": "STORAGE_PROVIDER is not mysql"}

    try:
        with get_mysql_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1 AS ok")
                row = cursor.fetchone()
        logger.info("MySQL 健康检查通过 database={}", settings.mysql_database)
        return {
            "enabled": True,
            "status": "ok" if row and row.get("ok") == 1 else "error",
            "host": settings.mysql_host,
            "port": settings.mysql_port,
            "database": settings.mysql_database,
        }
    except Exception as exc:
        logger.warning("MySQL 健康检查失败 database={} error={}", settings.mysql_database, exc)
        return {
            "enabled": True,
            "status": "error",
            "host": settings.mysql_host,
            "port": settings.mysql_port,
            "database": settings.mysql_database,
            "error": str(exc),
        }


def check_redis() -> dict[str, Any]:
    settings = get_settings().redis
    if not settings.enabled:
        return {"enabled": False, "status": "skipped", "reason": "REDIS_ENABLED is false"}

    try:
        client = get_redis_client()
        pong = client.ping()
        logger.info("Redis 健康检查通过")
        return {"enabled": True, "status": "ok" if pong else "error"}
    except Exception as exc:
        logger.warning("Redis 健康检查失败 error={}", exc)
        return {"enabled": True, "status": "error", "error": str(exc)}
