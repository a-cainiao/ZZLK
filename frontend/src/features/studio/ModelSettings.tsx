import { useEffect, useState } from "react"
import {
  Bot,
  CheckCircle2,
  Clapperboard,
  ImagePlus,
  KeyRound,
  LoaderCircle,
  PlugZap,
  ShieldCheck,
  Trash2,
} from "lucide-react"
import { call, type Resolution, type VideoCatalog } from "./client"
import { VideoPicker } from "./VideoControls"
import "./models.css"

type Provider = "volcengine" | "openai" | "dashscope" | "kimi"
type Source = "environment" | "local"
type Preferences = {
  text_provider: Provider
  text_model: string
  image_model: string
  video_model: string
  video_resolution?: Resolution
  video_budget_fen?: number | null
  sources: Record<Provider, Source>
  text_enabled: boolean
  image_limit: number
  video_limit: number
}
type SettingsData = {
  revision: string
  persistent: boolean
  max_image_limit?: number
  max_video_limit?: number
  video?: VideoCatalog
  preferences: Preferences
  providers: Record<
    Provider,
    { label: string; endpoint: string; default_model: string; environment: boolean; local: boolean }
  >
}
type Probe = { count: number; models: string[] }
type Props = {
  canConfigure: boolean
  suggestedImages: number
  fromPreview: boolean
  videoPreview?: boolean
  suggestedVideos?: number
  disabled: boolean
  onSaved: (prefs: Preferences, revision: string, textChanged: boolean) => Promise<void>
  onImageTrial: (theme: string, revision: string) => Promise<void>
  onClose: () => void
}
const ark = "volcengine"
const seedream55 = "doubao-seedream-5-5-261028"
const providers: Provider[] = ["volcengine", "openai", "dashscope", "kimi"]

