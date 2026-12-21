#!/usr/bin/env python3
"""把教案（Markdown）排成 Word。版式按规范写死在这里，不靠模型每次现写脚本。

    python3 lesson_docx.py 教案/教案.md [输出.docx]

不给输出路径时放在教案旁边，文件名带课题，如“《晚会开得非常成功》教案.docx”。
教案模式的备课工具 lesson_word 调的也是这里（见 chain_mcp.py）。

规范（见 docs/教案Word版式规范_2026-09-30.md）：
  字体  中文只用黑体、宋体、楷体；英文、数字、拼音用 Times New Roman。
        标题和行首标签黑体；正文宋体；师生话语、例句、板书用楷体（课堂上说出口、写上黑板的字）。
        序号里的数字（“（1）”“1.”“2.”）是 Times New Roman，括号跟正文用宋体；全角数字、字母一律转半角。
  标点  默认中文，极特殊情况才用英文：含汉字的引号、括号换成中文的，汉字后的半角逗号冒号等换成全角；
        中文标点一律用中文字体——引号“”‘’、破折号和数字间的连接号“—”、省略号、箭头这类中西共用的符号，
        Word 默认按西文排成 Times New Roman，这里每段文字按西文、中文切开，中文部分标成中文（w:hint），
        它们才用宋体（标题里黑体、话语里楷体）。英文句子、小数、时间等纯西文里的标点不动。
        中文和数字、字母之间不留空格（Word 会自动留出间距）。
  颜色  只用蓝和黑：标题蓝，正文黑；重点靠加粗。页眉页脚的水印灰色。
        不用红色、不在段落左边加竖条。
  层级  字号和粗细分层，黑白打印也分得清：题目 小二加粗 → 一级“一、” 四号加粗 → 二级“（一）” 小四
        → 三级“1.” 小四 → 四级“（1）” 五号 → 正文 五号，1.5 倍行距，段首空两格。每步的时间靠右对齐。
  框定  一级标题下细线分节；表格表头浅灰底、跨页重复表头；
        普通表格（如教学时间安排）每格上下左右都居中；板书设计按黑板分区左中右 1:2:1，外框加粗，内容从左上写起。
  页面  A4；页眉左边课题、右边灰色水印（BRAND）；页脚居中“第 X 页　共 Y 页”。
"""
import argparse
import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

SONG, HEI, KAI, TIMES = '宋体', '黑体', '楷体', 'Times New Roman'
BRAND = '梁老师团队——备课智能体'

# 中文字号（磅）
XIAO_ER, SI_HAO, XIAO_SI, WU_HAO, XIAO_WU = 18, 14, 12, 10.5, 9

INK = '262626'      # 正文：黑
MAIN = '22395C'     # 标题：蓝
LIGHT = 'A6A6A6'    # 页眉页脚的水印：灰
RULE = 'BFBFBF'     # 表格线

PAGE_W, MARGIN_LR, MARGIN_TB = 21.0, 3.17, 2.54
TEXT_W = PAGE_W - 2 * MARGIN_LR

CJK = '一-鿿㐀-䶿'
HAS_CJK = re.compile(f'[{CJK}]')
FULL = {',': '，', ';': '；', ':': '：', '?': '？', '!': '！'}
# 全角数字、字母换成半角，才会用 Times New Roman
HALF = {c: c - 0xFEE0 for c in [*range(0xFF10, 0xFF1A), *range(0xFF21, 0xFF3B), *range(0xFF41, 0xFF5B)]}
# 西文：英文、数字、拼音（带声调的字母）和半角符号。其余都算中文，包括“”‘’—…→· 这类中西共用的标点
LATIN = re.compile(r'[\x00-\x7f\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u02af\u0300-\u036f\u1e00-\u1eff]+')

# 这些标签后面是课堂上说的话、写在黑板上的字，用楷体；其余标签后面是操作说明，用宋体
SPEAKERS = ('师', '生', '教师', '学生', '甲', '乙')
SPOKEN = ('例', '例句', '板书')
MINUTES = re.compile(r'（(\d+(?:\.\d+)?)分钟）$')


# ── 文字规范化 ────────────────────────────────────────────────

