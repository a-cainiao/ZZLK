---
name: stage-3d-development
description: 开发或排查映作自由画布的 3D Box（stage.camera），用于调整 Three.js 布景、主体站位、镜头投影、灯光、WebGL 预览和单张机位参考图导出。
---

# 3D Box 布景与机位

## 区分编辑、预览与出图

- [工具注册表](../../backend/src/services/canvas_tools.py)中的 `stage.camera` 无输入，使用 `browser.still` 输出普通图片。[编辑器注册表](../../frontend/src/features/canvas/toolEditors.tsx)按需加载 Three.js 相关组件，保留普通画布的独立加载路径。
- 持久参数先在 `StageParameters` 定义默认值、范围或枚举。[StageEditor](../../frontend/src/features/canvas/StageEditor.tsx) 的滑块与重置操作读取服务端描述。新增字段为旧项目提供默认值，检查布景切换、镜头预设和重置是否会意外覆盖该字段。
- `StageDialog` 在弹窗内暂存参数与画幅。「取消」丢弃修改，「应用机位」一次写回卡片。预览读取确认单中的参数，只有「保存参考图」才提交一张 JPEG。

## 让画面与机位参数一致

- 在 [stageRenderer](../../frontend/src/features/canvas/stageRenderer.ts) 的 `createStage` 构建场景，在 `render` 更新参数。以米表示位置与距离，Y 轴向上，主体在 X/Z 平面站位，朝向绕 Y 轴旋转。角度保存为度，进入三角函数时转换为弧度。
- 环绕相机瞄准 `(aim_x, aim_y, 0)`，距离决定透视，焦距按毫米传给 `setFocalLength`。主光方向使用独立的 `key_light`，转动相机时保持光源的世界坐标。修改拖动范围时同步检查指针限幅和滑块范围。
- 取景器使用较小的预览尺寸。导出按[服务端订单](../../backend/src/services/canvas_generation.py)的 `resolution` 建立画布，保持画幅与投影一致。地面网格和构图线仅在编辑预览显示。
- WebGL 2 不可用时保留明确提示与历史原图。切换画幅、关闭弹窗、导出完成或中止时释放几何体、材质、阴影和渲染上下文。新增纹理等资源时补齐 `dispose`。
- [帧校验](../../backend/src/services/canvas_render.py)按画幅检查 JPEG 尺寸，单帧最多 512 KiB。重拍要保留原图及其参数，已连接的视频继续引用旧版首帧。

## 从仓库根目录验证

使用支持 WebGL 2 的 Playwright Chromium。下列用例还会裁剪参考图，需要 FFmpeg。

```sh
npm --prefix frontend run typecheck
npm --prefix frontend run test:studio -- canvas.spec.ts -g "3D Box"
```

[浏览器用例](../../frontend/tests/canvas.spec.ts)覆盖环绕、产品陈列、暖调重开、夜景重拍和下游引用。调整投影时补查竖版与方形取景，核对导出图的边缘裁切、投影方向和辅助线。调整资源管理时反复开关弹窗并观察是否出现上下文丢失。
