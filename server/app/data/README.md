# 技能目录

`skills_library.json.gz` 是项目已有的技能数据快照，包含 2,436 条公开技能记录，按 17 类整理。首次启动时 `app.skill_library` 将它们同步到 SQLite。

每条记录保留稳定标识 `id` 和来源编号 `source_id`，包括名称、类别、标签、简介和正文。`builtin`、`price` 和「内置」作者标签是工作台的展示字段。它们不代表原作者授权。第三方技能的使用及再分发条件须按各自来源核对。

`geng-skills/` 单独保留了原项目的 [许可文件](geng-skills/LICENSE)。
