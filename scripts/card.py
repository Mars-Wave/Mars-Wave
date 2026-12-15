import base64
import io
import re
from html import escape
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

import panels

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "site" / "template.html"
FONTS = ROOT / "site" / "fonts"
COLOR_TOKENS = ("paper", "ink", "muted", "hairline", "rule-strong")
THEME_BLOCKS = {"light": ":root {", "dark": ":root.dark {"}

WIDTH, PAD, RULE_Y = 960, 40, 36
HEADING_TRACKING = -0.01
STYLES = {
    "name": {"file": "bodoni-moda.woff2", "axes": {"wght": 560, "opsz": 24}, "size": 64, "tracking": HEADING_TRACKING},
    "title": {"file": "bodoni-moda-italic.woff2", "axes": {"wght": 560, "opsz": 20}, "size": 20, "tracking": HEADING_TRACKING},
    "figure": {"file": "bodoni-moda.woff2", "axes": {"wght": 560, "opsz": 9}, "size": 32, "tracking": HEADING_TRACKING},
    "anchor": {"file": "bodoni-moda.woff2", "axes": {"wght": 560, "opsz": 9}, "size": 52, "tracking": HEADING_TRACKING},
    "caption": {"file": "manrope.woff2", "axes": {"wght": 400}, "size": 12, "tracking": 0},
    "action": {"file": "manrope.woff2", "axes": {"wght": 500}, "size": 15, "tracking": 0},
}
BASELINES = {"name": 98, "action": 136, "title": 68, "figure": 113, "caption": 133, "anchor": 93, "anchor_caption": 118}
CAPTION_LEADING, FIGURES_GAP, BLOCK_GAP, ANCHOR_PAD = 16, 48, 48, 40
ANCHOR_RULE = (43, 141)
BOTTOM_ROOM = 44
UNDERLINE_DROP, RADIUS = 5, 6
ACTION_TEXT = "Open the interactive profile"
ARROW_GAP, ARROW_SIZE, ARROW_LIFT = 7, 8, 1.5
WINDOW_TITLE = "Over the last year"


def page_colors():
    text = TEMPLATE.read_text(encoding="utf-8")
    colors = {}
    for scheme, opener in THEME_BLOCKS.items():
        start = text.index(opener)
        block = text[start:text.index("}", start)]
        found = dict(re.findall(r"--([a-z-]+): (#[0-9a-f]{6})", block))
        colors[scheme] = {token: found[token] for token in COLOR_TOKENS}
    return colors


def noun(count, word):
    return word if count == 1 else f"{word}s"


def figures(content):
    since = content["calendar"]["days"][0]["date"]
    contributions = content["calendar"]["total"]
    active = sum(1 for project in content["projects"] if project["active"][:10] >= since)
    gained = content["stars"]["gained"]
    downloads = sum(release["downloads"] for release in content["releases"])
    window = [(contributions, noun(contributions, "contribution")), (active, f"{noun(active, 'project')} active"),
              (gained, f"{noun(gained, 'star')} gained")]
    return window, (downloads, [f"total {noun(downloads, 'download')}", "of my releases"])


class Face:
    def __init__(self, style, text):
        font = instancer.instantiateVariableFont(TTFont(FONTS / style["file"]), style["axes"])
        options = subset.Options()
        options.flavor = "woff"
        options.layout_features = ["kern", "liga", "lnum"]
        subsetter = subset.Subsetter(options)
        subsetter.populate(text=text)
        subsetter.subset(font)
        self.size, self.tracking = style["size"], style["tracking"]
        self.scale = style["size"] / font["head"].unitsPerEm
        self.cmap, self.advances = font.getBestCmap(), font["hmtx"].metrics
        buffer = io.BytesIO()
        font.flavor = "woff"
        font.save(buffer)
        self.data = base64.b64encode(buffer.getvalue()).decode("ascii")

    def width(self, text):
        advance = sum(self.advances[self.cmap[ord(character)]][0] for character in text if ord(character) in self.cmap)
        return advance * self.scale + self.tracking * self.size * max(len(text) - 1, 0)


def arrow(x, baseline, color):
    top, right = baseline - ARROW_SIZE, x + ARROW_SIZE
    return (f'<path d="M{x:.1f} {baseline:.1f}L{right:.1f} {top:.1f}M{x + ARROW_SIZE * .3:.1f} {top:.1f}H{right:.1f}V{top + ARROW_SIZE * .7:.1f}" '
            f'fill="none" stroke="{color}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>')


