"""
JARVIS — Sleep detection (v5.7.00, area-driven).

Determines whether Sam is asleep or napping. Rules (simple and explainable):

  SLEEPING =
    (occupancy in any bedroom-flagged area) AND (in quiet hours)
    OR
    (manual nap service still active)

User configures bedroom areas via a per-area toggle in the JARVIS options flow.
No ML, no opaque classifier.

Integrates with:
  - bedroom_areas: list of HA area_ids user flagged as bedrooms
  - observer_quiet_start / _end: the nightly quiet hours window
  - jarvis.nap service: manual override
"""
from __future__ import annotations

import logging
from datetime import datetime, time, timedelta
from typing import Iterable, Optional

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .audio_routing import is_any_bedroom_occupied

_LOGGER = logging.getLogger(__name__)


# Module-level manual nap override
_NAP_UNTIL: Optional[datetime] = None


def set_nap(duration_minutes: int = 30) -> None:
    """Called by jarvis.nap service — sets manual mute for N minutes."""
    global _NAP_UNTIL
    _NAP_UNTIL = dt_util.utcnow() + timedelta(minutes=duration_minutes)
    _LOGGER.info("JARVIS: manual nap for %d min until %s", duration_minutes, _NAP_UNTIL)


def clear_nap() -> None:
    """Explicit wake — cancels manual nap override."""
    global _NAP_UNTIL
    _NAP_UNTIL = None
    _LOGGER.info("JARVIS: manual nap cleared")


def _in_quiet_hours(quiet_start: str, quiet_end: str) -> bool:
    """Check if current local time is within the configured quiet window.
    Handles windows that cross midnight (e.g. 22:00 → 07:00)."""
    try:
        start = time.fromisoformat(quiet_start)
        end   = time.fromisoformat(quiet_end)
    except (ValueError, TypeError):
        _LOGGER.warning("invalid quiet hours '%s' -> '%s'", quiet_start, quiet_end)
        return False
    now_local = dt_util.now().time()
    if start <= end:
        return start <= now_local < end
    return now_local >= start or now_local < end


def is_sleeping(
    hass: HomeAssistant,
    *,
    bedroom_area_ids: Iterable[str] = (),
    quiet_start: str = "22:00",
    quiet_end: str = "07:00",
) -> tuple[bool, str]:
    """
    Return (sleeping, reason_string).

    Priority:
      1. Manual nap override (highest)
      2. Bedroom occupancy during quiet hours
      3. Otherwise not sleeping
    """
    global _NAP_UNTIL

    # Manual nap check
    if _NAP_UNTIL is not None:
        if dt_util.utcnow() < _NAP_UNTIL:
            minutes_left = (_NAP_UNTIL - dt_util.utcnow()).total_seconds() / 60
            return True, f"manual nap ({minutes_left:.0f}min remaining)"
        _NAP_UNTIL = None

    # Bozo: an entity you control decides "asleep" (e.g. a template that is on
    # only when everyone is in bed). Checked before anything that guesses.
    try:
        from . import bozo
        _sig = bozo.sleep_entity_state(hass)
        if _sig is not None:
            return _sig, "bozo sleep entity"
    except Exception:  # noqa: BLE001
        pass

    # Bozo: no sleep GUESSING of any kind unless bozo_sleep_inference is on —
    # that includes the wearable heuristic below, which pattern-matches entity
    # names and can mistake a presence sensor for a sleep signal. Only a manual
    # nap or your own bozo_sleep_entity (both handled above) can say "asleep".
    try:
        from . import bozo
        if not bozo.legacy_sleep_inference():
            return False, "awake (sleep guessing disabled)"
    except Exception:  # noqa: BLE001
        pass

    # Wearable sleep signal (v6.63.0) — if a biometric sleep entity is present
    # and enabled, it's stronger evidence than bedroom occupancy. Opt-in; returns
    # None when unavailable, so this is a no-op on systems without a wearable.
    try:
        from . import biometrics
        sig = biometrics.sleep_signal(hass)
        if sig is True:
            return True, "wearable reports asleep"
        if sig is False and not (bedroom_area_ids and _in_quiet_hours(quiet_start, quiet_end)):
            # wearable says awake and no strong occupancy signal → trust awake
            return False, "wearable reports awake"
    except Exception:
        pass

    # Bozo: bedroom-occupancy guessing is OFF by default (a dog, a late night,
    # someone asleep on the couch all fooled it). bozo_sleep_inference=true
    # restores the upstream behaviour.
    try:
        from . import bozo
        if not bozo.legacy_sleep_inference():
            return False, "awake (bedroom guessing disabled)"
    except Exception:  # noqa: BLE001
        pass

    # Bedroom + quiet hours
    if bedroom_area_ids and _in_quiet_hours(quiet_start, quiet_end):
        occupied, area_id = is_any_bedroom_occupied(hass, bedroom_area_ids)
        if occupied:
            return True, f"bedroom ({area_id}) occupied during quiet hours"

    return False, "awake"


def should_suppress(
    hass: HomeAssistant,
    *,
    urgency: str,
    bedroom_area_ids: Iterable[str] = (),
    quiet_start: str = "22:00",
    quiet_end: str = "07:00",
) -> tuple[bool, str]:
    """
    Should this announcement be suppressed due to sleep state?

    Critical NEVER suppresses (safety override).
    High:   audio suppressed, caller may still send push notification.
    Medium/Low: always suppressed when sleeping.
    """
    if urgency == "critical":
        return False, "critical urgency overrides sleep"

    sleeping, reason = is_sleeping(
        hass,
        bedroom_area_ids=bedroom_area_ids,
        quiet_start=quiet_start,
        quiet_end=quiet_end,
    )
    if sleeping:
        return True, reason
    return False, "awake"
