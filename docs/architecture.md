# Architecture

## Studio

The React workbench uses the FastAPI `/studio` routes. The production canvas reads the 14 steps from `graphs/studio.py`. The material canvas selects inputs for two existing operations. Writing goes through the same planner, scoped executor and project revisions. An independent clip uses the same payment confirmation and project lock as a reference image. Neither canvas needs its own project database.

1. A brief records the explicitly connected card IDs or the director's preferred cast. Writers receive the selected descriptions, aliases and costumes. The script supplies the missing people, locations and props. Extraction gives these elements IDs valid for one script revision.
2. The storyboard selects visible IDs per shot. The library checklist is derived from current elements, shots and cards. Collecting missing items creates unlocked drafts. Every confirmed card has its own version and references. Costumes of the same named character share an identity. A new costume can use a locked look of that character as input to an artwork candidate. The previous costume's references stay out of the new card.
3. `services/asset_matching.py` resolves explicit shot assignments, preferred looks and automatic matches in that order. During writing it can retain a character's name when their costume is still undecided. At binding time it checks which outfit the shot associates with that person and which views of a location are visible. `services/shot_design.py` shares this resolution between preview, binding and invalidation. If multiple choices remain, the shot needs review. A missing image uses text alone.
4. Image generation records the actual card versions and selected views with the output. The model receives each distinct file once, in the order shown in preview. A later edit invalidates only affected shots and dependent outputs. Shot video uses the approved frames and identity descriptions. Independent clips use the connected images directly.
5. SQLite revisions hold the saved inputs and outputs. Card images are content-addressed per project. Cross-project import copies selected files and creates local cards without copying shot numbers. Layout and unsaved selection drafts stay in the browser. Named selections capture ordered cards, versions, reference views and instructions in the project.

