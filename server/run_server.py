"""Entry point for the bundled backend (PyInstaller)."""

import argparse
import os

import uvicorn


def main() -> None:
    import sys
    if '--geng-cli' in sys.argv:
        import runpy
        from app.geng_audit import GENG_DIR
        script = GENG_DIR / 'scripts/geng_check.py'
        sys.argv = [str(script)] + sys.argv[sys.argv.index('--geng-cli') + 1:]
        sys.path.insert(0, str(script.parent))
        runpy.run_path(str(script), run_name='__main__')
        return
    parser = argparse.ArgumentParser(description="灵敏度加满的工作台 · bundled backend")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("YCFS_PORT", "8000")))
    parser.add_argument("--data-dir", default="")
    parser.add_argument("--mcp-bio", action="store_true", help="serve the bundled bioinformatics MCP on stdio")
    parser.add_argument("--mcp-tools", action="store_true")
    parser.add_argument("--mcp-struct", action="store_true")
    args = parser.parse_args()
    if args.data_dir:
        os.environ["YCFS_DATA_DIR"] = args.data_dir
    if args.mcp_struct:
        from app.bio_struct_mcp import main as struct_main
        struct_main()
        return
    if args.mcp_tools:
        from app.bio_tools_mcp import main as tools_main
        tools_main()
        return
    if args.mcp_bio:
        from app.bio_mcp import main as mcp_main

        mcp_main()
        return
    if args.data_dir:
        os.environ["YCFS_DATA_DIR"] = args.data_dir
    uvicorn.run("app.main:app", host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
