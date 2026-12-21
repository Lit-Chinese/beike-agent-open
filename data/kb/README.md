# 书库（data/kb）

智能体“翻书”读的都在这里。格式见 `docs/spec/06_数据格式.md`。

## 开源版里是空的

项目组自用的书库有 124 本教材、教参和专著的逐页正文，涉及出版物版权，不随开源版发布。没有书库时系统照常启动，查书类工具会返回“没有找到”。

## 放入自己的书

1. 准备你有权使用的书的逐页文字（每本一个 JSON，格式见 `docs/spec/06_数据格式.md`）。
2. 建库：

```bash
python3 -m pip install -r requirements-build.txt
python3 scripts/kb_library.py            # 生成 library/<版本>/library.sqlite3 并写 library/current.json
python3 scripts/kb_toc_summaries.py      # 可选：补目录摘要（要 DEEPSEEK_API_KEY）
```

3. 跑一遍 `tests/test_kb_library.py`、`tests/test_kb_preview.py`。
