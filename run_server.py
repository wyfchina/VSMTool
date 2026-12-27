"""VSMTool 本地 Web 服务启动入口。

示例：
    C:\\Users\\吴一帆\\AppData\\Local\\Programs\\Python\\Python312\\python.exe run_server.py
"""

from __future__ import annotations

import argparse

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="启动 CHAGE and ASKA 本地 Web 服务")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8090, help="监听端口（默认 8090）")
    parser.add_argument("--reload", action="store_true", help="开发模式自动重载")
    args = parser.parse_args()
    uvicorn.run("backend.app:app", host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
