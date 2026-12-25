"""用当前解释器安装的代理运行示例，不加载仓库根目录的源码。"""
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.append(str(Path(__file__).resolve().parent))
    from order_host.__main__ import main

    raise SystemExit(main())
