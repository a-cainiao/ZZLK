import { expect, test, type Page } from "@playwright/test"
import type { AudioMode, Plan, Project } from "../src/features/studio/client"

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true })

// Only project settings and local recommendations reach the server by default.
// Specific tests below also allow local writing steps or mock model previews.
test.beforeEach(async ({ page }) => {
  await page.route("**/api/studio/**", async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (request.method() === "POST") {
      const local = /\/(projects|settings)$/.test(path) ||
        (path.endsWith("/project-design") && !request.postDataJSON().use_llm)
      if (!local) {
        await route.abort()
        throw new Error("测试禁止调用生成或外部服务 " + path)
      }
    }
    await route.continue()
  })
})

async function startProject(page: Page, topic: string) {
  await page.goto("/studio")
  await page.getByTitle("新建项目").click()
  await expect(page.getByLabel("声音模式")).toHaveValue("")
  await expect(page.getByLabel("参考图模式")).toHaveValue("auto")
  await page.getByLabel("创作主题").fill(topic)
}

async function create(page: Page): Promise<Project> {
  const created = page.waitForResponse((res) =>
    res.url().endsWith("/studio/projects") && res.request().method() === "POST"
  )
  await button(page, "创建项目").click()
  const project = await (await created).json()
  await expect(page.getByRole("dialog")).not.toBeVisible()
  await expect(page.getByLabel("切换项目")).toHaveValue(project.id)
  return project
}

test("只给主题可获得六项本地建议，创建后保留来源且不运行制作流程", async ({ page }) => {
  await startProject(page, "咖啡萃取入门教程")
  const values = page.locator(".pf-values")
  await expect(values.locator("small")).toHaveText(Array(6).fill("本地建议"))
  await expect(values.locator("strong")).toHaveText(["45 秒", "9 镜", "16:9", "旁白配音", /写实/, /初学者/])
  await expect(page.getByLabel("镜头数", { exact: true })).not.toBeVisible()
  const project = await create(page)
  expect(project.settings).toMatchObject({
    duration_seconds: 45, scene_count: 9, ratio: "16:9", audio_mode: "narration", voiceover: true,
  })
  expect(project.outputs).toEqual({})
  expect(project.run).toBeNull()
  await page.reload()
  await button(page, "参数").click()
  await expect(values.locator("small")).toHaveText(Array(6).fill("本地建议"))
  await expect(page.getByLabel("总时长（秒）")).toHaveValue("")
  await expect(page.getByLabel("声音模式")).toHaveValue("")
})