def number(value):
    return f"{value:,}"


def build(name, window, anchor, colors):
    texts = {
        "name": name, "action": ACTION_TEXT, "title": WINDOW_TITLE,
        "figure": "".join(number(value) for value, _ in window),
        "anchor": number(anchor[0]), "caption": "".join(caption for _, caption in window) + "".join(anchor[1]),
    }
    faces = {style: Face(STYLES[style], text) for style, text in texts.items()}
    left_end = PAD + max(faces["name"].width(name), faces["action"].width(ACTION_TEXT)) + BLOCK_GAP
    columns = [max(faces["figure"].width(number(value)), faces["caption"].width(caption)) for value, caption in window]
    window_width = max(sum(columns) + FIGURES_GAP * (len(columns) - 1), faces["title"].width(WINDOW_TITLE))
    anchor_width = max(faces["anchor"].width(number(anchor[0])), *(faces["caption"].width(line) for line in anchor[1])) + 2 * ANCHOR_PAD
    rule_x = WIDTH - PAD - anchor_width
    window_x = left_end + max(0, (rule_x - left_end - window_width) / 2)
    anchor_x = (rule_x + WIDTH - PAD) / 2
    height = RULE_Y + BASELINES["action"] + BOTTOM_ROOM
    fonts = "".join(
        f"@font-face{{font-family:{style};src:url(data:font/woff;base64,{face.data}) format('woff')}}"
        f".{style}{{font-family:{style};font-size:{face.size}px;letter-spacing:{face.tracking}em}}"
        for style, face in faces.items())
    y = {key: RULE_Y + offset for key, offset in BASELINES.items()}

    def text(style, x, baseline, content, fill, anchor_at="start"):
        return (f'<text class="{style}" x="{x:.1f}" y="{baseline:.1f}" fill="{fill}" text-anchor="{anchor_at}">'
                f"{escape(content)}</text>")

    parts = [
        f'<rect x=".5" y=".5" width="{WIDTH - 1}" height="{height - 1}" rx="{RADIUS}" fill="{colors["paper"]}" stroke="{colors["hairline"]}"/>',
        f'<line x1="{PAD}" x2="{WIDTH - PAD}" y1="{RULE_Y}" y2="{RULE_Y}" stroke="{colors["ink"]}"/>',
        text("name", PAD, y["name"], name, colors["ink"]),
        text("action", PAD, y["action"], ACTION_TEXT, colors["ink"]),
        f'<line x1="{PAD}" x2="{PAD + faces["action"].width(ACTION_TEXT):.1f}" y1="{y["action"] + UNDERLINE_DROP}" '
        f'y2="{y["action"] + UNDERLINE_DROP}" stroke="{colors["rule-strong"]}"/>',
        arrow(PAD + faces["action"].width(ACTION_TEXT) + ARROW_GAP, y["action"] - ARROW_LIFT, colors["ink"]),
        text("title", window_x, y["title"], WINDOW_TITLE, colors["muted"]),
    ]
    x = window_x
    for (value, caption), column in zip(window, columns):
        parts += [text("figure", x, y["figure"], number(value), colors["ink"]), text("caption", x, y["caption"], caption, colors["muted"])]
        x += column + FIGURES_GAP
    parts += [
        f'<line x1="{rule_x:.1f}" x2="{rule_x:.1f}" y1="{RULE_Y + ANCHOR_RULE[0]}" y2="{RULE_Y + ANCHOR_RULE[1]}" stroke="{colors["hairline"]}"/>',
        text("anchor", anchor_x, y["anchor"], number(anchor[0]), colors["ink"], "middle"),
        *(text("caption", anchor_x, y["anchor_caption"] + index * CAPTION_LEADING, line, colors["muted"], "middle")
          for index, line in enumerate(anchor[1])),
    ]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" viewBox="0 0 {WIDTH} {height}" '
            f'role="img" aria-label="{escape(name)}: open the interactive profile"><style>{fonts}</style>{"".join(parts)}</svg>\n')


def write(content):
    profile = content["profile"]
    name = profile.get("name") or profile["login"]
    window, anchor = figures(content)
    panels.OUTPUT.mkdir(parents=True, exist_ok=True)
    for scheme, colors in page_colors().items():
        (panels.OUTPUT / f"masthead-{scheme}.svg").write_text(build(name, window, anchor, colors), encoding="utf-8")
