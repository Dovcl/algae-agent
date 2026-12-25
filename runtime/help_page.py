"""Render the user manual as one standalone HTML page without extra packages.

Covers the Markdown the manual uses: headings, paragraphs, nested lists,
fenced code, pipe tables, blockquotes, **bold**, `code` and links. Every
piece of text is HTML-escaped; links to other repository files become plain
text naming the file in the deployment folder, since only the manual is served.
"""
import html
import posixpath
import re

INLINE = re.compile(r"`([^`]+)`|\*\*(.+?)\*\*|\[([^\]]+)\]\(([^)\s]+)\)")
LIST_ITEM = re.compile(r"^( *)([-*]|\d+\.) +(.*)$")
TABLE_RULE = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")

STYLE = """
:root { color-scheme: light; }
body { margin: 0; background: #f7fbfa; color: #142f30; font: 16px/1.7 system-ui, -apple-system, "Segoe UI",
  "Malgun Gothic", "Apple SD Gothic Neo", sans-serif; }
main { max-width: 880px; margin: 0 auto; padding: 32px 20px 64px; overflow-wrap: anywhere; }
h1, h2, h3, h4 { line-height: 1.35; margin: 1.6em 0 0.5em; }
h1 { font-size: 1.9rem; margin-top: 0; }
h2 { font-size: 1.45rem; padding-top: 0.6em; border-top: 1px solid #d1e2dc; }
h3 { font-size: 1.15rem; }
a { color: #006d70; }
code { background: #e8f1ee; border-radius: 4px; padding: 0.1em 0.35em; font-size: 0.92em;
  font-family: ui-monospace, "Cascadia Mono", Consolas, monospace; }
pre { overflow-wrap: normal; background: #142f30; color: #f7fbfa; border-radius: 8px; padding: 14px 16px; overflow-x: auto; }
pre code { background: none; padding: 0; color: inherit; }
table { border-collapse: collapse; width: 100%; margin: 1em 0; background: #fff; font-size: 0.95rem; }
th, td { border: 1px solid #d1e2dc; padding: 8px 10px; text-align: left; vertical-align: top; }
th { background: #e8f1ee; }
blockquote { margin: 1em 0; padding: 0.6em 1em; border-left: 4px solid #006d70; background: #fff; }
li { margin: 0.25em 0; }
"""


def inline(text: str) -> str:
    out, pos = [], 0
    for match in INLINE.finditer(text):
        out.append(html.escape(text[pos:match.start()]))
        code, bold, label, url = match.groups()
        if code is not None:
            out.append(f"<code>{html.escape(code)}</code>")
        elif bold is not None:
            out.append(f"<strong>{inline(bold)}</strong>")
        elif url.startswith(("https://", "http://")):
            out.append(f'<a href="{html.escape(url)}" target="_blank" rel="noreferrer">{inline(label)}</a>')
        else:
            path = posixpath.normpath(posixpath.join("docs", url.split("#", 1)[0]))
            out.append(f"{inline(label)}(배포 폴더의 <code>{html.escape(path)}</code>)")
        pos = match.end()
    out.append(html.escape(text[pos:]))
    return "".join(out)


def cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def render_markdown(text: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    paragraph: list[str] = []
    lists: list[tuple[int, str]] = []  # (indent, "ul" | "ol"), innermost last

    def flush_paragraph() -> None:
        if paragraph:
            out.append(f"<p>{inline(' '.join(paragraph))}</p>")
            paragraph.clear()

    def close_lists(indent: int = -1) -> None:
        while lists and lists[-1][0] > indent:
            out.append(f"</{lists.pop()[1]}>")

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_paragraph()
            close_lists()
            body = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                body.append(lines[i])
                i += 1
            out.append(f"<pre><code>{html.escape(chr(10).join(body))}</code></pre>")
            i += 1
            continue
        if not stripped:
            flush_paragraph()
            i += 1
            continue
        item = LIST_ITEM.match(line)
        if item:
            flush_paragraph()
            indent, marker, content = len(item.group(1)), item.group(2), item.group(3)
            tag = "ul" if marker in "-*" else "ol"
            close_lists(indent)
            if lists and lists[-1][0] == indent and lists[-1][1] != tag:
                out.append(f"</{lists.pop()[1]}>")
            if not lists or lists[-1][0] < indent:
                start = int(marker[:-1]) if tag == "ol" else 1
                out.append(f'<ol start="{start}">' if start != 1 else f"<{tag}>")
                lists.append((indent, tag))
            out.append(f"<li>{inline(content)}")
            i += 1
            continue
        close_lists()
        heading = re.match(r"^(#{1,6}) +(.*)$", stripped)
        if heading:
            flush_paragraph()
            level = len(heading.group(1))
            out.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
        elif stripped.startswith("|") and i + 1 < len(lines) and TABLE_RULE.match(lines[i + 1].strip()):
            flush_paragraph()
            rows = [cells(stripped)]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(cells(lines[i]))
                i += 1
            head = "".join(f"<th>{inline(c)}</th>" for c in rows[0])
            body = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>" for row in rows[1:])
            out.append(f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>")
            continue
        elif stripped.startswith(">"):
            flush_paragraph()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            out.append(f"<blockquote><p>{inline(' '.join(quote))}</p></blockquote>")
            continue
        else:
            paragraph.append(stripped)
        i += 1
    flush_paragraph()
    close_lists()
    return "\n".join(out)


def manual_page(markdown: str) -> str:
    return (
        '<!DOCTYPE html>\n<html lang="ko"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>ALGent 사용자 매뉴얼</title><style>{STYLE}</style></head>"
        f"<body><main>\n{render_markdown(markdown)}\n</main></body></html>\n"
    )
