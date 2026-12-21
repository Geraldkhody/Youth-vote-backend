"""Turns the neutral document structure from
app/services/documents.py (build_document_data) into an actual file --
one function per format. Each renderer only reads
{"generated_at", "categories", "sections", "notice"} and returns a
ready-to-send BytesIO; none of them touch the database, so a new
section added to the registry in documents.py needs no renderer
change, as long as it reuses the same {"type": "heading"/"table", ...}
element shapes.

"notice" is an optional document-level string (not tied to any one
section): when present, every renderer draws it as a clearly visible
amber-tinted box right under the title, before any section. It's used
by app/services/viewer_documents.py to warn that the figures shown are
a demonstration view, not the real votes/amount.

Visual design (same across all three formats): the app's palette --
primary green #14684A, deep green #0F4D36, tint #E3EDE0, tint border
#C9DAC5, highlight amber #E8A33A, dark text #1F2A24, muted grey #6B7770.
Rank is centered, names are left-aligned, every other column (votes,
percent, the summary's value column) is right-aligned -- decided purely
from the column's header text (ALIGN_BY_HEADER below), since the
section registry only ever uses this fixed set of headers.

Cell values coming out of documents.py are typed, not pre-formatted:
plain str, a plain int (a count, shown with thousands separators), a
plain float (a percent, shown with one decimal and a "%" sign), or an
Amount (a whole-pesewas money value, shown as "GHS 12,345.00" -- the
letters GHS, never the cedi symbol, which the built-in PDF/Word fonts
don't have). _display_text() below turns any of those into display
text; Excel instead writes the typed value itself with a matching
number format, so its own thousands/decimal separators apply.
"""

import re
from io import BytesIO
from xml.sax.saxutils import escape as _xml_escape

from app.services.documents import Amount

# Characters Excel forbids in a sheet name.
_INVALID_SHEET_CHARS = re.compile(r"[\\/?*\[\]:]")

# Column alignment is decided by header text, not position, since the
# section registry (app/services/documents.py) only ever emits this
# fixed set of headers.
ALIGN_BY_HEADER = {
    "Rank": "CENTER",
    "Code": "LEFT",
    "Name": "LEFT",
    "Votes": "RIGHT",
    "Percent": "RIGHT",
    "Metric": "LEFT",
    "Value": "RIGHT",
}


def _align_for(header):
    return ALIGN_BY_HEADER.get(header, "LEFT")


def _format_int(value):
    return f"{value:,}"


def _format_amount(pesewas):
    whole, remainder = divmod(pesewas, 100)
    return f"GHS {whole:,}.{remainder:02d}"


def _format_percent(value):
    return f"{value:.1f}%"


def _display_text(value):
    """Turn a raw neutral-structure cell value into PDF/Word display
    text. Excel cells are written separately (see render_xlsx) as real
    typed values with a number format, not as this text."""
    if isinstance(value, Amount):
        return _format_amount(value.pesewas)
    if isinstance(value, bool):  # bool is an int subclass -- check first
        return str(value)
    if isinstance(value, int):
        return _format_int(value)
    if isinstance(value, float):
        return _format_percent(value)
    if value is None:
        return ""
    return str(value)


def _categories_text(document):
    return ", ".join(category.name for category in document["categories"])


