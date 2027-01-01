#!/usr/bin/env python3
"""Publish the tool records to the frontend, as data.

Each tool's record (``app.core.tools.TOOL_SPECS``) holds the facts about it
that are not a rule every tool follows: which tools start switched on, what
each exports to, which have rows of the whole community, and the kinds that
live inside each; the kinds something can wait on; the role keys of the
built-in tools; what a file of each
type exports as; the colours a new row's colour is picked from; the named
colors every color picker offers; a file theme's colors; the fonts every font menu offers; the
pattern of the word after ``#`` that names a kind in running text; the part
of running a community that adds each tool's community rows; the parts a
custom role on the member rung may hold; and the parts each kind of item page
lays out with. The frontend imports this file rather than copying those facts
by hand, so the two cannot drift.

Written beside the generated API types, by ``frontend/scripts/generate-api.sh``
after Orval has regenerated them (Orval empties that folder first), and
committed with them; ``scripts/ci/check codegen`` fails while it differs.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

# The surfaces live beside the community's model, whose module reads the
# settings: a dummy key lets them validate without a .env file, as the spec
# export does. Nothing here does any crypto.
os.environ.setdefault(
    "SECRET_KEY", "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0"
)

from app.core.cell_styles import CELL_STYLES
from app.core.file_types import FileType, export_formats
from app.core.fonts import FONTS
from app.core.palette import COLOR_PALETTE, PRESET_COLORS, PRESET_RAINBOW
from app.core.references import TRIGGER_WORD
from app.core.table_styles import TABLE_STYLES
from app.core.tool_set import BUILTIN_TOOLS
from app.core.tools import KINDS, TOOL_SPECS
from app.db.blocking import OPEN_FOR, OPEN_WHEN, UNSTARTED_WHEN
from app.models.platform.guild import (
    MEMBER_ROLE_SURFACES,
    AdminSurface,
    community_surface,
)
from app.models.platform.plugin_kind_code import ADOPTED_KIND_CODES
from app.models.tenant.initiative import PermissionKey
from app.schemas.color import THEME_SLOTS
from app.services.tenant.tool_layouts import DETAIL_PARTS

OUT = REPO_ROOT / "frontend" / "src" / "api" / "generated" / "tools.json"


def build() -> dict[str, object]:
    return {
        "tools": {
            tool.value: dataclasses.asdict(spec) for tool, spec in TOOL_SPECS.items()
        },
        # The kinds that live inside a tool, keyed by their wire name.
        "child_kinds": {
            kind.value: {
                field: getattr(kind, field)
                for field in (f.name for f in dataclasses.fields(kind))
                if field != "value"
            }
            for kind in KINDS.values()
            if kind.parent is not None
        },
        # The built-in kinds something can wait on to finish, and to start.
        "finishing_kinds": [
            BUILTIN_TOOLS.table_kinds[table] for table in (*OPEN_WHEN, *OPEN_FOR)
        ],
        "starting_kinds": [
            BUILTIN_TOOLS.table_kinds[table] for table in UNSTARTED_WHEN
        ],
        # Every role key of the built-in tools: each tool's pair, and the
        # capabilities inside one. A tool plug-in's are its kind's.
        "permission_keys": [key.value for key in PermissionKey],
        # What a file of each type exports as, in the order offered: the
        # editor's formats for its own types, the stored file for the rest.
        "file_types": {
            file_type.value: {"export_formats": list(export_formats(file_type))}
            for file_type in FileType
        },
        # The colours a new row's colour is picked from.
        "colors": list(COLOR_PALETTE),
        # The named colors every picker offers, most wanted first, and the
        # order a picker shows them in.
        "preset_colors": [dataclasses.asdict(preset) for preset in PRESET_COLORS],
        "preset_rainbow": list(PRESET_RAINBOW),
        # A file theme's colors, in the order a picker shows them, each with
        # its steps and what it is in the brand.
        "theme_slots": [
            {"role": slot.role, "brand": slot.brand, "steps": dict(slot.steps)}
            for slot in THEME_SLOTS
        ],
        # The cell styles a spreadsheet offers, in the gallery's order, each
        # with its group and the look it sets.
        "cell_styles": [dataclasses.asdict(style) for style in CELL_STYLES],
        # The table styles documents and spreadsheets offer, each with its look,
        # its color and what it sets on each part of a table.
        "table_styles": [dataclasses.asdict(style) for style in TABLE_STYLES],
        # The typefaces the font menus offer, in order, each with the CSS that
        # draws it.
        "fonts": [{"name": name, "family": family} for name, family in FONTS.items()],
        # The word after ``#`` that names a kind in running text, as a pattern.
        "trigger_word": TRIGGER_WORD,
        # The kinds of a tool that moved out of Initiative into a plug-in,
        # which the tool's old pages lead to.
        "moved_kinds": list(ADOPTED_KIND_CODES),
        # The part of running a community whose holders add the community's
        # own rows of each tool that has them.
        "community_surfaces": {
            tool.value: community_surface(tool).value
            for tool in TOOL_SPECS
            if tool.spec.community_rows
        },
        # The parts of running a community a custom role on the member rung
        # may hold, in the order every part is listed.
        "member_role_surfaces": [
            surface.value for surface in AdminSurface if surface in MEMBER_ROLE_SURFACES
        ],
        # The parts each kind of item page lays out with: a form part where
        # it can ask a form about its item, say.
        "detail_parts": {kind: sorted(parts) for kind, parts in DETAIL_PARTS.items()},
    }


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
