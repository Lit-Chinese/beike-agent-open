"""看 PDF：把 PDF 拆成页，按页给模型文字或图片。

为什么要有：dsh 自带的读文件工具只认纯文本，老师上传的 PDF 一律报“binary file”；dsh 把 PDF 附件交给模型时
也只给文件名和位置，不给内容（只有图片会交给模型看）。扫描版教材（每页一张图、没有文字层）连文字都抽不出来。
模型本身看得懂书页图片（生词、拼音、课文、问题都抄得对），缺的只是“拆成页”这一步。

做法：按页交给模型——这一页抽得出字（带文字层的 PDF）就给文字，又快又准；抽不出来（扫描页）就给这一页的图片。
一次最多 MAX_PAGES 页、其中图片最多 MAX_IMAGES 张（图片每张占一千多 token、
还一直留在对话里，文字页很省，所以只限图片）；图片够数就停，告诉模型从哪页接着看。
只读老师自己的东西：这节课的文件夹，和 dsh 存附件的地方。
"""
from __future__ import annotations

import io
import re
from pathlib import Path

MAX_PAGES = 30           # 一次最多看几页
MAX_IMAGES = 10          # 其中最多几页给图片（每张大约占一千多 token，还一直留在对话里）
MAX_BYTES = 300 * 1024 * 1024
TEXT_MIN = 40            # 一页抽出的字（去掉空白）少于这些，就当扫描页，给图片
TEXT_LIMIT = 6000        # 一页给模型的文字最多这么多字
LONG_SIDE = 1600         # 图片长边像素；dsh 交给模型前还会再按模型的要求缩
MODES = ("自动", "文字", "图片")


class PdfViewError(ValueError):
    """给智能体看的：说清楚哪里不对、怎么改。"""


def roots(task_folder: Path | None, dsh_home: str | None) -> list[Path]:
    """能读的地方：这节课的文件夹；dsh 存老师上传附件的目录。"""
    out = []
    if task_folder:
        out.append(Path(task_folder).resolve())
    if dsh_home:
        out.append((Path(dsh_home) / "attachments").resolve())
    return [p for p in out if p.is_dir()]


def _inside(path: Path, places: list[Path]) -> bool:
    return any(path == p or p in path.parents for p in places)


def find_pdf(file, places: list[Path], task_folder: Path | None) -> Path:
    """file：完整路径（老师上传的附件，对话里写着位置）、课文件夹里的相对路径，或只写文件名。"""
    name = str(file or "").strip().strip('"“”')
    if not name:
        raise PdfViewError("要写看哪个 PDF（file）：老师上传的附件写它的位置，或者写文件名。")
    if not places:
        raise PdfViewError("这节课没有能读的文件夹。")
    candidates = []
    raw = Path(name)
    if raw.is_absolute():
        candidates.append(raw)
    elif task_folder:
        candidates.append(Path(task_folder) / raw)
    for path in candidates:
        try:
            real = path.resolve(strict=True)
        except (FileNotFoundError, OSError):
            continue
        if not _inside(real, places):
            raise PdfViewError("只能看这节课文件夹里的 PDF，或老师在对话里上传的 PDF。")
        return _check(real)
    # 只写了文件名：在课文件夹和上传的附件里找同名的，取最新的一个
    base = raw.name
    found = []
    for place in places:
        for path in place.rglob("*"):
            if path.name == base and path.is_file() and not path.is_symlink():
                real = path.resolve()
                if _inside(real, places):
                    found.append(real)
    if not found:
        raise PdfViewError(f"没找到“{base}”。老师上传的 PDF 在对话里写着它的位置（attachments 开头的那串），照着写全。")
    return _check(max(found, key=lambda p: p.stat().st_mtime))


def _check(path: Path) -> Path:
    if not path.is_file():
        raise PdfViewError("这不是一个文件。")
    if path.stat().st_size > MAX_BYTES:
        raise PdfViewError(f"这个 PDF 太大（{path.stat().st_size // 1048576} MB），最多 {MAX_BYTES // 1048576} MB。")
    with path.open("rb") as fh:
        if fh.read(5) != b"%PDF-":
            raise PdfViewError(f"“{path.name}”不是 PDF。图片可以直接看，Word、PPT 要先另存为 PDF。")
    return path


