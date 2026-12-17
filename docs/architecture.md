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

## Execution and debugging

The workbench sends plans to `/studio/projects/{project}/preview` and starts the reviewed plan at `/studio/projects/{project}/run`. The same project API handles a single step, a set of steps, or the entire canvas. The harness checks dependencies, computes the shot scope, dispatches specialists and saves checkpoints. Clients read the current run from the project, request a pause between steps and inspect revisions and traces. See the [runnable example](../backend/README.md#用脚本调试分镜).

### Standalone LangGraph workflow

The [compiled graph](../backend/src/graphs/graph.py) remains available through `main_graph.invoke`, `main_graph.ainvoke` and the [flow CLI](../backend/README.md#langgraph-命令行). This pipeline initializes its own state, runs outline, story and element extraction, storyboard and reference generation, invokes the [retry subgraph](../backend/src/graphs/loop_graph_retry.py), then integrates and archives the result. Its optional MySQL snapshots are separate from studio project revisions.

The two execution paths share production nodes and service adapters. The studio schedules element extraction and binding separately and checkpoints paid video shots individually. In the standalone graph, the retry subgraph selects failed shots and shares a budget across attempts. The CLI reads environment settings directly. Studio preview confirmations apply only to project operations.

## Adapters and development

- Providers live in [services](../backend/src/services/). [Markdown prompts](../backend/prompts/) use level-two headings and Jinja placeholders.
- The local launcher uses mock providers and local storage by default. Simulated media have in-memory `mock://` identifiers. [Environment settings](../.env.example) select providers and optional infrastructure.
- The React frontend uses HTTP. Vite proxies `/api/*` to the selected backend, normally `http://127.0.0.1:5000/*`. The API also exposes health, independent asset registration and [OSS operations](oss接口文档.md).
