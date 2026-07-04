-- Video Agent Workflow 本地 MySQL 初始化脚本
-- 适用: MySQL 5.7+/8.x, utf8mb4

CREATE DATABASE IF NOT EXISTS `video_agent`
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE `video_agent`;

CREATE TABLE IF NOT EXISTS `workflow_runs` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `run_id` VARCHAR(64) NOT NULL,
  `status` VARCHAR(32) NOT NULL DEFAULT 'created',
  `user_request` TEXT NOT NULL,
  `llm_provider` VARCHAR(64) NOT NULL DEFAULT '',
  `llm_model` VARCHAR(128) NOT NULL DEFAULT '',
  `media_provider` VARCHAR(64) NOT NULL DEFAULT '',
  `production_plan` JSON NULL,
  `common_video_requirements` JSON NULL,
  `asset_library_path` VARCHAR(1024) NOT NULL DEFAULT '',
  `final_video_url` VARCHAR(2048) NOT NULL DEFAULT '',
  `quality_report` JSON NULL,
  `error_message` TEXT NULL,
  `request_payload` JSON NULL,
  `result_payload` JSON NULL,
  `created_at` TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  `completed_at` TIMESTAMP(3) NULL DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_workflow_runs_run_id` (`run_id`),
  KEY `idx_workflow_runs_status_created_at` (`status`, `created_at`),
  KEY `idx_workflow_runs_created_at` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `workflow_stage_status` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `run_id` VARCHAR(64) NOT NULL,
  `stage` VARCHAR(64) NOT NULL,
  `status` VARCHAR(32) NOT NULL,
  `message` VARCHAR(1024) NOT NULL DEFAULT '',
  `retry_count` INT NOT NULL DEFAULT 0,
  `metadata` JSON NULL,
  `started_at` TIMESTAMP(3) NULL DEFAULT NULL,
  `completed_at` TIMESTAMP(3) NULL DEFAULT NULL,
  `created_at` TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_workflow_stage_run_stage` (`run_id`, `stage`),
  KEY `idx_workflow_stage_status` (`status`),
  CONSTRAINT `fk_workflow_stage_run_id`
    FOREIGN KEY (`run_id`) REFERENCES `workflow_runs` (`run_id`)
    ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `workflow_artifacts` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `run_id` VARCHAR(64) NOT NULL,
  `stage` VARCHAR(64) NOT NULL DEFAULT '',
  `scene_index` INT NULL DEFAULT NULL,
  `artifact_type` VARCHAR(64) NOT NULL,
  `name` VARCHAR(255) NOT NULL DEFAULT '',
  `url` VARCHAR(2048) NOT NULL DEFAULT '',
  `local_path` VARCHAR(2048) NOT NULL DEFAULT '',
  `mime_type` VARCHAR(128) NOT NULL DEFAULT '',
  `metadata` JSON NULL,
  `created_at` TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  KEY `idx_workflow_artifacts_run_stage` (`run_id`, `stage`),
  KEY `idx_workflow_artifacts_type` (`artifact_type`),
  CONSTRAINT `fk_workflow_artifacts_run_id`
    FOREIGN KEY (`run_id`) REFERENCES `workflow_runs` (`run_id`)
    ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `asset_items` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `asset_id` VARCHAR(128) NOT NULL,
  `name` VARCHAR(255) NOT NULL,
  `type` VARCHAR(64) NOT NULL DEFAULT 'other',
  `path` VARCHAR(2048) NOT NULL DEFAULT '',
  `url` VARCHAR(2048) NOT NULL DEFAULT '',
  `description` TEXT NULL,
  `keywords` JSON NULL,
  `tags` JSON NULL,
  `fixed` TINYINT(1) NOT NULL DEFAULT 0,
  `metadata` JSON NULL,
  `created_at` TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_asset_items_asset_id` (`asset_id`),
  KEY `idx_asset_items_type` (`type`),
  KEY `idx_asset_items_fixed` (`fixed`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `workflow_human_feedback` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `run_id` VARCHAR(64) NOT NULL,
  `stage` VARCHAR(64) NOT NULL,
  `instruction` TEXT NOT NULL,
  `scene_indexes` JSON NULL,
  `attachments` JSON NULL,
  `metadata` JSON NULL,
  `created_at` TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  KEY `idx_workflow_feedback_run_stage` (`run_id`, `stage`),
  CONSTRAINT `fk_workflow_feedback_run_id`
    FOREIGN KEY (`run_id`) REFERENCES `workflow_runs` (`run_id`)
    ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
