🇳🇱 [Nederlands](../nl/README.md) | 🇬🇧 **English**

# Documentation — Alpha EMS Manager

Every guide for Alpha EMS Manager, the Home Assistant EMS for an AlphaESS home battery
and Frank Energie quarter-hour dynamic electricity prices.

Back to the [project page](../../README.md) (Dutch).

| Guide | What it explains |
|---|---|
| [Requirements](requirements.md) | What you need installed first |
| [Installation](installation.md) | Installing and upgrading Alpha EMS |
| [Configuration](configuration.md) | Every setting, step by step |
| [How Alpha EMS works](how-it-works.md) | Buying, solar, the battery and selling |
| [Sensors and entities](entities.md) | What every entity means |
| [Dashboard example](dashboard.md) | Copy-paste Lovelace cards for the insight sensors |
| [EV charging](ev-charging.md) | Planning the car with the battery, charge now, outages and safety |
| [Emergency backup reserve](emergency-reserve.md) | Holding back battery energy for grid outages |
| [Emergency power and safety validation](emergency-power.md) | Outage modes, the validation gate and the safety-validation guide |
| [Economics](economics.md) | Energy value, load shifting and payback |
| [Contract comparison](contract-comparison.md) | Indicative annual cost ranges per contract |
| [Control and safety](control-and-safety.md) | Off, Shadow and Live |
| [Solar](solar.md) | Solcast, forecasting and headroom |
| [Diagnostics](diagnostics.md) | Why did Alpha EMS do that? |
| [Learning limits](learning-limits.md) | The bounds and fallbacks of every learner |
| [Troubleshooting](troubleshooting.md) | Common problems |
| [Boiler hardware confirmation](boiler-hardware-confirmation.md) | One-shot check of the boiler set-point write |

## Where do I start?

New here? Read [Requirements](requirements.md) → [Installation](installation.md) →
[Configuration](configuration.md), in that order.

Already running it and want to understand what it does?
Start at [How Alpha EMS works](how-it-works.md).

Puzzled by a decision it made? See [Diagnostics](diagnostics.md).

## Developer documentation

- [Netting budget source for the last days of 2026](netting-budget-source.md) — research note
- [Architecture](../ARCHITECTURE.md) — how the integration is built internally
- [Trading Log](../TRADING_LOG.md) — a worked example of a logbook view
