"""Run from server/ with python check_api.py. Only routes exercised by passing tests count."""
from collections import defaultdict
import os
from pathlib import Path
import tempfile

import pytest


def main():
    os.chdir(Path(__file__).resolve().parent)
    with tempfile.TemporaryDirectory(prefix="workbench-api-") as tmp:
        os.environ.update(YCFS_DATA_DIR=tmp, YCFS_AGENT_BOOTSTRAP_DSH="0",
                          YCFS_ENABLE_LOCAL_EXECUTION="0", YCFS_MCP_CONFIG=str(Path(tmp) / "mcp.json"))
        os.environ.pop("YCFS_ADMIN_EMAIL", None)
        os.environ["YCFS_AGENT_DSH_HOME"] = str(Path(tmp) / "dsh")
        from app.main import app

        routes = sorted(f"{method.upper()} {path}" for path, methods in app.openapi()["paths"].items()
                        for method in methods if method in {"get", "post", "put", "patch", "delete", "head", "options"})
        calls = defaultdict(list)
        passed = set()

        class Capture:
            def __init__(self, app):
                self.app = app

            async def __call__(self, scope, receive, send):
                async def record(msg):
                    if msg["type"] == "http.response.start" and scope.get("route"):
                        key = scope["method"] + " " + scope["route"].path
                        test = os.environ.get("PYTEST_CURRENT_TEST", "").rsplit(" (", 1)[0]
                        calls[key].append((msg["status"], test))
                    await send(msg)
                await self.app(scope, receive, record)

        class Results:
            def pytest_runtest_logreport(self, report):
                if report.when == "call" and report.passed:
                    passed.add(report.nodeid)

        app.add_middleware(Capture)
        result = pytest.main(["tests", "-q", "--tb=short"], plugins=[Results()])
        rows = []
        missing = []
        redirects = {"GET /api/auth/github/start", "GET /api/auth/github/callback"}
        for route in routes:
            ok = [(s, t) for s, t in calls[route]
                  if t in passed and (s == 307 if route in redirects else 200 <= s < 300)]
            if not ok:
                missing.append(route)
            status = ok[0][0] if ok else "—"
            statuses = ", ".join(map(str, sorted({s for s, _ in calls[route]})))
            method, path = route.split(" ", 1)
            rows.append(f"| {method} | `{path}` | {status} | {statuses} |")
        print(f"OpenAPI: {len(routes) - len(missing)}/{len(routes)}", *missing, sep="\n")
        if result:
            return int(result)
        header = [
            "# 工作台接口回归", "",
            f"共 {len(routes)} 个 OpenAPI 接口，{len(routes) - len(missing)} 个在通过的测试中返回过预期状态码。",
            "GitHub 登录和回调要求 307 并校验跳转地址，其余接口要求 2xx。",
            "按 HTTP 方法与路径统计。其他状态码包含权限、错误输入等用例。", "",
            "在 server 目录执行 `python check_api.py` 可重新生成本表。测试使用临时数据和应用内 HTTP 请求。",
            "部分用例模拟了模型、SSH、GitHub、PubMed、安装程序等外部依赖。返回 2xx 不能证明真实账号、外部服务、流式输出或付费推理可用。", "",
            "| 请求方法 | 接口路径 | 成功响应 | 全部状态码 |", "| --- | --- | --- | --- |",
        ]
        Path(__file__).with_name("API_CHECK.md").write_text("\n".join(header + rows) + "\n", encoding="utf-8")
        return int(bool(missing))


if __name__ == "__main__":
    raise SystemExit(main())
