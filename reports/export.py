"""Writes a report (the dict from reports.builder.build_report) to PDF and Excel."""
import io
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw charts without a screen
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
from matplotlib import font_manager
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

_THOUSANDS = FuncFormatter(lambda value, _: f"{value:,.0f}")     # 1,200,000 instead of 1.2e6
NAVY = colors.HexColor("#1f3a5f")
BLUE = "#2a78d6"

# DejaVu Sans ships with matplotlib and contains the rupee sign, unlike the built-in PDF fonts.
_FONT, _FONT_BOLD = "Helvetica", "Helvetica-Bold"
try:
    pdfmetrics.registerFont(TTFont("DejaVu", font_manager.findfont("DejaVu Sans")))
    pdfmetrics.registerFont(TTFont("DejaVu-Bold", font_manager.findfont("DejaVu Sans:bold")))
    _FONT, _FONT_BOLD = "DejaVu", "DejaVu-Bold"
except Exception:  # pragma: no cover - fall back to the built-in font
    pass


def money(value: float, currency: str) -> str:
    return f"{currency}{value:,.2f}"


def _change(pct: float | None) -> str:
    if pct is None:
        return "n/a"
    return f"{'+' if pct > 0 else ''}{pct:.1f}%"


def _value(kpi: dict, field: str, currency: str) -> str:
    return money(kpi[field], currency) if kpi["is_money"] else f"{kpi[field]:,}"


# --------------------------------------------------------------------------- charts
def _png(fig) -> io.BytesIO:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=160, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return buf


def _style(ax):
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", color="#dddddd", linewidth=0.6)
    ax.set_axisbelow(True)
    ax.tick_params(labelsize=8)


def _trend_chart(report: dict) -> io.BytesIO:
    labels = [p["period"] for p in report["trend"]]
    values = [p["revenue"] for p in report["trend"]]
    fig, ax = plt.subplots(figsize=(7.2, 2.6))
    if report["trend_granularity"] == "hour" or len(values) <= 2:
        ax.bar(labels, values, color=BLUE, width=0.7)
    else:
        ax.plot(labels, values, color=BLUE, linewidth=2)
        ax.fill_between(labels, values, color=BLUE, alpha=0.08)
    step = max(1, len(labels) // 10)
    ax.set_xticks(range(0, len(labels), step))
    ax.set_xticklabels(labels[::step], rotation=30, ha="right")
    ax.set_ylabel(f"Revenue ({report['currency']})", fontsize=8)
    ax.set_title(f"Revenue per {report['trend_granularity']}", fontsize=10, loc="left")
    ax.yaxis.set_major_formatter(_THOUSANDS)
    _style(ax)
    return _png(fig)


def _bar_chart(rows: list[dict], title: str, currency: str) -> io.BytesIO:
    rows = rows[:10][::-1]  # largest at the top
    fig, ax = plt.subplots(figsize=(3.5, 2.6))
    ax.barh([r["name"][:22] for r in rows], [r["revenue"] for r in rows], color=BLUE, height=0.65)
    ax.set_title(title, fontsize=10, loc="left")
    ax.set_xlabel(f"Revenue ({currency})", fontsize=8)
    ax.xaxis.set_major_formatter(_THOUSANDS)
    ax.tick_params(axis="x", labelrotation=30)
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="x", color="#dddddd", linewidth=0.6)
    ax.set_axisbelow(True)
    ax.tick_params(labelsize=8)
    return _png(fig)