def render_pdf(document):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfgen import canvas as pdfcanvas
    from reportlab.platypus import (
        Flowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
    )

    PRIMARY_GREEN = colors.HexColor("#14684A")
    DEEP_GREEN = colors.HexColor("#0F4D36")
    TINT = colors.HexColor("#E3EDE0")
    TINT_BORDER = colors.HexColor("#C9DAC5")
    HIGHLIGHT_AMBER = colors.HexColor("#E8A33A")
    DARK_TEXT = colors.HexColor("#1F2A24")
    MUTED_GREY = colors.HexColor("#6B7770")
    ZEBRA = colors.HexColor("#F4F8F2")
    BAND_SUBTITLE = colors.HexColor("#DCEBD9")
    AMBER_TINT = colors.HexColor("#FCEEDD")

    margin = 18 * mm
    page_width, page_height = A4
    content_width = page_width - 2 * margin

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        topMargin=margin, bottomMargin=margin, leftMargin=margin, rightMargin=margin,
    )

    align_map = {"LEFT": TA_LEFT, "CENTER": TA_CENTER, "RIGHT": TA_RIGHT}

    def _cell_paragraph(text, align, bold=False, color=None):
        style = ParagraphStyle(
            "cell", fontName="Helvetica-Bold" if bold else "Helvetica", fontSize=9,
            textColor=color if color is not None else DARK_TEXT, alignment=align_map[align], leading=11,
        )
        return Paragraph(text, style)

    class _HeaderBand(Flowable):
        """Deep-green band at the top of the first page: the report
        title in white, with the generated time and categories as a
        smaller, wrapped line underneath."""

        def __init__(self, title, subtitle):
            Flowable.__init__(self)
            self.title = title
            self.subtitle = subtitle

        def wrap(self, avail_width, avail_height):
            self.width = avail_width
            self._lines = simpleSplit(self.subtitle, "Helvetica", 9, avail_width - 28)
            self.height = 20 + 20 + len(self._lines) * 12 + 8
            return self.width, self.height

        def draw(self):
            c = self.canv
            c.saveState()
            c.setFillColor(DEEP_GREEN)
            c.rect(0, 0, self.width, self.height, fill=1, stroke=0)
            c.setFillColor(colors.white)
            c.setFont("Helvetica-Bold", 18)
            c.drawString(14, self.height - 22, self.title)
            c.setFont("Helvetica", 9)
            c.setFillColor(BAND_SUBTITLE)
            y = self.height - 22 - 16
            for line in self._lines:
                c.drawString(14, y, line)
                y -= 12
            c.restoreState()

    class _CategoryHeading(Flowable):
        """A category heading with a short thick green rule to its left."""

        def __init__(self, text):
            Flowable.__init__(self)
            self.text = text
            self.height = 20

        def wrap(self, avail_width, avail_height):
            self.width = avail_width
            return self.width, self.height

        def draw(self):
            c = self.canv
            c.saveState()
            c.setFillColor(PRIMARY_GREEN)
            c.rect(0, 3, 3.5, self.height - 6, fill=1, stroke=0)
            c.setFillColor(DARK_TEXT)
            c.setFont("Helvetica-Bold", 12.5)
            c.drawString(10, self.height * 0.28, self.text)
            c.restoreState()

    class _PercentCell(Flowable):
        """A Percent-column cell: a thin horizontal green bar whose
        length is the percent value, with the "37.5%" text to its right."""

        def __init__(self, percent_value, bold=False):
            Flowable.__init__(self)
            self.percent_value = percent_value
            self.bold = bold
            self.height = 14

        def wrap(self, avail_width, avail_height):
            self.width = avail_width
            return self.width, self.height

        def draw(self):
            c = self.canv
            c.saveState()
            font_name = "Helvetica-Bold" if self.bold else "Helvetica"
            font_size = 8.5
            text = _format_percent(self.percent_value)
            text_width = c.stringWidth(text, font_name, font_size)
            bar_max_width = max(self.width - text_width - 8, 4)
            bar_width = bar_max_width * max(min(self.percent_value, 100), 0) / 100
            bar_height = 4
            bar_y = (self.height - bar_height) / 2
            c.setFillColor(TINT_BORDER)
            c.rect(0, bar_y, bar_max_width, bar_height, fill=1, stroke=0)
            c.setFillColor(PRIMARY_GREEN)
            c.rect(0, bar_y, bar_width, bar_height, fill=1, stroke=0)
            c.setFillColor(DARK_TEXT)
            c.setFont(font_name, font_size)
            c.drawString(bar_max_width + 6, self.height / 2 - 3, text)
            c.restoreState()

    class _MarkedNameCell(Flowable):
        """A rank-1 Name cell: a small amber dot marker followed by the
        bold name. A drawn dot, not a bullet glyph, since poppler-based
        PDF viewers (used to render the preview PNGs) have no font
        mapping for the Unicode bullet character reportlab would pick."""

        def __init__(self, text):
            Flowable.__init__(self)
            self.text = text
            self.height = 16

        def wrap(self, avail_width, avail_height):
            self.width = avail_width
            return self.width, self.height

        def draw(self):
            c = self.canv
            c.saveState()
            c.setFillColor(HIGHLIGHT_AMBER)
            c.circle(5, self.height / 2, 3, fill=1, stroke=0)
            c.setFillColor(DARK_TEXT)
            c.setFont("Helvetica-Bold", 9)
            c.drawString(14, self.height / 2 - 3, self.text)
            c.restoreState()

    class _NoticeBox(Flowable):
        """Document-level warning box (see module docstring's "notice"
        note): amber tint background and border, wrapped bold text."""

        def __init__(self, text):
            Flowable.__init__(self)
            self.text = text

        def wrap(self, avail_width, avail_height):
            self.width = avail_width
            self._lines = simpleSplit(self.text, "Helvetica-Bold", 9.5, avail_width - 24)
            self.height = len(self._lines) * 13 + 16
            return self.width, self.height

        def draw(self):
            c = self.canv
            c.saveState()
            c.setFillColor(AMBER_TINT)
            c.setStrokeColor(HIGHLIGHT_AMBER)
            c.setLineWidth(1)
            c.roundRect(1, 1, self.width - 2, self.height - 2, 6, fill=1, stroke=1)
            c.setFillColor(DARK_TEXT)
            c.setFont("Helvetica-Bold", 9.5)
            y = self.height - 14
            for line in self._lines:
                c.drawString(12, y, line)
                y -= 13
            c.restoreState()

    class _StatBox(Flowable):
        """One summary stat box: tint background and border, rounded
        corners, a large number with a small label underneath."""

        def __init__(self, value_text, label_text, height):
            Flowable.__init__(self)
            self.value_text = value_text
            self.label_text = label_text
            self.height = height

        def wrap(self, avail_width, avail_height):
            self.width = avail_width
            return self.width, self.height

        def draw(self):
            c = self.canv
            c.saveState()
            c.setFillColor(TINT)
            c.setStrokeColor(TINT_BORDER)
            c.setLineWidth(1)
            c.roundRect(1, 1, self.width - 2, self.height - 2, 6, fill=1, stroke=1)
            c.setFillColor(DARK_TEXT)
            c.setFont("Helvetica-Bold", 18)
            c.drawCentredString(self.width / 2, self.height * 0.52, self.value_text)
            c.setFont("Helvetica", 8)
            c.setFillColor(MUTED_GREY)
            c.drawCentredString(self.width / 2, self.height * 0.20, self.label_text)
            c.restoreState()

    # Column widths, as a fraction of the content width, for the tallies
    # tables -- "Name" takes whatever fraction is left over.
    COLUMN_FRACTIONS = {"Rank": 0.08, "Code": 0.12, "Votes": 0.15, "Percent": 0.25}

    def _column_widths(headers):
        fixed_total = sum(COLUMN_FRACTIONS.get(header, 0.0) for header in headers if header != "Name")
        name_fraction = max(1.0 - fixed_total, 0.25)
        widths = []
        for header in headers:
            fraction = name_fraction if header == "Name" else COLUMN_FRACTIONS.get(header, 0.15)
            widths.append(content_width * fraction)
        return widths

    def _build_table_flowable(element):
        headers = element["headers"]
        data_rows = element["rows"]
        total_row = element.get("total_row")
        all_rows = [headers] + data_rows + ([total_row] if total_row else [])
        col_widths = _column_widths(headers)
        rank_index = headers.index("Rank") if "Rank" in headers else None

        table_cells = []
        for row_index, row in enumerate(all_rows):
            is_header = row_index == 0
            is_total = total_row is not None and row_index == len(all_rows) - 1
            is_rank_one = (
                not is_header and not is_total
                and rank_index is not None and row[rank_index] == 1
            )
            cell_row = []
            for col_index, header in enumerate(headers):
                value = row[col_index]
                align = _align_for(header)
                if is_header:
                    cell_row.append(_cell_paragraph(header, align, bold=True, color=colors.white))
                    continue
                if header == "Percent" and isinstance(value, float):
                    cell_row.append(_PercentCell(value, bold=is_rank_one))
                    continue
                if header == "Name" and is_rank_one:
                    cell_row.append(_MarkedNameCell(_display_text(value)))
                    continue
                text = _xml_escape(_display_text(value))
                cell_row.append(_cell_paragraph(text, align, bold=is_rank_one or is_total))
            table_cells.append(cell_row)

        table = Table(table_cells, colWidths=col_widths, repeatRows=1)
        style_commands = [
            ("BACKGROUND", (0, 0), (-1, 0), DEEP_GREEN),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.6, TINT_BORDER),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]
        for data_row_index in range(len(data_rows)):
            if data_row_index % 2 == 1:
                table_row = data_row_index + 1
                style_commands.append(("BACKGROUND", (0, table_row), (-1, table_row), ZEBRA))
        if total_row is not None:
            last_row = len(all_rows) - 1
            style_commands.append(("BACKGROUND", (0, last_row), (-1, last_row), TINT))
            style_commands.append(("LINEABOVE", (0, last_row), (-1, last_row), 1.2, PRIMARY_GREEN))
        table.setStyle(TableStyle(style_commands))
        return table

    heading_style = ParagraphStyle(
        "SectionHeading", fontName="Helvetica-Bold", fontSize=13, textColor=DEEP_GREEN, spaceAfter=6,
    )

    subtitle = f"Categories: {_categories_text(document)}"
    flowables = [_HeaderBand("Youth Awards Report", subtitle), Spacer(1, 16)]

    notice_text = document.get("notice")
    if notice_text:
        flowables.append(_NoticeBox(_xml_escape(notice_text)))
        flowables.append(Spacer(1, 14))

    for section in document["sections"]:
        flowables.append(Paragraph(section["title"], heading_style))

        if section["key"] == "summary":
            stats = section["elements"][0]["rows"]  # [[label, value], ...]
            box_height = 2.3 * mm * 10  # ~2.3 cm
            box_width = content_width / len(stats)
            boxes = [
                _StatBox(_xml_escape(_display_text(value)), _xml_escape(label), box_height)
                for label, value in stats
            ]
            boxes_row = Table([boxes], colWidths=[box_width] * len(boxes))
            boxes_row.setStyle(TableStyle([
                ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]))
            flowables.append(boxes_row)
            flowables.append(Spacer(1, 14))
            continue

        elements = section["elements"]
        index = 0
        while index < len(elements):
            element = elements[index]
            if element["type"] == "heading":
                heading_flowable = _CategoryHeading(element["text"])
                next_element = elements[index + 1] if index + 1 < len(elements) else None
                if next_element and next_element["type"] == "table":
                    table_flowable = _build_table_flowable(next_element)
                    flowables.append(KeepTogether([heading_flowable, Spacer(1, 4), table_flowable]))
                    index += 2
                else:
                    flowables.append(heading_flowable)
                    index += 1
            elif element["type"] == "table":
                flowables.append(_build_table_flowable(element))
                index += 1
            else:
                index += 1
            flowables.append(Spacer(1, 12))
        flowables.append(Spacer(1, 4))

    # "Page X of Y" needs the total page count, which isn't known until
    # the whole document has been laid out -- this is the standard
    # reportlab two-pass recipe: buffer every page, then draw the footer
    # on each one once the final count is known, right before saving.
    class _NumberedCanvas(pdfcanvas.Canvas):
        def __init__(self, *args, **kwargs):
            pdfcanvas.Canvas.__init__(self, *args, **kwargs)
            self._saved_page_states = []

        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self._draw_footer(total_pages)
                pdfcanvas.Canvas.showPage(self)
            pdfcanvas.Canvas.save(self)

        def _draw_footer(self, total_pages):
            self.saveState()
            self.setFont("Helvetica", 8)
            self.setFillColor(MUTED_GREY)
            self.drawRightString(page_width - margin, margin * 0.45, f"Page {self.getPageNumber()} of {total_pages}")
            self.restoreState()

    doc.build(flowables, canvasmaker=_NumberedCanvas)
    buffer.seek(0)
    return buffer


