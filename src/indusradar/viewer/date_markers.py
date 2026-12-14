"""Mark Streamlit date_input calendar days that have daily reports (red underline)."""

from __future__ import annotations

import json
from datetime import date

import streamlit.components.v1 as components


def inject_daily_report_underlines(report_days: set[date] | list[date]) -> None:
    """Underline calendar cells whose dates exist in ``report_days``.

    Uses a fixed-width bottom bar (same length for 1-digit and 2-digit days),
    matching Streamlit's today underline color. Native today underline is off.
    """
    iso_dates = sorted({d.isoformat() for d in report_days})
    payload = json.dumps(iso_dates)
    components.html(
        f"""<!DOCTYPE html><html><body>
<script>
(function () {{
  const DATES = new Set({payload});
  const STYLE_ID = "ir-daily-report-underline-style";
  const CLASS = "ir-has-daily-report";
  const doc = window.parent.document;

  function ensureStyle() {{
    let style = doc.getElementById(STYLE_ID);
    if (!style) {{
      style = doc.createElement("style");
      style.id = STYLE_ID;
      doc.head.appendChild(style);
    }}
    // Fixed-width bar: same length for "4" and "14". No text-decoration / box-shadow.
    style.textContent = `
      [data-testid="stDateInputCalendar"] [role="button"][data-today] {{
        text-decoration: none !important;
      }}
      [data-testid="stDateInputCalendar"] [role="button"].${{CLASS}} {{
        position: relative !important;
        text-decoration: none !important;
        box-shadow: none !important;
      }}
      [data-testid="stDateInputCalendar"] [role="button"].${{CLASS}}::after {{
        content: "" !important;
        position: absolute !important;
        left: 50% !important;
        transform: translateX(-50%) !important;
        bottom: 2px !important;
        width: 14px !important;
        height: 2px !important;
        background: rgb(207, 66, 80) !important;
        border-radius: 1px !important;
        pointer-events: none !important;
      }}
    `;
  }}

  function parseLabel(label) {{
    if (!label) return null;
    let m = label.match(/(\\d{{4}})\\s*年\\s*(\\d{{1,2}})\\s*月\\s*(\\d{{1,2}})\\s*日/);
    if (m) {{
      return m[1] + "-" + m[2].padStart(2, "0") + "-" + m[3].padStart(2, "0");
    }}
    m = label.match(
      /(January|February|March|April|May|June|July|August|September|October|November|December)\\s+(\\d{{1,2}}),\\s*(\\d{{4}})/i
    );
    if (m) {{
      const months = {{
        january: 1, february: 2, march: 3, april: 4, may: 5, june: 6,
        july: 7, august: 8, september: 9, october: 10, november: 11, december: 12
      }};
      const mo = months[m[1].toLowerCase()];
      if (!mo) return null;
      return m[3] + "-" + String(mo).padStart(2, "0") + "-" + m[2].padStart(2, "0");
    }}
    return null;
  }}

  function mark() {{
    const cal = doc.querySelector('[data-testid="stDateInputCalendar"]');
    if (!cal) return;
    ensureStyle();
    cal.querySelectorAll('[role="button"][aria-label]').forEach((btn) => {{
      const iso = parseLabel(btn.getAttribute("aria-label"));
      const on = iso && DATES.has(iso);
      if (on) btn.classList.add(CLASS);
      else btn.classList.remove(CLASS);
    }});
  }}

  mark();
  const obs = new MutationObserver(() => mark());
  obs.observe(doc.body, {{ childList: true, subtree: true }});
}})();
</script>
</body></html>""",
        height=0,
        scrolling=False,
    )
