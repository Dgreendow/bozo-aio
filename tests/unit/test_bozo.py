"""Bozo overlay: presence-driven quiet mode, the exempt-room exception, the
sleep entity, interior-door detection, and the speech choke point.

Pure Python — no Home Assistant runtime (see conftest.py / fakes.py)."""
import json

from fakes import FakeHass


def _setup(load, monkeypatch, **cfg):
    bozo = load("bozo")
    jc = load("jarvis_config")
    monkeypatch.setattr(jc, "get", lambda k, d=None: cfg.get(k, d))
    return bozo


def _hass(**states):
    h = FakeHass()
    for eid, st in states.items():
        h.states.set(eid.replace("__", "."), st)
    return h


BASE = dict(
    bozo_owner_person="person.dave",
    bozo_quiet_when_home=["person.carly"],
    bozo_location_sensor="sensor.dg_location",
    bozo_exempt_locations=["garage"],
)


# ── quiet mode ───────────────────────────────────────────────────────────────

def test_disabled_without_owner_is_always_normal(load, monkeypatch):
    b = _setup(load, monkeypatch)
    h = _hass(person__carly="home")
    assert b.quiet_mode(h)[0] == "normal"


def test_carly_home_is_quiet(load, monkeypatch):
    b = _setup(load, monkeypatch, **BASE)
    h = _hass(person__dave="home", person__carly="home", sensor__dg_location="kitchen")
    assert b.quiet_mode(h)[0] == "quiet"


def test_carly_home_but_dave_in_garage_is_garage_only(load, monkeypatch):
    b = _setup(load, monkeypatch, **BASE)
    h = _hass(person__dave="home", person__carly="home", sensor__dg_location="Garage")
    assert b.quiet_mode(h)[0] == "garage_only"


def test_owner_away_is_quiet_even_if_location_says_garage(load, monkeypatch):
    b = _setup(load, monkeypatch, **BASE)
    h = _hass(person__dave="not_home", person__carly="not_home", sensor__dg_location="garage")
    assert b.quiet_mode(h)[0] == "quiet"


def test_dave_alone_home_is_normal(load, monkeypatch):
    b = _setup(load, monkeypatch, **BASE)
    h = _hass(person__dave="home", person__carly="not_home", sensor__dg_location="kitchen")
    assert b.quiet_mode(h)[0] == "normal"


def test_unknown_owner_state_fails_open(load, monkeypatch):
    b = _setup(load, monkeypatch, **BASE)
    h = _hass(person__dave="unavailable", person__carly="home")
    assert b.quiet_mode(h)[0] == "normal"


def test_manual_switch_forces_quiet(load, monkeypatch):
    b = _setup(load, monkeypatch, bozo_quiet_entity="input_boolean.bozo_quiet", **BASE)
    h = _hass(person__dave="home", person__carly="not_home",
              input_boolean__bozo_quiet="on", sensor__dg_location="den")
    assert b.quiet_mode(h)[0] == "quiet"


# ── speaker filter (the announce choke point) ────────────────────────────────

def test_filter_passes_everything_when_normal(load, monkeypatch):
    b = _setup(load, monkeypatch, **BASE)
    h = _hass(person__dave="home", person__carly="not_home")
    spk = ["media_player.kitchen", "media_player.garage_right"]
    assert b.filter_speakers(h, spk, "briefing") == spk


def test_filter_silences_when_quiet(load, monkeypatch):
    b = _setup(load, monkeypatch, **BASE)
    h = _hass(person__dave="home", person__carly="home", sensor__dg_location="den")
    assert b.filter_speakers(h, ["media_player.kitchen"], "briefing") == []


def test_filter_keeps_only_garage_speaker_when_dave_in_garage(load, monkeypatch):
    b = _setup(load, monkeypatch, **BASE)
    h = _hass(person__dave="home", person__carly="home", sensor__dg_location="garage")
    spk = ["media_player.kitchen", "media_player.garage_right", "media_player.den"]
    assert b.filter_speakers(h, spk, "observer") == ["media_player.garage_right"]


def test_safety_and_direct_reply_always_pass(load, monkeypatch):
    b = _setup(load, monkeypatch, **BASE)
    h = _hass(person__dave="not_home", person__carly="home")
    spk = ["media_player.kitchen"]
    assert b.filter_speakers(h, spk, "hazard") == spk      # smoke / CO / water
    assert b.filter_speakers(h, spk, "reply") == spk       # you asked it something


def test_uncontexted_announcements_are_not_exempt(load, monkeypatch):
    # callers that pass no context default to "chat" — proactive, so gated
    b = _setup(load, monkeypatch, **BASE)
    h = _hass(person__dave="home", person__carly="home", sensor__dg_location="den")
    assert b.filter_speakers(h, ["media_player.kitchen"], "chat") == []


