"""Shared multilingual vocabulary for discovery classifiers.

Data-only token sets (English, Dutch, German, French) plus small matching
helpers. Classifiers import their token sets from here; no vendor or brand
names appear in this module, only generic language terms.

Folding rules
-------------
Entity and device names are folded by :func:`fold` before matching:
case-folded (so German "ß" becomes "ss"), Unicode-decomposed and stripped of
combining accents ("énergie" -> "energie", "Bürger" -> "burger"). Every token
in this module is written in that folded, lower-case ASCII form.

Substring rules
---------------
* Matching is whole-word by default: a name is split into tokens on every
  non-alphanumeric character (:func:`tokenize`) and a role matches when a
  token is in the role's set (:func:`has_word`).
* Substring (prefix) matching exists only for the compound-word prefixes
  listed in :data:`PREFIXES`, via :func:`has_prefix`. A token matches when it
  starts with one of the role's prefixes. Plain "contains" matching is never
  used, so "car" does not match "carbon" and "ac" does not match "back".
* Ambiguous short words (for example German "last", "ein", "aus" or French
  "pont", "sol") are deliberately kept out of the sets.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

_SPLIT = re.compile(r"[^a-z0-9]+")


def fold(text: str) -> str:
    """Case-fold and strip accents so "Énergie" and "energie" compare equal."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def tokenize(*texts: str | None) -> frozenset[str]:
    """Folded whole-word tokens of the given texts (``None`` is skipped)."""
    out: set[str] = set()
    for text in texts:
        if text:
            out.update(t for t in _SPLIT.split(fold(text)) if t)
    return frozenset(out)


def has_word(tokens: Iterable[str], vocabulary: frozenset[str]) -> bool:
    """True when any token is a whole word of ``vocabulary``."""
    return any(t in vocabulary for t in tokens)


def has_prefix(tokens: Iterable[str], prefixes: tuple[str, ...]) -> bool:
    """True when any token starts with one of the documented ``prefixes``."""
    return any(t.startswith(prefixes) for t in tokens)


# --- units ---------------------------------------------------------------
POWER_UNITS = frozenset({"w", "kw", "mw"})
ENERGY_UNITS = frozenset({"wh", "kwh", "mwh"})

# --- grid / import / export ---------------------------------------------
GRID = frozenset(
    {"grid", "mains", "utility"}
    | {"elektriciteitsnet", "stroomnet"}  # nl
    | {"netz", "stromnetz", "netzbezug"}  # de
    | {"reseau"}  # fr
)
IMPORT = frozenset(
    {"import", "imported", "consumed", "purchase", "purchased"}
    | {"afname", "afgenomen", "inkoop"}  # nl
    | {"bezug", "bezogen", "netzbezug", "einkauf"}  # de
    | {"soutirage", "soutire", "achat"}  # fr
)
EXPORT = frozenset(
    {"export", "exported", "feedin", "feed", "returned", "injection", "sold"}
    | {"teruglevering", "teruggeleverd", "verkocht"}  # nl
    | {"einspeisung", "eingespeist", "netzeinspeisung", "verkauft"}  # de
    | {"injecte", "revente", "vendu"}  # fr
)
# Battery-side export/import tokens are narrower than the grid ones.
BATTERY_EXPORT = frozenset(
    {"export", "feedin", "feed", "injection"}
    | {"teruglevering"}  # nl
    | {"einspeisung"}  # de
)
BATTERY_IMPORT = frozenset({"import", "afname", "bezug", "soutirage"})

# Grid-meter device tokens (P1 / smart meter) and daily-counter tokens.
METER = frozenset(
    {"meter", "p1", "dsmr", "smartmeter", "slimme", "kwhmeter"}
    | {"teller", "slimmemeter"}  # nl
    | {"zahler", "stromzahler", "stromzaehler"}  # de
    | {"compteur"}  # fr
)
# Per-phase sensor words ("phase 2", "fase 3"); "l1".."l3" are matched by regex.
PHASE = frozenset({"phase", "phasen", "fase", "fases"})
DAILY = frozenset(
    {"daily", "today", "day"}
    | {"dagelijks", "vandaag", "dag"}  # nl
    | {"taglich", "heute", "tag"}  # de
    | {"quotidien", "journalier", "aujourdhui", "jour"}  # fr
)