def render_docx(document):
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    DEEP_GREEN = RGBColor(0x0F, 0x4D, 0x36)
    PRIMARY_GREEN = RGBColor(0x14, 0x68, 0x4A)
    MUTED_GREY = RGBColor(0x6B, 0x77, 0x70)
    DARK_TEXT = RGBColor(0x1F, 0x2A, 0x24)
    WHITE = RGBColor(0xFF, 0xFF, 0xFF)
    DEEP_GREEN_FILL = "0F4D36"
    ZEBRA_FILL = "F4F8F2"
    TINT_FILL = "E3EDE0"
    AMBER_TINT_FILL = "FCEEDD"

    align_map = {
        "LEFT": WD_ALIGN_PARAGRAPH.LEFT, "CENTER": WD_ALIGN_PARAGRAPH.CENTER, "RIGHT": WD_ALIGN_PARAGRAPH.RIGHT,
    }

    def _shade_cell(cell, hex_color):
        shading = OxmlElement("w:shd")
        shading.set(qn("w:val"), "clear")
        shading.set(qn("w:color"), "auto")
        shading.set(qn("w:fill"), hex_color)
        cell._tc.get_or_add_tcPr().append(shading)

    def _border_cell(cell, hex_color):
        borders = OxmlElement("w:tcBorders")
        for side in ("top", "left", "bottom", "right"):
            edge = OxmlElement(f"w:{side}")
            edge.set(qn("w:val"), "single")
            edge.set(qn("w:sz"), "8")
            edge.set(qn("w:color"), hex_color)
            borders.append(edge)
        cell._tc.get_or_add_tcPr().append(borders)

    def _repeat_header_row(row):
        header_marker = OxmlElement("w:tblHeader")
        header_marker.set(qn("w:val"), "true")
        row._tr.get_or_add_trPr().append(header_marker)

    def _set_cell_text(cell, text, align=WD_ALIGN_PARAGRAPH.LEFT, bold=False, color=None, size=None):
        cell.text = ""
        paragraph = cell.paragraphs[0]
        paragraph.alignment = align
        run = paragraph.add_run(text)
        run.bold = bold
        if color is not None:
            run.font.color.rgb = color
        if size is not None:
            run.font.size = size

    def _add_field_run(paragraph, field_code, size=None, color=None):
        run = paragraph.add_run()
        if size is not None:
            run.font.size = size
        if color is not None:
            run.font.color.rgb = color
        field_begin = OxmlElement("w:fldChar")
        field_begin.set(qn("w:fldCharType"), "begin")
        instruction = OxmlElement("w:instrText")
        instruction.set(qn("xml:space"), "preserve")
        instruction.text = field_code
        field_end = OxmlElement("w:fldChar")
        field_end.set(qn("w:fldCharType"), "end")
        run._r.append(field_begin)
        run._r.append(instruction)
        run._r.append(field_end)

    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)  # A4
    section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = Cm(2)

    title_paragraph = doc.add_paragraph()
    title_run = title_paragraph.add_run("Youth Awards Report")
    title_run.bold = True
    title_run.font.size = Pt(22)
    title_run.font.color.rgb = DEEP_GREEN

    meta_paragraph = doc.add_paragraph()
    meta_run = meta_paragraph.add_run(f"Categories: {_categories_text(document)}")
    meta_run.font.size = Pt(9.5)
    meta_run.font.color.rgb = MUTED_GREY

    notice_text = document.get("notice")
    if notice_text:
        notice_table = doc.add_table(rows=1, cols=1)
        notice_cell = notice_table.cell(0, 0)
        _set_cell_text(notice_cell, notice_text, bold=True, color=DARK_TEXT, size=Pt(10.5))
        _shade_cell(notice_cell, AMBER_TINT_FILL)
        _border_cell(notice_cell, "E8A33A")
        doc.add_paragraph()

    for section_data in document["sections"]:
        section_heading = doc.add_heading(section_data["title"], level=2)
        for run in section_heading.runs:
            run.font.color.rgb = DEEP_GREEN

        if section_data["key"] == "summary":
            stats = section_data["elements"][0]["rows"]  # [[label, value], ...]
            stat_table = doc.add_table(rows=2, cols=len(stats))
            stat_table.alignment = WD_TABLE_ALIGNMENT.CENTER
            for col_index, (label, value) in enumerate(stats):
                value_cell = stat_table.cell(0, col_index)
                label_cell = stat_table.cell(1, col_index)
                _set_cell_text(value_cell, _display_text(value), align=WD_ALIGN_PARAGRAPH.CENTER,
                                bold=True, color=DEEP_GREEN, size=Pt(20))
                _set_cell_text(label_cell, label, align=WD_ALIGN_PARAGRAPH.CENTER,
                                color=MUTED_GREY, size=Pt(9))
                _shade_cell(value_cell, TINT_FILL)
                _shade_cell(label_cell, TINT_FILL)
            continue

        for element in section_data["elements"]:
            if element["type"] == "heading":
                category_heading = doc.add_heading(element["text"], level=3)
                for run in category_heading.runs:
                    run.font.color.rgb = PRIMARY_GREEN
            elif element["type"] == "table":
                headers = element["headers"]
                rows = element["rows"]
                total_row = element.get("total_row")
                all_rows = [headers] + rows + ([total_row] if total_row else [])

                table = doc.add_table(rows=len(all_rows), cols=len(headers))
                table.style = "Table Grid"
                _repeat_header_row(table.rows[0])

                for row_index, row_values in enumerate(all_rows):
                    is_header = row_index == 0
                    is_total = total_row is not None and row_index == len(all_rows) - 1
                    for col_index, header in enumerate(headers):
                        value = row_values[col_index]
                        align = align_map[_align_for(header)]
                        cell = table.cell(row_index, col_index)
                        if is_header:
                            _set_cell_text(cell, header, align=align, bold=True, color=WHITE)
                            _shade_cell(cell, DEEP_GREEN_FILL)
                            continue
                        text = _display_text(value)
                        if is_total:
                            _set_cell_text(cell, text, align=align, bold=True, color=DEEP_GREEN)
                            _shade_cell(cell, TINT_FILL)
                        else:
                            _set_cell_text(cell, text, align=align, color=DARK_TEXT)
                            data_row_index = row_index - 1
                            if data_row_index % 2 == 1:
                                _shade_cell(cell, ZEBRA_FILL)

    footer_paragraph = doc.sections[0].footer.paragraphs[0]
    footer_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer_paragraph.add_run("").font.size = Pt(8)
    _add_field_run(footer_paragraph, "PAGE", size=Pt(8), color=MUTED_GREY)
    middle_run = footer_paragraph.add_run(" of ")
    middle_run.font.size = Pt(8)
    middle_run.font.color.rgb = MUTED_GREY
    _add_field_run(footer_paragraph, "NUMPAGES", size=Pt(8), color=MUTED_GREY)

    buffer = BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer


