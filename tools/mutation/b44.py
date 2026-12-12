"""Break each beta.44 claim on purpose, and prove a named test notices.

A green suite is not evidence. A test that would also pass against the broken
implementation it exists to protect is decoration, and the only way to find out which
kind you have is to break the thing and watch. A surviving mutation means the test is
vacuous and **the test gets rewritten**; it never means the mutation gets weakened.

**Why an instrumentation release needs a table at all.** beta.44 changes no planner
decision — that is its hard release gate, and the neutrality digests prove it. What it
adds is measurement, and a measurement fails in the way a decision does not: silently,
plausibly, and in a number nobody can check against anything. Worse, these particular
numbers are the calibration set a later release will use to price a physical arm cycle,
so a quietly wrong figure here becomes a quietly wrong economic parameter there.

The ``A`` family (arm boundary and refused run) targeted the removed DP arm-plan
block and its deleted test file, so it was dropped; only the ``M`` family remains.

The ``M`` mutations attack the **two clocks and the attribution**. The live capture is
the reason: one arm measured 37.3 s at the vendor register and 91.7 s at the first tick
that saw it, and a single figure would have reported the vendor as 2.5x slower than it
is. The attribution guards are the other half — ambient production charging the pack, or
already crossing the meter, must never be read as proof that a dispatch started.
"""

from __future__ import annotations

MEAS = "tests/test_beta44_arm_measurement.py"

MUTATIONS: list[tuple[str, str, str, str, str]] = [
    # =====================================================================
    # M -- the two clocks, and attribution
    # =====================================================================
    (
        "M1: activation is timed from our own tick, merging the two clocks",
        "coordinator.py",
        '                open_arm["activation_latency_s"] = round(\n'
        "                    (changed - written).total_seconds(), 1\n"
        "                )",
        '                open_arm["activation_latency_s"] = round(\n'
        "                    (now - written).total_seconds(), 1\n"
        "                )",
        f"{MEAS}::test_the_two_clocks_are_measured_separately",
    ),
    (
        "M2: a register already active at the claim is timed as this arm's activation",
        "coordinator.py",
        "            and active\n            and not self._arm_saw_dispatch\n        ):",
        "            and active\n        ):",
        f"{MEAS}::test_a_dispatch_already_running_at_the_claim_proves_nothing",
    ),
    (
        "M3: a register predating the claim publishes a negative latency",
        "coordinator.py",
        "            elif changed < written:\n"
        '                open_arm["evidence"] = ARM_EVIDENCE_STALE_REGISTER',
        "            elif False:\n"
        '                open_arm["evidence"] = ARM_EVIDENCE_STALE_REGISTER',
        f"{MEAS}::test_a_register_predating_the_claim_is_refused",
    ),
    (
        "M4: observation no longer waits for proven ownership",
        "coordinator.py",
        "            and self._ownership_now(snapshot, now) == OWNERSHIP_OWNED\n        ):",
        "        ):",
        f"{MEAS}::test_observation_waits_for_proven_ownership",
    ),
    (
        "M5: export delivery credits pre-existing production as dispatch delivery",
        "coordinator.py",
        "            caused = max(0.0, max(0.0, flows.grid_export_w) / 1000.0 - surplus)",
        "            caused = max(0.0, flows.grid_export_w) / 1000.0",
        f"{MEAS}::test_export_delivery_ignores_pre_existing_pv_export",
    ),
    (
        "M6: charge delivery credits ambient PV charging as proof the dispatch started",
        "coordinator.py",
        "            caused = max(0.0, charge_kw - surplus)",
        "            caused = charge_kw",
        f"{MEAS}::test_charge_delivery_does_not_credit_ambient_pv_charging",
    ),
    (
        "M7: an incoherent sample is measured anyway",
        "coordinator.py",
        # Re-anchored by beta.46: the gate reads the coherence *state* now,
        # because comparing the dataclass itself to the state string was
        # always true and cost the release its delivery evidence.
        "        if self._coherence is not None and not self._coherence.usable:",
        "        if False:",
        f"{MEAS}::test_an_incoherent_sample_yields_no_delivery_figure",
    ),
    (
        "M8: delivery fires inside the band the controller will not correct",
        "coordinator.py",
        # Re-anchored by beta.46: the branch now names why it attributed
        # nothing instead of returning silently.
        "        if caused <= DISPATCH_POWER_DEADBAND_KW:",
        "        if caused < 0.0:",
        f"{MEAS}::test_delivery_must_clear_the_deadband",
    ),
    (
        "M9: an unattributable surplus is treated as zero rather than refused",
        "coordinator.py",
        "        if surplus is None:\n"
        '            arm["delivery_evidence"] = ARM_EVIDENCE_UNATTRIBUTABLE\n'
        "            return",
        "        if surplus is None:\n            surplus = 0.0",
        f"{MEAS}::test_an_unreadable_production_surplus_refuses_to_attribute",
    ),
    (
        "M10: a superseded claim is not filed, so the calibration set stays empty",
        "coordinator.py",
        '        if open_arm is not None and open_arm.get("claim_id") != claim:\n'
        "            self._close_arm(open_arm, now)",
        '        if open_arm is not None and open_arm.get("claim_id") != claim:\n'
        "            pass",
        f"{MEAS}::test_a_new_claim_files_the_previous_arm",
    ),
    (
        "M11: the measurement ring is unbounded",
        "coordinator.py",
        "        self._arm_measurements: deque[dict[str, Any]] = deque(\n"
        "            maxlen=MAX_ARM_MEASUREMENTS_REPORTED\n        )",
        "        self._arm_measurements: deque[dict[str, Any]] = deque()",
        f"{MEAS}::test_the_measurement_ring_is_bounded",
    ),
]