export function ModelSettings({ canConfigure, suggestedImages, suggestedVideos, videoPreview, fromPreview, disabled, onSaved, onClose, onImageTrial }: Props) {
  const [current, setCurrent] = useState<SettingsData>()
  const [prefs, setPrefs] = useState<Preferences>()
  const [drafts, write] = useState<Partial<Record<Provider, string>>>({})
  const [remove, mark] = useState<Provider[]>([])
  const [tab, setTab] = useState<"text" | "media">(fromPreview ? "media" : "text")
  const [showMediaConfig, setShowMediaConfig] = useState(false)
  const [checking, wait] = useState("")
  const [error, fail] = useState("")
  const [notice, inform] = useState("")
  const [confirmSample, setConfirmSample] = useState(false)
  const [theme, setTheme] = useState("雨后清晨，一只青瓷茶杯放在窗边，柔和的晨光照亮水汽")
  const [results, setResults] = useState<Partial<Record<Provider, Probe>>>({})
  useEffect(() => {
    let live = true
    if (canConfigure)
      call<SettingsData>("/models")
        .then((data) => {
          if (live) {
            setCurrent(data)
            setPrefs(data.preferences)
          }
        })
        .catch(() => {
          if (live) fail("读取本机设置失败，请重新打开设置，或检查当前 Windows 用户权限。")
        })
    return () => {
      live = false
    }
  }, [canConfigure])

  if (!canConfigure)
    return (
      <div className="ms-help">
        <p>密钥管理仅在本机启动的工作台开放。请使用下方命令启动，然后打开终端打印的 127.0.0.1 地址。</p>
        <code>python scripts/studio_dev.py</code>
        <p>独立后端或远程部署可继续通过服务端环境配置模型。</p>
      </div>
    )
  if (!current || !prefs)
    return error ? (
      <p role="alert" className="vs-error">
        {error}
      </p>
    ) : (
      <LoaderCircle className="animate-spin" />
    )
  const provider = tab === "text" ? prefs.text_provider : ark
  const config = current.providers[provider]
  const source = prefs.sources[provider]
  const deleting = remove.includes(provider)
  const pending = !!checking
  const probe = results[provider]
  const available = (name: Provider) =>
    prefs.sources[name] === "environment"
      ? current.providers[name].environment
      : !remove.includes(name) && !!(drafts[name]?.trim() || current.providers[name].local)
  const textKey = available(prefs.text_provider)
  const mediaKey = available(ark)
  const imageDisplayName = /^(?:doubao[- ]?)?seedream[- ]?5[.-]5$/i.test(prefs.image_model.trim())
  const compact = fromPreview && !showMediaConfig && current.providers[ark][current.preferences.sources[ark]]
  // Older local servers only accept the original 0/1/2 choices.
  const maxImages = current.max_image_limit ?? 2
  const maxVideos = current.max_video_limit ?? 1
  const showVideo = !fromPreview || videoPreview
  const validVideo = Number.isInteger(prefs.video_limit) && prefs.video_limit >= 0 && prefs.video_limit <= maxVideos
    && (prefs.video_budget_fen == null || (Number.isInteger(prefs.video_budget_fen)
      && prefs.video_budget_fen >= 1 && prefs.video_budget_fen <= 100000000))
    && !!prefs.video_model.trim()
  const validLimit = Number.isInteger(prefs.image_limit) && prefs.image_limit >= 0 && prefs.image_limit <= maxImages
  const missing =
    (prefs.text_enabled && !textKey) || ((prefs.image_limit > 0 || prefs.video_limit > 0) && !mediaKey)
  const keyTitle = current.persistent ? "本机密钥" : "临时密钥"
  const stored = config.local && !deleting
  const saved = !remove.length && !Object.values(drafts).some((key) => !!key?.trim()) &&
    JSON.stringify(prefs) === JSON.stringify(current.preferences)
  const sampleReady =
    current.preferences.text_enabled &&
    prefs.text_enabled &&
    prefs.text_provider === current.preferences.text_provider &&
    prefs.text_model === current.preferences.text_model &&
    prefs.sources[provider] === current.preferences.sources[provider] &&
    !drafts[provider] &&
    !deleting
  function edit(patch: Partial<Preferences>) {
    setPrefs((p) => p && { ...p, ...patch })
    fail("")
    inform("")
    setConfirmSample(false)
  }
  function keyChange(value: string) {
    setConfirmSample(false)
    write((prev) => ({ ...prev, [provider]: value }))
    setResults((all) => ({ ...all, [provider]: undefined }))
    fail("")
    inform("")
  }
  function switchSource(next: Source) {
    if (!prefs) return
    keyChange("")
    edit({ sources: { ...prefs.sources, [provider]: next } })
  }
  function toggleDelete() {
    mark((list) => (deleting ? list.filter((n) => n !== provider) : [...list, provider]))
    keyChange("")
    if (!deleting && prefs) {
      edit({
        ...(provider === prefs.text_provider ? { text_enabled: false } : {}),
        ...(provider === ark ? { image_limit: 0, video_limit: 0 } : {}),
      })
    }
  }
  async function testConnection() {
    if (pending || !available(provider)) return
    setConfirmSample(false)
    wait("probe")
    fail("")
    inform("")
    setResults((all) => ({ ...all, [provider]: undefined }))
    try {
      const probe = await call<Probe>("/models/probe", {
        provider,
        source,
        key: source === "local" ? drafts[provider]?.trim() || undefined : undefined,
      })
      setResults((all) => ({ ...all, [provider]: probe }))
    } catch (e) {
      fail(e instanceof Error ? e.message : "连接检查失败")
    } finally {
      wait("")
    }
  }
  async function sample() {
    if (!sampleReady || !current || pending || disabled) return
    wait("sample")
    fail("")
    inform("")
    setConfirmSample(false)
    try {
      const result = await call<{ elapsed_ms: number; usage?: { total_tokens?: number } }>("/models/sample", {
        revision: current.revision,
        confirm: "one-text-request",
      })
      const tokens = result.usage?.total_tokens
      inform("已收到真实文本回复，耗时 " + result.elapsed_ms + " 毫秒" +
        (tokens != null ? "，共 " + tokens + " tokens" : "") + "。未发送项目内容。")
    } catch (e) {
      fail(e instanceof Error ? e.message : "未确认文本模型响应，请检查供应商记录。")
    } finally {
      wait("")
    }
  }
  async function imageTrial() {
    if (!saved || !current || !theme.trim() || !current.preferences.image_limit || pending || disabled) return
    wait("trial")
    fail("")
    inform("")
    try {
      await onImageTrial(theme.trim(), current.revision)
    } catch (e) {
      fail(e instanceof Error ? e.message : "无法准备单图测试")
    } finally {
      wait("")
    }
  }
  async function save(allOff = false) {
    if (!prefs || !current || pending || disabled || (!allOff && (!validLimit || !validVideo || missing))) return
    wait("save")
    fail("")
    inform("")
    setConfirmSample(false)
    try {
      const preferences = allOff
        ? { ...current.preferences, text_enabled: false, image_limit: 0, video_limit: 0 }
        : prefs
      const keys = allOff
        ? {}
        : Object.fromEntries(
            Object.entries(drafts)
              .filter(
                ([name, value]) =>
                  value.trim() &&
                  preferences.sources[name as Provider] === "local" &&
                  !remove.includes(name as Provider)
              )
              .map(([n, v]) => [n, v.trim()])
          )
      const data = await call<SettingsData>("/models", {
        revision: current.revision,
        preferences,
        keys,
        remove: allOff ? [] : remove,
      })
      write({})
      mark([])
      setCurrent(data)
      setPrefs(data.preferences)
      setResults({})
      const previous = current.preferences
      const textChanged = previous.text_enabled !== preferences.text_enabled ||
        previous.text_provider !== preferences.text_provider || previous.text_model !== preferences.text_model
      await onSaved(data.preferences, data.revision, textChanged)
      inform(
        allOff ? "已切回本地模拟，已存密钥保留。" : data.preferences.image_limit > 0
          ? "已保存，每次最多生成 " + data.preferences.image_limit + " 张图片。未发起任何生成请求。"
          : "已保存并生效。未发起任何生成请求。"
      )
    } catch (e) {
      fail(e instanceof Error ? e.message : "保存失败")
    } finally {
      wait("")
    }
  }

  const modelField = (
    name: keyof Pick<Preferences, "text_model" | "image_model" | "video_model">,
    label: string
  ) => (
    <label className="vs-field">
      {label}
      <input
        list={"models-" + provider}
        autoComplete="off"
        maxLength={160}
        value={prefs[name]}
        onChange={(e) => edit({ [name]: e.target.value })}
        placeholder="手动输入或检查连接后选择"
      />
    </label>
  )
  return (
    <div className="model-settings">
      <p className="ms-lead">本机所有工作台项目共用。保存后立即生效，服务重启后需重新开启真实调用。</p>
      {!fromPreview && <div className="ms-tabs">
        <button
          aria-pressed={tab === "text"}
          disabled={pending}
          onClick={() => {
            setTab("text")
            fail("")
            inform("")
          }}
        >
          <Bot size={17} />
          文本与导演 <small>{prefs.text_enabled ? "已开启" : "本地"}</small>
        </button>
        <button
          aria-pressed={tab === "media"}
          disabled={pending}
          onClick={() => {
            setTab("media")
            fail("")
            inform("")
            setConfirmSample(false)
          }}
        >
          <Clapperboard size={17} />
          图片与视频 <small>{prefs.image_limit || prefs.video_limit ? "按次确认" : "模拟"}</small>
        </button>
      </div>}
      <fieldset disabled={pending} className="ms-body">
        {tab === "text" ? (
          <div className="ms-grid">
            <label className="vs-field">
              文本供应商
              <select
                value={provider}
                onChange={(e) => {
                  const name = e.target.value as Provider
                  edit({
                    text_provider: name,
                    text_model:
                      name === current.preferences.text_provider
                        ? current.preferences.text_model
                        : current.providers[name].default_model,
                    text_enabled: false,
                  })
                }}
              >
                {providers.map((name) => (
                  <option key={name} value={name}>
                    {current.providers[name].label}
                  </option>
                ))}
              </select>
            </label>
            {modelField("text_model", "文本模型 ID")}
          </div>
        ) : compact ? (
          <div className="ms-profile">
            <span>火山方舟 · {videoPreview ? prefs.video_model : prefs.image_model}</span>
            <button type="button" onClick={() => setShowMediaConfig(true)}>查看模型与密钥</button>
          </div>
        ) : (
          <div>
            {!videoPreview && modelField("image_model", "图片模型 ID")}
            {showVideo && !current.video && modelField("video_model", "视频模型 ID")}
          </div>
        )}
        {tab === "media" && !compact && !videoPreview && (
          prefs.image_model.trim() === seedream55 ? (
            <p className="ms-lead">Seedream 5.5 每次生成 1 张。首尾帧分两次请求，尾帧会参考首帧。</p>
          ) : (
            <div className="ms-profile">
              <span>{imageDisplayName ? "这是模型展示名称，请填写完整的模型 ID。" : "可填入完整的模型 ID，再保存设置。"}</span>
              <button type="button" onClick={() => edit({ image_model: seedream55 })}>
                填入 Seedream 5.5
              </button>
            </div>
          )
        )}
        {tab === "media" && showVideo && current.video && !compact && (
          <VideoPicker catalog={current.video} label="默认视频" custom
            value={{ model: prefs.video_model, resolution: prefs.video_resolution || "480p" }}
            onChange={(v) => edit({ video_model: v.model, video_resolution: v.resolution })} />
        )}
        {probe && (
          <datalist id={"models-" + provider}>
            {probe.models.map((model) => (
              <option key={model} value={model} />
            ))}
          </datalist>
        )}
        {!compact && <section className="ms-key">
          <div className="ms-row">
            <strong>
              <KeyRound size={15} />
              {config.label}密钥
            </strong>
            <span className="ms-state" data-ready={available(provider)}>
              {available(provider) ? (drafts[provider] ? "待保存" : "已配置") : "未配置"}
            </span>
          </div>
          <code>{config.endpoint}</code>
          <div className="ms-sources">
            <label>
              <input
                type="radio"
                name="credential"
                value="environment"
                checked={source === "environment"}
                disabled={!config.environment}
                onChange={() => switchSource("environment")}
              />
              使用现有密钥{!config.environment && "（未检测到）"}
            </label>
            <label>
              <input
                type="radio"
                name="credential"
                value="local"
                checked={source === "local"}
                onChange={() => switchSource("local")}
              />
              {keyTitle}
            </label>
          </div>
          {source === "local" && (
            <div className="ms-row">
              <input
                key={provider}
                type="password"
                autoComplete="new-password"
                autoCapitalize="none"
                spellCheck={false}
                aria-label="API 密钥"
                disabled={deleting}
                maxLength={4096}
                value={drafts[provider] || ""}
                onChange={(e) => keyChange(e.target.value)}
                placeholder={
                  deleting ? "保存后将移除该密钥" : stored ? "已保存 · 留空保留，输入新值替换" : "粘贴 API Key"
                }
              />
              {config.local && (
                <button className="ms-delete" onClick={toggleDelete}>
                  <Trash2 size={14} />
                  {deleting ? "撤销移除" : "移除密钥"}
                </button>
              )}
            </div>
          )}
          <p>
            {source === "environment"
              ? "仅使用服务器已有配置，不改写 .env。"
              : current.persistent
                ? "使用当前 Windows 账户加密保存在项目目录外。"
                : "仅本次服务运行期间保留，重启后需重新输入。"}
            {provider === ark && " 方舟的文本和媒体共用此来源。"}
          </p>
          <div className="ms-row">
            <button
              className="vs-secondary"
              disabled={pending || !available(provider)}
              onClick={testConnection}
            >
              {checking === "probe" ? (
                <LoaderCircle className="animate-spin" size={15} />
              ) : (
                <PlugZap size={15} />
              )}
              检查连接
            </button>
            {probe ? (
              <span className="ms-ok">已连接 · {probe.count} 个可见模型</span>
            ) : (
              <small>仅查询模型列表，不生成内容</small>
            )}
          </div>
          {probe && <p>可在上方输入框中筛选模型。列表可见不代表有调用权限。</p>}
        </section>}
        {tab === "text" ? (
          <div className="ms-cap">
            <label>
              <input
                type="checkbox"
                checked={prefs.text_enabled}
                disabled={!textKey && !prefs.text_enabled}
                onChange={(e) => edit({ text_enabled: e.target.checked })}
              />
              本次启用真实文本模型
            </label>
            <p>保存后当前项目将使用该模型。发送指令、规划和复核会传输相关项目文字，可能多次计费。</p>
            {prefs.text_enabled &&
              (!sampleReady ? (
                <p>保存后可试发一条固定短句。</p>
              ) : confirmSample ? (
                <div className="ms-test">
                  <p className="ms-caution">
                    将向 {config.label} 的 {prefs.text_model} 发送一次「请只回复“连接成功”。」，最多 96 个输出
                    token，可能计费。不会发送项目内容。
                  </p>
                  <div className="ms-row">
                    <button className="vs-secondary" onClick={() => setConfirmSample(false)}>
                      取消
                    </button>
                    <button className="vs-primary" disabled={disabled || pending} onClick={sample}>
                      确认发送 1 次
                    </button>
                  </div>
                </div>
              ) : (
                <div className="ms-row">
                  <button
                    className="vs-secondary"
                    disabled={disabled || pending}
                    onClick={() => setConfirmSample(true)}
                  >
                    {checking === "sample" ? "等待真实回复…" : "试发一条文本"}
                  </button>
                  <small>可能计费 · 发送前会再次确认</small>
                </div>
              ))}
          </div>
        ) : (
          <div className="ms-cap">
            <div className={fromPreview && !videoPreview ? "ms-limits" : "ms-grid ms-limits"}>
              {!videoPreview && <label className="vs-field" htmlFor="ms-image-limit">
                <span className="ms-limit-label">
                  每次真实生图上限
                  {fromPreview && <small>本次预览 {suggestedImages} 张</small>}
                </span>
                <span className="ms-count">
                  <input
                    id="ms-image-limit"
                    aria-label="每次真实生图上限"
                    aria-describedby="ms-image-hint"
                    aria-invalid={!validLimit}
                    type="number"
                    inputMode="numeric"
                    min={0}
                    max={maxImages}
                    step={1}
                    value={Number.isNaN(prefs.image_limit) ? "" : prefs.image_limit}
                    placeholder={"0 – " + maxImages}
                    onChange={(e) => edit({ image_limit: e.currentTarget.valueAsNumber })}
                  />
                  <span aria-hidden>{prefs.image_limit === 0 ? "关闭" : "张"}</span>
                </span>
              </label>}
              {showVideo && <label className="vs-field">
                <span className="ms-limit-label">每次真实视频上限{videoPreview && <small>本次预览 {suggestedVideos} 段</small>}</span>
                <span className="ms-count">
                  <input aria-label="每次真实视频上限" type="number" min={0} max={maxVideos} step={1}
                    inputMode="numeric" value={Number.isNaN(prefs.video_limit) ? "" : prefs.video_limit}
                    onChange={(e) => edit({ video_limit: e.currentTarget.valueAsNumber })} />
                  <span aria-hidden>{prefs.video_limit === 0 ? "关闭" : "段"}</span>
                </span>
              </label>}
              {showVideo && current.video && <label className="vs-field">
                视频预算上限（元 / 次）
                <input type="number" min="0.01" max="1000000" step="0.01" inputMode="decimal" placeholder="选填，留空不限金额"
                  aria-label="视频预算上限" value={prefs.video_budget_fen == null ? "" : prefs.video_budget_fen / 100}
                  onChange={(e) => {
                    const yuan = e.currentTarget.valueAsNumber
                    const fen = Math.round(yuan * 100)
                    edit({ video_budget_fen: e.currentTarget.value === "" ? null :
                      (Math.abs(fen - yuan * 100) < 0.000001 ? fen : yuan * 100) })
                  }} />
              </label>}
            </div>
            {showVideo && <p>视频上限 0 至 {maxVideos} 段，填 0 关闭。预算按提交前的视频估价校验，实际以方舟账单为准。</p>}
            {!videoPreview && <><div className="ms-presets" role="group" aria-label="快捷填写生图上限">
              {[0, 1, 2].filter((n) => n <= maxImages).map((n) => (
                <button type="button" key={n} aria-pressed={prefs.image_limit === n}
                  onClick={() => edit({ image_limit: n })}>
                  {n === 0 ? "关闭生图" : n + " 张"}
                </button>
              ))}
              {suggestedImages > 2 && suggestedImages <= maxImages && (
                <button type="button" aria-pressed={prefs.image_limit === suggestedImages}
                  onClick={() => edit({ image_limit: suggestedImages })}>
                  按{fromPreview ? "本次预览" : "当前分镜"}填入 {suggestedImages} 张
                </button>
              )}
            </div>
            <p id="ms-image-hint">
              可填写 1 至 {maxImages} 张，填 0 关闭真实生图。只计算每次任务新增的图片，保存后不会自动生成。
            </p>
            {current.max_image_limit == null && <p className="ms-caution">当前后端只支持 2 张。重启工作台并刷新页面后可设置更高上限。</p>}
            {validLimit && prefs.image_limit > 0 && (
              <p className="ms-caution">
                {fromPreview && suggestedImages > prefs.image_limit
                  ? "本次预览超过上限 " + (suggestedImages - prefs.image_limit) + " 张。可提高上限，或返回预览减少张数。"
                  : "每次提交前请核对预览张数和费用，分次执行会分别计费。"}
              </p>
            )}
            </>}
            {prefs.video_limit > 0 && <p className="ms-caution">真实视频已开放，建议测试图片时保持关闭。</p>}
            {!fromPreview && prefs.image_limit > 0 && (saved ? (
              <div className="ms-trial">
                <label className="vs-field">
                  单图测试主题
                  <input value={theme} maxLength={200} onChange={(e) => setTheme(e.target.value)} />
                </label>
                <button className="vs-secondary" disabled={disabled || pending || !theme.trim()} onClick={imageTrial}>
                  <ImagePlus size={15} />
                  {checking === "trial" ? "准备预览…" : "新建单图测试"}
                </button>
                <p>在独立项目预览 1 张首帧，不调用文本或视频模型。</p>
              </div>
            ) : <p>保存后可在这里新建单图测试。</p>)}
          </div>
        )}
      </fieldset>
      {!!remove.length && (
        <p className="ms-caution">
          保存时移除{remove.map((n) => current.providers[n].label).join("、")}的{keyTitle}
          。供应商端的密钥仍然有效。
        </p>
      )}
      {missing && <p className="ms-caution">请补全已启用服务的密钥，或关闭对应的真实调用。</p>}
      {!validLimit && (
        <p className="vs-error" role="alert">请在「图片与视频」中填写 0 至 {maxImages} 的整数。</p>
      )}
      {!validVideo && <p className="vs-error" role="alert">请填写视频模型 ID、0 至 {maxVideos} 的整数上限，预算需为 0.01 至 1000000 元或留空。</p>}
      {error && (
        <p role="alert" className="vs-error">
          {error}
        </p>
      )}
      {notice && (
        <p className="ms-ok" role="status">
          <CheckCircle2 size={14} />
          {notice}
        </p>
      )}
      <div className="ms-footer">
        {!fromPreview && <button disabled={disabled || pending} className="ms-off" onClick={() => save(true)}>
          <ShieldCheck size={15} />
          切回模拟
        </button>}
        <button className="vs-secondary" disabled={pending} onClick={onClose}>
          {fromPreview ? "返回预览" : "关闭"}
        </button>
        <button className="vs-primary" disabled={disabled || pending || missing || !validLimit || !validVideo} onClick={() => save()}>
          {checking === "save" ? "正在保存" : fromPreview ? "保存并重新预览" : "保存设置"}
        </button>
      </div>
    </div>
  )
}
