"""Render the fictional demo corpus into real files of every supported format."""

from __future__ import annotations

import csv
import io

from app.demo import content as c


def _pdf_from_html(html: str, title: str) -> bytes:
    import pymupdf

    css = "body{font-family:sans-serif;font-size:10.5pt} h1{font-size:20pt} h2{font-size:14pt} td,th{padding:3px}"
    story = pymupdf.Story(html=html, user_css=css)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (54, 54, -54, -54)
    more = True
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    doc = pymupdf.open(stream=buf.getvalue(), filetype="pdf")
    doc.set_metadata(
        {"title": title, "author": "Northwind Robotics (fictional)", "creationDate": "D:20250115090000"}
    )
    return doc.tobytes(garbage=3, deflate=True)


def _docx(spec: dict) -> bytes:
    from docx import Document

    d = Document()
    d.core_properties.title = spec["title"]
    d.core_properties.author = "Northwind Robotics (fictional)"
    d.add_heading(spec["title"], level=0)
    for i, (heading, text) in enumerate(spec["sections"], start=1):
        d.add_heading(f"{i}. {heading}", level=1)
        d.add_paragraph(text)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _xlsx() -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Shipments 2024"
    for row in c.SALES_ROWS:
        ws.append(list(row))
    notes = wb.create_sheet("Notes")
    notes.append(["Note"])
    notes.append([c.DEMO_LABEL])
    notes.append(["Revenue figures are unaudited management estimates."])
    wb.properties.title = "Regional Shipments 2024"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _pptx() -> bytes:
    from pptx import Presentation

    prs = Presentation()
    for title, bullets, notes in c.ROADMAP_SLIDES:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = title
        body = slide.placeholders[1].text_frame
        body.text = bullets[0]
        for b in bullets[1:]:
            body.add_paragraph().text = b
        if notes:
            slide.notes_slide.notes_text_frame.text = notes
    prs.core_properties.title = "Product Roadmap 2025"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _csv() -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Robot serial", "Site", "Battery health (%)", "Charging mode", "Last service"])
    rows = [
        ("AT3-00012", "Rotterdam DC", 93, "opportunity", "2024-11-02"),
        ("AT3-00047", "Rotterdam DC", 88, "full-cycle", "2024-10-15"),
        ("AT3-00103", "Madrid Hub", 81, "full-cycle", "2024-09-30"),
        ("AT3-00118", "Madrid Hub", 91, "opportunity", "2024-12-01"),
        ("AT3-00240", "Helios St. Anna", 95, "opportunity", "2024-12-10"),
    ]
    w.writerows(rows)
    return buf.getvalue().encode()


def demo_files() -> list[tuple[str, bytes]]:
    """(file_name, bytes) for every demo document."""
    return [
        (
            "northwind-annual-report-2024.pdf",
            _pdf_from_html(c.ANNUAL_REPORT_HTML, "Northwind Robotics Annual Report 2024"),
        ),
        (
            "battery-degradation-study.pdf",
            _pdf_from_html(c.RESEARCH_PAPER_HTML, "Battery Degradation in Warehouse AMR Fleets"),
        ),
        ("fleetwise-user-guide.md", c.PRODUCT_DOCS_MD.encode()),
        ("fleetwise-api-reference.html", c.TECH_DOCS_HTML.encode()),
        ("remote-work-policy.docx", _docx(c.POLICY_DOC)),
        ("helios-msa-2024.docx", _docx(c.CONTRACT_V1)),
        ("helios-msa-2025-amended.docx", _docx(c.CONTRACT_V2)),
        ("leadership-meeting-2025-01-14.txt", c.MEETING_NOTES.encode()),
        ("regional-shipments-2024.xlsx", _xlsx()),
        ("product-roadmap-2025.pptx", _pptx()),
        ("battery-health-snapshot.csv", _csv()),
    ]


DEMO_EVAL_QUESTIONS = [
    {
        "question": "What was Northwind's revenue in 2024?",
        "expected_answer": "$84.2 million, up 38%.",
        "expected_files": ["northwind-annual-report-2024.pdf"],
        "expected_facts": ["84.2"],
        "category": "financial",
        "difficulty": "easy",
    },
    {
        "question": "Which supplier provided most lidar units and what share?",
        "expected_answer": "Lumora Sensors, 85% of lidar units in 2024.",
        "expected_files": ["northwind-annual-report-2024.pdf"],
        "expected_facts": ["Lumora", "85%"],
        "category": "risk",
        "difficulty": "medium",
    },
    {
        "question": "How much does opportunity charging reduce battery capacity fade?",
        "expected_answer": "By 38% relative to full-cycle charging (7.4% vs 11.9% per year).",
        "expected_files": ["battery-degradation-study.pdf"],
        "expected_facts": ["38%"],
        "category": "research",
        "difficulty": "medium",
    },
    {
        "question": "What is the API rate limit per key?",
        "expected_answer": "600 requests per minute, HTTP 429 when exceeded.",
        "expected_files": ["fleetwise-api-reference.html"],
        "expected_facts": ["600"],
        "category": "technical",
        "difficulty": "easy",
    },
    {
        "question": "How long do employees have to return equipment after leaving?",
        "expected_answer": "Within 10 business days.",
        "expected_files": ["remote-work-policy.docx"],
        "expected_facts": ["10 business days"],
        "category": "policy",
        "difficulty": "easy",
    },
    {
        "question": "What is the payment term in the amended Helios agreement?",
        "expected_answer": "Invoices payable within 30 days.",
        "expected_files": ["helios-msa-2025-amended.docx"],
        "expected_facts": ["30 days"],
        "category": "contract",
        "difficulty": "medium",
    },
    {
        "question": "What is the Premium plan price per robot per month in the user guide?",
        "expected_answer": "$229 per robot per month.",
        "expected_files": ["fleetwise-user-guide.md"],
        "expected_facts": ["229"],
        "category": "product",
        "difficulty": "easy",
    },
    {
        "question": "When will the Rotterdam assembly line start production and what is its budget?",
        "expected_answer": "June 2025, budget $4.2 million.",
        "expected_files": ["leadership-meeting-2025-01-14.txt"],
        "expected_facts": ["June 2025", "4.2"],
        "category": "operations",
        "difficulty": "medium",
    },
    {
        "question": "How many robots were shipped in Europe in 2024-Q4?",
        "expected_answer": "205 robots.",
        "expected_files": ["regional-shipments-2024.xlsx"],
        "expected_facts": ["205"],
        "category": "sales",
        "difficulty": "medium",
    },
    {
        "question": "What payload will Atlas-4 support?",
        "expected_answer": "800 kg, launching Q4 2025.",
        "expected_files": ["product-roadmap-2025.pptx"],
        "expected_facts": ["800 kg"],
        "category": "product",
        "difficulty": "easy",
    },
]
