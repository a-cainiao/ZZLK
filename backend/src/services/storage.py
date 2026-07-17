"""MySQL and Redis connection helpers."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from loguru import logger
from settings import get_settings


BACKEND_ROOT = Path(__file__).resolve().parents[2]
MYSQL_SCHEMA_PATH = BACKEND_ROOT / "sql" / "schema.sql"
TERMINAL_WORKFLOW_STATUSES = {"success", "failed", "cancelled"}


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


def mysql_storage_enabled() -> bool:
    return get_settings().storage.provider == "mysql"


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
    if not mysql_storage_enabled():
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


def _json_value(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _plain_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump()
        return dumped if isinstance(dumped, dict) else {}
    return {}


def _schema_statements() -> list[str]:
    """Return executable statements from the project-owned MySQL schema."""
    raw_sql = MYSQL_SCHEMA_PATH.read_text(encoding="utf-8")
    without_comments = "\n".join(
        line for line in raw_sql.splitlines() if not line.lstrip().startswith("--")
    )
    return [statement.strip() for statement in without_comments.split(";") if statement.strip()]


def ensure_mysql_schema() -> bool:
    """Create the configured database tables when MySQL persistence is enabled."""
    if not mysql_storage_enabled():
        return False

    try:
        with get_mysql_server_connection() as connection:
            with connection.cursor() as cursor:
                for statement in _schema_statements():
                    cursor.execute(statement)
        logger.debug("MySQL schema ready database={}", get_settings().storage.mysql_database)
        return True
    except Exception as exc:
        logger.warning("MySQL schema initialization failed error={}", exc)
        return False


def _artifact_rows(state: dict[str, Any]) -> list[tuple[Any, ...]]:
    rows: list[tuple[Any, ...]] = []
    for item in state.get("reference_images") or []:
        reference = _plain_mapping(item)
        scene_index = reference.get("scene_index")
        metadata = reference.get("generation_metadata") or {}
        for frame_type, url_key, path_key in (
            ("reference_first_frame", "first_frame_url", "first_frame_local_path"),
            ("reference_last_frame", "last_frame_url", "last_frame_local_path"),
        ):
            url = reference.get(url_key) or ""
            local_path = reference.get(path_key) or ""
            if url or local_path:
                rows.append(("generate_ref_images", scene_index, frame_type, f"scene_{scene_index}_{frame_type}", url, local_path, "image/*", _json_value(metadata)))

    for item in state.get("video_segments") or []:
        segment = _plain_mapping(item)
        scene_index = segment.get("scene_index")
        url = segment.get("video_url") or ""
        if url:
            rows.append(("retry_loop", scene_index, "video_segment", f"scene_{scene_index}_video", url, "", "video/*", _json_value(segment.get("generation_metadata") or {})))

    final_video_url = state.get("final_video_url") or ""
    if final_video_url:
        rows.append(("video_integration", None, "final_video", "final_video", final_video_url, "", "video/*", "{}"))
    return rows


def _upsert_assets(cursor: Any, assets: list[Any]) -> None:
    rows = []
    for item in assets:
        asset = _plain_mapping(item)
        asset_id = str(asset.get("asset_id") or "")
        if not asset_id:
            continue
        rows.append(
            (
                asset_id,
                str(asset.get("name") or asset_id),
                str(asset.get("type") or "other"),
                str(asset.get("path") or ""),
                str(asset.get("url") or ""),
                str(asset.get("description") or ""),
                _json_value(asset.get("keywords") or []),
                _json_value(asset.get("tags") or []),
                bool(asset.get("fixed", False)),
                _json_value(asset.get("metadata") or {}),
            )
        )
    if not rows:
        return
    cursor.executemany(
        """
        INSERT INTO asset_items
            (asset_id, name, type, path, url, description, keywords, tags, fixed, metadata)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            name = VALUES(name), type = VALUES(type), path = VALUES(path), url = VALUES(url),
            description = VALUES(description), keywords = VALUES(keywords), tags = VALUES(tags),
            fixed = VALUES(fixed), metadata = VALUES(metadata)
        """,
        rows,
    )


def persist_workflow_snapshot(
    *,
    run_id: str,
    status: str,
    request_payload: dict[str, Any],
    result_payload: dict[str, Any] | None = None,
) -> bool:
    """Persist the latest workflow snapshot without making persistence a runtime dependency.

    The graph remains runnable with local storage. When MySQL is selected, a persistence
    failure is logged and does not replace the original generation result or error.
    """
    if not mysql_storage_enabled():
        return False
    if not ensure_mysql_schema():
        return False

    state = {**request_payload, **(result_payload or {})}
    settings = get_settings()
    error_message = str(state.get("error") or "")
    is_terminal = status in TERMINAL_WORKFLOW_STATUSES
    try:
        with get_mysql_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO workflow_runs (
                        run_id, status, user_request, llm_provider, llm_model, media_provider,
                        production_plan, common_video_requirements, asset_library_path,
                        final_video_url, quality_report, error_message, request_payload,
                        result_payload, completed_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        CASE WHEN %s THEN CURRENT_TIMESTAMP(3) ELSE NULL END
                    )
                    ON DUPLICATE KEY UPDATE
                        status = VALUES(status),
                        user_request = IF(VALUES(user_request) <> '', VALUES(user_request), user_request),
                        llm_provider = VALUES(llm_provider), llm_model = VALUES(llm_model),
                        media_provider = VALUES(media_provider), production_plan = VALUES(production_plan),
                        common_video_requirements = VALUES(common_video_requirements),
                        asset_library_path = VALUES(asset_library_path), final_video_url = VALUES(final_video_url),
                        quality_report = VALUES(quality_report), error_message = VALUES(error_message),
                        request_payload = VALUES(request_payload), result_payload = VALUES(result_payload),
                        completed_at = CASE
                            WHEN VALUES(status) = 'running' THEN NULL
                            WHEN VALUES(status) IN ('success', 'failed', 'cancelled') THEN CURRENT_TIMESTAMP(3)
                            ELSE completed_at
                        END
                    """,
                    (
                        run_id,
                        status,
                        str(state.get("user_request") or ""),
                        settings.llm.provider,
                        settings.llm.model,
                        settings.media.provider,
                        _json_value(state.get("production_plan") or {}),
                        _json_value(state.get("common_video_requirements") or []),
                        str(state.get("asset_library_path") or ""),
                        str(state.get("final_video_url") or ""),
                        _json_value(state.get("quality_report") or {}),
                        error_message,
                        _json_value(request_payload),
                        _json_value(result_payload or {}),
                        is_terminal,
                    ),
                )

                stage_rows = []
                for stage, item in (_plain_mapping(state.get("stage_status")).items()):
                    execution = _plain_mapping(item)
                    stage_rows.append(
                        (
                            run_id,
                            str(stage),
                            str(execution.get("status") or "pending"),
                            str(execution.get("message") or ""),
                            int(execution.get("retry_count") or 0),
                            _json_value(execution.get("metadata") or {}),
                        )
                    )
                if stage_rows:
                    cursor.executemany(
                        """
                        INSERT INTO workflow_stage_status (run_id, stage, status, message, retry_count, metadata)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        ON DUPLICATE KEY UPDATE
                            status = VALUES(status), message = VALUES(message), retry_count = VALUES(retry_count),
                            metadata = VALUES(metadata), completed_at = CURRENT_TIMESTAMP(3)
                        """,
                        stage_rows,
                    )

                _upsert_assets(cursor, list(state.get("available_assets") or state.get("uploaded_assets") or []))

                if is_terminal:
                    cursor.execute("DELETE FROM workflow_artifacts WHERE run_id = %s", (run_id,))
                    artifact_rows = [(run_id, *row) for row in _artifact_rows(state)]
                    if artifact_rows:
                        cursor.executemany(
                            """
                            INSERT INTO workflow_artifacts
                                (run_id, stage, scene_index, artifact_type, name, url, local_path, mime_type, metadata)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                            """,
                            artifact_rows,
                        )

                    cursor.execute("DELETE FROM workflow_human_feedback WHERE run_id = %s", (run_id,))
                    feedback_rows = []
                    for item in state.get("human_feedback") or []:
                        feedback = _plain_mapping(item)
                        feedback_rows.append(
                            (
                                run_id,
                                str(feedback.get("stage") or ""),
                                str(feedback.get("instruction") or ""),
                                _json_value(feedback.get("scene_indexes") or []),
                                _json_value(feedback.get("attachments") or []),
                                _json_value(feedback.get("metadata") or {}),
                            )
                        )
                    if feedback_rows:
                        cursor.executemany(
                            """
                            INSERT INTO workflow_human_feedback
                                (run_id, stage, instruction, scene_indexes, attachments, metadata)
                            VALUES (%s, %s, %s, %s, %s, %s)
                            """,
                            feedback_rows,
                        )
        logger.info("工作流快照已写入 MySQL run_id={} status={}", run_id, status)
        return True
    except Exception as exc:
        logger.warning("工作流快照写入 MySQL 失败 run_id={} status={} error={}", run_id, status, exc)
        return False


def persist_asset_items(assets: list[Any]) -> bool:
    """Upsert registered assets when the optional MySQL store is enabled."""
    if not mysql_storage_enabled():
        return False
    if not ensure_mysql_schema():
        return False
    try:
        with get_mysql_connection() as connection:
            with connection.cursor() as cursor:
                _upsert_assets(cursor, assets)
        logger.info("素材已写入 MySQL count={}", len(assets))
        return True
    except Exception as exc:
        logger.warning("素材写入 MySQL 失败 count={} error={}", len(assets), exc)
        return False
