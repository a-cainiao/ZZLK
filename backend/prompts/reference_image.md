# Reference Image Prompt

## Frame Pair

生成一组共 2 张连续的 {{ video_ratio }} 参考图，用于同一个短视频镜头的首帧和尾帧。

第 1 张图是首帧：{{ first_frame_intent }}
第 2 张图是尾帧：{{ last_frame_intent }}

镜头信息：
分镜序号：{{ scene_index }}
{% if not (anchored_start and anchored_end) %}画面描述：{{ scene_description }}{% endif %}
景别与环境：{{ shot_type }} {{ scene_setting }}
中间运动：{{ motion_between_frames }}
整体风格：{{ style_hint }}

参考图说明：
{{ matched_assets_summary }}

固定视觉锚点：
{{ matched_element_summary }}
同一要素在两帧中是同一个体，保持数量、材质、细节纹理和相对尺度。素材名只作标识。其他镜头的图仅用于指定要素，不照搬机位、水位、姿态或动作进度。可变特征按这两帧各自的状态呈现。

必须保持：
同一主体、同一人物身份、同一服装发型、同一关键物体、同一场景布局、同一光线方向、同一画面比例和统一美术风格。两张图必须像同一个镜头的自然起止状态。

只允许变化：
只体现“{{ motion_between_frames }}”完成前后的状态差异，按照明确的运镜要求改变构图和景别，不换人、不换景、不换服装、不增加无关道具。

构图安全区：
{{ production_plan_summary }}
通用要求：{{ common_video_requirements }}
{{ video_ratio }} 构图，主体居中，上方和下方为字幕与平台 UI 预留安全区，关键物体不要贴边。

禁止项：
{{ negative_prompts }}；不要生成字幕、价格、二维码、电话、品牌水印、乱码文字、错误中文招牌、畸形手指、夸张脸部污渍和无关标志。

人工反馈：
{{ human_feedback }}

## First Frame

生成 1 张 {{ video_ratio }} 参考图，作为视频镜头首帧。

首帧状态：{{ first_frame_intent }}

镜头信息：
分镜序号：{{ scene_index }}
景别与环境：{{ shot_type }} {{ scene_setting }}
{% if not anchored_start %}构图和光线参考（若提及后续动作，仅呈现上述首帧状态）：{{ scene_description }}{% endif %}
整体风格：{{ style_hint }}

参考图说明：
{{ matched_assets_summary }}

固定视觉锚点：
{{ matched_element_summary }}
按上述固定特征保持同一个体的数量、材质、细节纹理和相对尺度，禁止无故复制、分裂、替换或增加碎片。素材名只作标识。其他镜头的图只参考指定要素，不照搬构图、位置、液位或动作进度。可变特征只按本镜首帧状态呈现，不提前展示动作结果。

画面要求：
主体身份、服装、发型、关键物体和场景布局必须清楚稳定。画面是静态可生成的起始状态，不要表现动作过程。{{ video_ratio }} 构图，主体居中，保留字幕安全区。

制作约束：
{{ production_plan_summary }}
通用要求：{{ common_video_requirements }}
禁止项：{{ negative_prompts }}；不要生成字幕、价格、二维码、电话、品牌水印、乱码文字、错误中文招牌、畸形手指、夸张脸部污渍和无关标志。

人工反馈：
{{ human_feedback }}

## Last Frame

生成 1 张 {{ video_ratio }} 参考图，作为视频镜头尾帧。

尾帧状态：{{ last_frame_intent }}

镜头信息：
分镜序号：{{ scene_index }}
景别与环境：{{ shot_type }} {{ scene_setting }}
{% if not anchored_end %}构图和光线参考（以尾帧状态为准）：{{ scene_description }}{% endif %}
整体风格：{{ style_hint }}

参考图说明：
{{ matched_assets_summary }}

固定视觉锚点：
{{ matched_element_summary }}
以本镜首帧为连续画面，保持同一个体的数量、材质、细节纹理和相对尺度，禁止无故复制、分裂、替换或增加碎片。素材名只作标识。跨镜基准图只参考指定要素，不能把可变特征复原到之前的状态。仅呈现本镜尾帧状态。

画面要求：
延续首帧的同一主体、服装、发型、场景、关键物体和光线，呈现动作结束后的状态和指定的运镜落点。不要突然换场景、换人物或换服装。{{ video_ratio }} 构图，保留字幕安全区。

制作约束：
{{ production_plan_summary }}
通用要求：{{ common_video_requirements }}
禁止项：{{ negative_prompts }}；不要生成字幕、价格、二维码、电话、品牌水印、乱码文字、错误中文招牌、畸形手指、夸张脸部污渍和无关标志。

人工反馈：
{{ human_feedback }}

## Video Continuity

跨镜主体约束为{{ identities }}。素材名只作标识。保持参考帧中的同一个体、数量、材质、相对尺度与纹理，避免中途复制、分裂、消失或替换。仅按本镜动作和起止状态推进允许的变化。

## Video Hold

原片共 {{ requested }} 秒。请在前 {{ seconds }} 秒内完成本镜动作并抵达结束构图，余下时间保持该状态，不再增加动作或台词。
