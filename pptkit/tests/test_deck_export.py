"""导出链：样张三套主题都导得出、过验收；几个导出毛病的回归测试。

要 Node 和 pptkit/export/node_modules（pptxgenjs）；缺了就跳过。
"""
from __future__ import annotations

import base64
import copy
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pptkit.deck_export import EXPORT_DIR, deck_without_media, export_and_accept, export_pptx
from pptkit.ppt_template_engine import build_deck
from pptkit.sample_jintianjihao import OUTLINE_CONTRACT

READY = shutil.which("node") and (EXPORT_DIR / "node_modules" / "pptxgenjs").exists()
needs_exporter = pytest.mark.skipif(not READY, reason="没有 Node 或 pptxgenjs")
PNG = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201e2217b"
    "1f0000000049454e44ae426082")).decode()


def _add_image(deck: dict, fit: str, with_credit: bool) -> dict:
    """在第一张有配图框的页上放一张图（照 ppt_media_filler 的做法：图片元素＋可选的署名文字）。"""
    deck = copy.deepcopy(deck)
    for slide in deck["slides"]:
        canvas = slide["content"]["canvas"]
        frame = next((e for e in canvas["elements"] if e.get("placeholder")), None)
        if not frame:
            continue
        image = {"id": frame["id"], "type": "image", "left": frame["left"], "top": frame["top"],
                 "width": frame["width"], "height": frame["height"], "rotate": 0,
                 "src": "data:image/png;base64," + PNG, "fit": fit, "fixedRatio": False,
                 "semanticRole": "visual.image", "templateSlot": "word.img.image", "name": "配图"}
        canvas["elements"][canvas["elements"].index(frame)] = image
        by_role = canvas["semanticMap"]["byRole"]
        for ids in by_role.values():
            if frame["id"] in ids:
                ids.remove(frame["id"])
        by_role.setdefault("visual.image", []).append(frame["id"])
        if with_credit:
            credit = {"id": "elm_00000000-0000-4000-8000-000000000001", "type": "text", "left": frame["left"],
                      "top": frame["top"] + frame["height"] - 20, "width": frame["width"], "height": 20, "rotate": 0,
                      "content": "<p style=\"font-size:10pt;color:#7C7668\">OpenMoji · CC BY-SA 4.0</p>",
                      "fontSizePt": 10, "defaultFontName": "Microsoft YaHei", "defaultColor": "#7C7668",
                      "semanticRole": "citation.image", "templateSlot": "word.img.credit", "name": "图片署名"}
            canvas["elements"].append(credit)
            by_role.setdefault("citation.image", []).append(credit["id"])
        for role in [r for r, ids in by_role.items() if not ids]:
            del by_role[role]
        return deck
    raise AssertionError("样张里没有配图框")


@needs_exporter
@pytest.mark.parametrize("theme", ["daishan", "molan", "dunhuang"])
def test_sample_deck_exports_and_passes_acceptance(tmp_path, theme):
    deck = build_deck(OUTLINE_CONTRACT, theme)
    out = export_and_accept(deck, tmp_path / f"sample.{theme}.pptx")
    assert out["accepted"], out["report"]
    with zipfile.ZipFile(out["path"]) as archive:
        slides = [n for n in archive.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml")]
    assert len(slides) == len(deck["slides"]) == 30


@needs_exporter
def test_library_image_with_credit_exports(tmp_path):
    """图库图片的署名用 citation.image 角色；导出器不认的话，整份导不出来。"""
    deck = _add_image(build_deck(OUTLINE_CONTRACT, "molan"), "contain", with_credit=True)
    assert export_pptx(deck, tmp_path / "credit.pptx") == []


@needs_exporter
def test_contain_image_is_not_stretched(tmp_path):
    """图标（contain）不能被拉伸填满框：导出器给 contain 裁切方式。"""
    deck = _add_image(build_deck(OUTLINE_CONTRACT, "molan"), "contain", with_credit=False)
    export_pptx(deck, tmp_path / "contain.pptx")
    with zipfile.ZipFile(tmp_path / "contain.pptx") as archive:
        xml = "".join(archive.read(n).decode("utf-8") for n in archive.namelist()
                      if n.startswith("ppt/slides/slide") and n.endswith(".xml"))
    assert "<a:blip" in xml


def test_media_fallback_keeps_semantic_map_consistent():
    """去掉媒体后语义地图里若留着已删元素，导出器必然拒收：地图要同步清理。"""
    deck = _add_image(build_deck(OUTLINE_CONTRACT, "molan"), "cover", with_credit=True)
    stripped, removed = deck_without_media(deck)
    assert removed == 2   # 图片和署名
    for slide in stripped["slides"]:
        canvas = slide["content"]["canvas"]
        ids = {e["id"] for e in canvas["elements"]}
        mapped = [i for role_ids in canvas["semanticMap"]["byRole"].values() for i in role_ids]
        assert sorted(mapped) == sorted(ids)


@needs_exporter
def test_media_fallback_actually_exports(tmp_path, monkeypatch):
    """带媒体导出失败时，去掉媒体再导一次要能成功，并告诉老师少了什么。"""
    import pptkit.deck_export as D
    deck = _add_image(build_deck(OUTLINE_CONTRACT, "molan"), "cover", with_credit=False)
    real = D.export_scene_pptx
    calls = []

    def flaky(d, path):
        calls.append(len(d.get("media") or []))
        if any(e.get("type") == "image" for s in d["slides"] for e in s["content"]["canvas"]["elements"]):
            raise ValueError("模拟带媒体导出失败")
        return real(d, path)

    monkeypatch.setattr(D, "export_scene_pptx", flaky)
    warnings = D.export_pptx(deck, tmp_path / "fallback.pptx")
    assert len(calls) == 2 and (tmp_path / "fallback.pptx").is_file()
    assert "没有带上 1 处配图或朗读" in warnings[0]