# --------------------------------------------------------------------------- PDF
def _table(data: list[list], widths: list[float], align_right_from: int = 1) -> Table:
    table = Table(data, colWidths=[w * cm for w in widths], repeatRows=1)
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), _FONT),
        ("FONTNAME", (0, 0), (-1, 0), _FONT_BOLD),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f6fa")]),
        ("ALIGN", (align_right_from, 0), (-1, -1), "RIGHT"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return table


def write_pdf(report: dict, path: Path) -> Path:
    cur = report["currency"]
    base = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=base["Title"], fontName=_FONT_BOLD, fontSize=17, textColor=NAVY,
                        alignment=0, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=base["Heading2"], fontName=_FONT_BOLD, fontSize=11.5, textColor=NAVY,
                        spaceBefore=12, spaceAfter=5)
    body = ParagraphStyle("body", parent=base["Normal"], fontName=_FONT, fontSize=9, leading=12)
    small = ParagraphStyle("small", parent=body, fontSize=8, textColor=colors.HexColor("#666666"))

    story = [
        Paragraph(report["title"], h1),
        Paragraph(f"{report['store']} &nbsp;|&nbsp; Period: {report['start_date']} to {report['end_date']} "
                  f"&nbsp;|&nbsp; Compared with: {report['compare_start']} to {report['compare_end']}", small),
        Paragraph(f"Generated by RetailSense AI on {report['generated_at'].replace('T', ' ')}", small),
        Paragraph("1. Key figures", h2),
        _table(
            [["Measure", "This period", "Previous period", "Change"]]
            + [[k["label"], _value(k, "current", cur), _value(k, "previous", cur), _change(k["change_pct"])]
               for k in report["kpis"]],
            [5.5, 4, 4, 3],
        ),
    ]

    if not report["kpis"][1]["current"]:
        story.append(Spacer(1, 10))
        story.append(Paragraph("No orders were recorded in this period.", body))
    else:
        story += [Paragraph("2. Revenue trend", h2), Image(_trend_chart(report), width=17 * cm, height=6.1 * cm)]

        charts = []
        if report["categories"]:
            charts.append(Image(_bar_chart(report["categories"], "Revenue by category", cur),
                                width=8.3 * cm, height=6.2 * cm))
        if report["regions"]:
            charts.append(Image(_bar_chart(report["regions"], "Top regions", cur), width=8.3 * cm, height=6.2 * cm))
        if charts:
            story += [Paragraph("3. Categories and regions", h2), Table([charts])]

        story += [
            Paragraph("4. Top products", h2),
            _table(
                [["#", "Product", "Category", "Units", "Revenue"]]
                + [[i, p["name"][:42], p["category"], f"{p['units']:,}", money(p["revenue"], cur)]
                   for i, p in enumerate(report["top_products"], 1)],
                [1, 7.5, 3.5, 1.8, 3.2], align_right_from=3,
            ),
        ]

        c = report["customers"]
        story += [
            Paragraph("5. Customers", h2),
            Paragraph(f"{c['new']:,} new and {c['returning']:,} returning customers bought in this period.", body),
        ]
        if report["segments"]:
            story += [
                Spacer(1, 5),
                _table(
                    [["Customer segment", "Customers who bought", "Revenue"]]
                    + [[s["segment"], f"{s['customers']:,}", money(s["revenue"], cur)] for s in report["segments"]],
                    [7, 5, 5],
                ),
            ]

    if report["forecast"]:
        week = report["forecast"][0]["week_starting"]
        story += [
            Paragraph(f"6. Demand forecast for the week starting {week}", h2),
            _table(
                [["Category", "Forecast", "Likely range (95%)", "Model", "Test error (MAPE)"]]
                + [[f["category"], money(f["predicted"], cur),
                    f"{money(f['lower'], cur)} - {money(f['upper'], cur)}", f["model"],
                    f"{f['mape']:.1f}%" if f["mape"] is not None else "n/a"] for f in report["forecast"]],
                [3.4, 3, 5.2, 2.2, 3.2],
            ),
        ]

    path.parent.mkdir(parents=True, exist_ok=True)
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm,
                      topMargin=1.6 * cm, bottomMargin=1.6 * cm, title=report["title"],
                      author="RetailSense AI").build(story)
    return path


# --------------------------------------------------------------------------- Excel
def _sheet(wb: Workbook, title: str, header: list[str], rows: list[list], money_cols: tuple = (),
           currency: str = "") -> None:
    ws = wb.create_sheet(title)
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3A5F")
        cell.alignment = Alignment(horizontal="center")
    for row in rows:
        ws.append(row)
    for col in money_cols:
        for cell in ws[get_column_letter(col)][1:]:
            cell.number_format = f'"{currency}"#,##0.00'
    for i, name in enumerate(header, 1):
        longest = max([len(str(name))] + [len(str(r[i - 1])) for r in rows if r[i - 1] is not None])
        ws.column_dimensions[get_column_letter(i)].width = min(max(longest + 4, 12), 50)
    ws.freeze_panes = "A2"


def write_excel(report: dict, path: Path) -> Path:
    cur = report["currency"]
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws["A1"], ws["A1"].font = report["title"], Font(bold=True, size=14, color="1F3A5F")
    ws["A2"] = f"{report['store']} | {report['start_date']} to {report['end_date']}"
    ws["A3"] = f"Compared with {report['compare_start']} to {report['compare_end']} | generated {report['generated_at']}"
    ws.append([])
    ws.append(["Measure", "This period", "Previous period", "Change (%)"])
    for cell in ws[5]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3A5F")
    for k in report["kpis"]:
        ws.append([k["label"], k["current"], k["previous"], k["change_pct"]])
        if k["is_money"]:
            for col in ("B", "C"):
                ws[f"{col}{ws.max_row}"].number_format = f'"{cur}"#,##0.00'
    ws.append([])
    ws.append(["New customers", report["customers"]["new"]])
    ws.append(["Returning customers", report["customers"]["returning"]])
    for col, width in zip("ABCD", (26, 18, 18, 14)):
        ws.column_dimensions[col].width = width

    _sheet(wb, "Trend", [report["trend_granularity"].title(), "Revenue", "Orders"],
           [[p["period"], p["revenue"], p["orders"]] for p in report["trend"]], (2,), cur)
    _sheet(wb, "Top products", ["SKU", "Product", "Category", "Units", "Revenue"],
           [[p["sku"], p["name"], p["category"], p["units"], p["revenue"]] for p in report["top_products"]], (5,), cur)
    _sheet(wb, "Categories", ["Category", "Revenue", "Orders", "Share (%)"],
           [[c["name"], c["revenue"], c["orders"], c["share"]] for c in report["categories"]], (2,), cur)
    _sheet(wb, "Regions", ["Region", "Revenue", "Orders", "Share (%)"],
           [[r["name"], r["revenue"], r["orders"], r["share"]] for r in report["regions"]], (2,), cur)
    _sheet(wb, "Segments", ["Segment", "Customers who bought", "Revenue"],
           [[s["segment"], s["customers"], s["revenue"]] for s in report["segments"]], (3,), cur)
    _sheet(wb, "Forecast", ["Category", "Week starting", "Forecast", "Lower", "Upper", "Model", "MAPE (%)"],
           [[f["category"], f["week_starting"], f["predicted"], f["lower"], f["upper"], f["model"], f["mape"]]
            for f in report["forecast"]], (3, 4, 5), cur)

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