def normalize(text):
    """中文标点、半角数字、去掉中西文之间的空格。纯西文里的标点不动。"""
    text = text.translate(HALF)
    text = re.sub(f'(?<=[{CJK}]) +(?=[A-Za-z0-9])', '', text)
    text = re.sub(f'(?<=[A-Za-z0-9]) +(?=[{CJK}])', '', text)
    swap = lambda open_, close: lambda m: f'{open_}{m.group(1)}{close}' if HAS_CJK.search(m.group(1)) else m.group(0)
    text = re.sub(r'"([^"\n]*)"', swap('“', '”'), text)
    text = re.sub(r"(?<![A-Za-z])'([^'\n]*)'", swap('‘', '’'), text)
    text = re.sub(f'(?<=[{CJK}])\\(([^()\\n]*)\\)', r'（\1）', text)
    text = re.sub(r'\(([^()\n]*)\)', swap('（', '）'), text)
    text = re.sub(f'(?<=[{CJK}）”’])([,;:?!])', lambda m: FULL[m.group(1)], text)
    text = re.sub(f'(?<=[{CJK}])\\.(?=$|\\s|[{CJK}])', '。', text)
    text = re.sub(f'(?<=[{CJK}])\\.\\.\\.|\\.\\.\\.(?=[{CJK}])', '……', text)
    return text


def bold_parts(text):
    """**加粗** → [(文字, 是否加粗)]"""
    parts = re.split(r'\*\*(.+?)\*\*', text)
    return [(p, i % 2 == 1) for i, p in enumerate(parts) if p]


def word_name(title):
    """Word 文件名带课题：“《晚会开得非常成功》教案.docx”。"""
    name = re.sub(r'[\\/:*?"<>|\s]', '', title) or '教案'
    return name + ('' if name.endswith('教案') else '教案') + '.docx'


# ── 底层格式 ────────────────────────────────────────────────

# Word 对子元素的先后顺序很严，手工加的元素要插在规定位置前面，否则会提示“文件内容有问题”
AFTER_COLOR = ('w:spacing', 'w:w', 'w:kern', 'w:position', 'w:sz', 'w:szCs', 'w:highlight', 'w:u', 'w:effect',
               'w:bdr', 'w:shd', 'w:fitText', 'w:vertAlign', 'w:rtl', 'w:cs', 'w:em', 'w:lang',
               'w:eastAsianLayout', 'w:specVanish', 'w:oMath')
AFTER_PBDR = ('w:shd', 'w:tabs', 'w:suppressAutoHyphens', 'w:kinsoku', 'w:wordWrap', 'w:overflowPunct',
              'w:topLinePunct', 'w:autoSpaceDE', 'w:autoSpaceDN', 'w:bidi', 'w:adjustRightInd', 'w:snapToGrid',
              'w:spacing', 'w:ind', 'w:contextualSpacing', 'w:mirrorIndents', 'w:suppressOverlap', 'w:jc',
              'w:textDirection', 'w:textAlignment', 'w:textboxTightWrap', 'w:outlineLvl', 'w:divId',
              'w:cnfStyle', 'w:rPr', 'w:sectPr', 'w:pPrChange')
AFTER_TBLBORDERS = ('w:shd', 'w:tblLayout', 'w:tblCellMar', 'w:tblLook', 'w:tblCaption', 'w:tblDescription')
AFTER_TCSHD = ('w:noWrap', 'w:tcMar', 'w:textDirection', 'w:tcFitText', 'w:vAlign', 'w:hideMark',
               'w:headers', 'w:cellIns', 'w:cellDel', 'w:cellMerge', 'w:tcPrChange')


def set_fonts(rpr, east, hint=None):
    """hint='eastAsia'：引号、破折号这类中西共用的符号用中文字体（中文输入法打字时 Word 也这样标）。"""
    fonts = rpr.find(qn('w:rFonts'))
    if fonts is None:
        fonts = OxmlElement('w:rFonts')
        rpr.insert(0, fonts)
    for theme in ('w:asciiTheme', 'w:hAnsiTheme', 'w:eastAsiaTheme', 'w:cstheme'):
        fonts.attrib.pop(qn(theme), None)
    for slot in ('w:ascii', 'w:hAnsi', 'w:cs'):
        fonts.set(qn(slot), TIMES)
    fonts.set(qn('w:eastAsia'), east)
    if hint:
        fonts.set(qn('w:hint'), hint)


def set_color(rpr, hex_):
    color = rpr.find(qn('w:color'))
    if color is None:
        color = OxmlElement('w:color')
        rpr.insert_element_before(color, *AFTER_COLOR)
    for theme in ('w:themeColor', 'w:themeShade', 'w:themeTint'):
        color.attrib.pop(qn(theme), None)
    color.set(qn('w:val'), hex_)