test("明示要求优先于默认建议，手动参数独立覆盖并可恢复自动", async ({ page }, info) => {
  await startProject(page, "茶园晨光")
  await page.getByLabel("项目创作约束").fill("时长一分半，六个镜头，横屏，风格为水墨国风，面向上班族，纯 BGM 无旁白")
  const values = page.locator(".pf-values")
  await expect(values.locator("strong")).toHaveText(["90 秒", "6 镜", "16:9", "仅背景音乐", "水墨国风", "上班族"])
  await expect(values.locator("small")).toHaveText(Array(6).fill("来自要求"))
  await page.getByRole("dialog").screenshot({ path: info.outputPath("project-design.png"), animations: "disabled" })
  await button(page, "手动调整").click()
  await page.getByLabel("总时长（秒）").fill("2")
  await page.getByLabel("镜头数", { exact: true }).fill("5")
  await expect(page.getByRole("alert")).toContainText("不匹配")
  await button(page, "全部改为自动").click()
  await expect(values.locator("small")).toHaveText(Array(6).fill("来自要求"))
  await page.getByLabel("画幅").selectOption("1:1")
  await page.getByLabel("声音模式").selectOption("silent")
  await page.getByLabel("目标观众").fill("大学生")
  await expect(values.locator("strong")).toHaveText(["90 秒", "6 镜", "1:1", "静音", "水墨国风", "大学生"])
  await page.setViewportSize({ width: 390, height: 840 })
  await expect.poll(() => page.getByRole("dialog").evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
  const project = await create(page)
  expect(project.settings).toMatchObject({
    duration_seconds: 90, scene_count: 6, ratio: "1:1", audio_mode: "silent", voiceover: false,
    style: "水墨国风", audience: "大学生",
    design_sources: { ratio: "manual", audio_mode: "manual", audience: "manual", scene_count: "text" },
  })
  await page.setViewportSize({ width: 1440, height: 900 })
  await button(page, "参数").click()
  await expect(page.getByLabel("声音模式")).toHaveValue("silent")
  await page.getByLabel("声音模式").selectOption("source")
  const saved = page.waitForResponse((r) => r.url().endsWith("/" + project.id + "/settings"))
  await button(page, "保存参数").click()
  expect((await (await saved).json()).settings).toMatchObject({ audio_mode: "source", voiceover: false })
})

test("原始要求和项目名分开，前六步保留样稿来源，切换文本模式后必须重新预览", async ({ page }) => {
  const topic = "请制作一支关于晨雾茶园的短片，先做分镜，暂时不要生成视频"
  const nodes = ["brief", "outline_gen", "story_gen", "key_elements", "storyboard", "asset_binding"]
  const runs: Plan[] = []
  await page.route("**/api/studio", async (route) => {
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...await response.json(), llm_enabled: true, text_model: "测试模型" } })
  })
  await startProject(page, topic)
  const project = await create(page)
  const url = "**/api/studio/projects/" + project.id
  await page.route(url + "/preview", async (route) => {
    const plan: Plan = route.request().postDataJSON()
    expect(plan).toMatchObject({
      nodes, scene_indexes: [], real_images: false, real_video: false,
      settings: { user_request: topic },
    })
    if (!plan.use_llm) return route.continue()
    if (plan.reuse_valid) {
      // When the final step is reusable the server need not schedule any text steps.
      return route.fulfill({ json: { plan, scopes: {}, models: {}, errors: [], images: 0, videos: 0,
        reused: { asset_binding: [1] }, invalidated: {}, replaced: {} } })
    }
    const scopes = Object.fromEntries(nodes.map((id) => [id, [0]]))
    await route.fulfill({ json: { plan, scopes, models: { brief: "测试模型" }, errors: [],
      images: 0, videos: 0, reused: {}, invalidated: {}, replaced: {}, max_text_requests: 11 } })
  })
  await page.route(url + "/run", async (route) => {
    // Let only the first six steps run with the local templates.
    const plan: Plan = route.request().postDataJSON()
    expect(plan).toMatchObject({ nodes, use_llm: false, reuse_valid: false, real_images: false, real_video: false })
    runs.push(plan)
    await route.continue()
  })
  await page.route(url + "/edit/outline_gen", (route) => route.continue())
  await expect(page.locator(".vs-project option:checked")).toHaveText("晨雾茶园")
  await expect(page.locator(".vs-local-mode")).toContainText("本地样稿")
  await page.getByLabel("自动执行").check()
  await page.locator(".vs-prepare").click()
  const modal = page.getByRole("dialog")
  await expect(modal.locator(".vs-text-plan")).toContainText("不调用文本模型")
  await modal.getByText("查看创作要求").click()
  await expect(modal.locator(".vs-text-plan")).toContainText(topic)
  await expect(modal.locator(".vs-plan > div")).toHaveCount(6)
  await expect(modal.locator(".vs-summary")).toContainText("模拟 0 张图 · 模拟 0 段视频")
  expect(runs).toHaveLength(0)
  await button(page, "开始执行").click()
  await expect(page.locator(".vs-last")).toContainText("未调用文本模型")
  await expect(page.locator(".studio-step").filter({ hasText: "本地样稿" })).toHaveCount(5)
  await expect(page.locator(".inspect-origin")).toContainText("上游分镜未调用文本模型")
  // Old projects have no explicit origins. They still have the model in their logs.
  await page.route(url, async (route) => {
    const response = await route.fetch()
    const previous: Project = await response.json()
    delete previous.origins
    await route.fulfill({ response, json: previous })
  }, { times: 1 })
  await page.reload()
  await expect(page.locator(".studio-step").filter({ hasText: "本地样稿" })).toHaveCount(5)
  await page.locator(".studio-step").filter({ hasText: "故事大纲" }).click()
  await expect(page.locator(".inspect-origin")).toContainText("本地样稿")
  await button(page, "启用真实文本").click()
  await page.getByLabel(/本项目使用真实文本模型/).check()
  await button(page, "保存参数").click()
  await expect(page.locator(".vs-tag")).toHaveText("文本模型")
  await expect(page.locator(".vs-safe")).toHaveText("媒体模拟")
  await expect(page.locator(".inspect-origin")).toContainText("本地样稿")
  await expect(page.locator(".inspect-origin")).not.toContainText("在「参数」")
  await page.getByLabel("自动执行").check()
  await page.locator(".studio-shot-list button").nth(1).click()
  await page.locator(".vs-prepare").click()
  await expect(modal.locator(".vs-text-plan")).toContainText("使用真实文本模型")
  await expect(modal.locator(".vs-plan > div")).toHaveCount(6)
  await page.getByLabel(/复用有效结果/).check()
  await expect(modal.locator(".vs-text-plan")).toContainText("本次不会重写以下本地样稿")
  await expect(modal.locator(".vs-text-plan")).toContainText("分镜设计")
  await expect(button(page, "没有待执行步骤")).toBeDisabled()
  await page.keyboard.press("Escape")
  await button(page, "编辑").click()
  await page.getByLabel("编辑产物").fill("手动填写的大纲")
  await button(page, "保存修改").click()
  await expect(page.locator(".inspect-origin")).toContainText("手动导入或编辑")
  expect(runs).toHaveLength(1)
})

