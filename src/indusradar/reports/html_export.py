"""Export report Markdown to a self-contained HTML document (viewer download)."""

from __future__ import annotations

import html
import re

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_UL = re.compile(r"^(\s*)[-*]\s+(.*)$")
_OL = re.compile(r"^(\s*)(\d+)[.)]\s+(.*)$")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_CODE = re.compile(r"`([^`]+)`")


def markdown_to_html_document(
    md_text: str,
    *,
    title: str | None = None,
    brand: str = "indusRadar",
) -> str:
    """Convert report Markdown to a standalone UTF-8 HTML page."""
    body = _markdown_body(md_text or "")
    doc_title = html.escape(title or _infer_title(md_text) or brand)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '<meta charset="utf-8"/>\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1"/>\n'
        f"<title>{doc_title}</title>\n"
        f"<style>{_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        f'<header class="brand">{html.escape(brand)}</header>\n'
        f'<main class="report">\n{body}\n</main>\n'
        "</body>\n"
        "</html>\n"
    )


def _infer_title(md_text: str) -> str | None:
    for line in (md_text or "").splitlines():
        m = _HEADING.match(line.strip())
        if m and len(m.group(1)) == 1:
            return m.group(2).strip()
    return None


def _inline(text: str) -> str:
    escaped = html.escape(text)
    escaped = _BOLD.sub(r"<strong>\1</strong>", escaped)
    escaped = _CODE.sub(r"<code>\1</code>", escaped)
    return escaped


def _markdown_body(md_text: str) -> str:
    lines = md_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    i = 0
    n = len(lines)

    def flush_para(buf: list[str]) -> None:
        if not buf:
            return
        text = " ".join(s.strip() for s in buf if s.strip())
        if text:
            out.append(f"<p>{_inline(text)}</p>")
        buf.clear()

    para: list[str] = []
    while i < n:
        raw = lines[i]
        stripped = raw.strip()
        if not stripped:
            flush_para(para)
            i += 1
            continue

        hm = _HEADING.match(stripped)
        if hm:
            flush_para(para)
            level = len(hm.group(1))
            out.append(f"<h{level}>{_inline(hm.group(2).strip())}</h{level}>")
            i += 1
            continue

        um = _UL.match(raw)
        if um:
            flush_para(para)
            items: list[str] = []
            while i < n:
                m = _UL.match(lines[i])
                if not m:
                    break
                items.append(_inline(m.group(2)))
                i += 1
            out.append("<ul>" + "".join(f"<li>{it}</li>" for it in items) + "</ul>")
            continue

        om = _OL.match(raw)
        if om:
            flush_para(para)
            items = []
            while i < n:
                m = _OL.match(lines[i])
                if not m:
                    break
                items.append(_inline(m.group(3)))
                i += 1
            out.append("<ol>" + "".join(f"<li>{it}</li>" for it in items) + "</ol>")
            continue

        para.append(stripped)
        i += 1

    flush_para(para)
    return "\n".join(out)


_CSS = """
:root {
  color-scheme: light;
  --ink: #1a1a1a;
  --muted: #5c5c5c;
  --line: #e6e6e6;
  --bg: #fafafa;
  --card: #ffffff;
  --accent: #0b3d4a;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: "PingFang SC", "Noto Sans SC", "Segoe UI", sans-serif;
  color: var(--ink);
  background: linear-gradient(180deg, #f3f6f7 0%, var(--bg) 240px);
  line-height: 1.65;
}
.brand {
  max-width: 880px;
  margin: 0 auto;
  padding: 28px 24px 0;
  font-size: 13px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--accent);
  font-weight: 600;
}
.report {
  max-width: 880px;
  margin: 12px auto 48px;
  padding: 28px 32px 40px;
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 12px;
  box-shadow: 0 10px 30px rgba(15, 40, 50, 0.06);
}
h1 { font-size: 1.75rem; margin: 0 0 0.6em; color: var(--accent); }
h2 {
  font-size: 1.2rem;
  margin: 1.6em 0 0.55em;
  padding-bottom: 0.25em;
  border-bottom: 1px solid var(--line);
}
h3 { font-size: 1.05rem; margin: 1.2em 0 0.4em; }
p { margin: 0.55em 0; }
ul, ol { margin: 0.4em 0 0.8em; padding-left: 1.35em; }
li { margin: 0.25em 0; }
code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.92em;
  background: #f0f3f4;
  padding: 0.1em 0.35em;
  border-radius: 4px;
}
strong { font-weight: 650; }
@media print {
  body { background: #fff; }
  .report { box-shadow: none; border: none; padding: 0; margin: 0; max-width: none; }
  .brand { padding-left: 0; }
}
"""
