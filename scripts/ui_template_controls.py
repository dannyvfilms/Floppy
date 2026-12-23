"""Identify semantic controls in Django fallbacks without matching prose or comments."""

import json
import sys
from html.parser import HTMLParser


class Controls(HTMLParser):
    """Collect rendered control starts, including their location."""

    def __init__(self):
        """Start an independent inventory for one revision."""
        super().__init__()
        self.items = []

    def handle_starttag(self, tag, attrs):
        """Ignore transport fields and classify visible controls."""
        props = dict(attrs)
        kind = props.get("type", "text")
        if tag == "input" and kind == "hidden":
            return
        family = {
            "button": "action",
            "dialog": "sheet",
            "select": "selection",
            "textarea": "group",
            "input": "group",
        }.get(tag)
        if tag == "input" and kind in {"date", "time", "datetime-local"}:
            family = "date"
        if props.get("role") in {"dialog", "alertdialog"}:
            family = "sheet"
        if family:
            self.items.append([family, self.getpos()[0], self.get_starttag_text()])


if __name__ == "__main__":
    results = []
    for text in json.load(sys.stdin):
        parser = Controls()
        parser.feed(text)
        parser.close()
        results.append(parser.items)
    json.dump(results, sys.stdout)
