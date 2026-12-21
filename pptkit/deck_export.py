"""课件导出：场景 JSON → 可编辑 PPTX（Node 导出器），再过最低交付验收。

- 导出器在 pptkit/export/（只依赖 pptxgenjs）；不要 OpenMAIC。
- “带媒体导不出来就去掉媒体再导一次”：去掉图片、音频后要同步语义地图，不然导出器必然拒收
  （地图里留着已删元素的编号），这个后备永远成功不了。所以把地图和图片署名一起清掉。
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from pptkit.acceptance import build_runtime_minimum_acceptance_report

EXPORT_DIR = Path(__file__).resolve().parent / "export"
EXPORTER = EXPORT_DIR / "export-teacher-deck.mjs"
MEDIA_TYPES = {"audio", "video", "image"}
TIMEOUT_S = 180


class ExportUnavailable(RuntimeError):
    """缺 Node 或导出器依赖：部署问题，不是课件内容的问题。"""


def export_scene_pptx(deck: dict[str, Any], path: str | Path) -> None:
    destination = Path(path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    node = os.environ.get("NODE_BINARY") or shutil.which("node")
    if not node:
        raise ExportUnavailable("缺少 Node.js，导不出 PPTX")
    if not (EXPORT_DIR / "node_modules" / "pptxgenjs").exists():
        raise ExportUnavailable(f"导出器缺少 pptxgenjs：在 {EXPORT_DIR} 里装好 node_modules（见 pptkit/README.md）")
    temporary = destination.with_suffix(".tmp.pptx")
    with tempfile.NamedTemporaryFile("w", suffix=".deck.json", dir=destination.parent, encoding="utf-8",
                                     delete=False) as handle:
        json.dump(deck, handle, ensure_ascii=False)
        deck_input = Path(handle.name)
    try:
        done = subprocess.run([node, str(EXPORTER), str(deck_input), str(temporary)], cwd=EXPORT_DIR,
                              capture_output=True, text=True, timeout=TIMEOUT_S, check=False)
        if done.returncode != 0:
            reason = (done.stderr or done.stdout or "未知错误").strip()
            raise ValueError(f"PPTX 导出失败：{reason[-1200:]}")
        os.replace(temporary, destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    finally:
        deck_input.unlink(missing_ok=True)


def deck_without_media(deck: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """复制一份去掉图片、音视频（连同图片署名）的课件，语义地图同步清理。"""
    stripped = copy.deepcopy(deck)
    removed = 0
    for slide in stripped.get("slides") or []:
        canvas = ((slide.get("content") or {}).get("canvas") or {}) if isinstance(slide, dict) else {}
        elements = canvas.get("elements")
        if not isinstance(elements, list):
            continue
        gone = {e.get("id") for e in elements if isinstance(e, dict) and (
            str(e.get("type") or "") in MEDIA_TYPES or e.get("semanticRole") == "citation.image")}
        if not gone:
            continue
        canvas["elements"] = [e for e in elements if not (isinstance(e, dict) and e.get("id") in gone)]
        removed += len(elements) - len(canvas["elements"])
        by_role = (canvas.get("semanticMap") or {}).get("byRole")
        if isinstance(by_role, dict):
            for role in list(by_role):
                kept = [i for i in by_role[role] if i not in gone]
                if kept:
                    by_role[role] = kept
                else:
                    del by_role[role]
    stripped["media"] = []
    return stripped, removed


def export_pptx(deck: dict[str, Any], path: str | Path) -> list[str]:
    """导出可编辑 PPTX。返回给老师看的降级说明；正常导出时是空列表。"""
    try:
        export_scene_pptx(deck, path)
        return []
    except ExportUnavailable:
        raise
    except Exception as exc:
        # 媒体是加分项，不是交付门：带媒体导不出来时，先给一份没有配图和小喇叭的可编辑 PPTX
        stripped, removed = deck_without_media(deck)
        if not removed:
            raise
        export_scene_pptx(stripped, path)
        return [f"下载版 PPTX 这次没有带上 {removed} 处配图或朗读：带媒体导出没成功（{str(exc)[:200]}），"
                "先交付不含媒体的可编辑文件。"]


def export_and_accept(deck: dict[str, Any], path: str | Path) -> dict[str, Any]:
    """导出并验收。没通过验收的 PPTX 改名为 .rejected.pptx，不当成品交付。"""
    path = Path(path)
    warnings = export_pptx(deck, path)
    report = build_runtime_minimum_acceptance_report(deck, path)
    if not report.get("success"):
        rejected = path.with_suffix(".rejected.pptx")
        os.replace(path, rejected)
        return {"accepted": False, "path": str(rejected), "warnings": warnings, "report": report}
    return {"accepted": True, "path": str(path), "warnings": warnings, "report": report}