def read_pages(spec, total: int) -> list[int]:
    """“3”“2-5”“1,3,5”或 [1, 3]；不写就从第 1 页起看 MAX_PAGES 页（不够就到最后一页；图片够数会提前停）。"""
    if spec in (None, "", []):
        return list(range(1, min(total, MAX_PAGES) + 1))
    items = spec if isinstance(spec, list) else re.split(r"[,，、\s]+", str(spec).strip())
    pages: list[int] = []
    for item in items:
        text = str(item).strip().replace("—", "-").replace("–", "-").replace("～", "-").replace("~", "-")
        if not text:
            continue
        m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", text)
        try:
            a, b = (int(m.group(1)), int(m.group(2))) if m else (int(text), int(text))
        except ValueError:
            raise PdfViewError(f"页码“{item}”看不懂，写成“3”“2-5”或“1,3,5”。") from None
        if a > b:
            a, b = b, a
        pages.extend(range(a, b + 1))
    pages = list(dict.fromkeys(pages))
    if not pages:
        raise PdfViewError("页码是空的，写成“3”“2-5”或“1,3,5”。")
    bad = [p for p in pages if not 1 <= p <= total]
    if bad:
        raise PdfViewError(f"这个 PDF 一共 {total} 页，没有第 {bad[0]} 页。")
    if len(pages) > MAX_PAGES:
        raise PdfViewError(f"一次最多看 {MAX_PAGES} 页（这次要了 {len(pages)} 页），分几次看，"
                           f"如先看“{pages[0]}-{pages[0] + MAX_PAGES - 1}”。")
    return pages


def look(path: Path, pages=None, mode: str = "自动") -> tuple[dict, list[tuple[int, bytes]]]:
    """看几页。回 (给模型和界面的摘要, [(页码, JPEG)])；摘要里每页写明给的是文字还是图片，文字页带上文字。"""
    import pypdfium2 as pdfium

    mode = str(mode or "自动").strip()
    if mode not in MODES:
        raise PdfViewError("as 只有三种：自动（有字给字、扫描页给图）、文字、图片。")
    try:
        doc = pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as exc:
        hint = "这个 PDF 加了密码，打不开；请老师去掉密码再传。" if "password" in str(exc).lower() else "这个 PDF 坏了，打不开。"
        raise PdfViewError(hint) from None
    try:
        total = len(doc)
        if total == 0:
            raise PdfViewError("这个 PDF 一页都没有。")
        wanted = read_pages(pages, total)
        shown, images, stopped = [], [], None
        for number in wanted:
            page = doc[number - 1]
            text = page.get_textpage().get_text_range().replace("\r", "").strip()
            chars = len(re.sub(r"\s", "", text))
            as_text = mode == "文字" or (mode == "自动" and chars >= TEXT_MIN)
            if mode == "文字" and chars == 0:
                as_text = False   # 扫描页没有字可给，照样给图
            if not as_text and len(images) >= MAX_IMAGES:
                stopped = number   # 图片够数了：这一页起下次再看
                break
            item = {"page": number, "as": "文字" if as_text else "图片", "chars": chars}
            if as_text:
                item["text"] = text if len(text) <= TEXT_LIMIT else text[:TEXT_LIMIT] + f"……（这一页共 {len(text)} 字，后面的没给）"
            else:
                width, height = page.get_size()
                scale = LONG_SIDE / max(width, height, 1)
                picture = page.render(scale=scale).to_pil().convert("RGB")
                buf = io.BytesIO()
                picture.save(buf, "JPEG", quality=85, optimize=True)
                images.append((number, buf.getvalue()))
            shown.append(item)
    finally:
        doc.close()
    if stopped:
        left = [p for p in wanted if p >= stopped]
        return {**_summary(path, total, shown, images),
                "more": f"这次给了 {MAX_IMAGES} 页图片，够数先停：第 {left[0]} 页起还没看（这次要看的还剩 {len(left)} 页），"
                        f"再调一次，pages 从 {left[0]} 写起。"}, images
    rest = [p for p in range(wanted[-1] + 1, total + 1)]
    summary = _summary(path, total, shown, images)
    if rest:
        summary["more"] = f"后面还有第 {rest[0]}—{total} 页没看，要看就再调一次（pages 写页码）。"
    return summary, images


def _summary(path: Path, total: int, shown: list[dict], images: list) -> dict:
    return {"file": path.name, "total_pages": total, "pages": shown,
            "note": ("文字页的文字在 pages 里；" if any(i["as"] == "文字" for i in shown) else "")
                    + ("图片页按顺序附在后面，看图读内容。" if images else "")}
