# Reference Image Prompt

## Frame Pair

生成一组共 2 张连续的竖屏参考图，用于同一个短视频镜头的首帧和尾帧。

第 1 张图是首帧：{{ first_frame_intent }}
第 2 张图是尾帧：{{ last_frame_intent }}

镜头信息：
分镜序号：{{ scene_index }}
画面描述：{{ scene_description }}
中间运动：{{ motion_between_frames }}
整体风格：{{ style_hint }}

参考图说明：
{{ matched_assets_summary }}

固定视觉锚点：
{{ matched_element_summary }}

必须保持：
同一主体、同一人物身份、同一服装发型、同一关键物体、同一场景布局、同一镜头距离、同一光线方向、同一画面比例和统一写实质感。两张图必须像同一个镜头的自然起止状态。

只允许变化：
只体现“{{ motion_between_frames }}”完成前后的状态差异，不换人、不换景、不换服装、不改变主体比例、不增加无关道具。

构图安全区：
{{ production_plan_summary }}
通用要求：{{ common_video_requirements }}
竖屏 9:16 构图，主体居中，上方和下方为字幕与平台 UI 预留安全区，关键物体不要贴边。

禁止项：
{{ negative_prompts }}；不要生成字幕、价格、二维码、电话、品牌水印、乱码文字、错误中文招牌、畸形手指、夸张脸部污渍和无关标志。

人工反馈：
{{ human_feedback }}

## First Frame

生成 1 张竖屏参考图，作为视频镜头首帧。

首帧状态：{{ first_frame_intent }}

镜头信息：
分镜序号：{{ scene_index }}
画面描述：{{ scene_description }}
中间运动：{{ motion_between_frames }}
整体风格：{{ style_hint }}

参考图说明：
{{ matched_assets_summary }}

固定视觉锚点：
{{ matched_element_summary }}

画面要求：
主体身份、服装、发型、关键物体和场景布局必须清楚稳定；画面是静态可生成的起始状态，不要表现动作过程。竖屏 9:16 构图，主体居中，保留字幕安全区。

制作约束：
{{ production_plan_summary }}
通用要求：{{ common_video_requirements }}
禁止项：{{ negative_prompts }}；不要生成字幕、价格、二维码、电话、品牌水印、乱码文字、错误中文招牌、畸形手指、夸张脸部污渍和无关标志。

人工反馈：
{{ human_feedback }}

## Last Frame

生成 1 张竖屏参考图，作为视频镜头尾帧。

尾帧状态：{{ last_frame_intent }}

镜头信息：
分镜序号：{{ scene_index }}
画面描述：{{ scene_description }}
中间运动：{{ motion_between_frames }}
整体风格：{{ style_hint }}

参考图说明：
{{ matched_assets_summary }}

固定视觉锚点：
{{ matched_element_summary }}

画面要求：
延续首帧的同一主体、服装、发型、场景、关键物体、镜头距离和光线，只体现动作自然结束后的状态。不要突然换场景、换人物、换服装或大幅改变主体比例。竖屏 9:16 构图，主体居中，保留字幕安全区。

制作约束：
{{ production_plan_summary }}
通用要求：{{ common_video_requirements }}
禁止项：{{ negative_prompts }}；不要生成字幕、价格、二维码、电话、品牌水印、乱码文字、错误中文招牌、畸形手指、夸张脸部污渍和无关标志。

人工反馈：
{{ human_feedback }}
