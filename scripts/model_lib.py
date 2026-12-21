"""三维物体素材库：词卡里能用鼠标转着看的苹果、香蕉、桌子……
（点开圆点时，词卡上出现能用鼠标转着看的三维物体；用 Kenney 免费模型做的常用名词素材库）。

素材来自 Kenney 的三个免费包（CC0，可商用、不用署名，见 third_party/models/NOTICE.md）：Food Kit、Furniture Kit、
Mini Shop；少数包里没有的（黑板、书包……）照 img2threejs 的做法用代码搭（scripts/model_shapes.py）。

不带原始模型包进仓库，只放转好的小文件 third_party/models/<名>.json：
  {"name", "kit", "p": [x, y, z, …]（毫米整数，底面在 0、最长边 1000）, "c": ["#rrggbb", …], "v": [每个顶点的颜色编号],
   "i": [三角形顶点下标]}
Kenney 的 GLB 用一张调色板图（colormap.png）给颜色，这里按每个顶点的贴图坐标取色烤成顶点颜色；家具包是 OBJ，按材质颜色。
网页里不用 GLTF 加载器，直接拼成 three.js 的 BufferGeometry（一个模型几 KB 到几十 KB，嵌进课件文件）。

词和模型的对应在 third_party/models/catalog.json：{"苹果": {"model": "apple", "en": "apple"}, …}，一个词一个模型；
同义词（番茄/西红柿）各写一条。只认整词，不猜（“苹果汁”不会配上苹果）。

重建素材：python3 scripts/model_lib.py build <放解压后三个包的目录>
"""
from __future__ import annotations

import json
import math
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODELS = HERE.parent / "third_party" / "models"
CATALOG = MODELS / "catalog.json"


def catalog() -> dict:
    return json.loads(CATALOG.read_text(encoding="utf8")) if CATALOG.is_file() else {}


def model_for(hanzi: str, table: dict | None = None) -> str | None:
    """这个词有没有三维模型：有就回模型名（整词对上才算）。"""
    entry = (table if table is not None else catalog()).get(str(hanzi or "").strip())
    if not entry:
        return None
    return entry["model"] if (MODELS / f"{entry['model']}.json").is_file() else None


def load(name: str) -> dict:
    if not re.fullmatch(r"[a-z0-9_-]+", name):
        raise ValueError(f"模型名不对：{name}")
    return json.loads((MODELS / f"{name}.json").read_text(encoding="utf8"))