test("前六步的预览若意外增加媒体步骤则停止", async ({ page }) => {
  await startProject(page, "清晨的小河")
  const project = await create(page)
  await page.route("**/api/studio/projects/" + project.id + "/preview", async (route) => {
    const plan: Plan = route.request().postDataJSON()
    await route.fulfill({ json: { plan, scopes: { video_generation: [1] }, images: 0, videos: 0 } })
  })
  await page.getByLabel("自动执行").check()
  await page.locator(".vs-prepare").click()
  await expect(page.getByRole("alert")).toContainText("预览超出了所选步骤")
  await expect(page.getByRole("dialog")).not.toBeVisible()
})

test("旧项目仅修改声音时保留空白参数和已完成的画面", async ({ page }) => {
  await openCut(page, "narration")
  await button(page, "参数").click()
  await page.getByLabel("声音模式").selectOption("music")
  await expect(page.locator(".pf-values strong")).toHaveText(["5 秒", "1 镜", "16:9", "仅背景音乐", "未指定", "未指定"])
  await expect(page.getByRole("dialog")).not.toContainText("将重置")
  const settings = page.waitForRequest((r) => r.url().endsWith("/settings"))
  await page.route("**/api/studio/projects/*/settings", (route) =>
    route.fulfill({ status: 409, json: { detail: "版本冲突" } }))
  await button(page, "保存参数").click()
  expect((await settings).postDataJSON().settings).toMatchObject({
    user_request: "河畔", duration_seconds: 5, scene_count: 1, ratio: "16:9",
    voiceover: false, audio_mode: "music", style: "", audience: "",
  })
  await expect(page.getByRole("alert")).toContainText("版本冲突")
})

test("开启可选文本规划后，输入不扣费，显式预览一次后才可创建", async ({ page }) => {
  let calls = 0
  await page.route("**/api/studio", async (route) => {
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...await response.json(), llm_enabled: true, text_model: "测试模型" } })
  })
  await page.route("**/api/studio/project-design", async (route) => {
    const body = route.request().postDataJSON()
    if (!body.use_llm) return route.fallback()
    calls++
    // The model result is a fixture. Only the local rules resolve its precedence.
    const suggestion = { style: "细腻的炭笔插画", audio_mode: "source", duration_seconds: 60 }
    const response = await route.fetch({ postData: { ...body, use_llm: false, suggestion } })
    await route.fulfill({ response, json: { ...await response.json(), suggestion,
      calls: [{ purpose: "project_design", elapsed_ms: 10, total_tokens: 120 }] } })
  })
  await startProject(page, "30 秒的山谷生活")
  const initial = await page.getByLabel("切换项目").inputValue()
  await page.getByLabel(/本项目使用真实文本模型/).check()
  await page.getByLabel("项目创作约束").fill("横屏")
  await expect(page.locator(".pf-values")).toContainText("16:9")
  expect(calls).toBe(0)
  await button(page, "AI 规划并预览").click()
  await expect(page.locator(".pf-values")).toContainText("细腻的炭笔插画")
  await expect(page.locator(".pf-values")).toContainText("AI 建议")
  await expect(page.locator(".vs-model-calls")).toContainText("120 tokens")
  await expect(page.getByLabel("切换项目")).toHaveValue(initial)
  await page.getByLabel("声音模式").selectOption("silent")
  const project = await create(page)
  expect(project.settings).toMatchObject({ duration_seconds: 30, ratio: "16:9", audio_mode: "silent",
    style: "细腻的炭笔插画", design_sources: { style: "ai", duration_seconds: "text", audio_mode: "manual" } })
  expect(calls).toBe(1)
})

