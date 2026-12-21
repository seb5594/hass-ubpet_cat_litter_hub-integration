"""The first login searches the server's other app profiles only after an unambiguous answer."""

import logging

import pytest
from test_history import load

setup = load("account_setup")
http = load("cloud_http")
BASE = {"account": "owner@example.test", "password": "pw", "app_key": "selected-key", "device_id": "install",
        "base_url": "https://eu.example.test", "app_id": "selected", "product": "model", "area_code": "DE"}
ALTERNATIVES = [{"app_id": "second", "app_key": "second-key"}, {"app_id": "third", "app_key": "third-key"}]


def fake_client(monkeypatch, answers, *, device_failure=None, device_calls=None):
    """Map each app ID to the exception its login raises, or ``None`` for success."""
    tried = []

    class Client:
        def __init__(self, **connection):
            self.app_id, self.account, self.area_code = connection["app_id"], connection["account"], "86"

        def login(self):
            tried.append(self.app_id)
            if answers.get(self.app_id):
                raise answers[self.app_id]

        def get_devices(self):
            if device_calls is not None:
                device_calls.append(self.app_id)
            if device_failure is not None:
                raise device_failure
            return [{"serialNumber": self.app_id}]

    monkeypatch.setattr(setup, "UbpetClient", Client)
    return tried


def test_selected_profile_is_kept_when_it_works(monkeypatch):
    tried = fake_client(monkeypatch, {})
    data, devices = setup.connect(BASE, ALTERNATIVES)
    assert tried == ["selected"] and data["app_id"] == "selected" and devices == [{"serialNumber": "selected"}]


def test_unknown_account_moves_on_to_the_next_profile(monkeypatch):
    tried = fake_client(monkeypatch, {"selected": http.UbpetAccountNotFoundError(400, {"code": 2004}),
                                      "second": http.UbpetAppRejectedError(400, {"code": 2013})})
    data, _ = setup.connect(BASE, ALTERNATIVES)
    assert tried == ["selected", "second", "third"]
    assert (data["app_id"], data["app_key"], data["area_code"]) == ("third", "third-key", "86")


def test_password_rejection_stops_the_search(monkeypatch):
    tried = fake_client(monkeypatch, {"selected": http.UbpetAccountNotFoundError(400, {"code": 2004}),
                                      "second": http.UbpetAuthenticationError(400, {"code": 2002})})
    with pytest.raises(http.UbpetAuthenticationError):
        setup.connect(BASE, ALTERNATIVES)
    assert tried == ["selected", "second"]


def test_the_selected_profile_answer_is_reported_when_nothing_matches(monkeypatch):
    first = http.UbpetAccountNotFoundError(400, {"code": 2004})
    fake_client(monkeypatch, {"selected": first, "second": http.UbpetAppRejectedError(400, {"code": 2013}),
                              "third": http.UbpetAppRejectedError(400, {"code": 2013})})
    with pytest.raises(http.UbpetAccountNotFoundError) as raised:
        setup.connect(BASE, ALTERNATIVES)
    assert raised.value is first


def setup_messages(caplog):
    return [record.getMessage() for record in caplog.records if record.name == setup.__name__]


def test_debug_logs_existing_fallback_and_credential_rejection(monkeypatch, caplog):
    tried = fake_client(monkeypatch, {
        "selected": http.UbpetAppRejectedError(400, {"code": 2013}),
        "second": http.UbpetAuthenticationError(401, {"code": 2002}),
    })
    with caplog.at_level(logging.DEBUG, logger=setup.__name__), pytest.raises(http.UbpetAuthenticationError):
        setup.connect(BASE, ALTERNATIVES)
    assert tried == ["selected", "second"]
    assert setup_messages(caplog) == [
        "Account setup failed: stage=login http_status=400 vendor_code=2013",
        "Account setup failed: stage=login http_status=401 vendor_code=2002",
    ]


@pytest.mark.parametrize("code", ["secret-token", 987654, {"account": "private-email"}, True])
def test_debug_log_omits_raw_codes_and_response_fields(monkeypatch, caplog, code):
    failure = http.UbpetApiError(403, {
        "code": code, "token": "private-token", "account": "private-email", "password": "private-password",
    })
    tried = fake_client(monkeypatch, {"selected": failure})
    with caplog.at_level(logging.DEBUG, logger=setup.__name__), pytest.raises(http.UbpetApiError) as raised:
        setup.connect(BASE, ALTERNATIVES)
    assert raised.value is failure
    assert tried == ["selected"]
    assert setup_messages(caplog) == [
        "Account setup failed: stage=login http_status=403 vendor_code=unrecognized",
    ]
    assert all(record.exc_info is None for record in caplog.records if record.name == setup.__name__)


def test_device_list_failure_does_not_restart_the_login(monkeypatch, caplog):
    failure = http.UbpetAccountNotFoundError(400, {"code": 2004, "serialNumber": "private-serial"})
    listed = []
    tried = fake_client(monkeypatch, {}, device_failure=failure, device_calls=listed)
    with caplog.at_level(logging.DEBUG, logger=setup.__name__), pytest.raises(http.UbpetAccountNotFoundError) as raised:
        setup.connect(BASE, ALTERNATIVES)
    assert raised.value is failure
    assert tried == listed == ["selected"]
    assert setup_messages(caplog) == [
        "Account setup failed: stage=device_list http_status=400 vendor_code=2004",
    ]


def test_transport_failure_has_no_request_details(monkeypatch, caplog):
    failure = OSError("private URL https://example.test/request?token=private")
    tried = fake_client(monkeypatch, {"selected": failure})
    with caplog.at_level(logging.DEBUG, logger=setup.__name__), pytest.raises(OSError) as raised:
        setup.connect(BASE, ALTERNATIVES)
    assert raised.value is failure
    assert tried == ["selected"]
    assert setup_messages(caplog) == [
        "Account setup failed: stage=login http_status=unavailable vendor_code=unavailable",
    ]


def test_setup_diagnostics_are_debug_only(monkeypatch, caplog):
    fake_client(monkeypatch, {"selected": http.UbpetApiError(401, {"code": 2002})})
    with caplog.at_level(logging.INFO, logger=setup.__name__), pytest.raises(http.UbpetApiError):
        setup.connect(BASE, ALTERNATIVES)
    assert not setup_messages(caplog)
