#!/usr/bin/env python3
"""按《教案Word版式规范》逐条检查一份教案 Word，出一张检查单。

    python3 check_lesson_docx.py 教案/《晚会开得非常成功》教案.docx

每条规则一行：✓ 通过，✗ 不通过并列出前几处原文。全部通过时退出码 0。
规则和 lesson_docx.py 开头的说明一一对应；再加规则，两边一起改。
"""
import re
import sys
import zipfile
from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lesson_docx as L

CHINESE_FONTS = {L.SONG, L.HEI, L.KAI}
HALF_PUNCT_NEAR_CJK = re.compile(f'[{L.CJK}][,;:?!"(]|[")][{L.CJK}]|[０-９]')


def _fonts(run):
    rpr = run._element.rPr
    return rpr.find(qn('w:rFonts')) if rpr is not None else None


def _all_paragraphs(doc):
    pars = [('正文', p) for p in doc.paragraphs]
    pars += [('表格', p) for t in doc.tables for row in t.rows for c in row.cells for p in c.paragraphs]
    for section in doc.sections:
        pars += [('页眉', p) for p in section.header.paragraphs] + [('页脚', p) for p in section.footer.paragraphs]
    return pars


def check(path):
    """返回 [(规则, 是否通过, 出问题的前几处)]。"""
    path = Path(path)
    doc = Document(path)
    xml = zipfile.ZipFile(path).read('word/document.xml').decode()
    parts = zipfile.ZipFile(path).namelist()
    header = ''.join(zipfile.ZipFile(path).read(n).decode() for n in parts if n.startswith('word/header'))
    footer = ''.join(zipfile.ZipFile(path).read(n).decode() for n in parts if n.startswith('word/footer'))
    runs = [(where, r) for where, p in _all_paragraphs(doc) for r in p.runs if r.text]
    results = []

    def rule(name, problems):
        results.append((name, not problems, problems[:3]))

    title = next((p.text for p in doc.paragraphs if p.style.name == '教案题目'), '')
    rule('文件名带课题', [] if title and path.name == L.word_name(title) else [f'文件名是“{path.name}”，题目是“{title}”'])

    rule('中文只用黑体、宋体、楷体',
         [f'{w}：“{r.text[:12]}”用了{_fonts(r).get(qn("w:eastAsia")) if _fonts(r) is not None else "默认字体"}'
          for w, r in runs if _fonts(r) is None or _fonts(r).get(qn('w:eastAsia')) not in CHINESE_FONTS])

    rule('英文、数字、拼音用 Times New Roman',
         [f'{w}：“{r.text[:12]}”' for w, r in runs
          if _fonts(r) is None or _fonts(r).get(qn('w:ascii')) != L.TIMES or _fonts(r).get(qn('w:hAnsi')) != L.TIMES])

    rule('中文标点用中文字体（引号、破折号、连接号等不落到 Times New Roman 上）',
         [f'{w}：“{r.text[:12]}”' for w, r in runs
          if L.LATIN.fullmatch(r.text) is None and (_fonts(r) is None or _fonts(r).get(qn('w:hint')) != 'eastAsia')])

    rule('中文里不夹半角标点、全角数字',
         [f'{w}：“…{p.text[max(m.start() - 6, 0):m.end() + 6]}…”' for w, p in _all_paragraphs(doc)
          for m in [HALF_PUNCT_NEAR_CJK.search(p.text)] if m])

    # 颜色既可能写在每段文字上，也可能写在样式里（Word 默认标题就是样式里的主题蓝）
    colors = {c.upper() for c in re.findall(r'<w:color w:val="([0-9A-Fa-f]{6})"', xml)}
    used_styles = {p.style.name: p.style for where, p in _all_paragraphs(doc) if where in ('正文', '表格')}
    colors |= {str(s.font.color.rgb) for s in used_styles.values()
               if s.font.color is not None and s.font.color.rgb is not None}
    rule('颜色只有蓝和黑（不用红）', [f'用了颜色 #{c}' for c in sorted(colors - {L.MAIN, L.INK})])

    rule('没有段落竖条', ['正文里有段落竖条'] if re.search(r'<w:pBdr>(?:(?!</w:pBdr>).)*<w:left ', xml) else [])

    headings = [p for p in doc.paragraphs if p.style.name.startswith('Heading') or p.style.name == '教案题目']
    rule('五级标题都排成 Word 标题（没有露出 #）',
         [f'“{p.text[:20]}”' for p in doc.paragraphs if p.text.lstrip().startswith('#')]
         or ([] if any(p.style.name == 'Heading 1' for p in headings) else ['没有一级标题']))

    rule('题目和一级标题加粗，其余标题不加粗',
         [f'“{p.text[:16]}”' for p in headings
          if (p.style.name in ('教案题目', 'Heading 1')) != all(r.bold for r in p.runs if r.text.strip())])

    plain = [t for t in doc.tables if not any('板书' in c.text for c in t.rows[0].cells)]
    rule('普通表格每格上下左右居中',
         [f'“{c.text[:12]}”' for t in plain for row in t.rows for c in row.cells
          if c.vertical_alignment != WD_CELL_VERTICAL_ALIGNMENT.CENTER
          or any(q.alignment != WD_ALIGN_PARAGRAPH.CENTER for q in c.paragraphs)])

    header_text = ''.join(re.findall(r'<w:t[^>]*>([^<]*)</w:t>', header))
    rule('页眉灰色水印“梁老师团队——备课智能体”',
         [] if L.BRAND in header_text and L.LIGHT in header else [f'页眉是“{header_text}”'])
    fields = re.findall(r'w:instr="\s*([A-Z]+)', footer) + re.findall(r'<w:instrText[^>]*>\s*([A-Z]+)', footer)
    rule('页脚有页码（第 X 页　共 Y 页）', [] if {'PAGE', 'NUMPAGES'} <= set(fields) else ['页脚没有页码'])

    normal = doc.styles['Normal']
    size = normal.font.size.pt if normal.font.size else None
    rule('正文五号宋体', [] if size == L.WU_HAO and normal.element.rPr.rFonts.get(qn('w:eastAsia')) == L.SONG
         else [f'正文是 {size} 磅'])
    return results


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print('用法：python3 check_lesson_docx.py 教案.docx')
        return 2
    results = check(argv[0])
    for name, ok, problems in results:
        print(('✓ ' if ok else '✗ ') + name + ('' if ok else '：' + '；'.join(problems)))
    failed = sum(not ok for _, ok, _ in results)
    print(f'共 {len(results)} 条，' + ('全部通过' if not failed else f'{failed} 条没通过'))
    return 0 if not failed else 1


if __name__ == '__main__':
    sys.exit(main())