# ── sleep ────────────────────────────────────────────────────────────────────

def test_sleep_entity_drives_asleep(load, monkeypatch):
    b = _setup(load, monkeypatch, bozo_sleep_entity="input_boolean.everyone_in_bed")
    assert b.sleep_entity_state(_hass(input_boolean__everyone_in_bed="on")) is True
    assert b.sleep_entity_state(_hass(input_boolean__everyone_in_bed="off")) is False
    assert b.sleep_entity_state(_hass(input_boolean__everyone_in_bed="unavailable")) is None


def test_no_sleep_entity_means_no_opinion(load, monkeypatch):
    b = _setup(load, monkeypatch)
    assert b.sleep_entity_state(_hass()) is None
    assert b.legacy_sleep_inference() is False


# ── interior doors ───────────────────────────────────────────────────────────

def test_bathroom_doors_are_interior_by_name(load, monkeypatch):
    b = _setup(load, monkeypatch)
    h = _hass(binary_sensor__bathroom_door="on", binary_sensor__guest_bath_door="on")
    assert b.is_interior(h, "binary_sensor.bathroom_door") is True
    assert b.is_interior(h, "binary_sensor.guest_bath_door") is True


def test_exterior_doors_windows_and_garage_are_not_interior(load, monkeypatch):
    b = _setup(load, monkeypatch)
    h = _hass(binary_sensor__back_door_contact="on", binary_sensor__garage_door_contact="on",
              binary_sensor__bedroom_window="on", binary_sensor__porch_door="on")
    for eid in ("binary_sensor.back_door_contact", "binary_sensor.garage_door_contact",
                "binary_sensor.bedroom_window", "binary_sensor.porch_door"):
        assert b.is_interior(h, eid) is False, eid


def test_explicit_lists_override_name_guessing(load, monkeypatch):
    b = _setup(load, monkeypatch,
               bozo_interior_entities=["binary_sensor.basement_door"],
               bozo_exterior_entities=["binary_sensor.bathroom_door"])
    h = _hass()
    assert b.is_interior(h, "binary_sensor.basement_door") is True
    assert b.is_interior(h, "binary_sensor.bathroom_door") is False


def test_floor_plan_kind_is_honoured(load, monkeypatch):
    fp = json.dumps({"1f": [
        {"type": "door", "kind": "interior", "entity": "binary_sensor.den_door"},
        {"type": "door", "kind": "exterior", "entity": "binary_sensor.bath_slider"},
    ]})
    b = _setup(load, monkeypatch, floor_plan_elements=fp)
    h = _hass()
    assert b.is_interior(h, "binary_sensor.den_door") is True
    assert b.is_interior(h, "binary_sensor.bath_slider") is False


def test_non_door_entities_are_never_interior(load, monkeypatch):
    b = _setup(load, monkeypatch)
    assert b.is_interior(_hass(), "sensor.bathroom_temperature") is False


# ── identity ─────────────────────────────────────────────────────────────────

def test_assistant_name_defaults_to_bozo_and_is_configurable(load, monkeypatch):
    assert _setup(load, monkeypatch).assistant_name() == "Bozo"
    assert _setup(load, monkeypatch, assistant_name="Jeeves").assistant_name() == "Jeeves"


# ── event-only (battery / eufy) cameras ──────────────────────────────────────

def test_detection_sensor_labels(load, monkeypatch):
    b = _setup(load, monkeypatch)
    f = b.label_for_sensor
    assert f("binary_sensor.front_door_person_detected") == "person"
    assert f("binary_sensor.front_door_motion_detected") == "motion"
    assert f("binary_sensor.yard_pet_detected") == "pet"
    assert f("binary_sensor.driveway_vehicle_detected") == "vehicle"
    assert f("binary_sensor.doorbell_ringing") == "doorbell"
    assert f("binary_sensor.cam_thing", "motion") == "motion"      # device_class fallback
    # not detections
    assert f("binary_sensor.yard_sound_detected") is None
    assert f("binary_sensor.yard_crying_detected") is None
    assert f("binary_sensor.yard_battery_low") is None
    assert f("binary_sensor.spring_light") is None                 # "ring" inside a word


def test_match_motion_sensors_by_shared_device(load, monkeypatch):
    b = _setup(load, monkeypatch)
    rows = [
        ("camera.front", "devA", ""),
        ("binary_sensor.front_person_detected", "devA", ""),
        ("binary_sensor.front_motion_detected", "devA", ""),
        ("binary_sensor.front_battery_low", "devA", ""),            # same device, not a detection
        ("binary_sensor.back_motion_detected", "devB", ""),         # different device
        ("camera.back", "devB", ""),
    ]
    m = b.match_motion_sensors({"camera.front"}, rows)
    assert m == {
        "binary_sensor.front_person_detected": ("camera.front", "person"),
        "binary_sensor.front_motion_detected": ("camera.front", "motion"),
    }


