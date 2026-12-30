from . import harness as h
from .test_h3b_charge_discharge_across_midnight import _shape, FIRST

async def test_dbg(build_harness):
    rig = await build_harness(env={}, price_override=_shape(1.50, 0.60))
    rig.inverter.soc = 80.0
    await rig.advance_to(FIRST)
    rs = await rig.run_rounds(1)
    st = rig.hass.states.get("sensor.alpha_ems_lp_plan_series")
    print("DBG keys", list(st.attributes))
    for q in st.attributes["quarters"][:14]:
        print("DBG", q)
