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


# ─── voice brevity ───────────────────────────────────────────────────────────

def voice_max_tokens(default: int) -> int:
    """Token budget for a spoken (satellite) reply: bozo_voice_max_tokens, 0=off."""
    try:
        v = int(_cfg("bozo_voice_max_tokens", 160))
    except (TypeError, ValueError):
        return default
    return v if v > 0 else default


def voice_full_context() -> bool:
    """True restores the full house snapshot on voice turns (default False)."""
    return bool(_cfg("bozo_voice_full_context", False))


def voice_tool_chars() -> int:
    """Max characters of any single tool result shown to the model on a voice
    turn (bozo_voice_tool_chars, 0 = unlimited)."""
    try:
        return max(0, int(_cfg("bozo_voice_tool_chars", 2500)))
    except (TypeError, ValueError):
        return 2500


def trim_for_voice(text: str) -> str:
    """Cut a spoken reply at a sentence boundary near bozo_voice_max_chars
    (default 280; 0 = off)."""
    try:
        limit = int(_cfg("bozo_voice_max_chars", 280))
    except (TypeError, ValueError):
        limit = 280
    text = str(text or "").strip()
    if limit <= 0 or len(text) <= limit:
        return text
    window = text[:limit]
    cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "),
              window.rfind("\n"))
    if cut >= int(limit * 0.4):
        return window[:cut + 1].strip()
    return window.rsplit(" ", 1)[0].rstrip(",;:") + "."


# ─── per-speaker volume caps ─────────────────────────────────────────────────

def volume_caps() -> dict:
    """{media_player entity_id: max volume 0..1} from bozo_speaker_max_volume.
    Values may be 0..1 or 1..100 (percent)."""
    raw = _as_map(_cfg("bozo_speaker_max_volume", {}))
    out: dict = {}
    for eid, v in raw.items():
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f > 1.0:
            f = f / 100.0
        out[str(eid).strip().lower()] = max(0.0, min(1.0, f))
    return out


def clamp_volume(entity_id: str, level: float) -> float:
    """Never exceed a speaker's configured cap (used by the ducking path)."""
    cap = volume_caps().get(str(entity_id).lower())
    return level if cap is None else min(level, cap)


async def apply_volume_caps(hass, speakers: Iterable[str], text: str = "") -> None:
    """Before speech: lower any capped speaker that is louder than its cap, then
    put it back afterwards (only if nobody touched it meanwhile). Fails open."""
    try:
        caps = volume_caps()
        if not caps:
            return
        import asyncio
        for eid in list(speakers):
            cap = caps.get(str(eid).lower())
            st = hass.states.get(eid)
            if cap is None or st is None:
                continue
            try:
                cur = float(st.attributes.get("volume_level"))
            except (TypeError, ValueError):
                continue
            if cur <= cap + 0.005:
                continue
            await hass.services.async_call(
                "media_player", "volume_set",
                {"entity_id": eid, "volume_level": cap}, blocking=True)

            async def _restore(eid=eid, cap=cap, cur=cur):
                try:
                    await asyncio.sleep(max(6.0, len(text) * 0.08 + 4.0))
                    now = hass.states.get(eid)
                    lvl = float(now.attributes.get("volume_level")) if now else None
                    if lvl is not None and abs(lvl - cap) < 0.02:
                        await hass.services.async_call(
                            "media_player", "volume_set",
                            {"entity_id": eid, "volume_level": cur}, blocking=True)
                except Exception:  # noqa: BLE001
                    pass
            hass.async_create_task(_restore())
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug("bozo volume cap skipped: %s", exc)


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


# ─── event-only cameras (battery / Wi-Fi cams that don't stream) ─────────────
#
# Eufy-style cameras sleep between events: a live stream is a black screen and
# wakes the battery. Treat them as "event-only": never part of the Command
# Center patrol, shown as a snapshot when they detect something, and their
# motion/person/pet sensors drive the same ``jarvis_camera_event`` the panel
# already focuses on for Frigate and Nest.
#
#   bozo_cam_event_only            []     camera entity_ids that are event-only
#   bozo_cam_event_only_auto       true   also treat every camera from the
#   bozo_cam_event_only_platforms  ["eufy_security", "eufy_sdk"]   platforms below as such
#   bozo_cam_always_live           []     camera entity_ids to exempt from both
#   bozo_cam_motion_map            {}     {"binary_sensor.x": "camera.y"} explicit
#                                         (otherwise: sensors on the camera's device)

# Words in a binary_sensor entity_id that mean "something was detected", mapped
# to the label shown on the panel (and matched by bozo_cam_ignore_labels).
_DETECT_WORDS = (
    ("person", "person"), ("human", "person"), ("people", "person"),
    ("vehicle", "vehicle"), ("car", "vehicle"),
    ("package", "package"),
    ("doorbell", "doorbell"), ("ringing", "doorbell"), ("ring", "doorbell"),
    ("dog", "dog"), ("cat", "cat"), ("pet", "pet"),
    ("motion", "motion"),
)
# Only these may match inside a longer word ("person_detected" → tokens already
# split it; this catches run-together names like "motiondetected"). Short words
# ("ring", "car", "cat") must be whole tokens so "spring" isn't a doorbell.
_SUBSTRING_OK = frozenset({"person", "vehicle", "package", "doorbell", "motion"})
# ...but not these, even if a camera device has them.
_NOT_DETECT = ("sound", "crying", "battery", "charging", "connected", "connected24h",
               "connectivity", "streaming", "encoding", "compression", "chime", "solar",
               "switch", "alarm", "low", "tamper", "wifi", "update", "online", "lock",
               "enabled")


