"""Fencing untrusted text in prompts (decision 35): text that would open or close a block is
escaped, so content from the observed system cannot end its block early and pose as
instructions.
"""

import re

BLOCK_TAGS = ("untrusted", "evidence", "snippets")
_TAG = re.compile(r"<(/?)(" + "|".join(BLOCK_TAGS) + r")\b", re.IGNORECASE)


def escape(content: str) -> str:
    return _TAG.sub(lambda m: f"&lt;{m.group(1)}{m.group(2)}", content)


def fence(source: str, content: str) -> str:
    return f'<untrusted source="{source}">\n{escape(content)}\n</untrusted>'