def run(par, text, east=SONG, color=INK, bold=False, size=None):
    """加一段文字。按西文、中文切开：西文（英文、数字、拼音）用 Times New Roman；
    中文和全部中文标点标成中文，用 east 指定的中文字体。"""
    pos = 0
    for m in LATIN.finditer(text):
        if m.start() > pos:
            _run(par, text[pos:m.start()], east, color, bold, size, chinese=True)
        _run(par, m.group(0), east, color, bold, size, chinese=False)
        pos = m.end()
    if pos < len(text):
        _run(par, text[pos:], east, color, bold, size, chinese=True)


def _run(par, text, east, color, bold, size, chinese):
    r = par.add_run(text)
    rpr = r._element.get_or_add_rPr()
    set_fonts(rpr, east, hint='eastAsia' if chinese else None)
    set_color(rpr, color)
    r.bold = bold
    if size:
        r.font.size = Pt(size)
    return r


def indent_chars(par, chars, size=WU_HAO):
    """首行缩进几个字。Word 认 firstLineChars；WPS、LibreOffice 还要看 firstLine（缇）。"""
    ind = par._p.get_or_add_pPr().get_or_add_ind()
    ind.set(qn('w:firstLineChars'), str(chars * 100))
    ind.set(qn('w:firstLine'), str(round(chars * size * 20)))


def border(par, side, color, size_eighths, space=4):
    ppr = par._p.get_or_add_pPr()
    bdr = ppr.find(qn('w:pBdr'))
    if bdr is None:
        bdr = OxmlElement('w:pBdr')
        ppr.insert_element_before(bdr, *AFTER_PBDR)
    edge = OxmlElement(f'w:{side}')
    edge.set(qn('w:val'), 'single')
    edge.set(qn('w:sz'), str(size_eighths))
    edge.set(qn('w:space'), str(space))
    edge.set(qn('w:color'), color)
    bdr.append(edge)


def right_tab(par):
    par.paragraph_format.tab_stops.add_tab_stop(Cm(TEXT_W), WD_TAB_ALIGNMENT.RIGHT)


def field(par, instr, color, size):
    """PAGE / NUMPAGES 这类域。"""
    fld = OxmlElement('w:fldSimple')
    fld.set(qn('w:instr'), instr)
    r = _run(par, '', SONG, color, False, size, chinese=False)
    r._element.getparent().remove(r._element)
    fld.append(r._element)
    t = OxmlElement('w:t')
    t.text = '1'
    r._element.append(t)
    par._p.append(fld)


# ── 样式和页面 ────────────────────────────────────────────────

HEADINGS = {  # 样式名: (字号, 段前, 段后)
    'Heading 1': (SI_HAO, 18, 6),
    'Heading 2': (XIAO_SI, 10, 4),
    'Heading 3': (XIAO_SI, 8, 3),
    'Heading 4': (WU_HAO, 6, 2),
    'Heading 5': (WU_HAO, 4, 0),
}


def build_styles(doc):
    normal = doc.styles['Normal']
    rpr = normal.element.get_or_add_rPr()
    set_fonts(rpr, SONG)
    set_color(rpr, INK)
    normal.font.size = Pt(WU_HAO)
    lang = OxmlElement('w:lang')
    lang.set(qn('w:val'), 'en-US')
    lang.set(qn('w:eastAsia'), 'zh-CN')
    rpr.append(lang)
    pf = normal.paragraph_format
    pf.line_spacing = 1.5
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)

    for name, (size, before, after) in HEADINGS.items():
        style = doc.styles[name]
        rpr = style.element.get_or_add_rPr()
        set_fonts(rpr, HEI)
        set_color(rpr, MAIN)
        style.font.size = Pt(size)
        style.font.bold = name == 'Heading 1'   # 一级标题“一、课型”统一加粗
        style.font.italic = False
        pf = style.paragraph_format
        pf.space_before = Pt(before)
        pf.space_after = Pt(after)
        pf.line_spacing = 1.3
        pf.keep_with_next = True

    title = doc.styles.add_style('教案题目', 1)
    title.base_style = normal
    rpr = title.element.get_or_add_rPr()
    set_fonts(rpr, HEI)
    set_color(rpr, MAIN)
    title.font.size = Pt(XIAO_ER)
    title.font.bold = True   # 一级标题加粗了，题目也加粗，层级才不倒
    title.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_after = Pt(14)
    title.paragraph_format.line_spacing = 1.2


