from custom_components.alpha_ems_manager.const import CONF_ALLOW_BATTERY_EXPORT
from .test_h3b_charge_discharge_across_midnight import _shape, FIRST

async def test_dbg(build_harness):
    rig = await build_harness(env={}, price_override=_shape(1.50, 0.60))
    rig.hass.config_entries.async_update_entry(rig.entry, options={**rig.entry.options, CONF_ALLOW_BATTERY_EXPORT: True})
    await rig.restart_ha()
    rig.inverter.soc = 80.0
    await rig.advance_to(FIRST)
    co = rig.coordinator
    orig = co._note_export_refusal
    def spy(*a, **k):
        print("DBG refusal", a)
        return orig(*a, **k)
    co._note_export_refusal = spy
    await rig.run_rounds(2)
    for _ in range(0):
        await rig.run_rounds(1)
        st = rig.hass.states.get("sensor.alpha_ems_control_state")
        print("DBG attrs", st.attributes.get("inhibit_reason"), st.attributes.get("authorization_refusal"), st.state)
