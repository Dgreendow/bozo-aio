"""Bozo overlay — household rules driven by Home Assistant entities.

This module is the whole of the fork's behaviour change, kept in one place so
merging upstream stays easy. Every other file only gets a small hook that calls
into here.

What it provides (all driven by config.json keys, all fail-open — any error
means "behave like upstream"):

* ``assistant_name()``      the name the assistant calls itself ("Bozo").
* ``quiet_mode()``          presence rules: nothing speaks when a listed person
                            is home, or when the owner is away, except in an
                            exempt room while the owner is in it.
* ``filter_speakers()``     applies those rules to a list of speakers. Called
                            from ``tts_helper.async_announce`` — the single
                            choke point for every spoken announcement.
* ``owner_area()``          the HA area the owner is in right now, from an
                            ESPresense-style location sensor (follow-me routing).
* ``sleep_entity_state()``  an HA entity you control decides "asleep"; the
                            bedroom-occupancy guessing is off by default.
* ``is_interior()``         interior doors never count as "left open" alerts or
                            as break-in entry points.

Config keys (all optional; defaults shown):

  assistant_name              "Bozo"
  bozo_owner_person           ""      person.dave   (empty = presence rules off)
  bozo_quiet_when_home        []      ["person.carly"]
  bozo_quiet_entity           ""      input_boolean that forces quiet when "on"
  bozo_location_sensor        ""      sensor.dg_location (room name, e.g. "garage")
  bozo_exempt_locations       ["garage"]  rooms that may still speak when quiet
  bozo_sleep_entity           ""      any entity; on/sleeping/asleep/true = asleep
  bozo_sleep_inference        false   true restores upstream bedroom guessing
  bozo_exterior_only          true    "left open" alerts for exterior openings only
  bozo_interior_entities      []      extra entity_ids to treat as interior
  bozo_exterior_entities      []      entity_ids to force-treat as exterior
  bozo_interior_keywords      see DEFAULT_INTERIOR_KEYWORDS
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Iterable, Optional

_LOGGER = logging.getLogger(__name__)

DEFAULT_NAME = "Bozo"

# Spoken announcements in these contexts are never silenced by quiet mode:
# safety (smoke / CO / water) and the person you are actively talking to.
SAFETY_CONTEXTS = frozenset({"hazard"})
USER_CONTEXTS = frozenset({"reply", "confirm", "test"})

DEFAULT_INTERIOR_KEYWORDS = (
    "bath", "bedroom", "closet", "pantry", "laundry", "interior",
    "hallway", "guest_room", "guest room",
)
_ON_VALUES = frozenset({"on", "true", "sleeping", "asleep", "home", "yes"})


# ─── config helpers ──────────────────────────────────────────────────────────

def _cfg(key: str, default: Any = None) -> Any:
    try:
        from . import jarvis_config
        value = jarvis_config.get(key, default)
        return default if value is None else value
    except Exception:  # noqa: BLE001 - never let config trouble break callers
        return default


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                value = json.loads(text)
            except Exception:  # noqa: BLE001
                value = text.split(",")
        else:
            value = text.split(",")
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    return []


def _norm(text: Any) -> str:
    """Lower-case, with spaces/underscores/dashes collapsed, for fuzzy room match."""
    return re.sub(r"[\s_\-]+", "", str(text or "").lower())


def _state(hass, entity_id: str) -> Optional[str]:
    if not entity_id:
        return None
    st = hass.states.get(entity_id)
    return None if st is None else str(st.state).lower()


# ─── identity ────────────────────────────────────────────────────────────────

def assistant_name() -> str:
    """What the assistant calls itself in prompts and replies."""
    return str(_cfg("assistant_name", DEFAULT_NAME) or DEFAULT_NAME)


# ─── quiet mode (presence rules) ─────────────────────────────────────────────

def owner_location(hass) -> str:
    """The owner's current room from the location sensor, or ''."""
    sensor = str(_cfg("bozo_location_sensor", "") or "")
    state = _state(hass, sensor)
    if not state or state in ("unknown", "unavailable", "none", "not_home"):
        return ""
    return state


def _owner_in_exempt_location(hass) -> bool:
    loc = _norm(owner_location(hass))
    if not loc:
        return False
    exempt = [_norm(x) for x in (_as_list(_cfg("bozo_exempt_locations", ["garage"])) or ["garage"])]
    return loc in exempt


def quiet_mode(hass) -> tuple[str, str]:
    """('normal' | 'quiet' | 'garage_only', reason).

    * manual switch ``bozo_quiet_entity`` on  → quiet
    * owner not home                          → quiet
    * a ``bozo_quiet_when_home`` person home  → quiet
    * quiet, but the owner is in an exempt room (and home) → exempt-room only
    Fails open to 'normal' on any error or unknown state.
    """
    try:
        forced = str(_cfg("bozo_quiet_entity", "") or "")
        owner = str(_cfg("bozo_owner_person", "") or "")
        reason = ""
        owner_state = _state(hass, owner) if owner else None
        if forced and _state(hass, forced) == "on":
            reason = "manual quiet switch is on"
        elif owner:
            if owner_state in (None, "unknown", "unavailable"):
                return "normal", "owner state unknown"
            if owner_state != "home":
                reason = "owner is away"
            else:
                for person in _as_list(_cfg("bozo_quiet_when_home", [])):
                    if _state(hass, person) == "home":
                        reason = f"{person} is home"
                        break
        if not reason:
            return "normal", "no quiet rule applies"
        owner_home = (owner_state == "home") if owner else True
        if owner_home and _owner_in_exempt_location(hass):
            return "garage_only", f"{reason}; owner is in {owner_location(hass)}"
        return "quiet", reason
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug("bozo quiet_mode failed open: %s", exc)
        return "normal", "error"