# ── 把 Kenney 的包转成小文件（开发时跑一次）────────────────────────────
def _mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _node_matrix(node: dict):
    if "matrix" in node:
        m = node["matrix"]
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]
    tx, ty, tz = node.get("translation", (0, 0, 0))
    qx, qy, qz, qw = node.get("rotation", (0, 0, 0, 1))
    sx, sy, sz = node.get("scale", (1, 1, 1))
    r = [[1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
         [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
         [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)]]
    return [[r[0][0] * sx, r[0][1] * sy, r[0][2] * sz, tx], [r[1][0] * sx, r[1][1] * sy, r[1][2] * sz, ty],
            [r[2][0] * sx, r[2][1] * sy, r[2][2] * sz, tz], [0, 0, 0, 1]]


def read_glb(path: Path, palette) -> list[tuple[list, list, list]]:
    """回 [(顶点坐标, 顶点颜色, 三角形下标)]，每块一组。palette：Kenney 的 colormap 图（PIL），按贴图坐标取色。"""
    data = path.read_bytes()
    length = struct.unpack_from("<I", data, 12)[0]
    gltf = json.loads(data[20:20 + length])
    pos = 20 + length
    binary = b""
    if pos < len(data):
        blen = struct.unpack_from("<I", data, pos)[0]
        binary = data[pos + 8:pos + 8 + blen]
    sizes = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
    kinds = {5126: "f", 5125: "I", 5123: "H", 5121: "B"}

    def accessor(index):
        acc = gltf["accessors"][index]
        view = gltf["bufferViews"][acc["bufferView"]]
        n, k = sizes[acc["type"]], kinds[acc["componentType"]]
        step = view.get("byteStride") or n * struct.calcsize(k)
        base = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        return [struct.unpack_from(f"<{n}{k}", binary, base + i * step) for i in range(acc["count"])]

    parts = []

    def walk(node_index, parent):
        node = gltf["nodes"][node_index]
        m = _mat_mul(parent, _node_matrix(node))
        if "mesh" in node:
            for prim in gltf["meshes"][node["mesh"]]["primitives"]:
                pts = [tuple(sum(m[r][c] * v for c, v in enumerate((*p, 1))) for r in range(3)) for p in accessor(prim["attributes"]["POSITION"])]
                material = gltf["materials"][prim["material"]] if "material" in prim else {}
                factor = material.get("pbrMetallicRoughness", {}).get("baseColorFactor", [1, 1, 1, 1])
                if "TEXCOORD_0" in prim["attributes"] and palette is not None:
                    w, h = palette.size
                    colors = [palette.getpixel((min(w - 1, max(0, int((u % 1) * w))), min(h - 1, max(0, int((v % 1) * h)))))[:3]
                              for u, v in accessor(prim["attributes"]["TEXCOORD_0"])]
                    colors = [tuple(round(c * f) for c, f in zip(col, factor)) for col in colors]
                else:
                    colors = [tuple(round(255 * f) for f in factor[:3])] * len(pts)
                index = [i[0] for i in accessor(prim["indices"])] if "indices" in prim else list(range(len(pts)))
                parts.append((pts, colors, index))
        for child in node.get("children", []):
            walk(child, m)

    identity = [[1 if r == c else 0 for c in range(4)] for r in range(4)]
    for root in gltf["scenes"][gltf.get("scene", 0)]["nodes"]:
        walk(root, identity)
    return parts


def read_obj(path: Path) -> list[tuple[list, list, list]]:
    colors, current = {}, (200, 200, 200)
    mtl = path.with_suffix(".mtl")
    if mtl.is_file():
        name = None
        for line in mtl.read_text(errors="ignore").splitlines():
            bits = line.split()
            if bits[:1] == ["newmtl"]:
                name = bits[1]
            elif bits[:1] == ["Kd"] and name:
                colors[name] = tuple(round(float(x) * 255) for x in bits[1:4])
    verts, pts, cols, index = [], [], [], []
    for line in path.read_text(errors="ignore").splitlines():
        bits = line.split()
        if not bits:
            continue
        if bits[0] == "v":
            verts.append(tuple(float(x) for x in bits[1:4]))
        elif bits[0] == "usemtl":
            current = colors.get(bits[1], current)
        elif bits[0] == "f":
            ids = [int(b.split("/")[0]) for b in bits[1:]]
            ids = [i - 1 if i > 0 else len(verts) + i for i in ids]
            for k in range(1, len(ids) - 1):   # 多边形拆成三角形；每个三角形自己的顶点，颜色不串
                for i in (ids[0], ids[k], ids[k + 1]):
                    index.append(len(pts))
                    pts.append(verts[i])
                    cols.append(current)
    return [(pts, cols, index)]


def pack(name: str, kit: str, parts) -> dict:
    """合成一块：底面放到 0、水平居中、最长边缩成 1000（毫米整数），颜色去重成调色板。"""
    pts = [p for part in parts for p in part[0]]
    lo = [min(p[k] for p in pts) for k in range(3)]
    hi = [max(p[k] for p in pts) for k in range(3)]
    scale = 1000 / max(hi[k] - lo[k] for k in range(3))
    cx, cz = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2
    palette, out_p, out_v, out_i = {}, [], [], []
    for points, colors, index in parts:
        base = len(out_p) // 3
        for (x, y, z), col in zip(points, colors):
            out_p += [round((x - cx) * scale), round((y - lo[1]) * scale), round((z - cz) * scale)]
            out_v.append(palette.setdefault("#%02x%02x%02x" % tuple(col), len(palette)))
        out_i += [base + i for i in index]
    return {"name": name, "kit": kit, "p": out_p, "c": list(palette), "v": out_v, "i": out_i}


KITS = {   # 包名 → (在解压目录里找模型的子路径, 格式)
    "Kenney Food Kit": ("dl_kenney_food-kit/Models/GLB format", "glb"),
    "Kenney Mini Shop": ("dl_kenney_mini-shop_2.0/Models/GLB format", "glb"),
    "Kenney Furniture Kit": ("dl_kenney_furniturePack/Models", "obj"),
}


def build(source: Path) -> list[str]:
    """把 catalog.json 里用到的模型从解压好的包里转出来。"""
    from PIL import Image
    wanted = {entry["model"]: entry["kit"] for entry in catalog().values() if entry.get("kit") in KITS}
    made = []
    for model, kit in sorted(wanted.items()):
        folder, kind = KITS[kit]
        folder = source / folder
        src = folder / f"{model.replace('_', '-') if kind == 'glb' else _obj_name(folder, model)}.{kind}"
        if kind == "glb":
            palette_path = folder / "Textures" / "colormap.png"
            palette = Image.open(palette_path).convert("RGB") if palette_path.is_file() else None
            parts = read_glb(src, palette)
        else:
            parts = read_obj(src)
        out = pack(model, kit, parts)
        (MODELS / f"{model}.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf8")
        made.append(model)
    return made


def _obj_name(folder: Path, model: str) -> str:
    """家具包的文件名是驼峰（bookcaseOpen），素材名统一小写加横线（bookcase-open）。"""
    for path in folder.glob("*.obj"):
        if re.sub(r"(?<!^)(?=[A-Z])", "-", path.stem).lower() == model:
            return path.stem
    raise FileNotFoundError(model)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "build":
        print("转好：", " ".join(build(Path(sys.argv[2]))))
    else:
        print(__doc__)