def page_setup(doc, title):
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(PAGE_W), Cm(29.7)
    section.left_margin = section.right_margin = Cm(MARGIN_LR)
    section.top_margin = section.bottom_margin = Cm(MARGIN_TB)

    # 页眉样式自带居中、靠右两个制表位，会把右边的字拉到中间，先清掉
    doc.styles['Header'].paragraph_format.tab_stops.clear_all()
    head = section.header.paragraphs[0]
    right_tab(head)
    run(head, title, color=LIGHT, size=XIAO_WU)
    run(head, '\t' + BRAND, color=LIGHT, size=XIAO_WU)
    head.paragraph_format.line_spacing = 1.0
    border(head, 'bottom', 'D9D9D9', 4, space=2)

    foot = section.footer.paragraphs[0]
    foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run(foot, '第', color=LIGHT, size=XIAO_WU)
    field(foot, 'PAGE', LIGHT, XIAO_WU)
    run(foot, '页　共', color=LIGHT, size=XIAO_WU)
    field(foot, 'NUMPAGES', LIGHT, XIAO_WU)
    run(foot, '页', color=LIGHT, size=XIAO_WU)


# ── 表格 ────────────────────────────────────────────────

def cell_fill(cell, hex_):
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), hex_)
    cell._tc.get_or_add_tcPr().insert_element_before(shd, *AFTER_TCSHD)


def table_borders(table, inner, outer, outer_size):
    borders = OxmlElement('w:tblBorders')
    table._tbl.tblPr.insert_element_before(borders, *AFTER_TBLBORDERS)
    for side in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        edge = OxmlElement(f'w:{side}')
        is_outer = side in ('top', 'left', 'bottom', 'right')
        edge.set(qn('w:val'), 'single')
        edge.set(qn('w:sz'), str(outer_size if is_outer else 4))
        edge.set(qn('w:space'), '0')
        edge.set(qn('w:color'), outer if is_outer else inner)
        borders.append(edge)


def col_widths(rows):
    """短的列按不折行给够宽度（最多按 12 个字算），剩下的宽度分给长的列。"""
    cols = max(len(r) for r in rows)
    longest = [max(len(line) for r in rows for line in (r[c] if c < len(r) else '').split('<br>'))
               for c in range(cols)]
    widths = [min(n, 12) * 0.37 + 0.5 for n in longest]
    rest, extra = TEXT_W - sum(widths), [max(n - 12, 0) for n in longest]
    if rest < 0:
        return [w * TEXT_W / sum(widths) for w in widths]
    share = extra if sum(extra) else [1] * cols
    return [w + rest * s / sum(share) for w, s in zip(widths, share)]


