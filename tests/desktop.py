"""Desktop tests open real windows, start Office or send real key events. They run only with
REX_DESKTOP_TESTS=1, never for another value, such as 0."""
import os


def wanted(environ=None):
    environ = os.environ if environ is None else environ
    return environ.get("REX_DESKTOP_TESTS") == "1"


ON = wanted()
