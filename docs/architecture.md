# Architecture

## Studio

The React workbench uses the FastAPI `/studio` routes. The production canvas reads the 14 steps from `graphs/studio.py`. The material canvas selects inputs for two existing operations. Writing goes through the same planner, scoped executor and project revisions. An independent clip uses the same payment confirmation and project lock as a reference image. Neither canvas needs its own project database.

1. A brief records the explicitly connected card IDs or the director's preferred cast. Writers receive the selected descriptions, aliases and costumes. The script supplies the missing people, locations and props. Extraction gives these elements IDs valid for one script revision.
2. The storyboard selects visible IDs per shot. The library checklist is derived from current elements, shots and cards. Collecting missing items creates unlocked drafts. Every confirmed card has its own version and references. Costumes of the same named character share an identity. A new costume can use a locked look of that character as input to an artwork candidate. The previous costume's references stay out of the new card.
3. `services/asset_matching.py` resolves explicit shot assignments, preferred looks and automatic matches in that order. During writing it can retain a character's name when their costume is still undecided. At binding time it checks which outfit the shot associates with that person and which views of a location are visible. `services/shot_design.py` shares this resolution between preview, binding and invalidation. If multiple choices remain, the shot needs review. A missing image uses text alone.
4. Image generation records the actual card versions and selected views with the output. The model receives each distinct file once, in the order shown in preview. A later edit invalidates only affected shots and dependent outputs. Shot video uses the approved frames and identity descriptions. Independent clips use the connected images directly.
5. SQLite revisions hold the saved inputs and outputs. Card images are content-addressed per project. Cross-project import copies selected files and creates local cards without copying shot numbers. Layouts and connections are local to the browser.

See [the workbench guide](导演工作台.md#角色定妆场景与素材画布) for the approval flow, debugging and manual review. The single workbench replaces the older console and its static preview pages.

### Video settings and execution

`services/seedance.py` resolves a shot's model and resolution from run-specific choices, saved project preferences, and the workbench fallback. `services/video_cost.py` calculates the estimate for each effective shot after reuse and lock checks. The same prices and pixel sizes drive the picker, the workflow preview, and standalone clips. The workbench accepts image inputs only for these video paths. Video-input rates require a separate calculation.

The preview signature covers the project revision, model settings revision, requested scope, and resolved estimate. Each dispatched shot reads the frozen spec. The harness stops before paid video submission if the storyboard changes estimated shot durations. Progress is checkpointed per paid shot. The version list holds metadata and local file keys. Adopting a take invalidates downstream editing without requesting new media. Export size and optional sharpening apply locally.

## LangGraph and compatibility APIs

The backend also exposes the existing LangGraph application under `backend/`:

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
and React Router. It talks to the backend only through HTTP APIs rather
than importing backend modules.

During local development, the frontend defaults to `VITE_API_BASE_URL=/api`.
Vite proxies `/api/*` to `http://127.0.0.1:5000/*`, so the app can call
`/health`, `/run`, `/rerun_stage`, and asset APIs without browser CORS friction.
The single studio UI uses `/studio` for project revisions, asset bindings, and execution.
