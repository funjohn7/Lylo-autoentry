"""Run one local operator session, including Playwright on Windows' Proactor loop."""
import argparse
import asyncio
import os
from pathlib import Path
import socket
import webbrowser

import uvicorn

from autoentry.server import create_app


async def serve(args):
    app = create_app(args.data)
    with socket.socket() as sock:
        if os.name == "posix":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", args.port))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))

        async def announce():
            while not server.started:
                await asyncio.sleep(0.05)
            print(f"Lylo AutoEntry  {url}\n数据目录  {args.data}\n按 Ctrl+C 退出", flush=True)
            if not args.no_open:
                await asyncio.to_thread(webbrowser.open, url)

        notice = asyncio.create_task(announce())
        try:
            await server.serve(sockets=[sock])
        finally:
            notice.cancel()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Lylo AutoEntry")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--data", type=Path, default=Path.home() / ".lylo-autoentry")
    options = parser.parse_args()
    options.data = options.data.expanduser().resolve()
    if os.name == "posix":
        os.umask(0o077)
    try:
        asyncio.run(serve(options))
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        raise SystemExit(f"启动失败，请检查数据目录或用 --port 8766 更换端口。{exc}") from None
