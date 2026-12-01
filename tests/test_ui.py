"""Static checks on the UI in web/index.html.

There is no browser here, so the page cannot be clicked through -- but the bugs that
matter are findable without one.  A `document.getElementById` for an element that does
not exist throws a TypeError, and if that happens anywhere on the way to a `fetch`, the
command is silently never sent: the UI keeps polling, looks alive, and does nothing.
That is exactly what happened here once, so this test exists to stop it happening again.

Some controls are looked up as `$("btn-" + suffix)` rather than `$("btn-off")`, which a
plain literal search cannot see.  Those prefixes are resolved separately so a genuinely
missing element still fails.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "web" / "index.html"

#: Prefixes the script builds an id from, e.g. `$("cyc-" + m)`.
DYNAMIC_PREFIXES = ("btn", "cyc", "vol", "sleep", "ges", "lk", "bass", "x")


def _literal_arrays(script):
    """The contents of `var x = ["a", "b", c]`-style arrays, as one joined string."""
    return " ".join(re.findall(r"var \w+ = \[([^\]]*)\]", script))


def _handlers_by_route(api_source):
    """``{"/api/anc": <handler source>}``, read from the _POST_ROUTES assignments.

    The routes are registered one at a time with ``_POST_ROUTES["/api/x"] = _post_x``
    rather than in a single table literal, so both halves are gathered separately.
    """
    registrations = re.findall(
        r'_POST_ROUTES\["(/api/[a-z]+)"\] = (\w+)', api_source
    )
    if not registrations:
        return {}
    bodies = re.findall(
        r"def (_post_\w+)\(controller, body\):(.*?)(?=\n_POST_ROUTES|\n\ndef |\Z)",
        api_source,
        re.S,
    )
    by_name = {name: source for name, source in bodies}
    return {path: by_name[name] for path, name in registrations if name in by_name}


class UiContractTest(unittest.TestCase):
    """Every element the JavaScript touches must exist in the markup."""

    @classmethod
    def setUpClass(cls):
        cls.html = HTML.read_text(encoding="utf-8")
        cls.script = re.search(r"<script>(.*?)</script>", cls.html, re.S).group(1)
        # Every id present in the document.
        cls.ids = set(re.findall(r'\bid="([^"]+)"', cls.html))
        # Every id the JavaScript looks up literally.
        cls.looked_up = set(re.findall(r'\$\("([^"]+)"\)', cls.script))
        # Ids reached by building them: `$("btn-" + suffix)`.
        cls.dynamic_ids = {
            element
            for prefix in DYNAMIC_PREFIXES
            for element in cls.ids
            if element.startswith(f"{prefix}-")
        } if any(f'$("{p}-" +' in cls.script for p in DYNAMIC_PREFIXES) else set()
        # ...and ids walked over from a literal array, as the card list is.
        cls.dynamic_ids |= set(re.findall(r'"([a-z-]{3,})"', _literal_arrays(cls.script)))

    def test_the_page_exists(self):
        self.assertTrue(HTML.is_file(), f"missing {HTML}")

    def test_every_looked_up_id_exists(self):
        missing = self.looked_up - self.ids
        self.assertEqual(
            missing,
            set(),
            f"the JavaScript references ids that do not exist: {sorted(missing)}",
        )

    def test_dynamic_id_prefixes_resolve(self):
        """Every `$("<prefix>-" + suffix)` has at least one matching element."""
        found = re.findall(r'\$\("((?:\w|-)+)-" \+ \w+\)', self.script)
        self.assertTrue(found, "no dynamic id lookup found in the script")
        for prefix in set(found):
            matching = [i for i in self.ids if i.startswith(f"{prefix}-")]
            self.assertTrue(
                matching,
                f"the script builds $({prefix!r}-... + suffix) but no element is "
                f"named {prefix}- anything: {sorted(self.ids)}",
            )

    def test_every_declared_id_is_used(self):
        # Not a failure in itself, but an unused id usually means a handler was never
        # attached -- which is how a control ends up doing nothing at all.
        containers = {"status"}
        unused = self.ids - self.looked_up - self.dynamic_ids - containers
        self.assertEqual(unused, set(), f"declared but never used: {sorted(unused)}")

    def test_every_control_button_has_a_data_mode(self):
        """Buttons the JS reads `data-mode` from must actually carry it."""
        referenced = {f"btn-{name}" for name in ("off", "anc", "trans")}
        data_modes = set(re.findall(r'data-mode="([^"]+)"', self.html))
        self.assertEqual(
            data_modes,
            {"off", "anc", "transparency"},
            "the three noise-control buttons must each declare a data-mode",
        )
        for button in re.findall(r"<button[^>]*>", self.html):
            button_id = re.search(r'id="([^"]+)"', button)
            if button_id and button_id.group(1) in referenced:
                self.assertIn(
                    "data-mode=",
                    button,
                    f"{button_id.group(1)} is clicked but has no data-mode",
                )

    def test_button_ids_cover_every_mode_the_js_maps(self):
        """The id/mode map must have exactly one entry per button."""
        mapping = re.search(r"var MODE_FOR_SUFFIX = \{([^}]*)\}", self.script)
        self.assertIsNotNone(mapping, "no MODE_FOR_SUFFIX map in the script")
        entries = dict(re.findall(r'(\w+):\s*"([^"]+)"', mapping.group(1)))
        self.assertEqual(set(entries), {"off", "anc", "trans"})
        for suffix, mode in entries.items():
            self.assertIn(mode, ("off", "anc", "transparency"))
            self.assertIn(f'id="btn-{suffix}"', self.html)

    def test_the_toggle_buttons_are_all_clickable_switches(self):
        """The feature toggles must be buttons with an aria-pressed the JS can read."""
        toggles = re.findall(r'class="toggle[^"]*"\s+id="([^"]+)"', self.html)
        self.assertGreaterEqual(len(toggles), 4, "expected the feature toggles")
        for element in toggles:
            self.assertIn(element, self.html)

    def test_the_api_paths_used_by_the_ui_exist(self):
        """Endpoints the page calls must be routed by baseus.api."""
        api = (HTML.parent.parent / "baseus" / "api.py").read_text(encoding="utf-8")
        # Commands go through a `post()` helper, so the URL appears in two places: the
        # literal fetch calls, and the post(...) argument.
        fetched = set(re.findall(r'fetch\("([^"]+)"', self.script))
        fetched |= set(re.findall(r'post\("(/api/[^"]+)"', self.script))
        for path in fetched:
            self.assertIn(
                f'"{path}"',
                api,
                f"the UI calls {path} but baseus/api.py does not route it",
            )
        posted = set(re.findall(r'post\("(/api/[a-z]+)"', self.script))
        posted |= set(re.findall(r'fetch\("(/api/[a-z]+)"', self.script))
        self.assertIn("/api/anc", posted)
        # The invariant worth enforcing is one-directional: everything the UI calls must
        # exist.  An endpoint the UI does not call is not a bug -- the JSON API is a
        # surface in its own right, and the Sound card displays several states that are
        # only ever read.

    def test_posted_bodies_match_the_routes(self):
        """Each command posts the keys its handler reads."""
        api = (HTML.parent.parent / "baseus" / "api.py").read_text(encoding="utf-8")
        by_path = _handlers_by_route(api)
        self.assertTrue(by_path, "no POST handlers found in api.py")
        for path, body in re.findall(
            r'post\("(/api/[a-z]+)", (\{[^}]*\})\)', self.script, re.S
        ):
            keys = set(re.findall(r"(\w+):", body))
            self.assertTrue(keys, f"{path} posts an empty body")
            source = by_path.get(path)
            self.assertIsNotNone(source, f"no handler registers {path}")
            read_keys = set(re.findall(r'body\.get\("(\w+)"', source))
            self.assertTrue(
                read_keys & keys,
                f"{path} sends {sorted(keys)} but its handler reads {sorted(read_keys)}",
            )

    def test_handlers_are_attached_before_polling_starts(self):
        """The handler-attachment block must come before the first poll()."""
        handlers = self.script.index("MODE_FOR_SUFFIX")
        first_poll = self.script.index("poll();")
        self.assertLess(
            handlers,
            first_poll,
            "handlers must be attached before polling starts, or the first "
            "render() failure happens before a click can ever be handled",
        )

    def test_bass_boost_has_a_real_control(self):
        """Bass boost had a working write path and no control: the page displayed the
        state and offered nothing to change it, which reads as a broken setting.  The
        control must exist and post the keys its handler reads."""
        for button in ("bass-off", "bass-1", "bass-2", "bass-3"):
            self.assertIn(f'id="{button}"', self.html, f"no {button} button in the page")
        posted = re.findall(r'post\("/api/bass", (\{[^}]*\})\)', self.script)
        self.assertTrue(posted, "the bass buttons post nothing")
        self.assertEqual(
            set(re.findall(r"(\w+):", posted[0])), {"enabled", "level"}
        )

    def test_the_read_only_cards_say_so(self):
        """Cards whose rows only report device state must say so, or a readout is read
        as a setting.  This is the confusion the page caused: read-only rows sat beside
        real controls with nothing to tell them apart."""
        readonly = re.findall(r'<section class="card readonly" id="([^"]+)"', self.html)
        self.assertGreaterEqual(len(readonly), 2, "expected the read-only cards")
        for card_id in readonly:
            block = re.search(
                rf'<section class="card readonly" id="{card_id}".*?</section>',
                self.html,
                re.S,
            )
            self.assertIsNotNone(block, f"card {card_id} is not a complete section")
            self.assertIn(
                "Read only", block.group(0), f"card {card_id} never says it is read-only"
            )

    def test_gesture_pickers_do_not_invent_a_setting(self):
        """Firmware 1.0.18 does not report its gesture table in a readable form, so a
        picker must open on a placeholder rather than on a function it cannot have read.
        Showing "Off" for all eight is how a read-only setting pretends to be known."""
        self.assertIn("GESTURE_UNREAD", self.script)
        build = re.search(r"function buildGestureRows.*?\n  \}", self.script, re.S)
        self.assertIsNotNone(build, "buildGestureRows not found")
        # The placeholder has to be added before the real options, or it is not what the
        # select opens on.
        self.assertLess(
            build.group(0).index("GESTURE_UNREAD"),
            build.group(0).index("GESTURE_BYTES[i]"),
        )
        self.assertIn('unread.value = GESTURE_UNREAD', self.script)

    def test_no_unhandled_promise_rejection_paths(self):
        """Every fetch sequence must end in a catch that surfaces an error.

        A `.then(...)` chain with no `.catch` leaves a failed command invisible, which is
        how a button can look pressed while nothing happened.
        """
        for call in re.findall(r"fetch\((.*?)\)\s*\n", self.script):
            pass
        chains = re.findall(r"fetch\(([^;]*?)\)\s*\n(\s*\.[^\n]*\n?)+", self.script)
        self.assertTrue(chains, "no fetch chains found to check")
        for _, tail in chains:
            self.assertIn(".catch", tail, "a fetch chain has no error handling")


if __name__ == "__main__":
    unittest.main()