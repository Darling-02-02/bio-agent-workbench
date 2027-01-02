"""Project CLI events onto public text and factual progress; omit private reasoning."""
import json


class EventDecoder:
    def __init__(self, agent):
        self.agent = agent
        self.has_text = False
        self.partial = False
        self.items = {}

    def text(self, text):
        if not isinstance(text, str) or not text:
            return []
        self.has_text = True
        return [{'type': 'content', 'data': text}]

    def decode(self, line):
        try:
            event = json.loads(line)
        except (ValueError, TypeError):
            return []  # Do not leak diagnostics or a malformed private event.
        if not isinstance(event, dict):
            return []
        typ = event.get('type')
        if self.agent == 'dsh':
            if typ == 'text':
                return self.text(event.get('text'))
            if typ == 'final' and not self.has_text:
                return self.text(event.get('text'))
            if typ == 'status' and event.get('phase') == 'step_start':
                return [{'type': 'progress', 'data': 'Agent 开始处理当前步骤。\n'}]
            if typ == 'tool_call':
                return [{'type': 'progress', 'data': 'Agent 正在调用工具。\n'}]
            if typ == 'tool_result':
                return [{'type': 'progress', 'data': '工具执行失败。\n' if event.get('status') == 'error' else '工具已返回结果。\n'}]
        elif self.agent == 'claude':
            if typ == 'system' and event.get('subtype') == 'api_retry':
                return [{'type': 'progress', 'data': 'Claude 正在重试请求。\n'}]
            if typ == 'stream_event':
                inner = event.get('event') or {}
                if inner.get('type') == 'message_start':
                    self.partial = False
                delta = inner.get('delta') or {}
                if inner.get('type') == 'content_block_delta' and delta.get('type') == 'text_delta':
                    self.partial = True
                    return self.text(delta.get('text'))
                if inner.get('type') == 'content_block_start' and (inner.get('content_block') or {}).get('type') == 'tool_use':
                    return [{'type': 'progress', 'data': 'Agent 正在调用工具。\n'}]
            if typ == 'assistant' and not self.partial:
                return self.text(''.join(b.get('text', '') for b in (event.get('message') or {}).get('content', []) if b.get('type') == 'text'))
            if typ == 'result':
                if event.get('is_error'):
                    return [{'type': 'error', 'data': 'Agent 返回执行错误，请检查本机运行记录。'}]
                if not self.has_text:
                    return self.text(event.get('result'))
        elif self.agent == 'codex':
            item = event.get('item') or {}
            if typ in ('item.updated', 'item.completed') and item.get('type') == 'agent_message':
                key = item.get('id', 'message')
                text = item.get('text', '')
                previous = self.items.get(key, '')
                self.items[key] = text
                return self.text(text[len(previous):] if text.startswith(previous) else text)
            if typ == 'item.started' and item.get('type') in ('command_execution', 'mcp_tool_call', 'web_search'):
                return [{'type': 'progress', 'data': 'Agent 正在调用工具。\n'}]
            # Codex emits recoverable transport retries as error events.
            if typ == 'error' and str(event.get('message', '')).lstrip().startswith('Reconnecting'):
                return [{'type': 'progress', 'data': 'Codex 正在重新连接。\n'}]
            if typ in ('error', 'turn.failed'):
                return [{'type': 'error', 'data': 'Agent 返回执行错误，请检查本机运行记录。'}]
        if self.agent == 'dsh' and typ == 'error':
            return [{'type': 'error', 'data': 'Agent 返回执行错误，请检查本机运行记录。'}]
        return []
