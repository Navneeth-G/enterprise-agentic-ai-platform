"""Small trend lines, drawn on the server as inline pictures: no drawing library needed."""
from __future__ import annotations

from html import escape

WIDTH, HEIGHT, EDGE = 320, 60, 4


def trend_svg(values: list[float | None], label: str) -> str:
    """One line through the values, oldest first, with a gap where there is no value."""
    known = [v for v in values if v is not None]
    said = f"{label}: first {known[0]:g}, last {known[-1]:g}" if known else f"{label}: no values yet"
    top = max([*known, 1])
    step = (WIDTH - 2 * EDGE) / max(len(values) - 1, 1)
    parts: list[list[str]] = [[]]
    for i, value in enumerate(values):
        if value is None:
            parts.append([])
        else:
            y = HEIGHT - EDGE - value / top * (HEIGHT - 2 * EDGE)
            parts[-1].append(f"{EDGE + i * step:.1f},{y:.1f}")
    drawn = "".join(
        f'<polyline points="{" ".join(p)}" fill="none" stroke="currentColor" stroke-width="2"/>' if len(p) > 1
        else f'<circle cx="{p[0].split(",")[0]}" cy="{p[0].split(",")[1]}" r="2.5" fill="currentColor"/>'
        for p in parts if p)
    return (f'<svg role="img" class="trend" viewBox="0 0 {WIDTH} {HEIGHT}" width="{WIDTH}" height="{HEIGHT}" '
            f'aria-label="{escape(said)}">{drawn}</svg>')
