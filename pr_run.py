# -*- coding: utf-8 -*-
"""
音轨锯 · PR 入口桥（M6 打包用）

背景：包内 `runtime\python.exe` 是嵌入式 Python，`python311._pth` 会把 sys.path 固定为
runtime 目录，**不包含脚本所在目录**；因此面板直接 `python StemSaw.py` 会 ModuleNotFoundError。
达芬奇侧用 launcher.py 手动插路径解决；这里给 PR 面板一个等价入口。

用法（面板 spawn）：
  runtime\python.exe <包根>\pr_run.py --host premiere --clip-json X --out-dir Y
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


def main():
    import StemSaw  # 导入期会读取 --host；premiere 宿主不会连接达芬奇
    return StemSaw.main()


if __name__ == '__main__':
    sys.exit(main())
