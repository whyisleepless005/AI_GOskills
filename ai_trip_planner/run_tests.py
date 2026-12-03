# -*- coding: utf-8 -*-
"""零依赖测试运行器：收集 test_core.py 里所有 test_* 函数并逐个执行。

用法:
    python run_tests.py
输出: 每个用例的通过/失败状态 + 汇总。全部通过退出码 0。
"""
import importlib
import os
import sys
import traceback

# 把项目根目录（ai_trip_planner 的上一级）加入模块搜索路径
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def main() -> int:
    mod = importlib.import_module("ai_trip_planner.tests.test_core")
    cases = [name for name in dir(mod) if name.startswith("test_")
             and callable(getattr(mod, name))]
    passed, failed = [], []
    for name in sorted(cases):
        fn = getattr(mod, name)
        try:
            fn()
            passed.append(name)
            print(f"  PASS  {name}")
        except Exception:
            failed.append(name)
            print(f"  FAIL  {name}")
            traceback.print_exc(limit=3)
    print("-" * 56)
    print(f"共 {len(cases)} 个用例: {len(passed)} 通过, {len(failed)} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