def render_xlsx(document):
    from decimal import Decimal

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.properties import PageSetupProperties

    DEEP_GREEN_HEX = "0F4D36"
    PRIMARY_GREEN_HEX = "14684A"
    TINT_HEX = "E3EDE0"
    ZEBRA_HEX = "F4F8F2"
    BORDER_HEX = "C9DAC5"
    MUTED_GREY_HEX = "6B7770"
    DARK_TEXT_HEX = "1F2A24"
    AMBER_HEX = "E8A33A"
    AMBER_TINT_HEX = "FCEEDD"

    header_fill = PatternFill("solid", fgColor=DEEP_GREEN_HEX)
    zebra_fill = PatternFill("solid", fgColor=ZEBRA_HEX)
    total_fill = PatternFill("solid", fgColor=TINT_HEX)
    header_font = Font(bold=True, color="FFFFFF")
    title_font = Font(bold=True, size=16, color=DEEP_GREEN_HEX)
    meta_font = Font(size=9, color=MUTED_GREY_HEX)
    category_font = Font(bold=True, size=12, color=PRIMARY_GREEN_HEX)
    total_font = Font(bold=True, color=DEEP_GREEN_HEX)
    notice_font = Font(bold=True, color=DARK_TEXT_HEX)

    notice_fill = PatternFill("solid", fgColor=AMBER_TINT_HEX)
    amber_side = Side(style="thin", color=AMBER_HEX)
    notice_border = Border(left=amber_side, right=amber_side, top=amber_side, bottom=amber_side)

    thin_side = Side(style="thin", color=BORDER_HEX)
    thin_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    total_top_side = Side(style="medium", color=PRIMARY_GREEN_HEX)
    total_border = Border(left=thin_side, right=thin_side, top=total_top_side, bottom=thin_side)

    alignment_by_key = {
        "LEFT": Alignment(horizontal="left", vertical="center"),
        "CENTER": Alignment(horizontal="center", vertical="center"),
        "RIGHT": Alignment(horizontal="right", vertical="center"),
    }

    def _cell_value_and_format(value):
        """Raw neutral-structure value -> (value to store, number format).
        Written as a real typed value (not pre-formatted text) so Excel's
        own thousands/decimal separators apply."""
        if isinstance(value, Amount):
            return Decimal(value.pesewas) / Decimal(100), '"GHS" #,##0.00'
        if isinstance(value, bool):
            return value, "General"
        if isinstance(value, int):
            return value, "#,##0"
        if isinstance(value, float):
            return value, '0.0"%"'
        if value == "":
            return None, "General"
        return value, "General"

    wb = Workbook()
    wb.remove(wb.active)  # the default blank sheet -- we create our own below

    categories_line = f"Categories: {_categories_text(document)}"
    used_sheet_names_lower = set()

    def _unique_sheet_name(name):
        # Excel sheet names: capped at 31 characters, unique within the
        # workbook (case-insensitively), and must not contain any of
        # \ / ? * [ ] : or start/end with an apostrophe. A category name
        # is free text (e.g. "Knights / Ladies") so it can contain any
        # of these -- replace them rather than let openpyxl raise.
        safe = _INVALID_SHEET_CHARS.sub(" ", name or "")
        safe = " ".join(safe.split())  # collapse repeated/leading/trailing spaces
        safe = safe.strip("'")
        safe = safe[:31].strip() or "Sheet"

        candidate = safe
        counter = 2
        while candidate.lower() in used_sheet_names_lower:
            suffix = f" {counter}"
            candidate = safe[: 31 - len(suffix)] + suffix
            counter += 1
        used_sheet_names_lower.add(candidate.lower())
        return candidate

    def _write_table(sheet, start_row, headers, rows, total_row):
        for col_index, header in enumerate(headers, start=1):
            cell = sheet.cell(row=start_row, column=col_index, value=header)
            cell.font = header_font
            cell.fill = header_fill
            cell.border = thin_border
            cell.alignment = alignment_by_key[_align_for(header)]

        for row_offset, row_values in enumerate(rows, start=1):
            excel_row = start_row + row_offset
            for col_index, header in enumerate(headers, start=1):
                excel_value, number_format = _cell_value_and_format(row_values[col_index - 1])
                cell = sheet.cell(row=excel_row, column=col_index, value=excel_value)
                cell.number_format = number_format
                cell.alignment = alignment_by_key[_align_for(header)]
                cell.border = thin_border
                if row_offset % 2 == 0:
                    cell.fill = zebra_fill

        last_data_row = start_row + len(rows)
        last_row = last_data_row
        if total_row:
            last_row = last_data_row + 1
            for col_index, header in enumerate(headers, start=1):
                excel_value, number_format = _cell_value_and_format(total_row[col_index - 1])
                cell = sheet.cell(row=last_row, column=col_index, value=excel_value)
                cell.number_format = number_format
                cell.alignment = alignment_by_key[_align_for(header)]
                cell.font = total_font
                cell.fill = total_fill
                cell.border = total_border

        sheet.freeze_panes = f"A{start_row + 1}"
        return last_row

    def _write_sheet(title, elements, notice_text=None):
        sheet = wb.create_sheet(_unique_sheet_name(title))
        sheet.sheet_properties.tabColor = PRIMARY_GREEN_HEX

        sheet.cell(row=1, column=1, value=title).font = title_font
        sheet.cell(row=2, column=1, value=categories_line).font = meta_font
        row_cursor = 4
        max_col = 1

        if notice_text:
            notice_cell = sheet.cell(row=row_cursor, column=1, value=notice_text)
            notice_cell.font = notice_font
            notice_cell.fill = notice_fill
            notice_cell.border = notice_border
            notice_cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            row_cursor += 2

        for element in elements:
            if element["type"] == "heading":
                sheet.cell(row=row_cursor, column=1, value=element["text"]).font = category_font
                row_cursor += 1
            elif element["type"] == "table":
                headers = element["headers"]
                last_row = _write_table(sheet, row_cursor, headers, element["rows"], element.get("total_row"))
                row_cursor = last_row + 2
                max_col = max(max_col, len(headers))

        for col_index in range(1, max_col + 1):
            column_letter = get_column_letter(col_index)
            longest = max(
                (
                    len(str(cell.value)) for row in sheet.iter_rows()
                    for cell in row if cell.column_letter == column_letter and cell.value is not None
                ),
                default=10,
            )
            sheet.column_dimensions[column_letter].width = min(max(longest + 2, 10), 40)

        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
        sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)

    notice_text = document.get("notice")

    for section in document["sections"]:
        if section["key"] == "tallies":
            # Elements alternate [heading, table] per category (see
            # _build_tallies_section) -- one sheet per category.
            elements = section["elements"]
            for i in range(0, len(elements), 2):
                heading_element, table_element = elements[i], elements[i + 1]
                _write_sheet(heading_element["text"], [table_element], notice_text=notice_text)
        else:
            _write_sheet(section["title"], section["elements"], notice_text=notice_text)

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer
