from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing, Rect
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _qr_drawing(payload: str, size_mm: float = 34) -> Drawing:
    size = size_mm * mm
    widget = qr.QrCodeWidget(payload, barLevel="L")
    bounds = widget.getBounds()
    w = bounds[2] - bounds[0]
    h = bounds[3] - bounds[1]
    d = Drawing(size, size, transform=[size / w, 0, 0, size / h, 0, 0])
    d.add(Rect(0, 0, w, h, fillColor=colors.white, strokeColor=None))
    d.add(widget)
    return d


def build_prescription_pdf(rx, verify_url: str = "") -> BytesIO:
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=f"Prescription {rx.rx_code or f'#{rx.id}'}",
    )
    ss = getSampleStyleSheet()
    body = ParagraphStyle("RxBody", parent=ss["BodyText"], fontSize=9.5, leading=13)
    muted = ParagraphStyle("RxMuted", parent=ss["BodyText"], fontSize=8, leading=11, textColor=colors.HexColor("#475569"))
    title_style = ParagraphStyle("RxTitle", parent=ss["Heading1"], fontSize=16, leading=20, textColor=colors.white)
    sub_style = ParagraphStyle("RxSub", parent=ss["BodyText"], fontSize=9, leading=12, textColor=colors.HexColor("#ccfbf1"))
    e = lambda s: escape(str(s) if s is not None and s != "" else "-")

    d, p = rx.doctor, rx.patient
    rx_label = rx.rx_code or f"PR-{rx.id:04d}"
    status_upper = (rx.status or "active").upper()

    # Header banner table
    header_left = [
        Paragraph(e(d.clinic_name or "Prescribe Digital Clinic"), title_style),
        Paragraph(
            f"Dr. {e(d.name)} &middot; {e(d.specialization or 'General Physician')} &middot; Reg. No. {e(d.registration_no)}",
            sub_style,
        ),
    ]
    if d.clinic_address:
        header_left.append(Paragraph(e(d.clinic_address), sub_style))

    header_right = Paragraph(
        f"<b><font color='white' size=11>{e(rx_label)}</font></b><br/>"
        f"<font color='#ccfbf1' size=8>Version v{rx.version} &middot; {e(status_upper)}</font>",
        ParagraphStyle("HdrRight", parent=body, alignment=2),
    )

    banner = Table([[header_left, header_right]], colWidths=[132 * mm, 46 * mm])
    banner.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#0f766e")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 9),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
        ])
    )
    story = [banner, Spacer(1, 5 * mm)]

    # Patient & Metadata Grid
    info = Table(
        [
            ["Patient", e(p.name), "Issue Date", rx.created_at.strftime("%d %b %Y %H:%M")],
            ["Age / Gender", f"{p.age or '-'} yrs / {p.gender or '-'}", "Blood / Weight", f"{p.blood_group or '-'} / {p.weight_kg or '-'} kg"],
            ["Allergies", e(p.allergies or "None reported"), "Vitals", e(rx.vitals or "-")],
        ],
        colWidths=[26 * mm, 64 * mm, 26 * mm, 62 * mm],
    )
    info.setStyle(
        TableStyle([
            ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
            ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ])
    )
    story.extend([info, Spacer(1, 4 * mm)])

    # Status / Allergy Callouts
    if rx.status == "revoked":
        story.append(
            Paragraph(
                f"<font color='#991b1b'><b>REVOKED PRESCRIPTION:</b> {e(rx.revoke_reason or 'Cancelled by issuing physician.')}</font>",
                body,
            )
        )
        story.append(Spacer(1, 3 * mm))
    elif rx.status == "dispensed" and rx.dispensed_at:
        pharm = rx.dispensed_by.pharmacy_name or rx.dispensed_by.name if rx.dispensed_by else "Verified Pharmacy"
        story.append(
            Paragraph(
                f"<font color='#92400e'><b>DISPENSED:</b> Fulfilled by {e(pharm)} on {rx.dispensed_at.strftime('%d %b %Y %H:%M')}.</font>",
                body,
            )
        )
        story.append(Spacer(1, 3 * mm))

    story.append(Paragraph(f"<b>Diagnosis:</b> {e(rx.diagnosis)}", body))
    story.append(Spacer(1, 3 * mm))
    story.append(Paragraph("<b>Prescribed Medications</b>", ss["Heading3"]))

    rows = [["#", "Medicine", "Dosage", "Frequency", "Duration", "Timing"]]
    for i, it in enumerate(rx.items, 1):
        rows.append([
            str(i),
            Paragraph(e(it.medicine), body),
            Paragraph(e(it.dosage), body),
            Paragraph(e(it.frequency), body),
            Paragraph(e(it.duration), body),
            Paragraph(e(it.timing), body),
        ])
    med_table = Table(
        rows,
        colWidths=[8 * mm, 52 * mm, 30 * mm, 32 * mm, 24 * mm, 32 * mm],
        repeatRows=1,
    )
    med_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f766e")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f5f9")]),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ])
    )
    story.append(med_table)

    if rx.notes:
        story.extend([Spacer(1, 4 * mm), Paragraph(f"<b>Clinical Advice / Notes:</b> {e(rx.notes)}", body)])
    if rx.follow_up:
        story.extend([Spacer(1, 2.5 * mm), Paragraph(f"<b>Follow-up Date:</b> {rx.follow_up.strftime('%d %b %Y')}", body)])
    if rx.override_reason:
        story.extend([
            Spacer(1, 3 * mm),
            Paragraph(
                f"<font color='#92400e'><b>Safety Alert Clinical Override Attestation:</b> {e(rx.override_reason)}</font>",
                muted,
            ),
        ])

    story.append(Spacer(1, 8 * mm))

    # Signature + Signed QR Verification Footer Block
    qr_payload = verify_url or rx.qr_token or rx_label
    qr_draw = _qr_drawing(qr_payload, size_mm=34)

    sig_block = [
        Paragraph("___________________________", body),
        Paragraph(f"<b>Dr. {e(d.name)}</b>", body),
        Paragraph(f"Reg. No: {e(d.registration_no)} &middot; {e(d.specialization or '')}", muted),
        Spacer(1, 2 * mm),
        Paragraph(
            f"<b>Cryptographic Seal:</b> SHA-256 <font face='Courier'>{e((rx.content_hash or '')[:20])}...</font><br/>"
            f"<b>Verification Token:</b> <font face='Courier'>{e(rx.qr_token or '-')}</font>",
            muted,
        ),
    ]
    if verify_url:
        sig_block.append(
            Paragraph(
                f"<b>Verify Link:</b> <link href=\"{e(verify_url)}\" color=\"#0f766e\"><u>{e(verify_url)}</u></link>",
                muted,
            )
        )
    qr_caption = [
        qr_draw,
        Paragraph("Scan to verify authenticity", muted),
    ]

    footer_tbl = Table([[sig_block, qr_caption]], colWidths=[130 * mm, 48 * mm])
    footer_tbl.setStyle(
        TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#cbd5e1")),
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (1, 0), (1, 0), "CENTER"),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ])
    )
    story.append(footer_tbl)
    story.append(Spacer(1, 4 * mm))
    story.append(
        Paragraph(
            "Generated by Prescribe Clinical Platform &middot; Verify authenticity via QR code.",
            muted,
        )
    )

    doc.build(story)
    buf.seek(0)
    return buf
