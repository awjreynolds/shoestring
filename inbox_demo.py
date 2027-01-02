"""Examples for the --demo process only. Never open the machine's queue."""

import atexit
import os
import tempfile
from pathlib import Path

import inbox
import project_list


def start():
    home = tempfile.TemporaryDirectory()
    atexit.register(home.cleanup)
    os.environ.pop(project_list.VARIABLE, None)
    project_list.PLACE = str(Path(home.name) / "machine.toml")

    def ask(project, action, about, title, advice, waiting, **more):
        terms = dict.fromkeys(inbox.TEXTS, "") | {key: [] for key in inbox.LISTS}
        terms.update(about=about, title=title, advice=advice, waiting=waiting, **more)
        key = {"action": action, "source": "demo", "object": "shop"}
        inbox.put(asks, project_list.Project(project), key, terms, f"Claude: {project} shop")

    with inbox.changed() as asks:
        ask(
            "Tide",
            "choose",
            "Tide sells surfboards. During Friday’s sale, checkout took up to 11 seconds.",
            "Which fix should we test before the next sale?",
            "Test a read copy. Search accounts for 71% of the queries.",
            "The test waits. The shop stays open.",
            choices=["Read copy", "Bigger database"],
            evidence=[
                "sale.png",
                "A read copy leaves the database 28% busy. A larger database leaves 49%.",
            ],
        )
        ask(
            "Grove",
            "publish",
            "Grove prints photos. The studio has a new price list for spring.",
            "Publish the new print prices?",
            "Wait until the shop signs off the delivery fee.",
            "Customers still see winter prices.",
            evidence=["The shop checked all 12 print sizes."],
        )
        ask(
            "Harbour",
            "look",
            "Harbour sells ferry tickets. A new label shows the last departure.",
            "Is “Last ferry home” clear?",
            "Use “Last return ferry” to make the direction clear.",
            "The current label stays in place.",
        )
        ask(
            "Grove",
            "hands",
            "The studio printer now holds thicker paper.",
            "Check the margin on the test print.",
            "Look for a white strip on the left.",
            "The print run waits.",
            steps=["Print one proof.", "Check the left edge."],
            checked="the real screen",
        )