See [the workbench guide](导演工作台.md#角色定妆场景与素材画布) for the approval flow, debugging and manual review. The single workbench replaces the older console and its static preview pages.

### Video settings and execution

`services/seedance.py` resolves a shot's model and resolution from run-specific choices, saved project preferences, and the workbench fallback. `services/video_cost.py` calculates the estimate for each effective shot after reuse and lock checks. The same prices and pixel sizes drive the picker, the workflow preview, and standalone clips. The workbench accepts image inputs only for these video paths. Video-input rates require a separate calculation.

The preview signature covers the project revision, model settings revision, requested scope, and resolved estimate. Each dispatched shot reads the frozen spec. The harness stops before paid video submission if the storyboard changes estimated shot durations. Progress is checkpointed per paid shot. The version list holds metadata and local file keys. Adopting a take invalidates downstream editing without requesting new media. Export size and optional sharpening apply locally.

## Execution and debugging

The workbench sends plans to `/studio/projects/{project}/preview` and starts the reviewed plan at `/studio/projects/{project}/run`. The same project API handles a single step, a set of steps, or the entire canvas. The harness checks dependencies, computes the shot scope, dispatches specialists and saves checkpoints. Clients read the current run from the project, request a pause between steps and inspect revisions and traces. See the [runnable example](../backend/README.md#用脚本调试分镜).

### Director tasks and recovery

- [Goal handling](../backend/src/harness/goals.py) records the original deliverable, allowed work, constraints, attempts, delegations and findings across runs. The scheduler can retry only bounded deterministic repairs. Missing footage holds the delivery branch while independent work proceeds. A checkpoint never authorizes a new paid media request.
- [Checkpoint selection](../backend/src/harness/continuation.py) intersects a shot or step selection with pending work. It keeps unselected work with the same goal, including on interruption. A pending replacement takes precedence over an older valid input.
- [One-shot local delivery](../backend/src/harness/auto_delivery.py) binds explicit consent to a waiting MP4 task, cut, review conditions and export settings. Selected input updates may carry consent forward. Saving the last required input consumes it. The harness then rechecks the new revision and starts only authorized local tools. A competing write wins over stale dispatch. No background poll submits work.
- [Shot matching](../backend/src/agents/clip_planning.py) proposes unused local clips for gaps in the cut. Weighted matching maximizes coverage first and the total number of matching card versions second. The user selects a subset after viewing each candidate. The service verifies every selected file and updates the pinned cuts in a single project revision. A single replacement can move several trims relative to the new in-point, with a separate confirmation.
- A local manifest may explicitly preserve time for absent footage. The harness omits those shots from quality checks and authorizes placeholders only in the timeline for that manifest. The resulting list identifies missing shots. No valid video or quality-check outputs are created for them. Local checks, sound, subtitles and manifest work can interrupt a paused MP4 goal and return to it. The original goal retains its budget, review gate and export settings.
- [Runtime state](../backend/src/services/studio_runtime.py) uses the project database for renewable leases, per-resource queues, reservations, receipts and isolated historical trials. The start checkpoint and media reservations commit together. The service stores the external task ID before polling. [Reconciliation](../backend/src/harness/recovery.py) uses the existing receipt or a previously stored file. Restoring a creative revision leaves operational records intact.
- [Editorial decisions](../backend/src/services/studio_edit.py) bind cuts to specific shot versions. The timeline records file inspection, human decisions, selected narration and subtitle timing. Local export rechecks media and approved audio. [Portable archives](../backend/src/services/studio_bundle.py) restore a new project without transferring active tasks, credentials or spending authority.
- [Footage review](../backend/src/agents/footage_review.py) compares source intervals by file digest, including identical files imported under different names. A bounded search can propose new in-points while preserving the order, duration and mix. The user previews these changes before saving. Human approval applies only to previously reviewed intervals.
- Optional checkpoints cover reference images before video dispatch, shot review before export, and the actual WAV selected for each spoken shot. Local recordings and synthesized takes share the same history and review path. Returning a film for revision keeps the original scope, limits and export settings. The director can draft quoted text changes or a cut from the feedback. The user confirms the changes before resuming.

The [numbered step parser](../backend/src/agents/step_scope.py) distinguishes explicit steps and ranges from dependency-based endpoints. Each concurrently scheduled tool captures its own input revision. Completed tools checkpoint independently while a sibling waits in a resource queue. Pausing cancels queued work and preserves the pending scope for a fresh preview.

[Offline debugging](../backend/src/harness/experiments.py) runs the selected segment on a copy. It reads a consistent ledger snapshot without reaping leases, signing quotes or acquiring execution rights. Missing inputs block dependent tools while independent branches can run. An explicit request to fill prerequisites uses the same dependency planner, ending the walk at usable inputs or forbidden tools. The report separates temporary steps and mock results from the original dispatch errors. Paused runs retain their own scope and are never expanded this way.

Historical round replay verifies the task, run, assignment and revision for each completed or failed delegation. Each tool receives its own original checkpoint, including the memory visible at dispatch. This keeps a changed upstream result from masking independent differences in later tools. Media digests are checked once per request. Only deterministic outputs receive an equality verdict. A round report is read-only and carries no adoption or dispatch authority.

Single-step trials may offer adoption for eligible outputs. The harness checks the returned data against the historical inputs, then against the current project at adoption. For example, an inspection report must match the selected take, file digest, cut ranges and human review. The director can repair a local sound plan within the original shot scope. A failed check after actual speech synthesis pauses the task for review.

The [clip planner](../backend/src/agents/clip_planning.py) matches local candidates to missing shots or explicitly targeted rejections and failed inspections. A batch import and a batch adoption each commit a single revision. Export verifies source digests again. When an original changes after inspection, the director can reopen that shot's inspection and the downstream edit within its original scope.

For projects without a storyboard, the [assembly planner](../backend/src/agents/assembly.py) builds an editable shot list directly from local footage. Preview and confirmation use the same file checks. The normalized proposal binds the order, cuts, text, sound settings and input revision. Confirmation saves the storyboard, adopted clips and edit in one revision. Rendering requires a separate execution preview.

The [delivery service](../backend/src/services/studio_delivery.py) checks the integration and archive against the accepted timeline. The director can retry a faulty local manifest or archive within its existing repair budget. Rendering a replacement movie requires another preview. A delivery ZIP uses a separate public manifest and includes only the verified movie and optional subtitles. It distinguishes review copies from approved films and refuses rejected or outdated output.

See the [operator guide](导演任务与交付.md) for endpoint details, limits and same-host deployment.

### Standalone LangGraph workflow

The [compiled graph](../backend/src/graphs/graph.py) remains available through `main_graph.invoke`, `main_graph.ainvoke` and the [flow CLI](../backend/README.md#langgraph-命令行). This pipeline initializes its own state, runs outline, story and element extraction, storyboard and reference generation, invokes the [retry subgraph](../backend/src/graphs/loop_graph_retry.py), then integrates and archives the result. Its optional MySQL snapshots are separate from studio project revisions.

The two execution paths share production nodes and service adapters. The studio schedules element extraction and binding separately and checkpoints paid video shots individually. In the standalone graph, the retry subgraph selects failed shots and shares a budget across attempts. The CLI reads environment settings directly. Studio preview confirmations apply only to project operations.

## Adapters and development

- Providers live in [services](../backend/src/services/). [Markdown prompts](../backend/prompts/) use level-two headings and Jinja placeholders.
- The local launcher uses mock providers and local storage by default. Simulated media have in-memory `mock://` identifiers. [Environment settings](../.env.example) select providers and optional infrastructure.
- The React frontend uses HTTP. Vite proxies `/api/*` to the selected backend, normally `http://127.0.0.1:5000/*`. The API also exposes health, independent asset registration and [OSS operations](oss接口文档.md).
