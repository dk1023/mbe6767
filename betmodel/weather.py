"""Kickoff wind forecasts for open-air NFL stadiums (Open-Meteo: free, no key, 16-day forecast).

Wind is the one weather factor that measurably moves NFL scoring: in the 2019-26 walk-forward
backtest, adding it cut the model's totals error from 13.34 to 13.23 points per game.
Domes and retractable roofs get no wind. If the forecast can't be fetched, the model uses
average conditions, i.e. exactly what it did before.
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

from . import db

# home stadium coordinates (lat, lon)
STADIUMS = {
    "ARI": (33.5276, -112.2626), "ATL": (33.7554, -84.4008), "BAL": (39.2780, -76.6227), "BUF": (42.7738, -78.7870),
    "CAR": (35.2258, -80.8528), "CHI": (41.8623, -87.6167), "CIN": (39.0955, -84.5161), "CLE": (41.5061, -81.6995),
    "DAL": (32.7473, -97.0945), "DEN": (39.7439, -105.0201), "DET": (42.3400, -83.0456), "GB": (44.5013, -88.0622),
    "HOU": (29.6847, -95.4107), "IND": (39.7601, -86.1639), "JAX": (30.3240, -81.6373), "KC": (39.0489, -94.4839),
    "LV": (36.0909, -115.1833), "LAC": (33.9535, -118.3392), "LA": (33.9535, -118.3392), "MIA": (25.9580, -80.2389),
    "MIN": (44.9738, -93.2581), "NE": (42.0909, -71.2643), "NO": (29.9511, -90.0812), "NYG": (40.8135, -74.0745),
    "NYJ": (40.8135, -74.0745), "PHI": (39.9008, -75.1675), "PIT": (40.4468, -80.0158), "SF": (37.4030, -121.9700),
    "SEA": (47.5952, -122.3316), "TB": (27.9759, -82.5033), "TEN": (36.1665, -86.7713), "WAS": (38.9078, -76.8645),
}
# outdoor stadiums teams used before moving (the past seasons' weather has to come from where the game was)
OLD_STADIUMS = {"O.co Coliseum": (37.7516, -122.2005), "Oakland-Alameda County Coliseum": (37.7516, -122.2005),
                "Ring Central Coliseum": (37.7516, -122.2005), "Qualcomm Stadium": (32.7831, -117.1196),
                "Los Angeles Memorial Coliseum": (34.0141, -118.2879), "StubHub Center": (33.8644, -118.2611),
                "TCF Bank Stadium": (44.9765, -93.2246)}
URL = ("https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
       "&hourly=wind_speed_10m,temperature_2m,precipitation,snowfall"
       "&wind_speed_unit=mph&temperature_unit=fahrenheit&timezone=UTC&forecast_days=16")
ARCHIVE = ("https://archive-api.open-meteo.com/v1/archive?latitude={lat}&longitude={lon}&start_date={a}&end_date={b}"
           "&hourly=precipitation,snowfall&timezone=UTC")
WX_DIR = Path(__file__).resolve().parent.parent / "data" / "nfl" / "wx"


def kickoff_utc(gameday, gametime):
    """nflverse kickoff (date + US Eastern clock time) as naive UTC."""
    try:
        t = pd.Timestamp(f"{str(gameday)[:10]} {gametime if isinstance(gametime, str) and gametime else '13:00'}")
        return t.tz_localize("America/New_York").tz_convert("UTC").tz_localize(None)
    except (ValueError, TypeError):
        return None


def site(team: str, stadium) -> tuple | None:
    """Coordinates of the stadium a home game was played in (old homes included), None if unknown."""
    if isinstance(stadium, str) and stadium in OLD_STADIUMS:
        return OLD_STADIUMS[stadium]
    return STADIUMS.get(team)


HIST_FORECAST = ("https://historical-forecast-api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
                 "&start_date={a}&end_date={b}&hourly=precipitation,snowfall,wind_speed_10m&wind_speed_unit=mph"
                 "&timezone=UTC")


def _season_forecast_hours(lat: float, lon: float, season: int) -> dict:
    """What the weather forecast said for each hour of an NFL season at a stadium (Open-Meteo's archive of past
    forecasts, 2022 on). This is what a bet placed before kickoff could have known, unlike the observed weather."""
    WX_DIR.mkdir(parents=True, exist_ok=True)
    f = WX_DIR / f"fc_{season}_{lat:.3f}_{lon:.3f}.json"
    today = pd.Timestamp.today().normalize()
    a, b = pd.Timestamp(f"{season}-09-01"), min(pd.Timestamp(f"{season + 1}-02-20"), today - pd.Timedelta(days=1))
    done = b < today - pd.Timedelta(days=30)
    if f.exists() and (done or time.time() - f.stat().st_mtime < 24 * 3600):
        return json.loads(f.read_text())
    if b <= a:
        return {"time": [], "precip": [], "snow": [], "wind": []}
    req = urllib.request.Request(HIST_FORECAST.format(lat=lat, lon=lon, a=a.date(), b=b.date()),
                                 headers={"User-Agent": "betmodel"})
    for attempt in range(4):
        try:
            body = json.loads(urllib.request.urlopen(req, timeout=60).read())
            break
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 3:
                raise
            time.sleep(20 * (attempt + 1))
    h = body.get("hourly") or {}
    out = {"time": h.get("time", []), "precip": h.get("precipitation", []), "snow": h.get("snowfall", []),
           "wind": h.get("wind_speed_10m", [])}
    f.write_text(json.dumps(out))
    return out


def attach_forecasts(g: pd.DataFrame, first_season: int = 2022, workers: int = 2) -> pd.DataFrame:
    """Add `fc_precip`, `fc_snow`, `fc_wind` (the forecast for the 3 game hours) to open-air home games."""
    from concurrent.futures import ThreadPoolExecutor
    g = g.copy()
    for c in ("fc_precip", "fc_snow", "fc_wind"):
        g[c] = np.nan
    rows = g[(g["season"] >= first_season) & g["roof"].isin(["outdoors", "open"]) & ~g["neutral"].astype(bool)]
    keys = {}
    for r in rows.itertuples():
        s = site(r.home_team, getattr(r, "stadium", None))
        if s is not None:
            keys.setdefault((round(s[0], 3), round(s[1], 3), int(r.season)), []).append(r.Index)

    def one(k):
        try:
            return k, _season_forecast_hours(k[0], k[1], k[2])
        except Exception as e:
            print(f"  ! forecast history {k}: {e}")
            return k, None
    with ThreadPoolExecutor(workers) as ex:
        got = dict(ex.map(one, list(keys)))
    for k, idxs in keys.items():
        ser = got.get(k)
        if not ser or not ser.get("time"):
            continue
        idx = {s: i for i, s in enumerate(ser["time"])}
        for i in idxs:
            t0 = kickoff_utc(g.at[i, "gameday"], g.at[i, "gametime"])
            if t0 is None:
                continue
            hrs = [idx.get((t0.floor("h") + pd.Timedelta(hours=j)).strftime("%Y-%m-%dT%H:%M")) for j in range(4)]
            hrs = [j for j in hrs if j is not None]
            for col, src in (("fc_precip", "precip"), ("fc_snow", "snow"), ("fc_wind", "wind")):
                v = [ser[src][j] for j in hrs if ser[src][j] is not None]
                if v:
                    g.at[i, col] = sum(v) / len(v)
    return g


def _season_hours(lat: float, lon: float, season: int) -> dict:
    """Hourly precipitation and snowfall at a stadium for one NFL season (Open-Meteo archive, saved to disk:
    a finished season once, the current one refreshed daily as the archive catches up)."""
    WX_DIR.mkdir(parents=True, exist_ok=True)
    f = WX_DIR / f"{season}_{lat:.3f}_{lon:.3f}.json"
    today = pd.Timestamp.today().normalize()
    a, b = pd.Timestamp(f"{season}-09-01"), min(pd.Timestamp(f"{season + 1}-02-20"), today - pd.Timedelta(days=6))
    done = b < today - pd.Timedelta(days=30)
    if f.exists() and (done or time.time() - f.stat().st_mtime < 24 * 3600):
        return json.loads(f.read_text())
    if b <= a:
        return {"time": [], "precip": [], "snow": []}
    req = urllib.request.Request(ARCHIVE.format(lat=lat, lon=lon, a=a.date(), b=b.date()), headers={"User-Agent": "betmodel"})
    for attempt in range(4):  # the free archive allows only so many requests a minute: wait and retry
        try:
            body = json.loads(urllib.request.urlopen(req, timeout=60).read())
            break
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 3:
                raise
            time.sleep(20 * (attempt + 1))
    h = body.get("hourly") or {}
    out = {"time": h.get("time", []), "precip": h.get("precipitation", []), "snow": h.get("snowfall", [])}
    f.write_text(json.dumps(out))
    return out


def _window(series: dict, t0) -> tuple[float | None, float | None]:
    """Mean precipitation (mm/h) and snowfall (cm/h) over the 3 game hours from kickoff."""
    if not series or not series.get("time"):
        return None, None
    idx = {s: i for i, s in enumerate(series["time"])}
    vals_p, vals_s = [], []
    for k in range(4):
        i = idx.get((t0.floor("h") + pd.Timedelta(hours=k)).strftime("%Y-%m-%dT%H:%M"))
        if i is not None:
            if series["precip"][i] is not None:
                vals_p.append(series["precip"][i])
            if series["snow"][i] is not None:
                vals_s.append(series["snow"][i])
    return (sum(vals_p) / len(vals_p) if vals_p else None), (sum(vals_s) / len(vals_s) if vals_s else None)


def attach_history(g: pd.DataFrame, first_season: int = 2014, workers: int = 2) -> pd.DataFrame:
    """Add `precip` (mm/h) and `snow` (cm/h) at kickoff for open-air home games (NaN for domes, neutral sites
    and games the archive doesn't cover yet). Free (Open-Meteo archive), saved under data/nfl/wx."""
    from concurrent.futures import ThreadPoolExecutor
    g = g.copy()
    g["precip"], g["snow"] = np.nan, np.nan
    rows = g[(g["season"] >= first_season) & g["roof"].isin(["outdoors", "open"]) & ~g["neutral"].astype(bool)]
    keys = {}
    for r in rows.itertuples():
        s = site(r.home_team, getattr(r, "stadium", None))
        if s is not None:
            keys.setdefault((round(s[0], 3), round(s[1], 3), int(r.season)), []).append(r.Index)

    def one(k):
        try:
            return k, _season_hours(k[0], k[1], k[2])
        except Exception as e:
            print(f"  ! weather history {k}: {e}")
            return k, None
    with ThreadPoolExecutor(workers) as ex:
        got = dict(ex.map(one, list(keys)))
    for k, idxs in keys.items():
        ser = got.get(k)
        for i in idxs:
            t0 = kickoff_utc(g.at[i, "gameday"], g.at[i, "gametime"])
            if ser and t0 is not None:
                p, s = _window(ser, t0)
                g.at[i, "precip"], g.at[i, "snow"] = p, s
    return g


def open_air(roof) -> bool:
    """Only true outdoor games get wind; retractable roofs (often blank before game day) count as closed."""
    return isinstance(roof, str) and roof in ("outdoors", "open")


def _ttl(kickoff_utc) -> float:
    """Hours a saved forecast is reused: 3, but 1 from 6 hours before kickoff, when the runs come every half hour
    and the forecast for the game's hours is firming up (it's free, so a fresh one costs nothing)."""
    try:
        left = (pd.Timestamp(kickoff_utc) - pd.Timestamp.now(tz="UTC").tz_localize(None)).total_seconds() / 3600
    except (TypeError, ValueError):
        return 3
    return 1 if left <= 6 else 3


def _hourly(team: str, ttl_h: float = 3) -> dict | None:
    key = f"openmeteo:2:{team}"
    hit = db.cache_get(key, ttl_h)
    if hit is not None:
        return hit
    lat, lon = STADIUMS[team]
    req = urllib.request.Request(URL.format(lat=lat, lon=lon), headers={"User-Agent": "betmodel"})
    body = json.loads(urllib.request.urlopen(req, timeout=20).read())
    h = body.get("hourly") or {}
    out = {"time": h.get("time", []), "wind": h.get("wind_speed_10m", []), "temp": h.get("temperature_2m", []),
           "precip": h.get("precipitation", []), "snow": h.get("snowfall", [])}
    db.cache_put(key, out)
    return out


def kickoff_weather(home: str, kickoff_utc: pd.Timestamp, roof, neutral: bool = False) -> dict:
    """Forecast for the 3 game hours: wind (mph), temp (F), precip (mm/h), snow (cm/h); all None if it doesn't
    apply (dome, neutral site) or can't be fetched (the model then assumes an average day)."""
    out = {"wind": None, "temp": None, "precip": None, "snow": None}
    if neutral or not open_air(roof) or home not in STADIUMS or kickoff_utc is None or pd.isna(kickoff_utc):
        return out
    try:
        h = _hourly(home, _ttl(kickoff_utc))
    except Exception as e:
        print(f"  ! weather for {home}: {e}")
        return out
    if not h or not h.get("time"):
        return out
    t = pd.to_datetime(h["time"])
    sel = (t >= kickoff_utc.floor("h")) & (t <= kickoff_utc.floor("h") + pd.Timedelta(hours=3))
    for k, src in (("wind", "wind"), ("temp", "temp"), ("precip", "precip"), ("snow", "snow")):
        v = [x for x, s in zip(h.get(src) or [], sel) if s and x is not None]
        out[k] = float(sum(v) / len(v)) if v else None
    return out


def kickoff_wind(home: str, kickoff_utc: pd.Timestamp, roof, neutral: bool = False) -> tuple[float | None, float | None]:
    """(wind mph, temp F) averaged over the 3 game hours, or (None, None) if not applicable/available."""
    if neutral or not open_air(roof) or home not in STADIUMS or kickoff_utc is None or pd.isna(kickoff_utc):
        return None, None
    try:
        h = _hourly(home, _ttl(kickoff_utc))
    except Exception as e:
        print(f"  ! weather for {home}: {e}")
        return None, None
    if not h or not h["time"]:
        return None, None
    t = pd.to_datetime(h["time"])
    sel = (t >= kickoff_utc.floor("h")) & (t <= kickoff_utc.floor("h") + pd.Timedelta(hours=3))
    w = [x for x, s in zip(h["wind"], sel) if s and x is not None]
    c = [x for x, s in zip(h["temp"], sel) if s and x is not None]
    if not w:
        return None, None
    return float(sum(w) / len(w)), (float(sum(c) / len(c)) if c else None)
