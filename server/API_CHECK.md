# 工作台接口回归

共 164 个 OpenAPI 接口，164 个在通过的测试中返回过预期状态码。
GitHub 登录和回调要求 307 并校验跳转地址，其余接口要求 2xx。
按 HTTP 方法与路径统计。其他状态码包含权限、错误输入等用例。

在 server 目录执行 `python check_api.py` 可重新生成本表。测试使用临时数据和应用内 HTTP 请求。
部分用例模拟了模型、SSH、GitHub、PubMed、安装程序等外部依赖。返回 2xx 不能证明真实账号、外部服务、流式输出或付费推理可用。

| 请求方法 | 接口路径 | 成功响应 | 全部状态码 |
| --- | --- | --- | --- |
| DELETE | `/api/agents/{agent_id}` | 200 | 200, 403 |
| DELETE | `/api/envs/{env_id}` | 200 | 200 |
| DELETE | `/api/literature/projects/{project_id}` | 200 | 200 |
| DELETE | `/api/marketplace/items/{item_id}` | 200 | 200, 401, 403, 404 |
| DELETE | `/api/mcp/servers/{server_id}` | 200 | 200 |
| DELETE | `/api/rag/docs/{doc_id}` | 200 | 200, 404 |
| DELETE | `/api/sessions/{session_id}` | 200 | 200 |
| DELETE | `/api/skills/{skill_id}` | 200 | 200 |
| DELETE | `/api/sop/projects/{project_id}` | 200 | 200, 404, 409 |
| DELETE | `/api/ssh/hosts/{host_id}` | 200 | 200 |
| DELETE | `/api/tasks/{task_id}` | 200 | 200 |
| DELETE | `/api/teams/{team_id}` | 200 | 200, 404 |
| DELETE | `/api/teams/{team_id}/agents/{node_id}` | 200 | 200, 400, 404 |
| GET | `/api/admin/prompts` | 200 | 200 |
| GET | `/api/agents` | 200 | 200 |
| GET | `/api/app/version` | 200 | 200 |
| GET | `/api/auth/github/callback` | 307 | 307, 400 |
| GET | `/api/auth/github/start` | 307 | 307 |
| GET | `/api/auth/github/status` | 200 | 200 |
| GET | `/api/auth/me` | 200 | 200 |
| GET | `/api/bridge/info` | 200 | 200, 401, 403 |
| GET | `/api/bridge/links` | 200 | 200 |
| GET | `/api/bridge/sessions` | 200 | 200 |
| GET | `/api/bridge/sessions/{session_id}` | 200 | 200, 404 |
| GET | `/api/chat/messages` | 200 | 200 |
| GET | `/api/chat/state` | 200 | 200 |
| GET | `/api/coder/notebook` | 200 | 200 |
| GET | `/api/envs` | 200 | 200 |
| GET | `/api/envs/scan` | 200 | 200 |
| GET | `/api/files` | 200 | 200 |
| GET | `/api/files/download` | 200 | 200 |
| GET | `/api/files/export-image` | 200 | 200, 400 |
| GET | `/api/files/preview` | 200 | 200, 400, 404 |
| GET | `/api/files/raw` | 200 | 200, 400, 404 |
| GET | `/api/fs/browse` | 200 | 200, 403 |
| GET | `/api/health` | 200 | 200 |
| GET | `/api/literature/blacklist` | 200 | 200 |
| GET | `/api/literature/digest/config` | 200 | 200 |
| GET | `/api/literature/digest/issues` | 200 | 200, 404 |
| GET | `/api/literature/geng/runs/{run_id}/file` | 200 | 200, 400, 404 |
| GET | `/api/literature/geng/status` | 200 | 200 |
| GET | `/api/literature/projects` | 200 | 200 |
| GET | `/api/literature/projects/{project_id}` | 200 | 200 |
| GET | `/api/literature/reports/{report_id}` | 200 | 200 |
| GET | `/api/marketplace/items` | 200 | 200, 400, 401 |
| GET | `/api/marketplace/items/{item_id}/export` | 200 | 200, 401, 403, 404 |
| GET | `/api/marketplace/previews/{filename}` | 200 | 200, 400, 401, 404 |
| GET | `/api/mcp/bio-tools/config` | 200 | 200 |
| GET | `/api/mcp/client-configs` | 200 | 200 |
| GET | `/api/mcp/presets` | 200 | 200 |
| GET | `/api/mcp/servers` | 200 | 200 |
| GET | `/api/mcp/tools` | 200 | 200 |
| GET | `/api/models` | 200 | 200 |
| GET | `/api/pet/status` | 200 | 200 |
| GET | `/api/pet/webm/{clip}` | 200 | 200 |
| GET | `/api/pipelines/catalog` | 200 | 200, 401 |
| GET | `/api/prompts` | 200 | 200 |
| GET | `/api/rag/docs` | 200 | 200 |
| GET | `/api/sessions` | 200 | 200 |
| GET | `/api/sessions/{session_id}` | 200 | 200 |
| GET | `/api/settings` | 200 | 200 |
| GET | `/api/skills` | 200 | 200 |
| GET | `/api/skills/{skill_id}` | 200 | 200 |
| GET | `/api/sop/blueprints` | 200 | 200 |
| GET | `/api/sop/projects` | 200 | 200 |
| GET | `/api/sop/projects/{project_id}/jobs` | 200 | 200 |
| GET | `/api/ssh/env-presets` | 200 | 200 |
| GET | `/api/ssh/hosts` | 200 | 200 |
| GET | `/api/ssh/hosts/{host_id}/files` | 200 | 200 |
| GET | `/api/stream` | 200 | 200, 401, 404 |
| GET | `/api/tasks` | 200 | 200 |
| GET | `/api/tasks/{task_id}` | 200 | 200 |
| GET | `/api/teams` | 200 | 200 |
| GET | `/api/teams/{team_id}` | 200 | 200, 404 |
| GET | `/api/usage` | 200 | 200 |
| PATCH | `/api/auth/me` | 200 | 200, 400, 401, 409 |
| PATCH | `/api/sessions/{session_id}` | 200 | 200, 400, 404 |
| POST | `/api/admin/prompts` | 200 | 200 |
| POST | `/api/auth/claim-local-admin` | 200 | 200 |
| POST | `/api/auth/github/local-cli` | 200 | 200, 403 |
| POST | `/api/auth/github/token` | 200 | 200 |
| POST | `/api/auth/login` | 200 | 200, 401 |
| POST | `/api/auth/logout` | 200 | 200 |
| POST | `/api/auth/register` | 200 | 200 |
| POST | `/api/bridge/links/{link_id}/callback` | 200 | 200 |
| POST | `/api/bridge/outbound/spawn` | 200 | 200, 403 |
| POST | `/api/bridge/sessions` | 200 | 200, 400, 403 |
| POST | `/api/bridge/sessions/{session_id}/message` | 200 | 200 |
| POST | `/api/bridge/token/rotate` | 200 | 200, 403 |
| POST | `/api/chat` | 200 | 200, 400 |
| POST | `/api/chat/stop` | 200 | 200, 404 |
| POST | `/api/coder/notebook` | 200 | 200 |
| POST | `/api/coder/notebook/cell-run` | 200 | 200, 403 |
| POST | `/api/coder/run` | 200 | 200, 403 |
| POST | `/api/envs` | 200 | 200 |
| POST | `/api/envs/install` | 200 | 200, 403 |
| POST | `/api/files/save-text` | 200 | 200, 400, 403 |
| POST | `/api/files/upload` | 200 | 200 |
| POST | `/api/fs/mkdir` | 200 | 200 |
| POST | `/api/fs/open-explorer` | 200 | 200, 400, 403 |
| POST | `/api/literature/digest/issues/{issue_id}/push` | 200 | 200 |
| POST | `/api/literature/digest/run` | 200 | 200 |
| POST | `/api/literature/geng/audit` | 200 | 200, 400, 403, 404 |
| POST | `/api/literature/projects` | 200 | 200 |
| POST | `/api/literature/scan` | 200 | 200 |
| POST | `/api/marketplace/discover-github` | 200 | 200 |
| POST | `/api/marketplace/import` | 200 | 200, 400, 401 |
| POST | `/api/marketplace/items` | 200 | 200, 400, 401 |
| POST | `/api/marketplace/items/{item_id}/fork` | 200 | 200, 400, 401, 403, 404 |
| POST | `/api/marketplace/items/{item_id}/star` | 200 | 200, 401, 403, 404 |
| POST | `/api/marketplace/sync-github-stars` | 200 | 200 |
| POST | `/api/mcp/call` | 200 | 200 |
| POST | `/api/mcp/presets/{preset_id}/install` | 200 | 200, 400, 403 |
| POST | `/api/mcp/refresh` | 200 | 200 |
| POST | `/api/mcp/scan` | 200 | 200 |
| POST | `/api/mcp/servers` | 200 | 200, 403 |
| POST | `/api/orchestrate` | 200 | 200, 400 |
| POST | `/api/pipelines/run` | 200 | 200, 401, 403, 404 |
| POST | `/api/plot/audit` | 200 | 200, 400, 401, 404 |
| POST | `/api/plot/auto-reproduce` | 200 | 200, 400, 401, 403, 404 |
| POST | `/api/prompts` | 200 | 200 |
| POST | `/api/rag/import-pubmed` | 200 | 200, 404 |
| POST | `/api/rag/import-workspace` | 200 | 200, 400 |
| POST | `/api/rag/query` | 200 | 200 |
| POST | `/api/rag/upload` | 200 | 200, 400 |
| POST | `/api/sessions` | 200 | 200, 400, 403, 404 |
| POST | `/api/sessions/{session_id}/distill-skill` | 200 | 200, 400 |
| POST | `/api/sessions/{session_id}/export-report` | 200 | 200, 400, 401, 404 |
| POST | `/api/sessions/{session_id}/report` | 200 | 200, 404 |
| POST | `/api/sessions/{session_id}/workspace` | 200 | 200, 403 |
| POST | `/api/skills` | 200 | 200 |
| POST | `/api/skills/recommend` | 200 | 200 |
| POST | `/api/skills/upload` | 200 | 200, 400 |
| POST | `/api/skills/{skill_id}/fork` | 200 | 200 |
| POST | `/api/sop/jobs/{job_id}/poll` | 200 | 200 |
| POST | `/api/sop/projects` | 200 | 200 |
| POST | `/api/sop/projects/{project_id}/init` | 200 | 200, 403 |
| POST | `/api/sop/projects/{project_id}/pull-deliverables` | 200 | 200 |
| POST | `/api/sop/projects/{project_id}/submit` | 200 | 200, 400 |
| POST | `/api/sop/projects/{project_id}/sync-up` | 200 | 200 |
| POST | `/api/ssh/check` | 200 | 200 |
| POST | `/api/ssh/exec` | 200 | 200 |
| POST | `/api/ssh/hosts` | 200 | 200 |
| POST | `/api/ssh/hosts/{host_id}/download` | 200 | 200, 400 |
| POST | `/api/ssh/hosts/{host_id}/upload` | 200 | 200, 400, 403, 404 |
| POST | `/api/ssh/parse` | 200 | 200 |
| POST | `/api/ssh/probe` | 200 | 200 |
| POST | `/api/ssh/provision-env` | 200 | 200 |
| POST | `/api/tasks/{task_id}/stop` | 200 | 200, 404 |
| POST | `/api/teams` | 200 | 200, 400 |
| POST | `/api/teams/{team_id}/agents` | 200 | 200, 400, 404, 409 |
| POST | `/api/teams/{team_id}/send` | 200 | 200, 400, 404, 409 |
| POST | `/api/teams/{team_id}/stop` | 200 | 200, 404 |
| PUT | `/api/admin/prompts/{prompt_id}` | 200 | 200, 404 |
| PUT | `/api/agents/{agent_id}` | 200 | 200, 400, 403 |
| PUT | `/api/auth/github/config` | 200 | 200, 403 |
| PUT | `/api/literature/blacklist` | 200 | 200 |
| PUT | `/api/literature/digest/config` | 200 | 200 |
| PUT | `/api/marketplace/items/{item_id}` | 200 | 200, 401, 403, 404 |
| PUT | `/api/mcp/bio-tools/config` | 200 | 200 |
| PUT | `/api/prompts/{prompt_id}` | 200 | 200, 404 |
| PUT | `/api/settings` | 200 | 200, 403 |
| PUT | `/api/skills/{skill_id}` | 200 | 200 |
| PUT | `/api/ssh/hosts/{host_id}` | 200 | 200 |
