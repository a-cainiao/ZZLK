import { expect, test, type Page } from "@playwright/test"
import type { Project, Preview } from "../src/features/studio/client"

const api = "/api/studio"
const btn = (page: Page, name: string) => page.getByRole("button", { name, exact: true })
const step = (page: Page) => page.locator(".studio-step").filter({ hasText: "视频片段" })
const mini = "doubao-seedance-2-0-mini-260615"
const fast = "doubao-seedance-2-0-fast-260128"
const standard = "doubao-seedance-2-0-260128"
const pixel = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/w8AAgMBAzR7Dk8AAAAASUVORK5CYII=", "base64")

async function reset(page: Page) {
  await page.goto(api)
  const ok = await page.evaluate(async () => {
    const url = "/api/studio/models"
    const current = await (await fetch(url)).json()
    if (current.persistent !== false) throw Error("测试只允许临时工作台")
    return (await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ revision: current.revision, preferences: {}, remove: ["volcengine"] }) })).ok
  })
  expect(ok).toBeTruthy()
}

test.beforeEach(async ({ page }) => {
  await reset(page)
  await page.route("**/api/studio/**", async (route) => {
    const req = route.request()
    if (req.method() === "POST" && /\/(run|chat|resume|probe|sample)$/.test(req.url())) {
      const plan = req.postDataJSON()
      if (plan.real_video || plan.real_images || plan.use_llm || req.headers()["x-studio-confirm"] ||
          /\/(asset-video|asset-image)\/run|\/(probe|sample|resume)$/.test(req.url())) {
        await route.abort()
        throw Error("禁止真实模型请求")
      }
    }
    await route.continue()
  })
})
test.afterEach(async ({ page }) => { await reset(page) })

async function fixture(page: Page, durations?: number[]) {
  const title = "青瓷茶杯广告"
  const p: Project = await (await page.request.post(api + "/projects", { data: {
    title, settings: { user_request: title, frame_mode: "first_frame_only", ratio: "16:9" },
  } })).json()
  const path = api + "/projects/" + p.id
  const created = await page.evaluate(async ({ path, p }) => (await fetch(path + "/run", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({
      revision: p.revision, settings: p.settings,
      nodes: ["brief", "outline_gen", "story_gen", "key_elements", "storyboard"], use_llm: false,
    }),
  })).ok, { path, p })
  expect(created).toBeTruthy()
  const read = async () => await (await page.request.get(path)).json() as Project
  await expect.poll(async () => (await read()).run?.status).toBe("success")
  let project = await read()
  if (durations) {
    const edited = await page.request.post(path + "/edit/storyboard", { data: {
      revision: project.revision,
      value: project.outputs.storyboard?.map((shot, i) => ({ ...shot, duration: durations[i] })),
    } })
    expect(edited.ok()).toBeTruthy()
    project = await edited.json()
  }
  const image = await page.request.post(path + "/images", {
    multipart: { file: { name: "test.png", mimeType: "image/png", buffer: pixel } },
  })
  const key = (await image.json()).key
  for (const i of [1, 2, 3]) {
    const response = await page.request.post(path + "/frames", {
      data: { revision: project.revision, first: key, scene_index: i },
    })
    expect(response.ok()).toBeTruthy()
    project = await response.json()
  }
  await page.addInitScript((id) => localStorage.setItem("studio.active", id), p.id)
  await page.goto("/studio")
  await expect(step(page)).toHaveCount(1)
  await step(page).click()
  return { modal: page.getByRole("dialog"), read, project }
}

test("短镜明确选择后才按四秒核价，模拟合成保留原分镜和参考帧", async ({ page }, info) => {
  const { modal, read, project } = await fixture(page, [5, 7, 3])
  await page.locator(".inspect-run").click()
  const bill = modal.locator(".vc-quote")
  const pad = bill.getByLabel(/短镜按 4 秒生成/)
  await expect(pad).not.toBeChecked()
  await expect(bill).toContainText("第 3 镜时长 3 秒")
  await pad.check()
  await expect(bill).toContainText("成片 15 秒 · 生成 16 秒")
  await expect(bill).toContainText("本次多计费 1 秒")
  await expect(bill.locator(".vc-heading b")).toHaveText("¥3.70")
  await page.screenshot({ path: info.outputPath("video-short.png"), animations: "disabled" })
  await btn(page, "开始执行").click()
  await expect(step(page)).toHaveAttribute("data-state", "success")
  const next = await read()
  expect(next.outputs.storyboard).toEqual(project.outputs.storyboard)
  expect(next.outputs.generate_ref_images).toEqual(project.outputs.generate_ref_images)
  expect(next.outputs.video_generation?.map((v) => [v.duration, v.source_duration])).toEqual([[5, 5], [7, 7], [3, 4]])
})

