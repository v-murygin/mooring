"""rich.py - the rich form of a screen: rich HTML for Telegram's sendRichMessage.

A view builds its plain HTML text as before and its rich HTML from the blocks here; `screen`
joins the two into a `Screen`, a str that is the plain text and carries the rich HTML in
`.rich`. `ui` sends `.rich` and falls back to the plain text when Telegram refuses it, so code
that reads a screen as text sees the same words either way. Every value passed in is already
escaped HTML. The layout: a bold title line, a striped compact table of fields, details for
what is secondary. Rich HTML is not documented to take `<tg-time>`, so a time tag in the rich
form is replaced by its fallback text.
"""

import re

_TG_TIME = re.compile(r"<tg-time [^>]*>(.*?)</tg-time>", re.DOTALL)


def untimed(html: str) -> str:
    """`html` with every `<tg-time>` replaced by its (escaped) fallback text."""
    return _TG_TIME.sub(r"\1", html)


class Screen(str):
    """A screen's plain HTML text that also carries its rich HTML in `rich`."""

    rich: str

    def __new__(cls, text: str, rich: str):
        made = super().__new__(cls, text)
        made.rich = untimed(rich)
        return made


def screen(text: str, *blocks: str) -> Screen:
    """`text` (the plain form) with the rich form made of `blocks`."""
    return Screen(text, "".join(blocks))


def title(html: str) -> str:
    """The bold first line of a screen; a bold paragraph, not a heading."""
    return f"<p><b>{html}</b></p>"


def line(html: str) -> str:
    return f"<p>{html}</p>"


def lines(html: str) -> str:
    """One paragraph per non-empty line of `html` (rich HTML does not keep a line break)."""
    return "".join(line(part) for part in html.split("\n") if part.strip())


def table(rows, head=None) -> str:
    """A striped compact table: `rows` are tuples of cells, `head` the header cells. A row of
    one cell under a wider table spans every column."""
    width = max([len(head or ())] + [len(row) for row in rows])
    out = ["<table striped compact>"]
    if head:
        out.append("<tr>" + "".join(f"<th>{cell}</th>" for cell in head) + "</tr>")
    for row in rows:
        if len(row) == 1 and width > 1:
            out.append(f'<tr><td colspan="{width}">{row[0]}</td></tr>')
        else:
            out.append("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>")
    out.append("</table>")
    return "".join(out)


def details(summary: str, body: str, open: bool = False) -> str:
    """A collapsible block; `body` is rich HTML (blocks)."""
    return f"<details{' open' if open else ''}><summary>{summary}</summary>{body}</details>"


def from_plain(text: str) -> str:
    """A plain screen in rich HTML, for an edit that must keep a rich message rich."""
    return lines(untimed(str(text)))


def append(text: str, suffix: str) -> str:
    """`text` with the HTML `suffix` after it, in both forms when `text` is a Screen."""
    if isinstance(text, Screen):
        return Screen(str(text) + suffix, text.rich + lines(suffix))
    return text + suffix
