# 三维物体素材库

VR 场景课件词卡里能转着看的三维物体（`scripts/model_lib.py`）。每个 `<名>.json` 是转好的小文件（顶点、顶点颜色、三角形），
词和模型的对应在 `catalog.json`（`kit` 写着出处）。

## Kenney（CC0 1.0，公共领域）

- Food Kit 2.0、Furniture Kit、Mini Shop 2.0，作者 Kenney（https://www.kenney.nl），从 OpenGameArt 下载
  （kenney_food-kit.zip、kenney_furniturePack.zip、kenney_mini-shop_2.0.zip）。
- 许可：Creative Commons Zero（http://creativecommons.org/publicdomain/zero/1.0/）——个人、教学、商业都能用，不用署名
  （作者希望署名“Kenney”，这里写上）。
- 原始模型包不进仓库；颜色从包里的 colormap.png（GLB）或材质颜色（OBJ）烤成顶点颜色。重建：
  `python3 scripts/model_lib.py build <放解压后三个包的目录>`。

## 代码搭的（本项目自己的）

黑板、书包、铅笔、直尺、橡皮、时钟、地球仪、雨伞、手机、本子（`scripts/model_shapes.py`）。照 img2threejs
（Apache-2.0，https://github.com/img2threejs/img2threejs）的做法：参考图 → 部件清单 → 一遍遍搭、截图对照着改；
没有用它的代码。重建：`python3 scripts/model_shapes.py`。
