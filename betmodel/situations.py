"""Game circumstances and weather the closing line may not fully price: features per NFL game, and walk-forward
tests of whether they predict what the close missed (final margin minus the closing spread, final total minus the
closing total). Only factors that keep helping on seasons they were never fitted on are worth using.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import weather

# UTC offset of each team's home in the season (Arizona doesn't use daylight time: about Pacific in the fall)
TZ = {"ARI": -7, "ATL": -5, "BAL": -5, "BUF": -5, "CAR": -5, "CHI": -6, "CIN": -5, "CLE": -5, "DAL": -6, "DEN": -7,
      "DET": -5, "GB": -6, "HOU": -6, "IND": -5, "JAX": -5, "KC": -6, "LV": -8, "LAC": -8, "LA": -8, "MIA": -5,
      "MIN": -6, "NE": -5, "NO": -6, "NYG": -5, "NYJ": -5, "PHI": -5, "PIT": -5, "SF": -8, "SEA": -8, "TB": -5,
      "TEN": -6, "WAS": -5, "OAK": -8, "SD": -8, "STL": -6}
OLD_COORDS = {"OAK": (37.7516, -122.2005), "SD": (32.7831, -117.1196), "STL": (38.6328, -90.1885)}


def _coords(team):
    return weather.STADIUMS.get(team) or OLD_COORDS.get(team)


def _miles(a, b) -> float:
    if a is None or b is None:
        return 0.0
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def features(r) -> dict:
    """Factors for one game (a row with nflverse columns, plus precip/snow when known). Margin factors are from
    the home team's side (positive = good for home); total factors move both teams' scoring."""
    home, away = r.home_team, r.away_team
    neutral = bool(getattr(r, "neutral", False))
    open_air = weather.open_air(getattr(r, "roof", None)) and not neutral
    wind = getattr(r, "wind", None)
    precip = getattr(r, "precip", None)
    snow = getattr(r, "snow", None)
    temp = getattr(r, "temp", None)
    ok = lambda v: v is not None and not (isinstance(v, float) and math.isnan(v))
    gt = str(getattr(r, "gametime", "") or "13:00")
    hour = int(gt[:2]) if gt[:2].isdigit() else 13
    hr, ar = getattr(r, "home_rest", None), getattr(r, "away_rest", None)
    tz_h, tz_a = TZ.get(home), TZ.get(away)
    shift = (tz_h - tz_a) if (tz_h is not None and tz_a is not None and not neutral) else 0  # >0: away went east
    surface = str(getattr(r, "surface", "") or "").lower()
    return {
        # weather (open-air home games only)
        "heavy_rain": float(open_air and ok(precip) and precip >= 1.0),
        "rain": float(min(precip, 3.0)) if open_air and ok(precip) else 0.0,
        "snowing": float(open_air and ok(snow) and snow > 0.1),
        "wind15": float(open_air and ok(wind) and wind >= 15),
        "windy": float(min(max(wind - 7, 0), 23)) / 10 if open_air and ok(wind) else 0.0,
        "cold": float(min(max(40 - temp, 0), 40)) / 10 if open_air and ok(temp) else 0.0,
        # circumstances
        "east_trip": float(max(shift, 0)),                 # time zones the away team crossed going east
        "west_early": float(not neutral and tz_a is not None and tz_a <= -7 and hour <= 13 and (tz_h or -5) == -5),
        "travel": 0.0 if neutral else _miles(_coords(home), _coords(away)) / 1000,
        "altitude": float(home == "DEN" and not neutral),
        "short_week": (float(ok(ar) and ar <= 5) - float(ok(hr) and hr <= 5)),   # + when only the away team is short
        "bye": (float(ok(hr) and hr >= 13) - float(ok(ar) and ar >= 13)),
        "turf": float(bool(surface) and "grass" not in surface and not neutral),
        "night": float(hour >= 19),
        "division": float(getattr(r, "div_game", 0) == 1),
    }


def totals_adjustment(feats: dict, coefs: dict | None = None) -> float:
    """Points to add to the market-based total for weather and surface the closing line under-prices. The
    coefficients (tuned.json "nfl" -> "totals_adj") come from 2014-26 games; walk-forward they improved the totals
    in both 2018-22 and 2023-26."""
    if coefs is None:
        from .slate import tuned
        coefs = tuned().get("nfl", {}).get("totals_adj") or {}
    return float(sum(float(v) * float(feats.get(k, 0.0)) for k, v in coefs.items() if not k.startswith("_")))


MARGIN_FEATS = ["east_trip", "west_early", "travel", "altitude", "short_week", "bye", "division"]
TOTAL_FEATS = ["heavy_rain", "rain", "snowing", "wind15", "windy", "cold", "turf", "night", "division"]


def frame(g: pd.DataFrame, first_season: int = 2014) -> pd.DataFrame:
    """Every finished game with closing lines: residuals vs the close and the factors."""
    d = g[(g["season"] >= first_season) & g["result"].notna() & g["spread_line"].notna() & g["total_line"].notna()
          & (g["game_type"] == "REG")].copy()
    f = pd.DataFrame([features(r) for r in d.itertuples()], index=d.index)
    d = pd.concat([d, f], axis=1)
    d["m_res"] = d["result"] - d["spread_line"]     # home margin minus the closing spread (home's expected margin)
    d["t_res"] = d["total"] - d["total_line"]
    return d


def walk_forward(d: pd.DataFrame, feats: list[str], target: str, seasons: list[int], ridge: float = 20.0) -> dict:
    """Fit residual = X·b (ridge, no intercept) on seasons before s, predict s. Returns out-of-sample RMSE of the
    close alone vs the close + adjustment, and the hit rate of the side the adjustment points to when it's big."""
    preds = []
    for s in seasons:
        tr, te = d[d["season"] < s], d[d["season"] == s]
        if len(tr) < 300 or te.empty:
            continue
        X, y = tr[feats].to_numpy(float), tr[target].to_numpy(float)
        b = np.linalg.solve(X.T @ X + ridge * np.eye(len(feats)), X.T @ y)
        preds.append(pd.Series(te[feats].to_numpy(float) @ b, index=te.index))
    if not preds:
        return {}
    p = pd.concat(preds)
    y = d.loc[p.index, target]
    out = {"n": len(p), "rmse_close": float(np.sqrt((y ** 2).mean())), "rmse_adj": float(np.sqrt(((y - p) ** 2).mean()))}
    for thr in (1.0, 2.0):
        sel = p.abs() >= thr
        hit = np.sign(y[sel]) == np.sign(p[sel])
        decided = y[sel] != 0
        out[f"hit_{thr:g}"] = (int(decided.sum()), float(hit[decided].mean()) if decided.any() else float("nan"))
    return out
