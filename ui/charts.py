"""Plotly charts. One y-axis each; colours from a colour-blind-checked palette."""

import itertools

import plotly.graph_objects as go
import streamlit as st

LIGHT = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
DARK = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]


def _dark() -> bool:
    return getattr(getattr(st.context, "theme", None), "type", None) == "dark"


def _figure(y_title: str, height: int = 320, right: int = 16) -> go.Figure:
    ink, grid = ("#9c9c9c", "#383838") if _dark() else ("#666666", "#e6e6e6")
    figure = go.Figure()
    figure.update_layout(
        height=height, margin={"l": 8, "r": right, "t": 52, "b": 8}, hovermode="x unified",
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", font={"color": ink, "size": 12},
        legend={"orientation": "h", "y": 1.02, "yanchor": "bottom", "x": 0}, showlegend=False,
    )  # fmt: skip
    figure.update_layout(title={"text": y_title, "font": {"size": 12}, "x": 0, "y": 0.98})
    figure.update_xaxes(showgrid=False, linecolor=grid, automargin=True)
    figure.update_yaxes(gridcolor=grid, zeroline=False, tickformat=",", automargin=True)
    return figure


def _show(figure: go.Figure, key: str, alt: str) -> None:
    st.plotly_chart(figure, theme=None, key=key, alt=alt, config={"displayModeBar": False})


def price(bars: dict, name: str, unit: str, key: str) -> None:
    figure = _figure(unit)
    color = (DARK if _dark() else LIGHT)[0]
    figure.add_scatter(
        x=bars["date"], y=bars["close"], mode="lines", name=name,
        line={"width": 2, "color": color}, hovertemplate="%{y:,.2f}<extra></extra>",
    )  # fmt: skip
    _show(figure, key, f"Line chart of {name} closing prices")


def _labelled_lines(
    lines: list[tuple[str, list, list, str]], y_title: str, key: str, alt: str
) -> None:
    """Lines with a legend, plus end labels when there are few enough to stay apart."""
    figure = _figure(y_title, right=110 if len(lines) <= 4 else 16)
    for name, x, y, color in lines:
        figure.add_scatter(
            x=x, y=y, mode="lines", name=name, line={"width": 2, "color": color},
            hovertemplate="%{y:,.1f}",
        )  # fmt: skip
    figure.update_layout(showlegend=True)
    # Without this, end labels stretch the axis past the last date.
    figure.update_xaxes(
        range=[min(x[0] for _, x, _, _ in lines), max(x[-1] for _, x, _, _ in lines)]
    )
    if len(lines) <= 4:
        values = [y[-1] for _, _, y, _ in lines]
        spread = max(max(y) for _, _, y, _ in lines) - min(min(y) for _, _, y, _ in lines)
        apart = sorted(values)
        if all(b - a > spread * 0.07 for a, b in itertools.pairwise(apart)):
            for name, x, y, _ in lines:
                figure.add_annotation(
                    x=x[-1], y=y[-1], text=f"{name} {y[-1]:,.0f}", showarrow=False,
                    xanchor="left", xshift=6,
                )  # fmt: skip
    _show(figure, key, alt)


def indexed(series: dict[str, dict], key: str) -> None:
    """Several stocks rebased to 100, so different price levels share one axis."""
    palette = DARK if _dark() else LIGHT
    lines = []
    for i, (name, bars) in enumerate(series.items()):
        closes = [c for c in bars["close"] if c]
        if closes:
            y = [c / closes[0] * 100 if c else None for c in bars["close"]]
            lines.append((name, bars["date"], y, palette[i % len(palette)]))
    if lines:
        _labelled_lines(lines, "Start = 100", key, f"Line chart comparing {', '.join(series)}")


def backtest(curve: list[dict], benchmark: str, key: str) -> None:
    x = [p["date"] for p in curve]
    palette = DARK if _dark() else LIGHT
    _labelled_lines(
        [
            ("Screen", x, [p["strategy"] * 100 for p in curve], palette[0]),
            (benchmark, x, [p["benchmark"] * 100 for p in curve], "#8a8a8a"),
        ],
        "₹100 invested",
        key,
        f"Line chart of the screen's simulated growth against {benchmark}",
    )
