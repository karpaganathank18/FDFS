"""Inline SVG icons matching the Figma design's icon set (Lucide, MIT).

The Figma frame is built with the Lucide icon set (the shadcn/Tailwind default).
The exported Figma SVGs come back as unnamed, truncated hashes, so instead of
guessing which hash is which, we reproduce the exact same open-source Lucide
glyphs inline. They inherit colour via ``currentColor`` so a single icon works
in white, muted or green contexts, and scale to any size.

``icon(name, size=16)`` returns an ``<svg>`` string ready to drop into an
``st.markdown(..., unsafe_allow_html=True)`` block.
"""

from __future__ import annotations

# name -> (mode, inner-svg). mode "stroke" uses fill=none stroke=currentColor;
# mode "fill" uses fill=currentColor (for solid glyphs like grip dots / zap).
_ICONS: dict[str, tuple[str, str]] = {
    "seat": (
        "stroke",
        (
            '<path d="M19 9V6a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2v3"/>'
            '<path d="M3 11v5a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-5a2 2 0 0 0-4 0v2H7v-2a2 2 0 0 0-4 0Z"/>'
            '<path d="M5 18v2"/><path d="M19 18v2"/>'
        ),
    ),
    "search": ("stroke", '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>'),
    "map-pin": (
        "stroke",
        (
            '<path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/>'
            '<circle cx="12" cy="10" r="3"/>'
        ),
    ),
    "bell": (
        "stroke",
        (
            '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/>'
            '<path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>'
        ),
    ),
    "settings": (
        "stroke",
        (
            '<path d="M20 7h-9"/><path d="M14 17H5"/>'
            '<circle cx="17" cy="7" r="3"/><circle cx="7" cy="17" r="3"/>'
        ),
    ),
    "chevron-left": ("stroke", '<path d="m15 18-6-6 6-6"/>'),
    "chevron-right": ("stroke", '<path d="m9 18 6-6-6-6"/>'),
    "chevron-down": ("stroke", '<path d="m6 9 6 6 6-6"/>'),
    "calendar": (
        "stroke",
        (
            '<rect width="18" height="18" x="3" y="4" rx="2"/><path d="M3 10h18"/>'
            '<path d="M8 2v4"/><path d="M16 2v4"/>'
        ),
    ),
    "sunrise": (
        "stroke",
        (
            '<path d="M12 2v8"/><path d="m4.93 10.93 1.41 1.41"/><path d="M2 18h2"/>'
            '<path d="M20 18h2"/><path d="m19.07 10.93-1.41 1.41"/><path d="M22 22H2"/>'
            '<path d="m8 6 4-4 4 4"/><path d="M16 18a4 4 0 0 0-8 0"/>'
        ),
    ),
    "sun": (
        "stroke",
        (
            '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/>'
            '<path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/>'
            '<path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/>'
            '<path d="m19.07 4.93-1.41 1.41"/>'
        ),
    ),
    "sunset": (
        "stroke",
        (
            '<path d="M12 10V2"/><path d="m4.93 10.93 1.41 1.41"/><path d="M2 18h2"/>'
            '<path d="M20 18h2"/><path d="m19.07 10.93-1.41 1.41"/><path d="M22 22H2"/>'
            '<path d="m16 6-4 4-4-4"/><path d="M16 18a4 4 0 0 0-8 0"/>'
        ),
    ),
    "moon": ("stroke", '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>'),
    "x": ("stroke", '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>'),
    "plus": ("stroke", '<path d="M5 12h14"/><path d="M12 5v14"/>'),
    "minus": ("stroke", '<path d="M5 12h14"/>'),
    "check": ("stroke", '<path d="M20 6 9 17l-5-5"/>'),
    "check-circle": (
        "stroke",
        '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
    ),
    "external-link": (
        "stroke",
        (
            '<path d="M15 3h6v6"/><path d="M10 14 21 3"/>'
            '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h6"/>'
        ),
    ),
    "edit": (
        "stroke",
        (
            '<path d="M12 20h9"/>'
            '<path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>'
        ),
    ),
    "refresh": (
        "stroke",
        (
            '<path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M21 3v5h-5"/>'
            '<path d="M21 12a9 9 0 0 1-15 6.7L3 16"/><path d="M3 21v-5h5"/>'
        ),
    ),
    "zap": (
        "fill",
        '<path d="M13 2 3 14h7l-1 8 10-12h-7l1-8Z"/>',
    ),
    "info": (
        "stroke",
        '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
    ),
    "lock": (
        "stroke",
        (
            '<rect width="18" height="11" x="3" y="11" rx="2"/>'
            '<path d="M7 11V7a5 5 0 0 1 10 0v4"/>'
        ),
    ),
    "film": (
        "stroke",
        (
            '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M7 3v18"/>'
            '<path d="M17 3v18"/><path d="M3 7.5h4"/><path d="M17 7.5h4"/>'
            '<path d="M3 12h18"/><path d="M3 16.5h4"/><path d="M17 16.5h4"/>'
        ),
    ),
    "grip": (
        "fill",
        (
            '<circle cx="9" cy="6" r="1.4"/><circle cx="9" cy="12" r="1.4"/>'
            '<circle cx="9" cy="18" r="1.4"/><circle cx="15" cy="6" r="1.4"/>'
            '<circle cx="15" cy="12" r="1.4"/><circle cx="15" cy="18" r="1.4"/>'
        ),
    ),
    "arrow-up": ("stroke", '<path d="m18 15-6-6-6 6"/>'),
    "arrow-down": ("stroke", '<path d="m6 9 6 6 6-6"/>'),
    "ticket": (
        "stroke",
        (
            '<path d="M2 9a3 3 0 0 1 0 6v2a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-2a3 3 0 0 1 0-6V7'
            'a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2Z"/><path d="M13 5v14"/>'
        ),
    ),
}


def icon(name: str, size: int = 16, *, stroke_width: float = 2.0, cls: str = "") -> str:
    """Return inline SVG markup for a named Lucide-style icon."""
    mode, body = _ICONS.get(name, _ICONS["info"])
    class_attr = f" class='{cls}'" if cls else ""
    if mode == "fill":
        paint = 'fill="currentColor" stroke="none"'
    else:
        paint = (
            f'fill="none" stroke="currentColor" stroke-width="{stroke_width}" '
            'stroke-linecap="round" stroke-linejoin="round"'
        )
    return (
        f"<svg{class_attr} xmlns='http://www.w3.org/2000/svg' width='{size}' "
        f"height='{size}' viewBox='0 0 24 24' {paint} aria-hidden='true'>{body}</svg>"
    )
