"""Run from the repository root after exporting QITAI_TOKEN for one project."""
from datetime import date
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk"))
from qitai import PushError, notify


def main():
    day = date.today().isoformat()
    try:
        result = notify(
            "今天的构建结果",
            {"columns": ["平台", "状态"], "rows": [["Android", "成功"], ["Windows", "成功"]]},
            format="table", summary="两项构建均已完成",
            actions=[{"action": "open_project", "label": "打开项目"}],
            externalId=f"build-demo:{day}",
        )
    except (ValueError, PushError) as exc:
        raise SystemExit(str(exc)) from None
    print("今天已投递过" if result["duplicate"] else "已投递", result["id"])


if __name__ == "__main__":
    main()
