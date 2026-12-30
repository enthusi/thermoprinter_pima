#!/usr/bin/env python3
"""Upcoming Algol minima and visible ISS passes."""

if __name__ == "__main__":
    from settings import use_local_venv

    use_local_venv()

import argparse
import json
import math
import sys
from datetime import UTC, datetime, timedelta
from importlib.util import find_spec
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import numpy as np
from skyfield.api import EarthSatellite, Star, load, load_file, wgs84

from bon import Bon, options
from settings import config


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    options(parser)
    parser.add_argument(
        "--days",
        type=int,
        default=7,
        choices=range(1, 11),
        help="number of days to cover (default 7)",
    )
    parser.add_argument("--iss-json", help="local CelesTrak GP JSON file")
    parser.add_argument(
        "--algol-only",
        action="store_true",
        help="skip ISS passes and work offline",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="include daylight passes and passes in shadow",
    )
    cfg = config("observer")
    parser.add_argument(
        "--lat",
        type=float,
        default=cfg.get("lat", 52.52),
        help="latitude in degrees, north positive",
    )
    parser.add_argument(
        "--lon",
        type=float,
        default=cfg.get("lon", 13.405),
        help="longitude in degrees, east positive",
    )
    parser.add_argument(
        "--height",
        type=float,
        default=cfg.get("height", 35),
        help="elevation in meters",
    )
    parser.add_argument(
        "--timezone",
        default=cfg.get("timezone", "Europe/Berlin"),
        help="time zone, e.g. Europe/Berlin",
    )
    args = parser.parse_args()
    if not (-90 <= args.lat <= 90 and -180 <= args.lon <= 180):
        parser.error("Check the coordinates")
    return args


GP_URL = "https://celestrak.org/NORAD/elements/gp.php?CATNR=25544&FORMAT=JSON"


def satellite(file, ts):
    cache = Path.home() / ".cache/pima/iss.json"
    now = datetime.now(UTC)

    def parse(data):
        obj = json.loads(data)
        if isinstance(obj, list):
            obj = obj[0]
        if int(obj["NORAD_CAT_ID"]) != 25544:
            raise ValueError("Expected ISS orbital data")
        sat = EarthSatellite.from_omm(ts, obj)
        if abs(now - sat.epoch.utc_datetime()) > timedelta(days=4):
            raise ValueError(
                "Orbital data older than four days or incorrect system clock"
            )
        return sat

    if file:
        return parse(Path(file).read_bytes())
    if cache.exists() and now.timestamp() - cache.stat().st_mtime < 10800:
        try:
            return parse(cache.read_bytes())
        except (ValueError, KeyError, TypeError, OSError, IndexError):
            print(
                "Invalid ISS cache. Downloading fresh data.", file=sys.stderr
            )
    try:
        with urlopen(
            Request(GP_URL, headers={"User-Agent": "thermoprinter_pima/1.0"}),
            timeout=15,
        ) as f:
            data = f.read(65536)
        sat = parse(data)
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(cache)
        return sat
    except (OSError, ValueError, TypeError, KeyError, IndexError) as e:
        if not cache.exists():
            raise
        print("Download failed. Checking cache:", e, file=sys.stderr)
        return parse(cache.read_bytes())


