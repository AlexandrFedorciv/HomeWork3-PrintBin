"""Mocked print-project search (the "recipe search" of this agent). Material names match inventory names."""


class ToolError(Exception):
    pass


def _m(name, quantity, unit):
    return {"name": name, "quantity": quantity, "unit": unit}


PROJECTS = [
    {"id": "cable-clips", "name": "Desk cable clips (set of 8)", "hours": 2, "difficulty": "beginner", "tags": ["desk", "tech", "organizing"],
     "needs": [_m("pla filament", 40, "g")], "steps": ["Print flat, 0.2 mm layers, no supports", "Snap onto the desk edge"]},
    {"id": "phone-stand", "name": "Adjustable phone stand", "hours": 2.5, "difficulty": "beginner", "tags": ["desk", "tech"],
     "needs": [_m("pla filament", 60, "g"), _m("felt pad", 4, "pcs")], "steps": ["Print both parts lying flat", "Press the hinge together", "Stick felt pads under the base"]},
    {"id": "magnetic-tool-holder", "name": "Magnetic tool holder", "hours": 5, "difficulty": "beginner", "tags": ["workshop", "organizing", "wall"],
     "needs": [_m("pla filament", 120, "g"), _m("neodymium magnet 10x3", 6, "pcs"), _m("super glue", 2, "ml"), _m("wood screw 4x30", 2, "pcs")],
     "steps": ["Print the bar", "Glue magnets into the pockets", "Screw to the wall"]},
    {"id": "headphone-stand", "name": "Headphone stand", "hours": 7, "difficulty": "beginner", "tags": ["desk", "tech", "gift"],
     "needs": [_m("pla filament", 180, "g"), _m("felt pad", 3, "pcs")], "steps": ["Print upright with a brim", "Add felt pads to the base"]},
    {"id": "pi-case", "name": "Raspberry Pi 4 case", "hours": 4, "difficulty": "intermediate", "tags": ["tech", "electronics"],
     "needs": [_m("petg filament", 90, "g"), _m("m3 heat-set insert", 4, "pcs"), _m("m3 screw", 4, "pcs")],
     "steps": ["Print base and lid in PETG", "Melt the inserts in with a soldering iron", "Close with M3 screws"]},
    {"id": "spool-holder", "name": "Filament spool holder with bearings", "hours": 5, "difficulty": "intermediate", "tags": ["workshop", "printer-upgrade"],
     "needs": [_m("petg filament", 150, "g"), _m("608 bearing", 2, "pcs"), _m("m3 screw", 2, "pcs")],
     "steps": ["Print the arms and hub", "Press-fit the bearings", "Bolt together"]},
    {"id": "self-watering-planter", "name": "Self-watering planter", "hours": 8, "difficulty": "intermediate", "tags": ["home", "plants", "gift"],
     "needs": [_m("petg filament", 220, "g")], "steps": ["Print pot and reservoir in PETG (watertight)", "Use 3 walls, 20% infill"]},
    {"id": "drawer-grid", "name": "Drawer organizer grid (6 bins)", "hours": 10, "difficulty": "beginner", "tags": ["organizing", "home", "workshop"],
     "needs": [_m("pla filament", 300, "g")], "steps": ["Print bins in batches of 3", "Arrange in the drawer"]},
    {"id": "watch-strap", "name": "Flexible watch strap", "hours": 1, "difficulty": "advanced", "tags": ["wearable", "gift"],
     "needs": [_m("tpu filament", 15, "g")], "steps": ["Print slowly (20 mm/s) in TPU", "Fit the pins"]},
    {"id": "wall-hooks", "name": "Wall hook set (4 hooks)", "hours": 3, "difficulty": "beginner", "tags": ["home", "wall", "organizing"],
     "needs": [_m("petg filament", 50, "g"), _m("wood screw 4x30", 8, "pcs")], "steps": ["Print on their side for strength", "Screw into the wall"]},
    {"id": "kids-puzzle", "name": "Kids' animal puzzle", "hours": 3, "difficulty": "beginner", "tags": ["kids", "gift", "home"],
     "needs": [_m("pla filament", 80, "g")], "steps": ["Print with a color change at 2 mm", "Sand the edges"]},
    {"id": "headset-wall-mount", "name": "Under-desk headset hook", "hours": 1.5, "difficulty": "beginner", "tags": ["desk", "tech"],
     "needs": [_m("pla filament", 35, "g"), _m("wood screw 4x30", 2, "pcs")], "steps": ["Print upright", "Screw under the desk"]},
]

BY_ID = {p["id"]: p for p in PROJECTS}
MATERIALS = {"pla": "pla filament", "petg": "petg filament", "tpu": "tpu filament"}


def search_projects(query: str = "", max_hours: float | None = None, allowed_filaments: list[str] | None = None,
                    difficulty: str | None = None) -> dict:
    """Find print projects. query matches words in the name or tags; empty query lists everything that passes the filters."""
    allowed = None
    if allowed_filaments:
        unknown = [f for f in allowed_filaments if f.lower() not in MATERIALS]
        if unknown:
            raise ToolError(f"Unknown filament(s) {unknown}. Known: {', '.join(MATERIALS)}.")
        allowed = {MATERIALS[f.lower()] for f in allowed_filaments}
    words = [w for w in query.lower().replace(",", " ").split() if w not in {"and", "or", "for", "the", "a"}]

    def matches(p):
        text = (p["name"] + " " + " ".join(p["tags"])).lower()
        return ((not words or any(w in text for w in words))
                and (max_hours is None or p["hours"] <= max_hours)
                and (difficulty is None or p["difficulty"] == difficulty.lower())
                and (allowed is None or all(n["name"] in allowed for n in p["needs"] if n["name"].endswith("filament"))))

    found = [p for p in PROJECTS if matches(p)]
    if not found:
        tags = sorted({t for p in PROJECTS for t in p["tags"]})
        raise ToolError(f"No projects match query={query!r}, max_hours={max_hours}, filaments={allowed_filaments}, "
                        f"difficulty={difficulty}. Try fewer filters. Known tags: {', '.join(tags)}.")
    return {"projects": found}


def required_materials(project_ids):
    """Total materials needed for a set of projects, in base units: {name: (quantity, unit)}."""
    totals = {}
    for pid in project_ids:
        if pid not in BY_ID:
            raise ToolError(f"Unknown project id '{pid}'. Use ids from search_projects.")
        for n in BY_ID[pid]["needs"]:
            qty, _ = totals.get(n["name"], (0, n["unit"]))
            totals[n["name"]] = (qty + n["quantity"], n["unit"])
    return totals
