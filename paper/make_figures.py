"""Figures for the IEEE paper that do not come from the experiments.

    python paper/make_figures.py [path/to/dashboard_screenshot.png]

fig_architecture.png  - system architecture (Fig. 1)
fig_dashboard.png     - cropped Overview page of the dashboard (Fig. 2), if a screenshot is given
"""
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

HERE = Path(__file__).resolve().parent
plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"]})
INK, EDGE, TINT, ACCENT = "#111111", "#444444", "#eef3fb", "#2a78d6"


def box(ax, x, y, w, h, title, sub="", fill="white", edge=EDGE, lw=0.8, size=7):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=1.6",
                                fc=fill, ec=edge, lw=lw))
    if sub:
        ax.text(x + w / 2, y + h * 0.64, title, ha="center", va="center", fontsize=size, weight="bold", color=INK)
        ax.text(x + w / 2, y + h * 0.30, sub, ha="center", va="center", fontsize=size - 1, color=INK, linespacing=1.1)
    else:
        ax.text(x + w / 2, y + h / 2, title, ha="center", va="center", fontsize=size, weight="bold", color=INK,
                linespacing=1.1)


def arrow(ax, start, end, dashed=False, label="", label_xy=None, size=6):
    ax.add_patch(FancyArrowPatch(start, end, arrowstyle="-|>", mutation_scale=7, lw=0.8, color=EDGE,
                                 linestyle=(0, (3, 2)) if dashed else "-", shrinkA=0, shrinkB=0))
    if label:
        ax.text(*label_xy, label, ha="center", va="center", fontsize=size, color=INK, style="italic")


def architecture() -> None:
    fig, ax = plt.subplots(figsize=(3.5, 3.55))
    ax.set_xlim(0, 100), ax.set_ylim(0, 102), ax.axis("off")

    # Row 1: store -> ingestion
    box(ax, 1, 82, 34, 17, "WooCommerce", "store (orders,\nproducts, customers)")
    box(ax, 63, 82, 36, 17, "Webhook receiver", "HMAC check + ETL\n(FastAPI)")
    arrow(ax, (35, 94), (63, 94), label="order webhook", label_xy=(49, 97.2))
    arrow(ax, (35, 86), (63, 86), dashed=True, label="REST re-sync", label_xy=(49, 83.0))

    # Row 2: database
    box(ax, 63, 62, 36, 13, "PostgreSQL", "normalised schema")
    arrow(ax, (81, 82), (81, 75))

    # Row 3: analytics / ML layer
    ax.add_patch(FancyBboxPatch((1, 22), 98, 33, boxstyle="round,pad=0,rounding_size=1.6",
                                fc=TINT, ec=ACCENT, lw=0.8, linestyle=(0, (3, 2))))
    ax.text(3, 51.6, "Analytics and ML layer (scheduled by APScheduler)", fontsize=6.5, weight="bold", color=INK,
            va="center")
    labels = [("Sales", "KPIs, trends,\nrankings"), ("Segments", "RFM + K-Means\n(hourly)"),
              ("Forecasts", "ARIMA / Prophet\n(nightly)"), ("Reports", "day, week, month\nPDF + Excel")]
    for i, (title, sub) in enumerate(labels):
        box(ax, 3 + i * 24, 25, 22, 22, title, sub, size=6.5)
    arrow(ax, (81, 62), (81, 55))

    # Row 4: API -> dashboard -> admin
    box(ax, 63, 3, 36, 14, "REST API", "JWT login, bcrypt")
    box(ax, 1, 3, 40, 14, "Dashboard", "Streamlit, refresh 10 s")
    arrow(ax, (81, 22), (81, 17))
    arrow(ax, (63, 10), (41, 10), label="JSON / files", label_xy=(52, 13.2))

    fig.tight_layout(pad=0.1)
    fig.savefig(HERE / "fig_architecture.png", dpi=300)
    plt.close(fig)


def dashboard(screenshot: Path) -> None:
    from PIL import Image
    image = Image.open(screenshot)
    image.crop((360, 435, 1385, 1000)).save(HERE / "fig_dashboard.png")   # Reports page, generated monthly report


if __name__ == "__main__":
    architecture()
    if len(sys.argv) > 1:
        dashboard(Path(sys.argv[1]))
    print("Figures written to", HERE)
