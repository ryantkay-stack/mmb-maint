"""Starting values for the editable lists. These mirror mmb-default-lookups.md.

Administrators can rename, add, or deactivate any of them in the app. Loading
these again does not overwrite values that already exist.
"""

CLASSIFICATION = ["Corrective", "PM", "Other"]

TRADE = ["Electrical", "Plumbing", "HVAC", "Grounds", "Cleaning", "Contractor"]

REQUEST_SOURCE = [
    "Tenant call", "Tenant portal", "Inspection", "Staff observation",
    "Preventive maintenance", "Other",
]

LOCATION_TYPE = [
    "Floor", "Room", "Common area", "Mechanical room", "Roof", "Exterior", "Parking", "Other",
]

ASSET_TYPE = [
    # Power
    "Backup generator", "Electrical panel", "Diesel fire pump", "Transformer",
    "Lighting (common area)",
    # Heating and cooling
    "Hallway HVAC unit", "Split system (unit)", "Rooftop unit", "Central air handler",
    "Water heater", "Boiler", "Exhaust fan",
    # Life safety
    "Fire suppression system", "Fire alarm panel", "Smoke and CO detector",
    "Fire extinguisher", "Emergency lighting", "Door lock (managed)",
    # Vertical transport
    "Elevator",
    # Building operations
    "Roll-up door", "Trash chute", "Compactor", "Parking gate or access control",
    # Unit-level
    "Refrigerator", "Range or oven", "Dishwasher", "Washer", "Dryer", "W/D Combined", "Microwave",
    "Garbage disposal", "Thermostat",
    # Other
    "Plumbing fixture", "Irrigation system", "Pump",
]

FAILURE_CONDITION = [
    "Not cooling", "Not heating", "No power", "Leaking", "Clogged or backed up",
    "Not working", "Noisy or vibrating", "Odor", "Smoke or burning smell",
    "Will not lock or unlock", "Damaged", "Alarm or fault light", "Failed inspection",
    "Routine PM due",
]

FAILURE_MODE = [
    "Worn seal or gasket", "Tripped breaker", "Blown fuse", "Clogged filter",
    "Low refrigerant", "Failed capacitor", "Failed contactor", "Failed motor or fan",
    "Failed thermostat or control", "Failed igniter or pilot", "Sensor fault",
    "Corroded or damaged wiring", "Clogged drain or line", "Failed valve or fitting",
    "Failed pump", "Battery dead or weak", "Dirty or blocked coils", "Worn belt",
    "Lock mechanism failure", "Lock battery low", "Door or frame misaligned",
    "Water damage", "Cause unknown", "Scheduled maintenance (no fault)",
]

FAILURE_ACTION = [
    "Replaced part", "Repaired in place", "Cleaned", "Reset", "Adjusted or calibrated",
    "Tightened or secured", "Lubricated", "Charged refrigerant", "Replaced filter",
    "Replaced battery", "Cleared blockage", "Tested and verified",
    "Inspected, no action needed", "Referred to vendor",
    "Temporarily repaired (follow-up needed)",
    "Not repaired (parts ordered or deferred)",
]

DOCUMENT_CATEGORY = [
    "Manual", "Warranty", "Photo", "Invoice", "License", "Insurance",
    "Service record", "Inspection report", "Other",
]

# Suggested links: which failure modes are likely for each condition.
CONDITION_MODES = {
    "Not cooling": ["Clogged filter", "Low refrigerant", "Failed capacitor", "Dirty or blocked coils"],
    "Not heating": ["Failed igniter or pilot", "Failed thermostat or control", "Sensor fault"],
    "No power": ["Tripped breaker", "Blown fuse", "Failed contactor"],
    "Leaking": ["Worn seal or gasket", "Failed valve or fitting", "Clogged drain or line"],
    "Clogged or backed up": ["Clogged drain or line"],
    "Will not lock or unlock": ["Lock battery low", "Lock mechanism failure", "Door or frame misaligned"],
    "Alarm or fault light": ["Sensor fault", "Battery dead or weak", "Failed thermostat or control"],
    "Routine PM due": ["Scheduled maintenance (no fault)"],
}

# Suggested remedies for each failure mode.
MODE_ACTIONS = {
    "Worn seal or gasket": ["Replaced part", "Repaired in place"],
    "Tripped breaker": ["Reset", "Tested and verified"],
    "Blown fuse": ["Replaced part", "Tested and verified"],
    "Clogged filter": ["Replaced filter"],
    "Low refrigerant": ["Charged refrigerant", "Tested and verified"],
    "Failed capacitor": ["Replaced part"],
    "Failed contactor": ["Replaced part"],
    "Failed motor or fan": ["Replaced part"],
    "Failed thermostat or control": ["Replaced part", "Adjusted or calibrated"],
    "Failed igniter or pilot": ["Replaced part"],
    "Sensor fault": ["Adjusted or calibrated", "Replaced part"],
    "Corroded or damaged wiring": ["Repaired in place", "Replaced part"],
    "Clogged drain or line": ["Cleared blockage"],
    "Failed valve or fitting": ["Replaced part", "Tightened or secured"],
    "Failed pump": ["Replaced part"],
    "Battery dead or weak": ["Replaced battery"],
    "Dirty or blocked coils": ["Cleaned"],
    "Worn belt": ["Replaced part"],
    "Lock mechanism failure": ["Replaced part"],
    "Lock battery low": ["Replaced battery"],
    "Door or frame misaligned": ["Adjusted or calibrated", "Tightened or secured"],
    "Water damage": ["Repaired in place", "Referred to vendor"],
    "Cause unknown": ["Referred to vendor", "Inspected, no action needed"],
    "Scheduled maintenance (no fault)": ["Inspected, no action needed", "Lubricated", "Replaced filter"],
}

# Weekly walkthrough. Draft items; the business will confirm the real list.
WEEKLY_WALKTHROUGH = [
    "Lobby and entrances clear and clean",
    "Hallway lights working",
    "Trash chute room clear and clean",
    "Parking lot and exterior lighting working",
    "Mechanical room: no leaks, odors, or unusual noise",
    "Fire extinguishers and exit signs in place",
    "Roll-up doors operate correctly",
    "Grounds: debris cleared, walkways safe",
]

ALL_LISTS = {
    "classification": CLASSIFICATION,
    "trade": TRADE,
    "request_source": REQUEST_SOURCE,
    "location_type": LOCATION_TYPE,
    "asset_type": ASSET_TYPE,
    "failure_condition": FAILURE_CONDITION,
    "failure_mode": FAILURE_MODE,
    "failure_action": FAILURE_ACTION,
    "document_category": DOCUMENT_CATEGORY,
}