def _speaker_in_exempt_room(hass, speaker: str) -> bool:
    """True if this speaker lives in (or is named for) an exempt room."""
    exempt = [_norm(x) for x in (_as_list(_cfg("bozo_exempt_locations", ["garage"])) or ["garage"])]
    sid = _norm(speaker)
    if any(room and room in sid for room in exempt):
        return True
    try:
        from . import audio_routing
        area = audio_routing.entity_area(hass, speaker)
        if area:
            names = {_norm(area)}
            try:
                from homeassistant.helpers import area_registry as ar
                rec = ar.async_get(hass).async_get_area(area)
                if rec is not None:
                    names.add(_norm(rec.name))
            except Exception:  # noqa: BLE001
                pass
            return any(room in names for room in exempt)
    except Exception:  # noqa: BLE001
        pass
    return False


def filter_speakers(hass, speakers: Iterable[str], context: str = "") -> list[str]:
    """Apply the presence rules to a speaker list for this announcement.

    Safety and direct-reply contexts always pass. Everything else is dropped
    when quiet, or narrowed to the exempt room's speakers.
    """
    speakers = list(speakers)
    if context in SAFETY_CONTEXTS or context in USER_CONTEXTS:
        return speakers
    mode, why = quiet_mode(hass)
    if mode == "normal":
        return speakers
    if mode == "quiet":
        _LOGGER.debug("bozo: silenced [%s] (%s)", context, why)
        return []
    kept = [s for s in speakers if _speaker_in_exempt_room(hass, s)]
    _LOGGER.debug("bozo: exempt-room only [%s] (%s) %s -> %s", context, why, speakers, kept)
    return kept


# ─── follow-me routing ───────────────────────────────────────────────────────

def owner_area(hass) -> Optional[str]:
    """The HA area_id matching the owner's current room, or None."""
    loc = _norm(owner_location(hass))
    if not loc:
        return None
    try:
        from homeassistant.helpers import area_registry as ar
        for area in ar.async_get(hass).async_list_areas():
            if _norm(area.name) == loc or _norm(area.id) == loc:
                return area.id
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug("bozo owner_area lookup failed: %s", exc)
    return None


# ─── sleep ───────────────────────────────────────────────────────────────────

def sleep_entity_state(hass) -> Optional[bool]:
    """True/False from the configured sleep entity; None when none is set."""
    entity = str(_cfg("bozo_sleep_entity", "") or "")
    if not entity:
        return None
    state = _state(hass, entity)
    if state is None or state in ("unknown", "unavailable"):
        return None
    return state in _ON_VALUES


def legacy_sleep_inference() -> bool:
    """Upstream's 'someone is in a bedroom during quiet hours' guess. Off."""
    return bool(_cfg("bozo_sleep_inference", False))


# ─── interior vs exterior openings ───────────────────────────────────────────

_FP_CACHE: dict = {"raw": None, "kinds": {}}


def _walk(obj: Any):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _walk(v)


def _floorplan_kinds() -> dict[str, str]:
    """entity_id -> 'interior'/'exterior' from the placed floor-plan openings."""
    raw = _cfg("floor_plan_elements", "")
    if raw is _FP_CACHE["raw"] or raw == _FP_CACHE["raw"]:
        return _FP_CACHE["kinds"]
    kinds: dict[str, str] = {}
    try:
        data = json.loads(raw) if isinstance(raw, str) and raw else raw
        for node in _walk(data):
            ent = node.get("entity")
            kind = str(node.get("kind") or "").lower()
            if isinstance(ent, str) and ent and kind in ("interior", "exterior"):
                kinds[ent.lower()] = kind
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug("bozo floor-plan parse failed: %s", exc)
    _FP_CACHE["raw"] = raw
    _FP_CACHE["kinds"] = kinds
    return kinds


def exterior_only() -> bool:
    return bool(_cfg("bozo_exterior_only", True))


def is_interior(hass, entity_id: str) -> bool:
    """True if this is an INTERIOR door that should never alert as 'left open'
    or count as a break-in entry point. Windows and garage doors never are."""
    try:
        eid = str(entity_id or "").lower()
        if not eid:
            return False
        if eid in {x.lower() for x in _as_list(_cfg("bozo_exterior_entities", []))}:
            return False
        if eid in {x.lower() for x in _as_list(_cfg("bozo_interior_entities", []))}:
            return True
        kind = _floorplan_kinds().get(eid)
        if kind == "interior":
            return True
        if kind == "exterior":
            return False
        st = hass.states.get(entity_id) if hass is not None else None
        fname = (st.attributes.get("friendly_name") if st is not None else "") or ""
        dclass = (st.attributes.get("device_class") if st is not None else "") or ""
        name = f"{eid} {fname}".lower()
        if "garage" in name or "window" in name or dclass in ("window", "garage_door", "garage"):
            return False
        if "door" not in name and dclass not in ("door", "opening"):
            return False
        keywords = _as_list(_cfg("bozo_interior_keywords", list(DEFAULT_INTERIOR_KEYWORDS)))
        return any(k.lower() in name for k in keywords)
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug("bozo is_interior failed open: %s", exc)
        return False
