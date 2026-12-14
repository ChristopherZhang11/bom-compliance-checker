"""BOM 校核系统 v2.0 启动入口（自动挂载 vendor 离线依赖，支持 Windows / Linux 服务器部署）。"""

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENDOR = ROOT / "vendor"
if str(VENDOR) not in sys.path:
    sys.path.insert(0, str(VENDOR))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.server import run_server

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="BOM 关键器件归档校核系统 v2.0 服务")
    parser.add_argument("--host", default=os.environ.get("BOMCHECK_HOST", "0.0.0.0"), help="监听地址（默认 0.0.0.0）")
    parser.add_argument("--port", type=int, default=int(os.environ.get("BOMCHECK_PORT", "8765")), help="监听端口（默认 8765）")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port)
