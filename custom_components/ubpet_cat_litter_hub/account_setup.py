"""First login of a new or changed account, independent of Home Assistant.

Regional app variants keep their accounts under their own app ID on the same server. When the
selected app profile gets an unambiguous "no such account" or "app not accepted" answer, the other
known app profiles of that server are tried. Any password rejection stops the search at once, so
no extra failed password attempts are produced. Other servers are never tried automatically.
"""

from __future__ import annotations

import logging

from .api import UbpetClient
from .cloud_http import UbpetAccountNotFoundError, UbpetApiError, UbpetAppRejectedError

_LOGGER = logging.getLogger(__name__)
# Only codes already recognized by the account API may be copied from a response.
_SETUP_VENDOR_CODES = frozenset({1009, 2002, 2004, 2006, 2010, 2011, 2013, 2014, 2019, 2042, 2342})


def _log_setup_failure(stage: str, failure: UbpetApiError | OSError) -> None:
    if not _LOGGER.isEnabledFor(logging.DEBUG):
        return
    status, code = "unavailable", "unavailable"
    if isinstance(failure, UbpetApiError):
        if type(failure.status) is int and 100 <= failure.status <= 599:
            status = failure.status
        if isinstance(failure.payload, dict) and "code" in failure.payload:
            raw_code = failure.payload["code"]
            code = raw_code if type(raw_code) is int and raw_code in _SETUP_VENDOR_CODES else "unrecognized"
    # Never interpolate the exception: it may contain response values or connection details.
    _LOGGER.debug("Account setup failed: stage=%s http_status=%s vendor_code=%s", stage, status, code)

# Entry fields handed to the REST client; mirrors const.CLIENT_KEYS plus the area code.
_CLIENT_FIELDS = ("account", "password", "app_key", "device_id", "base_url", "app_id", "product", "area_code")
_UNKNOWN_TO_THIS_APP = (UbpetAccountNotFoundError, UbpetAppRejectedError)


def connect(data: dict, alternative_apps: list[dict] | tuple = ()) -> tuple[dict, list]:
    """Log in and list the boxes.

    Returns the entry data that worked, including the account and area code the server accepted,
    and the device list. Raises the answer of the selected app profile if no profile knows the account.
    """
    first_failure = None
    for candidate in (data, *({**data, **app} for app in alternative_apps)):
        client = UbpetClient(**{key: candidate[key] for key in _CLIENT_FIELDS})
        try:
            client.login()
        except (UbpetApiError, OSError) as failure:
            _log_setup_failure("login", failure)
            # REMOVED: Catch only the fallback exceptions here; diagnostics now cover every safe failure.
            # except _UNKNOWN_TO_THIS_APP as failure:
            #     first_failure = first_failure or failure
            #     continue
            if isinstance(failure, _UNKNOWN_TO_THIS_APP):
                first_failure = first_failure or failure
                continue
            raise
        accepted = {**candidate, "account": client.account, "area_code": client.area_code}
        try:
            return accepted, client.get_devices()
        except (UbpetApiError, OSError) as failure:
            _log_setup_failure("device_list", failure)
            raise
    raise first_failure