# --- PV / forecast / load -------------------------------------------------
PV = frozenset(
    {"pv", "solar", "photovoltaic", "panel", "panels"}
    | {"zonnepanelen", "zonnepaneel", "zon", "zonne", "fotovoltaisch"}  # nl
    | {"photovoltaik", "solarstrom", "sonne", "solaranlage"}  # de
    | {"photovoltaique", "solaire", "panneau", "panneaux"}  # fr
)
FORECAST = frozenset(
    {"forecast", "estimate", "estimated", "predicted", "prediction"}
    | {"voorspelling", "verwacht", "prognose"}  # nl
    | {"vorhersage", "prognose", "geschatzt"}  # de
    | {"prevision", "previsions", "estime", "prevu"}  # fr
)
FORECAST_ATTRS = frozenset(
    {"wh_period", "wh_hours", "forecast", "forecasts", "watts", "detailedforecast"}
)
LOAD = frozenset(
    {"house", "home", "household", "load", "consumption"}
    | {"huis", "woning", "verbruik", "huishouden"}  # nl
    | {"haus", "hausverbrauch", "verbrauch", "haushalt"}  # de
    | {"maison", "consommation", "foyer"}  # fr
)
INVERTER = frozenset({"inverter"} | {"omvormer"} | {"wechselrichter"} | {"onduleur"})

# Tokens of power sensors that belong to some other asset or are net values.
OTHER_ASSET = frozenset(
    {
        "battery",
        "charger",
        "laadpaal",
        "laadstation",
        "laadpunt",
        "ev",
        "boiler",
        "heater",
        "heat",
        "pump",
        "climate",
        "ac",
        "ups",
        "net",
        "netto",
    }
    | {"batterij", "accu", "warmtepomp", "verwarming"}  # nl
    | {"batterie", "waermepumpe", "warmepumpe", "heizung", "ladestation"}  # de/fr
    | {"chauffage", "pompe", "borne"}  # fr
)

# --- battery --------------------------------------------------------------
BATTERY = frozenset({"battery", "batteries", "accu", "batterij", "akku", "batterie"})
# Whole-word tokens of batteries that are not the home battery (EV, UPS and the
# battery levels of personal devices such as phones and tablets).
NOT_HOME_BATTERY = frozenset(
    {
        "ev",
        "ups",
        "vehicle",
        "car",
        "charger",
        "phone",
        "smartphone",
        "tablet",
        "mobile",
        "watch",
    }
    | {"voertuig", "telefoon", "mobiel", "horloge"}  # nl
    | {"fahrzeug", "wagen", "handy", "uhr"}  # de
    | {"vehicule", "voiture", "telephone", "montre"}  # fr
)
# Sibling-entity words that show the battery belongs to a vehicle.
VEHICLE_EVIDENCE = frozenset(
    {"plug", "plugged", "range", "mileage", "odometer", "tyre", "tire"}
)
# Name words of battery-powered sensors and gadgets (not a storage system).
DEVICE_BATTERY = frozenset(
    {"sensor", "detector", "remote", "thermostat", "lock", "tracker", "doorbell"}
    | {"motion", "door", "window", "smoke", "sensors"}
    | {"device", "gadget", "apparaat", "toestel", "gerat", "geraet"}
)
# State-of-health / ageing words: a SoH value is not a state of charge.
HEALTH = frozenset({"soh", "health", "degradation", "ageing", "aging", "wear"})
CHARGE = frozenset({"charge", "charging", "laden", "opladen", "chargement"})
DISCHARGE = frozenset(
    {"discharge", "discharging", "ontladen", "ontlading", "entladen", "decharge"}
)
NET = frozenset({"net", "usable", "available", "bruikbaar", "nutzbar", "utilisable"})
GROSS = frozenset(
    {"gross", "nominal", "rated", "total"}
    | {"bruto", "nominaal", "totaal"}  # nl
    | {"brutto", "nominal", "gesamt"}  # de
    | {"brut", "nominale"}  # fr
)
MIN = frozenset(
    {"min", "minimum", "reserve", "backup"}
    | {"minimaal", "noodstroom"}  # nl
    | {"mindest", "notstrom"}  # de
    | {"minimale", "secours"}  # fr
)
MAX = frozenset(
    {"max", "maximum", "upper"}
    | {"maximaal", "bovengrens"}  # nl
    | {"maximal", "obergrenze"}  # de
    | {"maximale"}  # fr
)
MODE = frozenset(
    {"mode", "operation", "operating", "working", "work"}
    | {"modus", "werking", "bedrijfsmodus"}  # nl
    | {"betriebsmodus", "betrieb"}  # de
    | {"fonctionnement"}  # fr
)
EFFICIENCY = frozenset({"efficiency"} | {"rendement"} | {"wirkungsgrad", "effizienz"})
ROUND_TRIP = frozenset({"roundtrip", "round", "trip"})
CONTROL_DOMAINS = frozenset({"number", "select", "switch"})

