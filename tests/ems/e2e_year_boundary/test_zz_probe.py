from .test_h6_h8_reports import *
async def test_probe(harness):
    store = harness.coordinator.finance_day_store
    for _ in range(h.ROUNDS + 2):
        r = (await harness.run_rounds(1))[0]
        st = r.local.strftime("%d-%m %H:%M")
        if st in ("31-12 23:45","01-01 00:00","01-01 00:15","02-01 00:00"):
            a = harness.six_figures()["attributes"]
            print("P", st, len(store.days()), a["six_figures_regime"], a["yesterday_ems_extra_eur"], a["yesterday_solar_benefit_eur"], a.get("yesterday_ems_extra_eur_reason"), a["year_ems_extra_eur"], a["last_year_netting_2026_ems_extra_eur"])
    rows=[decode_row(x) for x in store.rows()]
    print("P rows", [(x.date, x.plain_self_consumption_cost_eur, x.actual_net_cost_eur, x.cost_no_solar_no_battery_eur) for x in rows])
