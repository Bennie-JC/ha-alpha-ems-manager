"""Dashboard release-check helpers. Holds the one shared HA version constant."""

#: Home Assistant version installed by the pinned
#: ``pytest-homeassistant-custom-component`` in requirements-test.txt.
#: tests/test_dashboard_card_schema.py asserts it equals
#: ``homeassistant.const.__version__``. Import it; never redefine it.
RELEASE_CHECK_HA_VERSION = "2026.2.3"
