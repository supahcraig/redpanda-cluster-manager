"""Tiny helpers that write clean, hand-editable SVG."""
from xml.sax.saxutils import escape

FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"

STYLE = f"""
  <style>
    svg {{ font-family: {FONT}; }}
    .bg      {{ fill: #ffffff; }}
    .region  {{ fill: #f6f8fa; stroke: #d0d7de; stroke-dasharray: 6 5; }}
    .vpc     {{ fill: #eef2f6; stroke: #c3ccd5; }}
    .host    {{ fill: #ffffff; stroke: #8c959f; stroke-width: 1.5; }}
    .panel   {{ fill: #f6f8fa; stroke: #d0d7de; }}
    .chip    {{ fill: #ffffff; stroke: #d0d7de; }}
    .cp      {{ fill: #fff4ef; stroke: #e2401b; stroke-width: 1.5; }}
    .rp      {{ fill: #fff8f6; stroke: #f0a38f; }}
    .node    {{ fill: #ffffff; stroke: #f0a38f; }}
    .pod     {{ fill: #e2401b; }}
    .cloud   {{ fill: #eef6ff; stroke: #9ec5f4; }}
    .client  {{ fill: #effaf2; stroke: #8fd1a3; }}
    .laptop  {{ fill: #f6f8fa; stroke: #d0d7de; }}
    .warn    {{ fill: #fff8e5; stroke: #e5c46a; }}
    .t       {{ fill: #1f2328; }}
    .m       {{ fill: #59636e; }}
    .w       {{ fill: #ffffff; }}
    .a       {{ fill: #c4320f; }}
    .b       {{ fill: #0a5bb5; }}
    .g       {{ fill: #1a7f37; }}
    .h       {{ font-weight: 600; }}
    .mono    {{ font-family: {MONO}; }}
    .ln      {{ stroke: #57606a; stroke-width: 1.5; fill: none; }}
    .lna     {{ stroke: #e2401b; stroke-width: 1.75; fill: none; }}
    .lnb     {{ stroke: #3d84d6; stroke-width: 1.5; fill: none; }}
    .lng     {{ stroke: #2da44e; stroke-width: 1.5; fill: none; }}
    .dash    {{ stroke-dasharray: 5 4; }}
    .arr     {{ fill: #57606a; }}
    .arra    {{ fill: #e2401b; }}
    .arrb    {{ fill: #3d84d6; }}
    .arrg    {{ fill: #2da44e; }}
    .badge   {{ fill: #1f2328; }}
    @media (prefers-color-scheme: dark) {{
      .bg      {{ fill: #0d1117; }}
      .region  {{ fill: #111720; stroke: #3d444d; }}
      .vpc     {{ fill: #151c26; stroke: #3d444d; }}
      .host    {{ fill: #0d1117; stroke: #6e7681; }}
      .panel   {{ fill: #161b22; stroke: #30363d; }}
      .chip    {{ fill: #0d1117; stroke: #30363d; }}
      .cp      {{ fill: #2a160f; stroke: #f0643f; }}
      .rp      {{ fill: #1d1311; stroke: #7a3a2a; }}
      .node    {{ fill: #0d1117; stroke: #7a3a2a; }}
      .pod     {{ fill: #e2401b; }}
      .cloud   {{ fill: #0f1b2b; stroke: #2f5f97; }}
      .client  {{ fill: #0f1f16; stroke: #2e6b3f; }}
      .laptop  {{ fill: #161b22; stroke: #30363d; }}
      .warn    {{ fill: #231d0b; stroke: #7d6a2a; }}
      .t       {{ fill: #e6edf3; }}
      .m       {{ fill: #9198a1; }}
      .a       {{ fill: #ff7b59; }}
      .b       {{ fill: #6cb0ff; }}
      .g       {{ fill: #56d364; }}
      .ln      {{ stroke: #8b949e; }}
      .arr     {{ fill: #8b949e; }}
      .lnb     {{ stroke: #58a6ff; }}
      .arrb    {{ fill: #58a6ff; }}
      .badge   {{ fill: #e6edf3; }}
    }}
  </style>"""


class Svg:
    def __init__(self, w, h, title, desc):
        self.w, self.h, self.parts = w, h, []
        self.title, self.desc = title, desc

    def add(self, s):
        self.parts.append("  " + s)

    def comment(self, s):
        self.parts.append(f"\n  <!-- {escape(s)} -->")

    def rect(self, x, y, w, h, cls, rx=10):
        self.add(f'<rect class="{cls}" x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}"/>')

    def text(self, x, y, s, cls="t", size=13, anchor="start", weight=None):
        a = f' text-anchor="{anchor}"' if anchor != "start" else ""
        self.add(f'<text class="{cls}" x="{x}" y="{y}" font-size="{size}"{a}>{escape(s)}</text>')

    def lines(self, x, y, rows, cls="m", size=12, gap=17, anchor="start"):
        for i, r in enumerate(rows):
            self.text(x, y + i * gap, r, cls, size, anchor)

    def path(self, d, cls="ln", arrow="arr", dash=False):
        c = cls + (" dash" if dash else "")
        m = f' marker-end="url(#{arrow})"' if arrow else ""
        self.add(f'<path class="{c}" d="{d}"{m}/>')

    def badge(self, cx, cy, n):
        self.add(f'<circle class="badge" cx="{cx}" cy="{cy}" r="10"/>')
        self.add(f'<text class="bg" x="{cx}" y="{cy + 4}" font-size="12" font-weight="700" text-anchor="middle">{n}</text>')

    def render(self):
        markers = "".join(
            f'\n    <marker id="{m}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            f'<path class="{m}" d="M0,0 L10,5 L0,10 z"/></marker>'
            for m in ("arr", "arra", "arrb", "arrg"))
        head = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
                f'viewBox="0 0 {self.w} {self.h}" role="img" aria-labelledby="title desc">\n'
                f'  <title id="title">{escape(self.title)}</title>\n  <desc id="desc">{escape(self.desc)}</desc>'
                f'{STYLE}\n  <defs>{markers}\n  </defs>\n')
        body = f'  <rect class="bg" x="0" y="0" width="{self.w}" height="{self.h}" rx="16"/>\n' + "\n".join(self.parts)
        return head + body + "\n</svg>\n"