def direction(az):
    return "N NE E SE S SW W NW".split()[int((az + 22.5) // 45) % 8]


class Almanac:
    def __init__(self, args):
        self.zone = ZoneInfo(args.timezone)
        self.ts = load.timescale(builtin=True)
        self.eph = load_file(
            str(
                Path(find_spec("skyfield_data").origin).parent
                / "data"
                / "de421.bsp"
            )
        )
        self.earth, self.sun = self.eph["earth"], self.eph["sun"]
        self.star = Star(
            ra_hours=3 + 8 / 60 + 10.1324535 / 3600,
            dec_degrees=40 + 57 / 60 + 20.328013 / 3600,
        )
        self.site = wgs84.latlon(args.lat, args.lon, elevation_m=args.height)
        self.obs = self.earth + self.site

    def minima(self, start, end):
        # Linear fit based on Zejda 2025, doi:10.5817/OEJV2025-0268
        epoch, period = 2460296.47419, 2.86735500
        jd = start.timestamp() / 86400 + 2440587.5
        k = math.floor((jd - epoch) / period)
        ra, dec = self.star.ra.radians, self.star.dec.radians
        unit = np.array(
            [
                math.cos(dec) * math.cos(ra),
                math.cos(dec) * math.sin(ra),
                math.sin(dec),
            ]
        )
        while True:
            t0 = datetime.fromtimestamp(
                (epoch + k * period - 2440587.5) * 86400, UTC
            )
            dt = t0
            for _ in range(4):
                t = self.ts.from_datetime(dt)
                vec = (self.earth - self.sun).at(t).position.au
                dt = t0 - timedelta(seconds=float(vec @ unit) * 499.004783836)
            if dt >= end:
                return
            if dt >= start:
                yield dt
            k += 1

    def date(self, dt):
        d = dt.astimezone(self.zone)
        return "Mon Tue Wed Thu Fri Sat Sun".split()[d.weekday()] + d.strftime(
            " %d.%m."
        )

    def hm(self, dt):
        return dt.astimezone(self.zone).strftime("%H:%M")

    def passes(self, sat, start, end, all_passes=False):
        times, events = sat.find_events(
            self.site,
            self.ts.from_datetime(start),
            self.ts.from_datetime(end),
            altitude_degrees=10,
        )
        begin = start
        for dt, code in list(zip(times.utc_datetime(), events)) + [(end, 2)]:
            if code == 0:
                begin = dt
            if code != 2 or begin is None:
                continue
            steps = np.arange(0, (dt - begin).total_seconds(), 3)
            if len(steps) > 0:
                t = self.ts.from_datetime(begin) + steps / 86400
                el, az, _ = (sat - self.site).at(t).altaz()
                night = (
                    self.obs.at(t)
                    .observe(self.sun)
                    .apparent()
                    .altaz()[0]
                    .degrees
                    <= -6
                )
                ok = el.degrees >= 10
                if not all_passes:
                    ok &= night & sat.at(t).is_sunlit(self.eph)
                ix = np.flatnonzero(ok)
                for block in np.split(ix, np.where(np.diff(ix) > 1)[0] + 1):
                    if len(block) < 2:
                        continue
                    a, b = block[0], block[-1]
                    peak = block[np.argmax(el.degrees[block])]
                    yield (
                        t[a].utc_datetime(),
                        t[b].utc_datetime(),
                        direction(az.degrees[a]),
                        direction(az.degrees[b]),
                        round(el.degrees[peak]),
                        direction(az.degrees[peak]),
                    )
            begin = None

    def print_week(self, args):
        start = datetime.now(UTC)
        end = start + timedelta(days=args.days)
        page = Bon("ISS + Algol")
        page.line(
            f"{self.date(start)} {self.hm(start)} to "
            f"{self.date(end)} {self.hm(end)}",
            17,
        )
        page.line(f"{args.lat:.2f}° / {args.lon:.2f}°  ·  {self.zone}", 17)
        page.rule()
        page.line("ALGOL   /   Primary minima", 21, bold=True)
        alg = list(self.minima(start, end))
        if not alg:
            page.line("No minimum in this period.")
        for dt in alg:
            t = self.ts.from_datetime(dt)
            h = self.obs.at(t).observe(self.star).apparent().altaz()[0].degrees
            s = self.obs.at(t).observe(self.sun).apparent().altaz()[0].degrees
            status = "Day" if s >= 0 else ("Twilight" if s > -12 else "Night")
            rounded = dt + timedelta(seconds=30)
            page.line(
                f"{self.date(rounded)}  {self.hm(rounded)}   {h:.0f}°   {status}",
                19,
            )
        page.line("Light travel time included", 17)
        failed = False
        if not args.algol_only:
            page.rule()
            page.line(
                "ISS   /   All passes above 10°"
                if args.all
                else "ISS   /   Visible passes",
                21,
                bold=True,
            )
            try:
                sat = satellite(args.iss_json, self.ts)
                rows = list(self.passes(sat, start, end, args.all))
                page.line(
                    "Orbit epoch "
                    + sat.epoch.utc_datetime()
                    .astimezone(self.zone)
                    .strftime("%d.%m. %H:%M"),
                    17,
                )
                page.line(
                    "Includes shadow and daylight"
                    if args.all
                    else "ISS ≥ 10°, sunlit, Sun ≤ −6°",
                    16,
                )
                if not rows:
                    page.line("No matching passes.")
                for t, u, x, y, h, z in rows:
                    page.line(
                        f"{self.date(t)}  {self.hm(t)}–{self.hm(u)}"
                        f"   {x} → {y}   {h}° {z}",
                        16,
                    )
                page.line(
                    "Altitude and direction at peak. Times may change.",
                    16,
                )
            except (OSError, ValueError, TypeError, KeyError, IndexError) as e:
                failed = True
                print("ISS:", e, file=sys.stderr)
                page.line(
                    "No orbital data. Try again later.",
                    18,
                )
        page.output(args)
        if failed:
            sys.exit(2)


def main():
    args = parse_args()
    try:
        Almanac(args).print_week(args)
    except (OSError, ValueError) as exc:
        sys.exit(f"Weekly forecast: {exc}")


if __name__ == "__main__":
    main()
