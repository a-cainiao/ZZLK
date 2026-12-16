# 已定稿素材直接创作短片

## User

生成一段 {{ duration }} 秒、画幅 {{ ratio }} 的连续视频。{{ action }}
{% if style %}统一画面风格为{{ style }}。{% endif %}
{% if requirements %}画面要求为{{ requirements }}。{% endif %}

已选素材与输入图片的对应关系
{% for item in items %}{{ item.name }}（{{ item.category }}{% if item.aliases %}，又称{{ item.aliases | join("、") }}{% endif %}）{% if item.images %}参考{{ item.images | join("、") }}{% else %}使用以下文字设定{% endif %}。{{ item.traits }}
{% endfor %}
将各个角度视为同一主体的外形参考。角色三视图只对应一人，保持人物的五官、身材比例、衣着及发型，不展示设定稿或分格画面。沿用场景图中的建筑布局、门窗位置与关键陈设。道具的数量、材质和相对尺度保持稳定。画面中不生成字幕、说明文字、标记或水印。
{% if mute %}仅输出画面，不安排旁白、对白、音乐和音效。{% endif %}
