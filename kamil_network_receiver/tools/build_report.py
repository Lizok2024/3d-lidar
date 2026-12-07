"""Создать A4 PDF из report.md; нужны ReportLab, pypdf и шрифты Windows."""
from html import escape
import json
from pathlib import Path
import re

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, PageBreak,
                               Preformatted, Table, TableStyle)
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]


def inline(text: str) -> str:
    result = escape(text)
    result = re.sub(r"\*\*(.*?)\*\*", r"<b>\1</b>", result)
    result = re.sub(r"`(.*?)`", r'<font name="Consolas">\1</font>', result)
    return result


def main() -> None:
    fonts = Path("C:/Windows/Fonts")
    for name, filename in (("Arial", "arial.ttf"), ("Arial-Bold", "arialbd.ttf"),
                           ("Arial-Italic", "ariali.ttf"), ("Arial-BoldItalic", "arialbi.ttf"),
                           ("Consolas", "consola.ttf")):
        pdfmetrics.registerFont(TTFont(name, str(fonts / filename)))
    pdfmetrics.registerFontFamily("Arial", normal="Arial", bold="Arial-Bold",
                                  italic="Arial-Italic", boldItalic="Arial-BoldItalic")
    body = ParagraphStyle("Body", fontName="Arial", fontSize=10.5, leading=15,
                          spaceAfter=8, alignment=TA_LEFT, textColor=colors.HexColor("#202830"))
    title = ParagraphStyle("Title", parent=body, fontName="Arial-Bold", fontSize=20,
                           leading=25, spaceBefore=6, spaceAfter=18)
    heading = ParagraphStyle("Heading", parent=body, fontName="Arial-Bold", fontSize=13,
                             leading=18, spaceBefore=13, spaceAfter=8, keepWithNext=True)
    code = ParagraphStyle("Code", fontName="Consolas", fontSize=8.3, leading=11,
                           spaceBefore=5, spaceAfter=12, backColor=colors.HexColor("#f2f4f6"),
                           borderPadding=7)
    cell = ParagraphStyle("Cell", parent=body, fontSize=9.2, leading=12, spaceAfter=0)
    source = (ROOT / "report.md").read_text(encoding="utf-8")
    author_match = re.search(r"^\*\*Автор: (.+)\*\*$", source, re.MULTILINE)
    if author_match is None:
        raise ValueError("В report.md отсутствует строка с именем автора")
    author = author_match.group(1)
    lines = source.splitlines()
    story = []
    index = 0
    width = A4[0] - 44 * mm
    while index < len(lines):
        line = lines[index].strip()
        if not line:
            index += 1
            continue
        if line == "<!-- pagebreak -->":
            story.append(PageBreak())
        elif line.startswith("# "):
            story.append(Paragraph(inline(line[2:]), title))
        elif line.startswith("## "):
            story.append(Paragraph(inline(line[3:]), heading))
        elif line.startswith("```"):
            content = []
            index += 1
            while index < len(lines) and not lines[index].startswith("```"):
                content.append(lines[index])
                index += 1
            for row in content:
                if pdfmetrics.stringWidth(row, "Consolas", code.fontSize) > width - 14:
                    raise ValueError(f"Строка кода слишком длинная: {row}")
            story.append(Preformatted("\n".join(content), code))
        elif line.startswith("|"):
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                values = [v.strip() for v in lines[index].strip().strip("|").split("|")]
                if not all(re.fullmatch(r"[-: ]+", value) for value in values):
                    rows.append([Paragraph(inline(value), cell) for value in values])
                index += 1
            index -= 1
            widths = [width * 0.18, width * 0.19, width * 0.63]
            if "Группа проверок" in rows[0][0].text:
                widths = [width * 0.50, width * 0.19, width * 0.31]
            table = Table(rows, colWidths=widths, repeatRows=1, hAlign="LEFT")
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e7edf2")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f6f8fa")]),
                ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor("#8293a2")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]))
            story.extend([table, Spacer(1, 10)])
        else:
            paragraph = [line]
            while index + 1 < len(lines) and lines[index + 1].strip() and not lines[index + 1].startswith(("#", "|", "```", "<!--")):
                index += 1
                paragraph.append(lines[index].strip())
            story.append(Paragraph(inline(" ".join(paragraph)), body))
        index += 1

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Arial", 8)
        canvas.setFillColor(colors.HexColor("#64717c"))
        canvas.drawString(22 * mm, 14 * mm, f"{author} • Сетевой приёмник 3D-лидара")
        canvas.drawRightString(A4[0] - 22 * mm, 14 * mm, str(doc.page))
        canvas.restoreState()

    output = ROOT / "report.pdf"
    doc = SimpleDocTemplate(str(output), pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm,
                            topMargin=18 * mm, bottomMargin=22 * mm,
                            title="Разработка модуля приёма и декодирования сетевых данных для 3D-лидара на ESP32",
                            author=author)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    reader = PdfReader(output)
    texts = [page.extract_text() for page in reader.pages]
    combined = "\n".join(texts)
    headings = [line[3:] for line in lines if line.startswith("## ")]
    for name in headings:
        if name not in combined:
            raise AssertionError(f"В PDF отсутствует раздел {name}")
    if any(len(text.strip()) < 100 or "\ufffd" in text for text in texts):
        raise AssertionError("Пустая страница или ошибка извлечения текста")
    result = {"pages": len(reader.pages), "sections": len(headings),
              "text_extraction": "passed", "cyrillic": "passed",
              "characters_by_page": [len(t) for t in texts], "bytes": output.stat().st_size}
    (ROOT / "validation").mkdir(exist_ok=True)
    (ROOT / "validation/pdf_check.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
