"""Writes tests/fixtures/guide_nav_sample.pdf: a small made-up guide for the walkthrough tests.

    pip install reportlab && python scripts/make_guide_nav_sample.py tests/fixtures/guide_nav_sample.pdf

Page 1 has no navigation, the alert list breaks across pages 2 and 3, and one step wraps
onto a second line.
"""
import sys

from reportlab.lib.pagesizes import A5
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate

ss = getSampleStyleSheet()
H, P = ss["Heading2"], ss["BodyText"]


def footer(canvas, doc):
    canvas.drawString(40, 20, f"Example Console User Guide, page {doc.page}")


story = [
    Paragraph("Example Console User Guide", ss["Title"]),
    Paragraph("1.1 About this guide", H),
    Paragraph("This guide describes the Example Console, a made-up product used only in tests. It covers "
              "alert levels and user accounts.", P),
    PageBreak(),
    Paragraph("2.1 Alert level", H),
    Paragraph("To change the alert level:", P),
    Paragraph("1. Go to Admin Settings from the main menu.", P),
    Paragraph("2. Select Alerts.", P),
    PageBreak(),
    Paragraph("3. Open the Limits tab.", P),
    Paragraph("4. Edit Alert level, then click Save.", P),
    Paragraph("The new level applies to new events only.", P),
    Paragraph("2.2 Users", H),
    Paragraph("Path: Admin Settings > Users", P),
    Paragraph("1. Click Add user.", P),
    Paragraph("2. Enter the name and e-mail address of the new user, then click Save to create the account.", P),
    Paragraph("To remove a user:", P),
    Paragraph("1. Select the user in the Users list.", P),
    Paragraph("2. Click Remove user.", P),
]
SimpleDocTemplate(sys.argv[1], pagesize=A5, title="Example Console User Guide", invariant=1).build(
    story, onFirstPage=footer, onLaterPages=footer)
