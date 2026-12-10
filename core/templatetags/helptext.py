"""{{ topic.body|help_body }}: a Help topic's plain text as paragraphs, with "1." lines as numbered steps."""
import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()
STEP = re.compile(r"^\s*\d+[.)]\s+")


@register.filter
def help_body(text):
    html = []
    for block in re.split(r"\n\s*\n", (text or "").strip()):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        if all(STEP.match(line) for line in lines):
            html.append("<ol>" + "".join(f"<li>{escape(STEP.sub('', line))}</li>" for line in lines) + "</ol>")
        else:
            # A paragraph may lead into steps ("...online:\n1. ..."): split them.
            first_step = next((i for i, line in enumerate(lines) if STEP.match(line)), None)
            if first_step and all(STEP.match(line) for line in lines[first_step:]):
                html.append("<p>" + "<br>".join(escape(line) for line in lines[:first_step]) + "</p>")
                html.append("<ol>" + "".join(f"<li>{escape(STEP.sub('', line))}</li>" for line in lines[first_step:]) + "</ol>")
            else:
                html.append("<p>" + "<br>".join(escape(line) for line in lines) + "</p>")
    return mark_safe("".join(html))