def label_for_sensor(entity_id: str, device_class: str = "") -> Optional[str]:
    """Detection label for a binary_sensor on a camera device, or None if it
    isn't a detection sensor. Pure (no HA)."""
    name = str(entity_id or "").lower().split(".", 1)[-1]
    tokens = re.split(r"[^a-z0-9]+", name)
    if any(t in _NOT_DETECT for t in tokens):
        return None
    for word, label in _DETECT_WORDS:
        if word in tokens or (word in _SUBSTRING_OK and word in name):
            return label
    if str(device_class or "").lower() in ("motion", "occupancy", "moving"):
        return "motion"
    return None


def _base_name(entity_id: str) -> str:
    """'camera.backyard_2' -> 'backyard' (HA appends _2/_3 on name clashes)."""
    return re.sub(r"_\d+$", "", str(entity_id).lower().split(".", 1)[-1])


def match_motion_sensors(event_only: Iterable[str], rows: Iterable[tuple],
                         explicit: Optional[dict] = None) -> dict:
    """{sensor_entity_id: (camera_entity_id, label)}.

    ``rows`` are (entity_id, device_id, device_class[, platform]) for every
    registry entity. A detection sensor belongs to an event-only camera when they
    share a device; failing that, when (platform known) it is from the same
    integration and its name starts with the camera's name — eufy keeps the
    sensors on separate devices ("backyard_motion" for camera.backyard_2, and
    "security_system_backdoor_doorbell_ringing" for the doorbell). ``explicit``
    entries ({sensor: camera}) always win. Pure (no HA)."""
    event_only = {str(c).lower() for c in event_only}
    norm = []
    for r in rows:
        e, d, dc = str(r[0]).lower(), r[1], r[2]
        p = str(r[3]).lower() if len(r) > 3 and r[3] else ""
        norm.append((e, d, dc, p))
    cam_device = {e: d for e, d, _, _ in norm if e in event_only and d}
    cam_platform = {e: p for e, _, _, p in norm if e in event_only and p}
    other_cam_devices = {d for e, d, _, _ in norm
                         if e.startswith("camera.") and e not in event_only and d}
    by_device: dict = {}
    for cam, dev in cam_device.items():
        by_device.setdefault(dev, []).append(cam)
    bases = sorted(((_base_name(c), c) for c in event_only), key=lambda x: -len(x[0]))
    out: dict = {}
    for eid, dev, dclass, plat in norm:
        if not eid.startswith("binary_sensor."):
            continue
        if dev in by_device:
            label = label_for_sensor(eid, dclass)
            if label:
                out[eid] = (by_device[dev][0], label)
            continue
        if not plat or dev in other_cam_devices:
            continue
        label = label_for_sensor(eid, "")        # name only — never device_class here
        if not label:
            continue
        sname = eid.split(".", 1)[1]
        if sname.startswith("security_system_"):
            sname = sname[len("security_system_"):]
        for base, cam in bases:
            if base and sname.startswith(base + "_") and cam_platform.get(cam) == plat:
                out[eid] = (cam, label)
                break
    for sensor, cam in (explicit or {}).items():
        sensor, cam = str(sensor).lower(), str(cam).lower()
        out[sensor] = (cam, label_for_sensor(sensor) or "motion")
    return out


def _as_map(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _registry_rows(hass) -> list[tuple]:
    from homeassistant.helpers import entity_registry as er
    rows = []
    for ent in er.async_get(hass).entities.values():
        dclass = getattr(ent, "device_class", None) or getattr(ent, "original_device_class", None) or ""
        rows.append((ent.entity_id, ent.device_id, dclass, getattr(ent, "platform", "") or ""))
    return rows


def event_only_cameras(hass) -> set[str]:
    """Camera entity_ids that should never stream, only show on events."""
    try:
        explicit = {x.lower() for x in _as_list(_cfg("bozo_cam_event_only", []))}
        exempt = {x.lower() for x in _as_list(_cfg("bozo_cam_always_live", []))}
        auto: set[str] = set()
        if _cfg("bozo_cam_event_only_auto", True):
            platforms = {p.lower() for p in
                         (_as_list(_cfg("bozo_cam_event_only_platforms", ["eufy_security", "eufy_sdk"])) or ["eufy_security", "eufy_sdk"])}
            try:
                for eid, _dev, _dc, platform in _registry_rows(hass):
                    if eid.startswith("camera.") and platform.lower() in platforms:
                        auto.add(eid.lower())
            except Exception as exc:  # noqa: BLE001 - no registry (tests) → explicit only
                _LOGGER.debug("bozo event_only registry scan skipped: %s", exc)
        return (explicit | auto) - exempt
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug("bozo event_only_cameras failed open: %s", exc)
        return set()


_MOTION_CACHE: dict = {"at": None, "map": {}}


def motion_target(hass, sensor_entity_id: str) -> Optional[tuple[str, str]]:
    """(camera_entity_id, label) if this binary_sensor is a detection sensor for
    an event-only camera, else None. Cached ~2 min (it's called per state change)."""
    import time
    try:
        now = time.monotonic()
        if _MOTION_CACHE["at"] is None or now - _MOTION_CACHE["at"] > 120:
            rows = []
            try:
                rows = _registry_rows(hass)
            except Exception:  # noqa: BLE001
                pass
            _MOTION_CACHE["map"] = match_motion_sensors(
                event_only_cameras(hass), rows, _as_map(_cfg("bozo_cam_motion_map", {})))
            _MOTION_CACHE["at"] = now
        return _MOTION_CACHE["map"].get(str(sensor_entity_id).lower())
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug("bozo motion_target failed open: %s", exc)
        return None


def reset_motion_cache() -> None:
    _MOTION_CACHE["at"] = None
    _MOTION_CACHE["map"] = {}
