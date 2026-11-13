"""
Maintenance mode and feature kill-switches.

This is the practical implementation of "let the Super Administrator
switch the system off and back on from the dashboard." A literal
"turn off PostgreSQL" button isn't something an application can safely
expose to itself - the panel used to flip it back on would itself need the
database to authenticate the Super Administrator, which makes that button
a one-way door. What a kill-switch like this actually needs to do, and
what real production systems mean by it, is: put the application into
maintenance/read-only mode so ordinary users are safely locked out (or
locked to read-only) while the Super Administrator can still get in and
flip it back.

For that reason, this flag is deliberately stored in a local JSON file,
NOT in the database via SystemSetting - so it keeps working even if the
database is the exact thing that's unhealthy right now (which is often
when you most want a maintenance switch to still work).

Three levels:
    "off"        - normal operation (default).
    "read_only"  - GET requests proceed as normal; any POST/PUT/PATCH/
                   DELETE from a non-superadmin is rejected with 503. Lets
                   students keep viewing their dashboard/timetable while
                   you do maintenance, without risking new writes.
    "full"       - every request from a non-superadmin is rejected with
                   503, including reads. For more invasive maintenance.

Individual feature kill-switches (e.g. "pause new registrations" or
"pause PDF uploads") are stored the same way, as a flat dict of booleans,
so they can be flipped independently of the master maintenance level.
"""
import json
import os
import tempfile
import threading

# An RLock (re-entrant) on purpose: set_level() holds the lock while it reads the current state. With a plain Lock
# that second acquisition waited for itself forever, which froze the "switch level" request AND every other request
# (each request checks the maintenance state), so the Super Administrator saw the switch "refused".
_LOCK = threading.RLock()
_STATE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "instance", "maintenance_state.json")
LEVELS = ("off", "read_only", "full")

_DEFAULT_STATE = {
    "level": "off",  # off | read_only | full
    "message": "",
    "features": {
        "registration_enabled": True,
        "document_uploads_enabled": True,
        "pdf_uploads_enabled": True,  # legacy compatibility
        "quiz_taking_enabled": True,
    },
}


class MaintenanceStateError(RuntimeError):
    """The maintenance switch could not be saved (for example the server's disk is read-only)."""


def _fresh_default():
    return {**_DEFAULT_STATE, "features": dict(_DEFAULT_STATE["features"])}


def _write(state):
    """Write the state file atomically: a crash half-way leaves the old file, never a broken one."""
    directory = os.path.dirname(_STATE_FILE)
    try:
        os.makedirs(directory, exist_ok=True)
        handle, tmp_path = tempfile.mkstemp(prefix=".maintenance-", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(handle, "w") as f:
                json.dump(state, f, indent=2)
            os.replace(tmp_path, _STATE_FILE)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise MaintenanceStateError(f"The maintenance setting could not be saved: {exc.strerror or exc}") from exc


def _read():
    """Current state, merged with defaults. A missing or damaged file means normal operation."""
    try:
        with open(_STATE_FILE, "r") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            state = {}
    except (OSError, json.JSONDecodeError):
        state = {}
    merged = _fresh_default()
    merged.update({k: v for k, v in state.items() if k != "features"})
    # Backfill flags added in newer versions so an older saved file cannot crash a lookup.
    merged["features"] = {**_DEFAULT_STATE["features"], **(state.get("features") or {})}
    if merged.get("level") not in LEVELS:
        merged["level"] = "off"
    return merged


def get_state() -> dict:
    with _LOCK:
        return _read()


def set_level(level: str, message: str = ""):
    if level not in LEVELS:
        raise ValueError("level must be one of: off, read_only, full")
    with _LOCK:
        state = _read()
        state["level"] = level
        state["message"] = str(message or "")[:500]
        _write(state)
    return state


def set_feature(feature_name: str, enabled: bool):
    with _LOCK:
        state = _read()
        if feature_name not in state["features"]:
            raise ValueError(f"Unknown feature flag: {feature_name}")
        state["features"][feature_name] = bool(enabled)
        _write(state)
    return state


def is_feature_enabled(feature_name: str) -> bool:
    return get_state()["features"].get(feature_name, True)


def is_document_uploads_enabled() -> bool:
    """Read the generic flag, while honoring legacy state files that only contain the PDF flag."""
    state = get_state()
    features = state.get("features", {})
    if "document_uploads_enabled" in features:
        return bool(features["document_uploads_enabled"])
    return bool(features.get("pdf_uploads_enabled", True))