// Provide a single, already imported clip to the UI. No media is produced or rendered.
async function openCut(page: Page, mode: AudioMode) {
  const id = "a".repeat(32)
  const root = "**/api/studio/projects/" + id
  const project = {
    id, title: "已有素材", revision: 5, assets: [], locks: {}, logs: [], history: [], memory: [], run: null,
    review: { warnings: [], total_warnings: 0, advice: "", local_clips: [1], pending: [] },
    settings: { user_request: "河畔", duration_seconds: 5, scene_count: 1, ratio: "16:9",
      frame_mode: "auto", voiceover: mode === "narration", audio_mode: mode },
    outputs: {
      storyboard: [{ scene_index: 1, title: "清晨", description: "河畔", duration: 5 }],
      video_generation: [{ scene_index: 1, source: "local", description: "clip.mp4", video_url: "studio-clip://clip.mp4" }],
    },
    status: { storyboard: "success", video_generation: "success" },
    valid: { storyboard: [1], video_generation: [1] },
  } satisfies Project
  await page.route("**/api/studio", async (route) => {
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...await response.json(), projects: [{ id, title: project.title }] } })
  })
  await page.route(root, (route) => route.fulfill({ json: project }))
  await page.route(root + "/media/**", (route) => route.fulfill({ status: 204 }))
  await page.route(root + "/music?*", async (route) => {
    const req = route.request()
    expect(req.url()).toContain("revision=5")
    expect(req.headers()["content-type"]).toContain("multipart/form-data")
    expect(req.postDataBuffer()?.toString()).toContain('name="file"; filename="song.wav"')
    await route.fulfill({ json: { ...project, revision: 6,
      settings: { ...project.settings, music_key: "b".repeat(64) + ".wav", music_name: "song.wav" } } })
  })
  await page.route(root + "/preview", async (route) => {
    const plan: Plan = route.request().postDataJSON()
    expect(plan.export_mode).toBe(mode)
    expect(plan.nodes).not.toContain("video_generation")
    expect(plan.nodes).not.toContain("generate_ref_images")
    await route.fulfill({ json: { plan, errors: [], models: {}, scopes: { video_integration: [0] },
      images: 0, videos: 0, reused: {}, invalidated: {}, replaced: {} } })
  })
  await page.goto("/studio")
}

for (const [mode, label] of [["silent", "静音"], ["music", "仅背景音乐"]] as const) {
  test(label + "模式在时间线和成片预览中保持一致", async ({ page }) => {
    await openCut(page, mode)
    await button(page, "分镜与时间线").click()
    await expect(page.locator(".sb-voice")).toContainText(label)
    await expect(page.getByRole("button", { name: /离线配音/ })).not.toBeVisible()
    await page.keyboard.press("Escape")
    await button(page, "镜头素材").click()
    await expect(page.getByLabel("用离线旁白替换原声")).not.toBeVisible()
    const submit = button(page, "预览本地导出计划")
    const upload = page.getByLabel("导入背景音乐", { exact: true })
    if (mode === "music") {
      await expect(submit).toBeDisabled()
      await upload.setInputFiles({ name: "bad.txt", mimeType: "text/plain", buffer: Buffer.from("text") })
      await expect(page.getByRole("alert")).toContainText("MP3")
      await expect(submit).toBeDisabled()
      await upload.setInputFiles({ name: "song.wav", mimeType: "audio/wav", buffer: Buffer.from("test") })
      await expect(page.getByLabel("试听背景音乐")).toHaveAttribute("src", /\/music\/b{64}\.wav$/)
      await expect(page.getByLabel("替换背景音乐")).toBeEnabled()
    } else await expect(upload).toHaveCount(0)
    await submit.click()
    await expect(page.getByLabel("成片交付")).toHaveValue(mode)
    await expect(page.locator(".vs-summary")).toContainText("模拟 0 段视频")
  })
}
