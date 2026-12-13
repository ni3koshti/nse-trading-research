"""Plotly figure builders for the NSE Swing Trading dashboard."""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


def build_stock_analysis_figure(
    frame: pd.DataFrame,
    symbol: str,
    *,
    breakout_signals: pd.DataFrame | None = None,
    pullback_signals: pd.DataFrame | None = None,
) -> go.Figure:
    """Render daily candlesticks, moving averages, volume, RSI, MACD, and ATR."""
    df = frame.copy()
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.loc[df["Date"].notna()].sort_values("Date")

    fig = make_subplots(
        rows=5,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.03,
        row_heights=[0.42, 0.14, 0.15, 0.15, 0.14],
        subplot_titles=(
            f"{symbol} Daily Price & Moving Averages",
            "Volume",
            "RSI (14)",
            "MACD",
            "ATR (14)",
        ),
    )

    fig.add_trace(
        go.Candlestick(
            x=df["Date"],
            open=df["Open"],
            high=df["High"],
            low=df["Low"],
            close=df["Close"],
            name="OHLC",
            increasing_line_color="#16a34a",
            decreasing_line_color="#dc2626",
        ),
        row=1,
        col=1,
    )
    for col_name, color in (("EMA20", "#2563eb"), ("EMA50", "#f59e0b"), ("SMA200", "#7c3aed")):
        if col_name in df.columns:
            fig.add_trace(
                go.Scatter(
                    x=df["Date"],
                    y=df[col_name],
                    mode="lines",
                    name=col_name,
                    line={"width": 1.5, "color": color},
                ),
                row=1,
                col=1,
            )

    if breakout_signals is not None and not breakout_signals.empty:
        sig_dates = pd.to_datetime(breakout_signals["date"], errors="coerce")
        merged = df.merge(
            pd.DataFrame({"Date": sig_dates, "sig_price": breakout_signals["entry_reference_price"]}),
            on="Date",
            how="inner",
        )
        if not merged.empty:
            fig.add_trace(
                go.Scatter(
                    x=merged["Date"],
                    y=merged["High"] * 1.015,
                    mode="markers",
                    name="Breakout Signal",
                    marker={"symbol": "triangle-up", "size": 10, "color": "#15803d"},
                ),
                row=1,
                col=1,
            )

    if pullback_signals is not None and not pullback_signals.empty:
        sig_dates = pd.to_datetime(pullback_signals["date"], errors="coerce")
        merged = df.merge(
            pd.DataFrame({"Date": sig_dates, "sig_price": pullback_signals["entry_reference_price"]}),
            on="Date",
            how="inner",
        )
        if not merged.empty:
            fig.add_trace(
                go.Scatter(
                    x=merged["Date"],
                    y=merged["Low"] * 0.985,
                    mode="markers",
                    name="EMA20 Pullback Signal",
                    marker={"symbol": "diamond", "size": 9, "color": "#0284c7"},
                ),
                row=1,
                col=1,
            )

    fig.add_trace(
        go.Bar(x=df["Date"], y=df["Volume"], name="Volume", marker_color="#64748b"),
        row=2,
        col=1,
    )

    if "RSI14" in df.columns:
        fig.add_trace(
            go.Scatter(
                x=df["Date"],
                y=df["RSI14"],
                mode="lines",
                name="RSI14",
                line={"width": 1.4, "color": "#0f766e"},
            ),
            row=3,
            col=1,
        )
        fig.add_hline(y=55, line_dash="dot", line_color="#16a34a", row=3, col=1)
        fig.add_hline(y=50, line_dash="dot", line_color="#64748b", row=3, col=1)

    if "MACD" in df.columns:
        fig.add_trace(
            go.Scatter(
                x=df["Date"],
                y=df["MACD"],
                mode="lines",
                name="MACD",
                line={"width": 1.4, "color": "#2563eb"},
            ),
            row=4,
            col=1,
        )
    if "MACD_SIGNAL" in df.columns:
        fig.add_trace(
            go.Scatter(
                x=df["Date"],
                y=df["MACD_SIGNAL"],
                mode="lines",
                name="MACD Signal",
                line={"width": 1.2, "color": "#ea580c"},
            ),
            row=4,
            col=1,
        )

    if "ATR14" in df.columns:
        fig.add_trace(
            go.Scatter(
                x=df["Date"],
                y=df["ATR14"],
                mode="lines",
                name="ATR14",
                line={"width": 1.4, "color": "#9333ea"},
            ),
            row=5,
            col=1,
        )

    fig.update_layout(
        height=920,
        xaxis_rangeslider_visible=False,
        margin={"l": 40, "r": 20, "t": 50, "b": 30},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0.0},
    )
    return fig


def build_equity_drawdown_figures(equity: pd.DataFrame, title_prefix: str = "") -> tuple[go.Figure, go.Figure]:
    """Build equity curve and drawdown percentage Plotly figures."""
    df = equity.copy()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.loc[df["date"].notna()].sort_values("date")

    eq_fig = go.Figure()
    eq_fig.add_trace(
        go.Scatter(
            x=df["date"],
            y=df["equity"],
            mode="lines",
            name="Portfolio Equity",
            line={"color": "#2563eb", "width": 2},
        )
    )
    if "running_peak_equity" in df.columns:
        eq_fig.add_trace(
            go.Scatter(
                x=df["date"],
                y=df["running_peak_equity"],
                mode="lines",
                name="Running Peak",
                line={"color": "#94a3b8", "width": 1.2, "dash": "dot"},
            )
        )
    eq_fig.update_layout(
        title=f"{title_prefix}Equity Curve (INR)".strip(),
        height=340,
        margin={"l": 40, "r": 20, "t": 45, "b": 30},
        yaxis_title="INR",
    )

    dd_fig = go.Figure()
    dd_fig.add_trace(
        go.Scatter(
            x=df["date"],
            y=df["drawdown_pct"],
            mode="lines",
            fill="tozeroy",
            name="Drawdown %",
            line={"color": "#dc2626", "width": 1.5},
        )
    )
    dd_fig.update_layout(
        title=f"{title_prefix}Drawdown (%)".strip(),
        height=280,
        margin={"l": 40, "r": 20, "t": 45, "b": 30},
        yaxis_title="Drawdown %",
    )
    return eq_fig, dd_fig
