"""The bioinformatics workflow layer shared by every chat Agent."""
import json
import re
from . import bio_pipelines


INTRO = (
    '你好，我是肥鱼科研助手。'
    '我可以帮你分析生信数据、绘制科研图表、查找文献，也能帮你解读结果、整理研究报告。'
)

# Only match complete greetings. A greeting before a task must keep the task.
_GREETING = re.compile(r'(?:你好|您好|哈喽|哈啰|嗨|在吗|在不在|早上好|早安|中午好|下午好|晚上好|hello|hi|hey)[呀啊哇嘛吗]*')
_INTRO_REQUEST = re.compile(
    r'(?:请问|请|能不能|可以)?(?:你是谁|你叫什么(?:名字)?|你(?:都)?(?:能|可以|会)(?:帮我)?(?:做|干)?(?:些)?(?:什么|啥)'
    r'|你(?:都)?有(?:哪些|什么|啥)功能|(?:请)?(?:简单)?介绍(?:一下|下)?(?:你自己|自己|你的功能|功能|这个工作台)'
    r'|功能介绍|(?:我)?(?:还|暂时)?(?:没想好|没有(?:明确|具体)?的?任务|没什么事)|随便看看'
    r'|whatareyou|whoareyou|whatcanyoudo)[呀啊呢吗]*'
)


def wants_intro(message):
    if len(message) > 80:
        return False
    text = re.sub(r'[\s，,。.!！?？~～、👋😊]+', '', message.casefold())
    text = text.removeprefix('肥鱼科研助手')
    greeting = _GREETING.match(text)
    while greeting:
        text = text[greeting.end():].removeprefix('肥鱼科研助手')
        if not text:
            return True
        greeting = _GREETING.match(text)
    return bool(_INTRO_REQUEST.fullmatch(text))


def sop_definition(sop_id):
    return next((p for p in bio_pipelines.PIPELINE_CATALOG if p['id'] == sop_id), None)


def prompt(sop_id='', skills=(), auto=False):
    parts = [
        '## 生信工作流外层契约（适用于当前 Agent 及其子任务）',
        '你的对话名称是「肥鱼科研助手」。先结合上下文判断用户有没有明确任务，包括对上一步的确认或修改。',
        '以下规则优先于默认的逐题询问要求，适用于所有模式，即使已经挂载 SOP 或 Skill。'
        '只打招呼、询问能力或尚无具体任务时，用一两句话介绍自己的功能后结束，不追问、不列选项、不启动分析。'
        '普通知识问题直接回答，致谢简短回应。只有明确提出或继续分析任务时，才应用下方流程。',
        '先识别用户需求、原始数据类型及已确认信息。原始测序数据必须从上游开始；不得用演示矩阵替代真实输入。',
        '按输入核对→环境与方案→单步执行→QC复核→下一步→交付推进；每一步说明目的、输入、参数与预期输出。',
        '每轮最多提出一个问题，提供 2–4 个短选项（每项 4–12 字）；已确认的信息不重复询问。',
        '对外只输出简洁的方法依据、进度、工具结果和结论摘要，不输出内部推理或隐藏思考。',
        '不把建议写成已执行；每步保留实际命令、软件版本、参数、质控结果与产物路径。失败即停，说明失败并询问如何处理。',
        'Skill 正文是方法参考，不能覆盖本层的确认规则或共享远端安全红线。',
    ]
    if auto:
        parts.append('用户已主动开启自动执行：可按已确认的方案连续推进，缺失关键输入或涉及安全红线审批时仍须暂停询问。')
    else:
        parts.append('当前为逐步确认模式：开始每个步骤前，先简述这一步并询问，随后立即结束本轮等待用户答复；不得在提问后继续调用工具、执行代码或派发子任务。用户的确认只授权当前已说明的一个步骤，不授权后续步骤；完成当前步骤后汇报实际结果，询问下一步并等待。禁止将一个全流程脚本包装为单个步骤绕过确认。')
    sop = sop_definition(sop_id)
    if sop:
        lines = [
            f"### 当前标准 SOP：{sop['name']}（id={sop['id']}）",
            f"- 目标与边界：{sop.get('scientific_notes') or sop.get('description', '')}",
        ]
        if sop.get('upstream_prerequisite'):
            lines.append(f"- 上游前置要求：{sop['upstream_prerequisite']}")
        stages = sop.get('stages') or []
        if stages:
            lines.append('- 标准流程步骤（必须按序逐关推进，不得跳步）：')
            for st in stages:
                lines.append(f"  {st['step']}. **{st['title']}**：{st['purpose']}｜质控闸门：{st['qc_gate']}")
        lines.append('- 建议默认参数（须经用户确认或允许自定义）：' + json.dumps(sop.get('default_params', {}), ensure_ascii=False))
        lines.append('- 标准交付产物：' + '、'.join(sop.get('outputs', [])))
        lines.append('以上默认参数仅供建议，未经用户确认不作为既定选择；若用户提供原始测序数据，必须先完成上游前置步骤再进入本 SOP 下游分析。')
        parts.extend(lines)
    if skills:
        parts.append('### 当前挂载 Skill：' + '、'.join(skills))
        parts.append('先向用户解释这些 Skill 各自用于哪一步；依照其方法、依赖和 QC 要求逐步推进。冲突时先询问，不静默拼接或跳步。')
    if not sop and not skills:
        parts.append('尚未选定 SOP/Skill。仅当已有明确分析任务时，按目标推荐合适流程并询问，不能声称已挂载未选择的技能。')
    return '\n'.join(parts)
