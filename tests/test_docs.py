"""The roadmap must keep its open work: an item list that silently empties is a plan that lies.

This exists because a single roadmap edit dropped eleven items while leaving the section heading in
place - the gate reads code, not prose, so nothing noticed for commits. The file is checked for shape
rather than content: a section, an item count floor, and a done-condition on every item.
"""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# A floor, not the current length: the list legitimately shrinks as work lands, and what this
# guards is the failure that already happened twice - the section heading surviving while its
# items vanish. It drops with the list (8 -> 3 -> 2 -> 1 -> 0 as items closed). An empty list is
# allowed only when the section says so explicitly, so a silent emptying still fails.
MINIMUM_ITEMS = 0


def main() -> None:
    path = os.path.join(ROOT, "docs", "roadmap.md")
    with open(path, encoding="utf-8") as handle:
        text = handle.read()

    assert "## Open work (the todo list)" in text, "the open work section is missing"
    section = text.split("## Open work (the todo list)", 1)[1].split("\n## ", 1)[0]
    items = re.findall(r"^- \[ \] \*\*(.+?)\*\*", section, flags=re.M)
    assert len(items) >= MINIMUM_ITEMS, (
        f"the open work list has {len(items)} items, expected at least {MINIMUM_ITEMS}: {items}"
    )
    if not items:
        assert "No open work remains" in section, (
            "the open work list is empty without saying so explicitly"
        )
    blocks = re.split(r"^- \[ \]", section, flags=re.M)[1:]
    for name, block in zip(items, blocks):
        # Emphasis and line wrapping are document formatting, not content: "*Done\n  when*" is
        # still a done-condition, and a check that reads raw text calls it missing.
        plain = " ".join(block.replace("*", "").replace("`", "").split())
        assert "Done when" in plain, f"open work item '{name}' has no done-condition"
    print(f"docs: {len(items)} open items, each with a done-condition")


if __name__ == "__main__":
    main()
