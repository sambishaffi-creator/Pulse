"""Maintenance switch: it must never freeze, must persist, and must lock students out without locking out the owner."""
import json
import signal
import threading

import pytest

from app.extensions import db as _db
from app.models import Role
from app.services import maintenance as m
from tests.conftest import auth_headers, make_user


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "_STATE_FILE", str(tmp_path / "maintenance_state.json"))
    return tmp_path


def within(seconds, fn, *args):
    """Run fn in a thread; fail (instead of hanging the whole test run) if it does not finish."""
    out = {}
    def run():
        try:
            out["value"] = fn(*args)
        except BaseException as exc:                       # noqa: BLE001
            out["error"] = exc
    t = threading.Thread(target=run, daemon=True)
    t.start(); t.join(seconds)
    assert not t.is_alive(), f"{getattr(fn, '__name__', fn)} did not finish in {seconds}s (deadlock?)"
    if "error" in out:
        raise out["error"]
    return out.get("value")


# ---- the service ---------------------------------------------------------------------------------

def test_changing_the_level_finishes_and_is_remembered():
    state = within(5, m.set_level, "read_only", "Back at 6pm")
    assert state["level"] == "read_only"
    assert within(5, m.get_state)["level"] == "read_only" and m.get_state()["message"] == "Back at 6pm"
    within(5, m.set_level, "full", "")
    within(5, m.set_level, "off", "")
    assert m.get_state()["level"] == "off"


def test_the_lock_can_be_taken_again_by_the_same_thread():
    with m._LOCK:
        with m._LOCK:
            pass                                           # a plain Lock would freeze here


def test_feature_switches_finish_and_persist():
    within(5, m.set_feature, "registration_enabled", False)
    assert m.is_feature_enabled("registration_enabled") is False
    within(5, m.set_feature, "registration_enabled", True)
    assert m.is_feature_enabled("registration_enabled") is True
    with pytest.raises(ValueError):
        m.set_feature("does_not_exist", True)


def test_invalid_levels_are_refused_and_nothing_changes():
    with pytest.raises(ValueError):
        m.set_level("sideways")
    assert m.get_state()["level"] == "off"


def test_a_damaged_state_file_means_normal_operation():
    with open(m._STATE_FILE, "w") as f:
        f.write("{ this is not json")
    assert m.get_state()["level"] == "off"
    with open(m._STATE_FILE, "w") as f:
        json.dump({"level": "bogus"}, f)
    assert m.get_state()["level"] == "off"


def test_older_state_files_get_new_flags_filled_in():
    with open(m._STATE_FILE, "w") as f:
        json.dump({"level": "read_only", "features": {"registration_enabled": False}}, f)
    state = m.get_state()
    assert state["level"] == "read_only" and state["features"]["quiz_taking_enabled"] is True
    assert state["features"]["registration_enabled"] is False


def test_saving_is_atomic_and_leaves_no_temporary_files(isolated_state):
    m.set_level("read_only", "x")
    assert [p.name for p in isolated_state.iterdir()] == ["maintenance_state.json"]


def test_an_unwritable_location_is_reported_not_swallowed(tmp_path, monkeypatch):
    blocker = tmp_path / "file-not-a-folder"
    blocker.write_text("x")
    monkeypatch.setattr(m, "_STATE_FILE", str(blocker / "state.json"))
    with pytest.raises(m.MaintenanceStateError):
        m.set_level("full")


# ---- the routes ---------------------------------------------------------------------------------------

@pytest.fixture()
def boss(app):
    return make_user(_db, email="owner@example.com", role=Role.SUPERADMIN, is_protected=True)


class _Frozen(AssertionError):
    pass


def post_level(client, boss, level, message=""):
    """POST the switch, but fail (instead of hanging the whole test run) if the server freezes."""
    def on_alarm(signum, frame):
        raise _Frozen("the maintenance request did not finish in 10s (deadlock?)")
    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(10)
    try:
        return client.post("/api/superadmin/maintenance/level", headers=auth_headers(boss),
                           json={"level": level, "message": message})
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_the_superadmin_can_switch_between_all_levels(client, boss):
    for level in ("read_only", "full", "off", "read_only", "off"):
        resp = post_level(client, boss, level, "Short break")
        assert resp.status_code == 200, resp.get_data(as_text=True)
        assert resp.get_json()["state"]["level"] == level
        assert client.get("/api/superadmin/maintenance", headers=auth_headers(boss)).get_json()["level"] == level


def test_a_bad_level_is_a_400(client, boss):
    assert post_level(client, boss, "sideways").status_code == 400


def test_a_save_failure_is_a_clear_500(client, boss, monkeypatch):
    def broken(state):
        raise m.MaintenanceStateError("The maintenance setting could not be saved: Read-only file system")
    monkeypatch.setattr(m, "_write", broken)
    resp = post_level(client, boss, "full")
    assert resp.status_code == 500 and "could not be saved" in resp.get_json()["error"]


def test_only_the_superadmin_can_change_it(client):
    student = make_user(_db, email="s@example.com")
    assert client.post("/api/superadmin/maintenance/level", headers=auth_headers(student), json={"level": "full"}).status_code == 403
    assert m.get_state()["level"] == "off"


# ---- what students experience ----------------------------------------------------------------------------

def test_read_only_lets_students_read_but_not_write(client, boss):
    student = make_user(_db, email="s2@example.com")
    post_level(client, boss, "read_only", "Updating")
    assert client.get("/api/semesters", headers=auth_headers(student)).status_code == 200
    blocked = client.post("/api/semesters", headers=auth_headers(student), json={"semester_name": "X"})
    assert blocked.status_code == 503 and blocked.get_json()["maintenance"] is True and blocked.get_json()["error"] == "Updating"


def test_full_maintenance_blocks_students_but_never_the_owner(client, boss):
    student = make_user(_db, email="s3@example.com")
    post_level(client, boss, "full", "Big update")
    assert client.get("/api/semesters", headers=auth_headers(student)).status_code == 503
    assert client.get("/api/semesters", headers=auth_headers(boss)).status_code == 200
    assert client.get("/api/superadmin/maintenance", headers=auth_headers(boss)).status_code == 200
    assert post_level(client, boss, "off").status_code == 200                 # the owner can always switch it back
    assert client.get("/api/semesters", headers=auth_headers(student)).status_code == 200


def test_health_and_login_still_work_during_full_maintenance(client, boss):
    make_user(_db, email="s4@example.com", password="Passw0rd")
    post_level(client, boss, "full")
    assert client.get("/api/health").status_code == 200
    assert client.post("/api/auth/login", json={"email": "s4@example.com", "password": "Passw0rd"}).status_code == 200


def test_the_web_app_itself_is_not_locked_so_it_can_show_a_notice(client, boss):
    post_level(client, boss, "full")
    assert client.get("/login").status_code != 503
    assert client.get("/assets/anything.js").status_code != 503