# --- EV charger / vehicle -------------------------------------------------
VEHICLE = frozenset(
    {"ev", "vehicle", "car"}
    | {"voertuig"}  # nl
    | {"fahrzeug", "elektroauto"}  # de
    | {"vehicule", "voiture"}  # fr
)
CHARGER = frozenset(
    {"charger", "wallbox", "evse", "laadpaal", "laadstation", "laadpunt"}
    | {"ladestation", "ladesaule", "ladepunkt", "ladegerat"}  # de
    | {"borne", "recharge", "chargeur"}  # fr
)
NOT_CAR = frozenset(
    {"bike", "ebike", "scooter", "ups", "mower"}
    | {"fiets", "elektrischefiets", "grasmaaier", "maaier"}  # nl
    | {"fahrrad", "rasenmaher", "roller"}  # de
    | {"velo", "tondeuse", "trottinette"}  # fr
)
PLUG = frozenset(
    {"plug", "plugged", "cable", "connected"}
    | {"stekker", "kabel", "aangesloten", "verbonden"}  # nl
    | {"stecker", "kabel", "angeschlossen", "verbunden"}  # de
    | {"prise", "cable", "branche", "connecte"}  # fr
)
CAPACITY = frozenset({"capacity", "capaciteit", "kapazitat", "capacite"})

# --- tariff ----------------------------------------------------------------
TARIFF = frozenset(
    {"tariff", "price", "prices"}
    | {"tarief", "tarieven", "prijs", "prijzen", "stroomprijs"}  # nl
    | {"tarif", "preis", "preise", "strompreis"}  # de
    | {"prix", "tarifs"}  # fr
)
# Keys that mark a price entity carrying future prices as attributes.
FUTURE_KEYS = frozenset(
    {
        "raw_today",
        "raw_tomorrow",
        "today",
        "tomorrow",
        "prices",
        "price_forecast",
        "forecast",
        "future_prices",
    }
)
#: Name tokens of cost, aggregate and spread sensors. A price source is a
#: tariff, never a running cost or a statistic over tariffs.
NOT_TARIFF_TOKENS = frozenset(
    {"cost", "costs", "kosten", "spent", "total", "sum", "cumulative", "bill"}
    | {"min", "max", "minimum", "maximum", "spread", "range", "delta"}
    | {"average", "avg", "mean", "median", "lowest", "highest"}
)
TARIFF_WORDS = frozenset({"tariff", "tarief", "price", "prijs", "rate"})
TARIFF_OPTIONS = frozenset(
    {"peak", "off_peak", "offpeak", "normal", "low", "high", "day", "night"}
    | {"dal", "piek", "normaal", "dag", "nacht"}
)


PRICE_PLATFORMS = frozenset({"nordpool", "entsoe"})

# --- UPS / network (misc classifier) ----------------------------------------
UPS_PLATFORMS = frozenset({"nut"})
NETWORK_PLATFORMS = frozenset({"snmp"})
UPS = frozenset({"ups"})
RUNTIME = frozenset({"runtime", "remaining", "autonomy"})
UPS_LOAD = frozenset({"load"})
STATUS = frozenset({"status", "state"})
UPS_OPTIONS = frozenset(
    {"online", "on_battery", "onbattery", "ol", "ob", "low_battery", "lb", "bypass"}
)
SWITCH = frozenset({"switch"})
POE = frozenset({"poe"})
PORT = frozenset({"port", "ports"})

# Documented compound-word prefixes for :func:`has_prefix` (folded form).
PREFIXES: dict[str, tuple[str, ...]] = {
    "charger": ("laadpa", "laadst", "laadpu", "ladest", "ladesa", "ladepu"),
    "pv": ("zonnepan", "photovolt", "fotovolt"),
    "grid": ("netzbez", "netzein"),
}