def add_table(doc, rows, board):
    cols = max(len(r) for r in rows)
    table = doc.add_table(rows=0, cols=cols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    table_borders(table, RULE, '595959' if board else RULE, 12 if board else 4)
    if board and cols == 3:
        widths = [TEXT_W / 4, TEXT_W / 2, TEXT_W / 4]   # 左右两块窄、主板书宽，和黑板的分区一样
    elif board:
        widths = [TEXT_W / cols] * cols
    else:
        widths = col_widths(rows)
    for ci, width in enumerate(widths):
        table.columns[ci].width = Cm(width)
    for ri, cells in enumerate(rows):
        row = table.add_row()
        trpr = row._tr.get_or_add_trPr()
        trpr.append(OxmlElement('w:cantSplit'))
        if ri == 0:
            trpr.append(OxmlElement('w:tblHeader'))
        total = bool(cells) and cells[0].strip() in ('合计', '总计')
        # 普通表格（如教学时间安排）每一格上下左右都居中；板书设计照黑板从左上往下写，只有表头居中
        board_body = board and ri > 0
        for ci, cell in enumerate(row.cells):
            cell.width = Cm(widths[ci])
            cell.vertical_alignment = (WD_CELL_VERTICAL_ALIGNMENT.TOP if board_body
                                       else WD_CELL_VERTICAL_ALIGNMENT.CENTER)
            if ri == 0:
                cell_fill(cell, 'F2F2F2')
            text = cells[ci] if ci < len(cells) else ''
            for li, line in enumerate(text.split('<br>')):
                par = cell.paragraphs[0] if li == 0 else cell.add_paragraph()
                par.paragraph_format.line_spacing = 1.25
                if not board_body:
                    par.alignment = WD_ALIGN_PARAGRAPH.CENTER
                east = HEI if ri == 0 else (KAI if board else SONG)
                for part, bold in bold_parts(normalize(line)):
                    run(par, part, east=east, color=MAIN if ri == 0 else INK, bold=bold or total, size=WU_HAO)
    doc.add_paragraph().paragraph_format.line_spacing = 1.0


def parse_table(lines):
    rows = []
    for line in lines:
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if all(set(c) <= set('-: ') for c in cells):
            continue
        rows.append(cells)
    return rows


# ── 正文 ────────────────────────────────────────────────

def heading(doc, level, text, color=MAIN):
    par = doc.add_paragraph(style=f'Heading {level}')
    text = normalize(text)
    minutes = MINUTES.search(text) if level >= 2 else None
    if minutes:
        text = text[:minutes.start()]
        right_tab(par)
    for part, bold in bold_parts(text):
        run(par, part, east=HEI, color=color, bold=bold or level == 1)   # 一级标题统一加粗
    if minutes:
        run(par, f'\t{minutes.group(1)}分钟', east=HEI, color=color)
    if level == 1:
        border(par, 'bottom', 'D5DCE6', 6, space=3)
    return par


def speech(par, text):
    """师生话语用楷体；话语里的（动作提示）用宋体，一眼分清“要说的”和“要做的”。"""
    for part, bold in bold_parts(text):
        for piece in re.split(r'(（[^（）]*）)', part):
            if piece:
                is_action = piece.startswith('（') and piece.endswith('）')
                run(par, piece, east=SONG if is_action else KAI, bold=bold)


def inline_labels(par, text):
    """“实物类：…图片类：…”这种段落里的小标签用黑体。"""
    for part, bold in bold_parts(text):
        for piece in re.split(f'((?:^|(?<=[。；]))[{CJK}]{{2,4}}类：)', part):
            if piece:
                is_label = re.fullmatch(f'[{CJK}]{{2,4}}类：', piece)
                run(par, piece, east=HEI if is_label else SONG, bold=bold)


def body(doc, text):
    par = doc.add_paragraph()
    indent_chars(par, 2)
    text = normalize(text)
    # 行首“材料：”“练习：”“提示词：”这类一到五个字的标签
    label = re.match(f'^([{CJK}]{{1,5}})：', text)
    if label:
        name = label.group(1)
        run(par, name + '：', east=HEI)
        rest = text[label.end():]
        if name in SPEAKERS or name in SPOKEN:
            speech(par, rest)
        else:
            inline_labels(par, rest)
        return par
    stage = re.match(f'^（[{CJK}]{{1,4}}）', text)   # “（过渡）”；“（1）”这种序号不算，和正文一样
    if stage:
        run(par, stage.group(0), east=HEI)
        text = text[stage.end():]
    inline_labels(par, text)
    return par


def convert(src, dst=None):
    """把教案 Markdown 排成 Word，返回 Word 的路径。不给 dst 时放在教案旁边，文件名带课题。"""
    src = Path(src)
    lines = src.read_text(encoding='utf-8').splitlines()
    title = normalize(next((l[2:].strip() for l in lines if l.startswith('# ')), src.stem))
    dst = Path(dst) if dst else src.with_name(word_name(title))
    doc = Document()
    build_styles(doc)
    page_setup(doc, title)
    doc.core_properties.title = title

    section = ''     # 当前一级标题，用来认出“板书设计”
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue
        if line.startswith('|'):
            block = []
            while i < len(lines) and lines[i].strip().startswith('|'):
                block.append(lines[i])
                i += 1
            rows = parse_table(block)
            if rows:
                add_table(doc, rows, board='板书' in section or any('板书' in h for h in rows[0]))
            continue
        i += 1
        m = re.match(r'^(#{1,6})\s+(.*)$', line)
        if m:
            depth, text = len(m.group(1)), m.group(2).strip()
            if depth == 1:
                par = doc.add_paragraph(style='教案题目')
                run(par, normalize(text), east=HEI, color=MAIN, bold=True)
                continue
            level = min(depth - 1, 4)
            if level == 1:
                section = text
            heading(doc, level, text)
            continue
        # 正文里没用 # 的小标题：“（一）认知领域”“受控操练（2分钟）”
        if re.fullmatch(r'（[一二三四五六七八九十]{1,3}）[^。；，：]{1,20}', line):
            heading(doc, 2, line)
            continue
        if re.fullmatch(r'[^。；，：（）]{2,16}（\d+(?:\.\d+)?分钟）', line):
            heading(doc, 5, line)
            continue
        if line.startswith(('- ', '* ')):
            line = '· ' + line[2:]
        body(doc, line.lstrip('> '))

    doc.save(dst)
    return dst


def main(argv=None):
    parser = argparse.ArgumentParser(description='把教案 Markdown 排成固定版式的 Word')
    parser.add_argument('src', help='教案 Markdown，如 教案/教案.md')
    parser.add_argument('dst', nargs='?', help='输出的 Word；不给时放在教案旁边，文件名带课题')
    args = parser.parse_args(argv)
    print(convert(args.src, args.dst))


if __name__ == '__main__':
    sys.exit(main())
