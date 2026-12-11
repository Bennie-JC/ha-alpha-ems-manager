"""PV arrays with their own orientation: solar position and plane-of-array (POA) irradiance.

The weather snapshot only stores global horizontal (GHI) and the global tilted irradiance
of ONE fixed plane (GTI), so the diffuse/direct split is estimated with the Erbs
correlation and the POA irradiance of any plane follows from the Hay-Davies transposition
(circumsolar + isotropic sky diffuse + ground reflection). Solar position uses the
Spencer/NOAA formulas; no extra dependency (pvlib is not pinned).

Azimuth convention (compass): 0 = north, 90 = east, 180 = south, 270 = west.
All plane geometry is an ASSUMPTION until measured data is available.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
import pandas as pd

LAT_DEG, LON_DEG = 52.10, 5.18  # De Bilt (public weather snapshot location)
ALBEDO = 0.2
SOLAR_CONSTANT = 1361.0
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,24}$")
MIN_COSZ = 0.087  # below ~5 deg elevation the beam/diffuse split is not trusted: all diffuse


@dataclass(frozen=True)
class PVArray:
    name: str
    kwp: float
    azimuth_deg: float
    tilt_deg: float

    def __post_init__(self) -> None:
        if not _NAME.match(self.name):
            raise ValueError(f"PV array name {self.name!r} must match [A-Za-z0-9_-]{{1,24}}")
        if not self.kwp > 0:
            raise ValueError("PV array kwp must be > 0")
        if not 0 <= self.azimuth_deg <= 360:
            raise ValueError("PV array azimuth must be within 0..360 degrees (90 east, 180 south, 270 west)")
        if not 0 <= self.tilt_deg <= 90:
            raise ValueError("PV array tilt must be within 0..90 degrees")

    @property
    def column(self) -> str:
        return f"pvarr_{self.name}_kw"


def parse_pv_array(text: str) -> PVArray:
    """``NAME:KWP:AZIMUTH_DEG:TILT_DEG`` -> PVArray."""
    parts = str(text).split(":")
    if len(parts) != 4:
        raise ValueError(f"--pv-array expects NAME:KWP:AZIMUTH_DEG:TILT_DEG, got {text!r}")
    try:
        kwp, az, tilt = (float(x) for x in parts[1:])
    except ValueError as exc:
        raise ValueError(f"--pv-array {text!r}: kwp, azimuth and tilt must be numbers") from exc
    return PVArray(parts[0], kwp, az, tilt)


def parse_pv_arrays(items) -> tuple[PVArray, ...]:
    """Strings, dicts or PVArray objects -> validated tuple with unique names."""
    out = []
    for it in items or ():
        if isinstance(it, PVArray):
            out.append(it)
        elif isinstance(it, dict):
            out.append(PVArray(str(it["name"]), float(it["kwp"]), float(it["azimuth_deg"]), float(it["tilt_deg"])))
        else:
            out.append(parse_pv_array(it))
    if len({a.name for a in out}) != len(out):
        raise ValueError("PV array names must be unique")
    return tuple(out)


def solar_position(index: pd.DatetimeIndex, lat_deg: float = LAT_DEG, lon_deg: float = LON_DEG):
    """(cos zenith, unit sun vector east/north/up, extraterrestrial normal irradiance W/m2) per timestamp."""
    utc = index.tz_convert("UTC")
    doy = utc.day_of_year.to_numpy(float)
    hour = utc.hour.to_numpy(float) + utc.minute.to_numpy(float) / 60.0 + utc.second.to_numpy(float) / 3600.0
    g = 2 * np.pi * (doy - 1 + (hour - 12) / 24) / 365
    decl = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g) - 0.006758 * np.cos(2 * g)
            + 0.000907 * np.sin(2 * g) - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    eot_min = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g)
                        - 0.014615 * np.cos(2 * g) - 0.040849 * np.sin(2 * g))
    omega = np.radians(15.0 * (hour + lon_deg / 15.0 + eot_min / 60.0 - 12.0))  # + = afternoon
    lat = np.radians(lat_deg)
    cosz = np.sin(lat) * np.sin(decl) + np.cos(lat) * np.cos(decl) * np.cos(omega)
    east = -np.cos(decl) * np.sin(omega)
    north = np.sin(decl) * np.cos(lat) - np.cos(decl) * np.sin(lat) * np.cos(omega)
    i0 = SOLAR_CONSTANT * (1 + 0.033 * np.cos(2 * np.pi * doy / 365))
    return cosz, (east, north, cosz), i0


def erbs_diffuse_fraction(kt) -> np.ndarray:
    kt = np.clip(np.asarray(kt, float), 0.0, 1.0)
    mid = 0.9511 - 0.1604 * kt + 4.388 * kt**2 - 16.638 * kt**3 + 12.336 * kt**4
    return np.where(kt <= 0.22, 1 - 0.09 * kt, np.where(kt <= 0.8, mid, 0.165))


def poa_irradiance(ghi_wm2, index: pd.DatetimeIndex, azimuth_deg: float, tilt_deg: float,
                   albedo: float = ALBEDO) -> np.ndarray:
    """Plane-of-array irradiance (W/m2) of a plane from GHI at the instants ``index`` (Hay-Davies)."""
    ghi = np.clip(np.asarray(ghi_wm2, float), 0.0, None)
    cosz, (e, n, u), i0 = solar_position(index)
    day = cosz > MIN_COSZ
    cz = np.where(day, cosz, 1.0)
    kt = np.where(day, ghi / (i0 * cz), 0.0)
    dhi = np.where(day, erbs_diffuse_fraction(kt) * ghi, ghi)
    dni = np.where(day, np.clip((ghi - dhi) / cz, 0.0, 0.9 * i0), 0.0)
    beta, alpha = np.radians(tilt_deg), np.radians(azimuth_deg)
    normal = (np.sin(beta) * np.sin(alpha), np.sin(beta) * np.cos(alpha), np.cos(beta))
    cos_aoi = np.clip(e * normal[0] + n * normal[1] + u * normal[2], 0.0, None)
    ai = np.clip(dni / i0, 0.0, 1.0)  # Hay-Davies anisotropy index
    rb = np.where(day, cos_aoi / cz, 0.0)
    sky = (1 + np.cos(beta)) / 2
    poa = dni * cos_aoi + dhi * (ai * rb + (1 - ai) * sky) + ghi * albedo * (1 - np.cos(beta)) / 2
    return np.clip(poa, 0.0, 1.25 * i0)
