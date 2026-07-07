# Architecture

The backend is a plain LangGraph application under `backend/`:

1. `outline_gen`: generate a video/story outline from `user_request`
2. `story_gen`: expand the outline into complete story/video content and extract key roles, scenes, and objects
3. `storyboard`: create structured storyboard scenes
4. `generate_ref_images`: create reference artifacts per scene
5. `retry_loop`: generate video segments and evaluate quality
6. `video_integration`: create the final video artifact
7. `asset_management`: write an asset library manifest

Runtime adapters live in `backend/src/services`:

- `llm.py`: mock or OpenAI-compatible chat model
- `media.py`: mock local media backend
- `assets.py`: load user assets from a manifest or directory, create keywords,
  and match role/scene/object assets to storyboard scenes

The public graph state now carries production-facing context:

- `production_plan`: target platform, aspect ratio, resolution, style,
  negative prompts, and user requirements
- `common_video_requirements`: reusable vertical-video constraints, such as
  safe areas, centered subject framing, subtitle space, and no watermark
- `asset_library_path`: local directory or JSON manifest path
- `uploaded_assets`: manually registered role, supporting role, scene, object,
  audio, or video assets
- `human_feedback`: stage-scoped instructions and attachments that can be used
  to rerun only part of the workflow
- `target_scene_indexes`: restricts reference image or video regeneration to
  selected storyboard scenes

Stage rerun is exposed through HTTP rather than hidden inside a node. The
`/rerun_stage` endpoint accepts the previous state snapshot, a stage name, new
human feedback, and optional scene indexes. It replays downstream nodes from the
requested stage so a failed video segment can be regenerated without repeating
successful reference image work.

Video segment generation supports configurable parallelism through
`PARALLEL_VIDEO_WORKERS`. The retry subgraph keeps previously successful
segments and regenerates only failed or user-selected scenes.

Model and infrastructure switching is represented as service configuration:

- `LLM_PROVIDER=mock|openai|dashscope|volcengine|kimi`
- `MEDIA_PROVIDER=mock|dashscope|volcengine`
- `STORAGE_PROVIDER=local|mysql`
- `OBJECT_STORAGE_PROVIDER=local|oss|s3`
- `REDIS_ENABLED=true|false`

Provider SDKs should stay inside `backend/src/services` adapters. Graph nodes
must continue to depend only on project protocols and Pydantic state models, so
the default mock backend remains runnable on Windows/conda.

Prompts live in `backend/prompts` as Markdown files. Prompt files use level-two
headings such as `## System`, `## User`, `## First Frame`, and support Jinja
placeholders.

Configuration is loaded from `.env` only. Non-secret settings from the removed
JSON config are represented as environment variables in `.env.example`; actual
secret values are intentionally absent. The mock media backend writes JSON
artifacts under `runtime/media`. This keeps Windows development fast and
dependency-light. Linux deployment can reuse the same graph and replace service
adapters without touching node contracts.

Frontend code belongs under `frontend/`. It is a React + TypeScript + Vite
single-page app with Tailwind CSS, shadcn/ui source components, TanStack Query,
Zustand, and React Router. It talks to the backend only through HTTP APIs rather
than importing backend modules.

During local development, the frontend defaults to `VITE_API_BASE_URL=/api`.
Vite proxies `/api/*` to `http://127.0.0.1:5000/*`, so the app can call
`/health`, `/run`, `/rerun_stage`, and asset APIs without browser CORS friction.
Static HTML prototypes from the earlier phase are kept under `frontend/legacy/`.
