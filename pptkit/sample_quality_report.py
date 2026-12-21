"""为已有的模板样板课件生成静态质量报告，不重建或覆盖 PPTX。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pptkit.ppt_template_quality import build_quality_report, write_quality_report


def report_directory(directory: str | Path) -> list[Path]:
    root = Path(directory)
    reports: list[Path] = []
    for deck_path in sorted(root.glob("*.deck.json")):
        stem = deck_path.name.removesuffix(".deck.json")
        pptx_path = root / f"{stem}.pptx"
        deck = json.loads(deck_path.read_text(encoding="utf-8"))
        if not isinstance(deck, dict):
            raise ValueError(f"{deck_path.name} 顶层必须是 JSON 对象")
        report = build_quality_report(deck, pptx_path)
        report_path = write_quality_report(
            report,
            root / f"{stem}.quality-report.json",
        )
        reports.append(report_path)
        print(
            f"[{report['status']}] {pptx_path.name}: "
            f"{report['summary']['errorCount']} 个错误，"
            f"{report['summary']['warningCount']} 个提醒 -> {report_path.name}"
        )
    if not reports:
        raise FileNotFoundError(f"{root} 中没有 *.deck.json")
    return reports


def main() -> None:
    default_dir = (
        Path(__file__).resolve().parents[1]
        / "output"
        / "template_engine_sample"
    )
    directory = Path(sys.argv[1]) if len(sys.argv) > 1 else default_dir
    report_directory(directory)


if __name__ == "__main__":
    main()
