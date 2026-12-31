"""打包入口（Release 用）：启动本机服务并自动打开浏览器。

普通源码运行不需要它（仍是 `python web/app.py`）。
打成 exe 后双击的就是本文件：
  1. 找一个空闲端口（优先 8000，被占就往后挪）；
  2. 起 FastAPI 服务（`web.app:app`）；
  3. 等服务能连上后，用系统默认浏览器打开首页。

服务只监听 127.0.0.1，不对外网开放；关掉控制台窗口进程就退出。
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path


def base_dir() -> Path:
    """资源根目录：冻结后是 PyInstaller 的解包目录，源码运行时是仓库根。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def pick_port(preferred: int = 8000, span: int = 20) -> int:
    """从 preferred 起找一个能绑定的端口。"""
    for port in range(preferred, preferred + span):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"{preferred}–{preferred + span - 1} 端口都被占用，无法启动本地服务。")


def wait_and_open(port: int, url: str) -> None:
    """等服务可连接后再开浏览器，避免打开时页面还没起来。"""
    for _ in range(150):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                break
        except OSError:
            time.sleep(0.1)
    try:
        webbrowser.open(url)
    except Exception:  # 打不开浏览器不算致命错误，窗口里已经打印了地址
        pass


def main() -> int:
    base = base_dir()
    if str(base) not in sys.path:
        sys.path.insert(0, str(base))
    try:
        os.chdir(base)
    except OSError:
        pass

    print("=" * 56)
    print("  炼题工坊 ItemForge · 本地服务")
    print("  浏览器会自动打开界面；使用期间请不要关闭本窗口。")
    print("=" * 56, flush=True)

    try:
        port = pick_port()
        url = f"http://127.0.0.1:{port}/"

        import uvicorn  # noqa: PLC0415

        from web.app import app  # noqa: PLC0415  导入即完成静态资源定位与台账恢复

        threading.Thread(target=wait_and_open, args=(port, url), daemon=True).start()
        print(f"  地址：{url}", flush=True)
        print("  关闭本窗口即退出程序。", flush=True)
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as exc:  # 双击启动时别闪退得没头没尾，给出原因再退出
        traceback.print_exc()
        print(f"\n启动失败：{exc}", flush=True)
        try:
            input("按回车键退出…")
        except EOFError:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