test("视频节点逐镜设置、模拟执行和版本采用，保留其余镜头与全部首帧", async ({ page }, info) => {
  const { modal, read, project } = await fixture(page)
  await expect(step(page)).toContainText("Mini · 480p")
  await page.getByRole("button", { name: /视频规格 · Mini/ }).click()
  await expect(btn(page, "1080p")).toBeDisabled()
  await expect(btn(page, "4K")).toBeDisabled()
  await modal.getByText("对比 5 秒价格", { exact: false }).click()
  const prices = modal.getByRole("table", { name: "各模型生成 5 秒的预估费用" })
  await expect(prices.getByRole("button")).toHaveCount(8)
  await expect(prices).toContainText("¥25.27")
  await prices.getByRole("button", { name: /选择 Fast 720p/ }).click()
  await expect(modal.getByLabel("项目视频模型")).toHaveValue(fast)
  await btn(page, "跟随工作台").click()
  await modal.getByText("对比 5 秒价格", { exact: false }).click()
  await page.getByRole("button", { name: /按镜头设置/ }).click()
  await page.getByLabel("选择第 1 镜视频").check()
  await page.getByLabel("选择第 3 镜视频").check()
  await page.getByRole("button", { name: /精品制作/ }).click()
  await expect(btn(page, "1080p")).toHaveAttribute("aria-pressed", "true")
  await page.screenshot({ path: info.outputPath("video-specs.png"), animations: "disabled" })
  await btn(page, "全选镜头").click()
  await btn(page, "保存并预览选中镜头").click()
  const bill = modal.locator(".vc-quote")
  await expect(bill).toContainText("¥25.94")
  await expect(bill).toContainText("模拟不扣费")
  await expect(bill.getByLabel("本次视频模型")).toHaveValue("mixed")
  await expect(bill.locator(".vc-presets [aria-pressed=true]")).toHaveCount(0)
  await expect(bill.locator(".vc-line")).toHaveCount(3)
  await page.screenshot({ path: info.outputPath("video-preview.png"), animations: "disabled" })
  await expect(btn(page, "1080p")).toBeDisabled()
  await btn(page, "480p").click()
  await expect(bill.locator(".vc-heading b")).toHaveText("¥5.78")
  await expect(bill.locator(".vc-line").filter({ hasText: "标准版 · 480p" })).toHaveCount(2)
  await expect(bill.locator(".vc-line").filter({ hasText: "Mini · 480p" })).toHaveCount(1)
  await expect(btn(page, "480p")).toHaveAttribute("aria-pressed", "true")
  await btn(page, "恢复默认").click()
  await expect(bill.locator(".vc-heading b")).toHaveText("¥25.94")
  await page.setViewportSize({ width: 390, height: 840 })
  await expect.poll(() => modal.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
  await page.screenshot({ path: info.outputPath("mobile-video.png"), animations: "disabled" })
  await page.setViewportSize({ width: 1440, height: 900 })
  await btn(page, "开始执行").click()
  await expect(step(page)).toHaveAttribute("data-state", "success")
  const first = await read()
  expect(first.outputs.video_generation?.map((row) => row.video_spec?.resolution)).toEqual(["1080p", "480p", "1080p"])
  expect(first.outputs.generate_ref_images).toEqual(project.outputs.generate_ref_images)
  await page.getByLabel("给导演发送指令").fill("用 Fast 720p 只给第2镜重新生成视频")
  await btn(page, "发送").click()
  await expect(bill).toContainText("¥4.00")
  await expect(bill.getByLabel("本次视频模型")).toHaveValue(fast)
  await btn(page, "开始执行").click()
  await expect.poll(async () => (await read()).video_versions?.length).toBe(1)
  await expect(step(page)).toHaveAttribute("data-state", "success")
  await btn(page, "查看版本").click()
  await expect(modal.getByLabel("镜头素材编号")).toHaveValue("2")
  await modal.getByText("对比其他版本", { exact: false }).click()
  await page.screenshot({ path: info.outputPath("video-versions.png"), animations: "disabled" })
  await btn(page, "采用 V1").click()
  await expect(modal).toContainText("已切换视频版本")
  expect((await read()).outputs.video_generation).toEqual(first.outputs.video_generation)
})

test("批量调整分辨率保留逐镜模型，导演按保存的设置核价", async ({ page }) => {
  const { modal, read, project } = await fixture(page)
  await page.getByRole("button", { name: /视频规格 · Mini/ }).click()
  await page.getByRole("button", { name: /按镜头设置/ }).click()
  await page.getByLabel("选择第 2 镜视频").check()
  await page.getByRole("button", { name: /日常制作/ }).click()
  await btn(page, "全选镜头").click()
  await expect(modal.getByLabel("选中镜头模型")).toHaveValue("mixed")
  await expect(btn(page, "4K")).toBeDisabled()
  await btn(page, "480p").click()
  await expect(modal.locator(".vc-shots label").nth(1)).toContainText("Fast · 480p")
  await btn(page, "保存规格").click()
  await expect(modal).toHaveCount(0)
  const saved = await read()
  expect(saved.outputs).toEqual(project.outputs)
  expect(saved.settings.video_overrides?.[2]).toEqual({ model: fast, resolution: "480p" })
  await page.getByLabel("给导演发送指令").fill("按当前设置估算全片视频多少钱")
  await btn(page, "发送").click()
  await expect(page.getByText(/合计约 ¥4.18/)).toBeVisible()
  await expect(modal).toHaveCount(0)
  expect((await read()).outputs).toEqual(project.outputs)
})

test("待更新的旧图必须逐镜核对，沿用后只重新预览选中镜头", async ({ page }, info) => {
  const { modal, read, project } = await fixture(page)
  const changed = await page.request.post(api + "/projects/" + project.id + "/edit/storyboard", {
    data: { revision: project.revision, value: project.outputs.storyboard?.map((s) =>
      ({ ...s, first_frame_intent: "青瓷茶杯保持同一位置，画面 " + s.scene_index })) },
  })
  expect(changed.ok()).toBeTruthy()
  const edited: Project = await changed.json()
  expect(edited.valid.generate_ref_images).toEqual([])
  await page.reload()
  await step(page).click()
  await page.locator(".inspect-run").click()
  const panel = modal.locator(".vc-review")
  await panel.locator("summary").click()
  await expect(panel.getByRole("checkbox", { checked: true })).toHaveCount(0)
  await expect(btn(page, "沿用并预览所选 0 镜")).toBeDisabled()
  await expect(btn(page, "开始执行")).toBeDisabled()
  await panel.getByLabel("确认沿用第 1 镜参考图").check()
  await panel.getByLabel("确认沿用第 3 镜参考图").check()
  await page.screenshot({ path: info.outputPath("video-review.png"), animations: "disabled" })
  await page.setViewportSize({ width: 390, height: 840 })
  await expect.poll(() => modal.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
  for (const i of [1, 3]) {
    const trigger = panel.getByRole("button", { name: "查看第 " + i + " 镜首帧" })
    await trigger.click()
    const original = page.getByAltText("第 " + i + " 镜首帧原图")
    await expect(original).toBeVisible()
    await page.keyboard.press("Escape")
    await expect(original).toBeHidden()
    await expect(panel).toBeVisible()
    await expect(trigger).toBeFocused()
    await expect(panel.getByRole("checkbox", { checked: true })).toHaveCount(2)
  }
  await btn(page, "沿用并预览所选 2 镜").click()
  await expect(panel).toHaveCount(0)
  await expect(modal.locator(".vc-line")).toHaveCount(2)
  await expect(modal.locator(".vc-quote")).toContainText("¥2.32")
  await expect(modal).toContainText("模拟 0 张图 · 模拟 2 段视频")
  await expect(btn(page, "开始执行")).toBeEnabled()
  const current = await read()
  expect(current.valid.generate_ref_images).toEqual([1, 3])
  expect(current.revision).toEqual(edited.revision + 1)
  expect(current.outputs).toEqual(edited.outputs)
  expect(current.run).toBeNull()
})

test("不同模型和预算重新核价，限定为付费预览，绝不提交视频", async ({ page }, info) => {
  const { modal, read, project } = await fixture(page)
  await btn(page, "设置").click()
  await page.getByRole("button", { name: /图片与视频/ }).click()
  await page.getByLabel("API 密钥").fill("mock-video-test-only")
  await page.getByLabel("默认视频模型").selectOption(standard)
  await btn(page, "4K").click()
  await page.getByLabel("默认视频模型").selectOption(mini)
  await expect(btn(page, "4K")).toBeDisabled()
  await expect(btn(page, "720p")).toHaveAttribute("aria-pressed", "true")
  await btn(page, "480p").click()
  await page.getByLabel("每次真实视频上限").fill("3")
  await page.getByLabel("视频预算上限").fill("3.48")
  await page.screenshot({ path: info.outputPath("video-settings.png"), animations: "disabled" })
  await btn(page, "保存设置").click()
  await expect(modal.getByRole("status")).toContainText("已保存")
  await btn(page, "关闭").click()
  await page.locator(".inspect-run").click()
  await expect(modal.locator(".vc-quote")).toContainText("¥3.48")
  const planned = page.waitForResponse((response) => response.url().endsWith("/preview"))
  await modal.getByLabel(/本次使用真实视频生成/).check()
  const ready: Preview = await (await planned).json()
  expect(ready.confirmation).toBeTruthy()
  const submit = btn(page, "确认并提交付费任务")
  await expect(submit).toBeEnabled()
  await btn(page, "720p").click()
  await expect(modal).toContainText("超过本次预算")
  await expect(submit).toBeDisabled()
  await btn(page, "调整视频上限").click()
  await expect(modal.getByLabel("每次真实生图上限")).not.toBeVisible()
  await page.getByLabel("视频预算上限").fill("7.44")
  await btn(page, "保存并重新预览").click()
  await expect(modal.locator(".vc-quote")).toContainText("预算 ¥7.44")
  await expect(submit).toBeEnabled()
  await page.route("**/api/studio/projects/*/preview", (route) =>
    route.fulfill({ status: 409, json: { detail: "核价请求失败" } }), { times: 1 })
  await btn(page, "480p").click()
  await expect(modal).toContainText("核价请求失败")
  await expect(submit).toBeDisabled()
  await page.keyboard.press("Escape")
  expect((await read()).revision).toEqual(project.revision)
})