def test_explicit_motion_map_wins(load, monkeypatch):
    b = _setup(load, monkeypatch)
    m = b.match_motion_sensors(set(), [], {"binary_sensor.garage_pir": "camera.garage"})
    assert m == {"binary_sensor.garage_pir": ("camera.garage", "motion")}


def test_event_only_explicit_and_exempt(load, monkeypatch):
    b = _setup(load, monkeypatch,
               bozo_cam_event_only=["camera.front", "camera.side"],
               bozo_cam_always_live=["camera.side"])
    assert b.event_only_cameras(_hass()) == {"camera.front"}


def test_motion_target_uses_config_map(load, monkeypatch):
    b = _setup(load, monkeypatch,
               bozo_cam_event_only=["camera.front"],
               bozo_cam_motion_map={"binary_sensor.front_pir": "camera.front"})
    b.reset_motion_cache()
    assert b.motion_target(_hass(), "binary_sensor.front_pir") == ("camera.front", "motion")
    assert b.motion_target(_hass(), "binary_sensor.unrelated") is None


def test_real_eufy_sdk_layout_name_matching(load, monkeypatch):
    """Dave's actual setup: eufy_sdk sensors live on separate devices from the
    cameras, with names like backyard_motion for camera.backyard_2."""
    b = _setup(load, monkeypatch)
    eufy_cams = ["camera.backdoor_doorbell", "camera.backyard_2", "camera.front_yard_2",
                 "camera.garage_3", "camera.hot_swap", "camera.kitchen", "camera.living_room_2"]
    rows = [(c, f"dev_{c}", "", "eufy_sdk") for c in eufy_cams]
    rows += [("camera.driveway_2", "dev_fr", "", "frigate")]
    sensors = [
        "binary_sensor.backdoor_doorbell_motion", "binary_sensor.backdoor_doorbell_person",
        "binary_sensor.backyard_motion", "binary_sensor.backyard_person",
        "binary_sensor.front_yard_person", "binary_sensor.garage_motion_2",
        "binary_sensor.garage_person", "binary_sensor.kitchen_person",
        "binary_sensor.living_room_motion", "binary_sensor.hot_swap_person",
        "binary_sensor.security_system_backdoor_doorbell_ringing",
        "binary_sensor.security_system_backdoor_doorbell_package",
    ]
    noise = [  # eufy_sdk sensors that are NOT detections
        "binary_sensor.backyard_streaming", "binary_sensor.backyard_charging",
        "binary_sensor.backyard_solar_connected24h", "binary_sensor.kitchen_streaming",
        "binary_sensor.backdoor_doorbell_chime_switch",
        "binary_sensor.security_system_backdoor_doorbell_connectivity",
        "binary_sensor.security_system_backdoor_doorbell_high_compression_encoding",
        "binary_sensor.security_system_kitchen_alarm", "binary_sensor.server_eufy_homebase2_alarm",
    ]
    rows += [(s, f"dev_s_{s}", "", "eufy_sdk") for s in sensors + noise]
    # a different integration's presence sensor in the garage must NOT trigger the eufy cam
    rows += [("binary_sensor.garage_presence_zone", "dev_esp", "occupancy", "esphome"),
             ("binary_sensor.garage_motion_other", "dev_esp", "motion", "esphome")]

    m = b.match_motion_sensors(eufy_cams, rows)
    assert m["binary_sensor.backyard_motion"] == ("camera.backyard_2", "motion")
    assert m["binary_sensor.backyard_person"] == ("camera.backyard_2", "person")
    assert m["binary_sensor.front_yard_person"] == ("camera.front_yard_2", "person")
    assert m["binary_sensor.garage_motion_2"] == ("camera.garage_3", "motion")
    assert m["binary_sensor.garage_person"] == ("camera.garage_3", "person")
    assert m["binary_sensor.kitchen_person"] == ("camera.kitchen", "person")
    assert m["binary_sensor.living_room_motion"] == ("camera.living_room_2", "motion")
    assert m["binary_sensor.hot_swap_person"] == ("camera.hot_swap", "person")
    assert m["binary_sensor.backdoor_doorbell_person"] == ("camera.backdoor_doorbell", "person")
    assert m["binary_sensor.security_system_backdoor_doorbell_ringing"] == ("camera.backdoor_doorbell", "doorbell")
    assert m["binary_sensor.security_system_backdoor_doorbell_package"] == ("camera.backdoor_doorbell", "package")
    for n in noise + ["binary_sensor.garage_presence_zone", "binary_sensor.garage_motion_other"]:
        assert n not in m, n


