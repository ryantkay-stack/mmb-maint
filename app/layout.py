"""The Ranstead layout: the floors, units, and Floor 1 rooms for the pilot building.

Used by the demo seed (fresh installs) and by "Apply Ranstead layout" on the
Locations page (existing installs). Floors 1–12 and the basement are unchanged.
"""

PROPERTY_NAME = "The Ranstead"
PROPERTY_ADDRESS = "1813 Ranstead St, Philadelphia, PA 19103"
BUILDING_NAME = "Main building"

# Units per floor. Floor 1 has no units. Floors 2–7 have nine; floors 8–12 have six.
UNITS_PER_FLOOR = {**{level: 9 for level in range(2, 8)}, **{level: 6 for level in range(8, 13)}}

# Rooms on Floor 1, with their room types from the location_type list.
FLOOR_1_ROOMS = [
    ("Mailroom", "Common area"),
    ("Elevator Lobby", "Common area"),
    ("Pet Wash Station", "Other"),
    ("ADA Bathroom", "Room"),
    ("Fire Control Center", "Room"),
    ("Trash Room", "Room"),
    ("Garage", "Parking"),
    ("Generator Room", "Mechanical room"),
    ("Coffee Shop", "Common area"),
]


def unit_slots() -> list[tuple[int, str]]:
    """Every unit in the building as (floor level, unit number), in order.
    Floor 7 has units 701–709 and floor 8 has units 801–806."""
    slots = []
    for level in sorted(UNITS_PER_FLOOR):
        for n in range(1, UNITS_PER_FLOOR[level] + 1):
            slots.append((level, f"{level}{n:02d}"))
    return slots
