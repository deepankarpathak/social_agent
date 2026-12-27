"""When a website starts failing, leave it alone for a while and use another one."""
import logging
import time

import requests

log = logging.getLogger("net")
COOLDOWN = 600
_resting = {}


def resting(name):
    return _resting.get(name, 0) > time.time()


def first_that_works(choices):
    """choices: [(service name, function)]. Returns the first non-empty result, or None."""
    for name, fetch in choices:
        if resting(name):
            continue
        try:
            result = fetch()
            if result:
                return result
        except requests.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else 0
            if code == 429 or code >= 500:  # throttled or down: skip it for ten minutes
                _resting[name] = time.time() + COOLDOWN
            log.warning("%s answered %s, trying the next source", name, code)
        except Exception as exc:
            log.warning("%s failed (%s), trying the next source", name, str(exc)[:120])
    return None