def test_in_bedroom_presence_sensor_is_not_a_sleep_signal(load, monkeypatch):
    load("bozo")
    bio = load("biometrics")
    assert bio._classify("binary_sensor.dave_in_bedroom_bayesian",
                         "Dave in Bedroom Bayesian", "", "occupancy") is None
    assert bio._classify("binary_sensor.dave_in_bed", "Dave in bed", "", "") == "sleep_state"


def test_volume_caps_parse_and_clamp(load, monkeypatch):
    b = _setup(load, monkeypatch,
               bozo_speaker_max_volume={"media_player.living_room_sonos_3": 25,
                                        "media_player.kitchen": 0.4})
    caps = b.volume_caps()
    assert caps["media_player.living_room_sonos_3"] == 0.25
    assert caps["media_player.kitchen"] == 0.4
    assert b.clamp_volume("media_player.living_room_sonos_3", 0.8) == 0.25
    assert b.clamp_volume("media_player.living_room_sonos_3", 0.1) == 0.1
    assert b.clamp_volume("media_player.other", 0.9) == 0.9


def test_volume_caps_empty_is_noop(load, monkeypatch):
    b = _setup(load, monkeypatch)
    assert b.volume_caps() == {}
    assert b.clamp_volume("media_player.x", 0.7) == 0.7


def test_trim_for_voice(load, monkeypatch):
    b = _setup(load, monkeypatch, bozo_voice_max_chars=60)
    short = "Four times four is sixteen."
    assert b.trim_for_voice(short) == short
    long = "Sentence one is here. Sentence two is a little longer than the first. Sentence three keeps going."
    out = b.trim_for_voice(long)
    assert len(out) <= 60 and out.endswith(".")
    b2 = _setup(load, monkeypatch, bozo_voice_max_chars=0)
    assert b2.trim_for_voice(long) == long


def test_voice_token_defaults(load, monkeypatch):
    b = _setup(load, monkeypatch)
    assert b.voice_max_tokens(512) == 160
    assert b.voice_tool_chars() == 2500
    b2 = _setup(load, monkeypatch, bozo_voice_max_tokens=0)
    assert b2.voice_max_tokens(512) == 512


def test_voice_full_context_default_off(load, monkeypatch):
    b = _setup(load, monkeypatch)
    assert b.voice_full_context() is False
    b2 = _setup(load, monkeypatch, bozo_voice_full_context=True)
    assert b2.voice_full_context() is True


def test_calculator_is_exact_and_safe(load):
    agent = load("agent")
    c = agent._safe_calc
    assert c("5*30") == 150
    assert c("5 x 30") == 150
    assert c("(12+8)/4") == 5
    assert c("2^10") == 1024
    for bad in ("__import__('os')", "open('x')", "2**9999", "a+1"):
        try:
            c(bad)
        except Exception:
            continue
        raise AssertionError(bad)


def test_camera_question_detection(load):
    agent = load("agent")
    f = agent._looks_like_camera_look
    for yes in ("What's going on in the driveway?",
                "Use the camera to look at the driveway and describe what you see",
                "Is anyone at the front door", "show me the backyard"):
        assert f(yes), yes
    for no in ("What's the weather outside", "Is the front door locked",
               "turn on the porch light", "what is 4x4",
               "close the garage door", "any packages at the front door",
               "what time is it", ""):
        assert not f(no), no


def test_camera_aliases(load, monkeypatch):
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[2] / "custom_components"
           / "jarvis" / "camera.py").read_text()
    a = src.index("def _alias_camera")
    b = src.index("def resolve_camera_entity")
    jc = load("jarvis_config")
    monkeypatch.setattr(jc, "get", lambda k, d=None: (
        {"driveway": "camera.driveway_2", "front yard": "camera.garage_3"}
        if k == "bozo_camera_aliases" else d))
    import types
    pkg = types.ModuleType("pkg")
    pkg.jarvis_config = jc
    ns = {"HomeAssistant": object}
    code = src[a:b].replace("from . import jarvis_config", "jarvis_config = _jc")
    ns["_jc"] = jc
    exec(code, ns)
    f = ns["_alias_camera"]
    h = FakeHass()
    h.states.set("camera.driveway_2", "idle")
    h.states.set("camera.garage_3", "idle")
    assert f(h, "driveway") == "camera.driveway_2"
    assert f(h, "the driveway camera") == "camera.driveway_2"
    assert f(h, "Front Yard") == "camera.garage_3"
    assert f(h, "backyard") is None
    assert f(FakeHass(), "driveway") is None


def test_manifest_is_valid():
    import json as _j
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    m = _j.loads((root / "custom_components" / "jarvis" / "manifest.json").read_text())
    assert m["domain"] == "jarvis" and m["version"].count(".") == 2
    assert _j.loads((root / "hacs.json").read_text())["name"]
