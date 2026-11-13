"""
Reports subsystem (FR-REPORT-01..05). Generates downloadable PDF or CSV
performance reports summarising topic mastery and quiz history for a unit
or an entire semester.
"""
from xml.sax.saxutils import escape
import os
import uuid
import pandas as pd
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.units import cm

NAVY = colors.HexColor("#1A2947")
GOLD = colors.HexColor("#F5A623")


def _rows_for_units(units):
    rows = []
    for u in units:
        for t in u.topics:
            rows.append({
                "Unit": u.unit_name,
                "Topic": t.topic_name,
                "Mastery (%)": float(t.mastery_score or 0),
                "Quizzes Taken": len(t.quiz_sessions),
                "Last Studied": t.last_studied.strftime("%Y-%m-%d") if t.last_studied else "Never",
            })
    return rows


def generate_csv(units, output_folder, title="report") -> str:
    os.makedirs(output_folder, exist_ok=True)
    rows = _rows_for_units(units)
    df = pd.DataFrame(rows)
    filename = f"{title}_{uuid.uuid4().hex[:8]}.csv"
    path = os.path.join(output_folder, filename)
    df.to_csv(path, index=False)
    return path


def generate_pdf(units, output_folder, title="Performance Report", student_name="") -> str:
    os.makedirs(output_folder, exist_ok=True)
    filename = f"{title.replace(' ', '_')}_{uuid.uuid4().hex[:8]}.pdf"
    path = os.path.join(output_folder, filename)

    doc = SimpleDocTemplate(path, pagesize=A4, topMargin=2*cm, bottomMargin=2*cm)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("TitleNavy", parent=styles["Title"], textColor=NAVY)
    elements = [
        Paragraph("StudyPulse Adaptive Study Planner", title_style),
        Paragraph(escape(str(title)), styles["Heading2"]),
        Paragraph(f"Student: {escape(str(student_name))}", styles["Normal"]),
        Spacer(1, 0.5*cm),
    ]

    rows = _rows_for_units(units)
    data = [["Unit", "Topic", "Mastery (%)", "Quizzes Taken", "Last Studied"]]
    for r in rows:
        data.append([r["Unit"], r["Topic"], f'{r["Mastery (%)"]:.1f}', str(r["Quizzes Taken"]), r["Last Studied"]])

    if len(data) == 1:
        data.append(["-", "No data yet", "-", "-", "-"])

    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F4F6FA")]),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    elements.append(table)

    avg = sum(r["Mastery (%)"] for r in rows) / len(rows) if rows else 0
    elements.append(Spacer(1, 0.5*cm))
    elements.append(Paragraph(f"Overall average mastery: {avg:.1f}%", styles["Normal"]))

    doc.build(elements)
    return path
