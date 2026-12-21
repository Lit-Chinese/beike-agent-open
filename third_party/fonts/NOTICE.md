# 字体说明

打印类素材（词卡、练习、字帖、中文 UNO、部首卡、游戏卡片的 PDF）排版用这三套字体。文件和线上服务器系统里装的是同一批（Debian 包），所以本机和服务器排出来一模一样。`scripts/print_cards.py` 的 `font_file` 先找环境变量 `BEIKE_FONT_DIR`，再找这里，最后找系统字体目录。

| 文件 | 字体 | 来源 | 许可 |
|---|---|---|---|
| `NotoSansCJK-Regular.ttc` | 思源黑体（Noto Sans CJK，取集合里的第 3 个，简体中文） | Debian `fonts-noto-cjk` | SIL Open Font License 1.1 |
| `ukai.ttc` | 文鼎 PL 中楷（AR PL UKai） | Debian `fonts-arphic-ukai` | Arphic Public License，全文见 `ARPHICPL.TXT`，随字体一起分发 |
| `LXGWWenKai-Regular.ttf` | 霞鹜文楷 | Debian `fonts-lxgw-wenkai` | SIL Open Font License 1.1 |

三套字体都允许随软件一起分发，不许单独出售；不改字形、不改名。
