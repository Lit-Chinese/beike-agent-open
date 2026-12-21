"""Editable local outputs bound to effective task decisions and job revisions."""
from __future__ import annotations

import html
import tempfile
from pathlib import Path

from task_runtime import TaskRuntime
from chain_step import ChainError


class OutputService:
    def __init__(self, runtime: TaskRuntime):
        self.runtime = runtime

    def build(self, job_id: str, expected_revision: int) -> dict:
        state = self.runtime.snapshot()
        job = next((row for row in state["jobs"] if row["id"] == job_id), None)
        if not job or job["status"] != "pending":
            raise ChainError("没有待完成的成果任务")
        if job["kind"] not in {"lesson_plan", "ppt", "game"}:
            raise ChainError("图片与音频需要已配置的外部生成器回传文件")
        payload = job["payload"]
        decisions = [row for row in state["decisions"]
                     if row["id"] in (payload.get("decision_ids") or [])
                     and row["status"] == "current"]
        suffix = {"lesson_plan": ".docx", "ppt": ".pptx", "game": ".html"}[job["kind"]]
        scratch = self.runtime.path.parent / "outputs" / ".scratch"
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(suffix=suffix, dir=scratch, delete=False) as stream:
            prepared = Path(stream.name)
        try:
            if job["kind"] == "lesson_plan":
                self._docx(prepared, payload, decisions)
            elif job["kind"] == "ppt":
                self._pptx(prepared, payload, decisions)
            else:
                self._game(prepared, payload, decisions)
            return self.runtime.complete_job(job_id, prepared, suffix[1:], expected_revision)
        finally:
            prepared.unlink(missing_ok=True)

    @staticmethod
    def _docx(path: Path, payload: dict, decisions: list[dict]) -> None:
        from docx import Document
        from docx.shared import Pt
        from docx.oxml.ns import qn
        doc = Document()
        for style_name in ("Normal", "Title", "Heading 1", "Heading 2", "List Bullet"):
            style = doc.styles[style_name]
            style.font.name = "Songti SC"
            style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "Songti SC")
        doc.styles["Normal"].font.size = Pt(11)
        doc.add_heading(payload.get("title") or "备课教案", 0)
        if "sections" in payload:
            from lesson_plan_workbench import SECTION_SPECS
            for key, heading in SECTION_SPECS:
                doc.add_heading(heading, level=1)
                content = payload["sections"][key]
                for line in content.splitlines() or ["待补充"]:
                    doc.add_paragraph(line or " ")
        else:
            doc.add_heading("教学目标", level=1)
            for goal in payload.get("goals") or []:
                doc.add_paragraph(goal, style="List Bullet")
            doc.add_heading("教学步骤", level=1)
            for step in payload.get("steps") or []:
                doc.add_heading(step.get("phase") or "教学活动", level=2)
                if step.get("minutes") is not None:
                    doc.add_paragraph(f"用时：{step['minutes']} 分钟")
                doc.add_paragraph("教师：" + (step.get("teacher") or "待补"))
                doc.add_paragraph("学生：" + (step.get("learners") or "待补"))
        doc.add_heading("本版依据与待核事项", level=1)
        for row in decisions:
            doc.add_paragraph(f"{row['label']}：{row['reason']}", style="List Bullet")
            for evidence in row["evidence"]:
                state = evidence.get("source_verification", "待核")
                doc.add_paragraph(f"《{evidence['book']}》{evidence.get('page') or '页码待核'}："
                                  f"{evidence['quote']}（{state}）")
        for paragraph in doc.paragraphs:
            for run in paragraph.runs:
                run.font.name = "Songti SC"
                run._element.get_or_add_rPr().get_or_add_rFonts().set(
                    qn("w:eastAsia"), "Songti SC")
        doc.save(path)

    @staticmethod
    def _pptx(path: Path, payload: dict, decisions: list[dict]) -> None:
        from pptx import Presentation
        from pptx.util import Inches, Pt
        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)
        if payload.get("ppt_workbench") == 1:
            from pptx.dml.color import RGBColor
            from pptx.enum.shapes import MSO_SHAPE
            from ppt_workbench import PAGE_TYPES
            palettes = {
                "daishan": ("F6F4EE", "2A2E33", "4F7D6B", "E2DFD5"),
                "molan": ("F7F4EC", "232F42", "22395C", "C2A15B"),
                "dunhuang": ("F8F0E1", "4A3826", "C97E3D", "EBDCC0"),
            }
            bg, ink, accent, rule = palettes[payload["theme_id"]]
            def color(hex_value):
                return RGBColor.from_string(hex_value)
            def textbox(slide, x, y, w, h, value, size, hex_value, bold=False):
                shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
                shape.text_frame.word_wrap = True
                shape.text_frame.paragraphs[0].text = value
                run = shape.text_frame.paragraphs[0].runs[0]
                run.font.name = "Songti SC"
                run.font.size = Pt(size)
                run.font.bold = bold
                run.font.color.rgb = color(hex_value)
                return shape
            for index, page in enumerate(payload["slides"], 1):
                slide = prs.slides.add_slide(prs.slide_layouts[6])
                slide.background.fill.solid()
                slide.background.fill.fore_color.rgb = color(bg)
                band = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(0.18), prs.slide_height)
                band.fill.solid()
                band.fill.fore_color.rgb = color(accent)
                band.line.fill.background()
                textbox(slide, 0.7, 0.42, 8, 0.42,
                        f"{PAGE_TYPES[page['page_type']]}  /  {index:02d}", 13, accent, True)
                textbox(slide, 0.7, 1.05, 11.9, 0.9, page["title"], 31, ink, True)
                divider = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.7), Inches(2.03), Inches(11.9), Inches(0.025))
                divider.fill.solid()
                divider.fill.fore_color.rgb = color(rule)
                divider.line.fill.background()
                if page["objective"]:
                    textbox(slide, 0.75, 2.25, 11.6, 0.58, "本页目标  " + page["objective"], 16, accent)
                bullets = page["bullets"]
                font_size = 23 if len(bullets) <= 5 else 19
                for row, bullet in enumerate(bullets):
                    y = 3.02 + row * (0.67 if len(bullets) <= 5 else 0.47)
                    textbox(slide, 0.86, y, 11.55, 0.53, f"{row + 1:02d}  {bullet}", font_size, ink)
                textbox(slide, 10.3, 7.02, 2.1, 0.3, f"{index} / {len(payload['slides'])}", 10, accent)
                if page["teacher_note"]:
                    notes = slide.notes_slide.notes_text_frame
                    notes.text = page["teacher_note"]
            prs.save(path)
            return
        pages = [{"title": payload.get("title") or "课堂课件",
                  "bullets": payload.get("goals") or []}] + (payload.get("slides") or [])
        pages.append({"title": "本版教学安排", "bullets": [
            f"{row['label']}：{row['reason']}" for row in decisions]})
        for page in pages:
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            title = slide.shapes.add_textbox(Inches(0.8), Inches(0.5), Inches(11.7), Inches(0.9))
            p = title.text_frame.paragraphs[0]
            p.text = page.get("title") or ""
            p.font.name = "Songti SC"
            p.font.size = Pt(32)
            body = slide.shapes.add_textbox(Inches(1.0), Inches(1.7), Inches(11.2), Inches(5.2))
            frame = body.text_frame
            frame.word_wrap = True
            for i, bullet in enumerate(page.get("bullets") or []):
                p = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
                p.text = "• " + str(bullet)
                p.font.name = "Songti SC"
                p.font.size = Pt(22)
                p.space_after = Pt(12)
        prs.save(path)

    @staticmethod
    def _game(path: Path, payload: dict, decisions: list[dict]) -> None:
        esc = html.escape
        title = esc(payload.get("title") or "课堂活动卡")
        rules = "".join(f"<li>{esc(str(rule))}</li>" for rule in payload.get("rules") or [])
        prompts = "".join(f"<li>{esc(str(item))}</li>" for item in payload.get("prompts") or [])
        source = "".join(f"<li>{esc(row['label'])}：{esc(row['reason'])}</li>"
                         for row in decisions)
        path.write_text(f"""<!doctype html><html lang="zh"><meta charset="utf-8">
<title>{title}</title><style>body{{font-family:'Songti SC',serif;max-width:52em;
margin:3em auto;line-height:1.7}}h1,h2{{color:#17395c}}li{{margin:.4em 0}}</style>
<h1>{title}</h1><h2>玩法</h2><ol>{rules}</ol><h2>任务卡</h2><ul>{prompts}</ul>
<h2>本版教学安排</h2><ul>{source}</ul></html>""", encoding="utf-8")
