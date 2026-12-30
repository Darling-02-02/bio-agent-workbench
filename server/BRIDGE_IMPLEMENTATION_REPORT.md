# Agent Bridge backend delivery

Implemented only within server/:
- app/agent_bridge.py: persisted rotating 32-byte Bridge token, loopback/cookie/token authentication, Bridge REST router, inbound real-session execution and wait support, bounded artifacts listing, outbound Orca launch and managed CLI fallback, live links, callback summaries, copy-ready snippets.
- app/db.py: bridge_links schema and user/update index.
- app/agents.py: optional extra_env for independent CLI process credentials without process-global environment mutation.
- app/main.py: Bridge router registration before static mount, BRIDGE_OUT protocol execution and reports, Bridge background task shutdown.
- app/bio_tools_mcp.py: four Bridge tools, schemas, authenticated loopback HTTP helper with proxy and redirect protection.
- tests/test_agent_bridge.py: 12 async tests covering authentication, execution gates, real inbound sessions, replies/artifacts, local output/callback/environment, Orca receipts/completion callback, fallback failures, directives, user isolation, wait timeout and MCP registration.

Validation (C:/Python313/python.exe, run from server/):
- python -m pytest tests/test_agent_bridge.py -q: 12 passed, 5 warnings in 9.56s.
- python -m pytest tests -q: 4 failed, 232 passed, 5 warnings, 33 subtests passed in 76.38s.
- All four failures are test_bio_marketplace.py::test_bundle_roundtrip_all_languages_and_licenses for Apache-2.0 (python/r/pymol/bash), at line 185: exported LICENSE lacks the expected creation year. That separately added marketplace code was not modified by this task.
- An earlier full suite before marketplace tests appeared passed 182 tests and 33 subtests.

Notes for integration:
- Execution requires YCFS_ENABLE_LOCAL_EXECUTION=1. GET /api/bridge/info requires a local authenticated cookie or the existing Bridge token.
- Local runs store managed:<link_id> peer references, live output and final exit status in output_preview.
- Successful Orca launch receipts remain running until the spawned agent reports completion; receipt success does not claim the agent task finished.
- Additional POST /api/bridge/links/{link_id}/callback accepts {summary,status:done|failed}, updates link status and appends a summary to its parent session. Its URL is automatically included in outbound prompts.
- Standalone processes receive BIO_BRIDGE_TOKEN, BIO_BRIDGE_URL and BIO_BRIDGE_PARENT_SESSION_ID via subprocess environment. Orca prompts also identify the local token file, because Orca-hosted new chats may not inherit the launch client's environment.
- Bridge endpoint outbound requests use the request's actual loopback port. Chat-emitted outbound directives and standalone MCP clients use BIO_BRIDGE_URL, or YCFS_PORT (default 8000).
- No real external agent was launched during verification; host/CLI execution was mocked in tests.
