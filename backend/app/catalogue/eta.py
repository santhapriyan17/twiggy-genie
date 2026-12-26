"""The single ETA service.

ETA is a deterministic SIMULATION, not road routing:
  distance_km    = great-circle (haversine) distance, Earth radius 6371.0088 km (IUGG mean radius)
  travel_minutes = ceil(distance_km / TRAVEL_SPEED_KMPH * 60)      (0 when distance is 0)
  dish ETA       = prep_minutes + travel_minutes
  cart ETA       = max(prep_minutes over cart lines) + travel_minutes
A limit `max_eta_minutes` is satisfied when ETA <= limit (inclusive).
"""

from __future__ import annotations

import math

from app.config import get_settings

EARTH_RADIUS_KM = 6371.0088


def validate_coordinates(lat: float, lng: float) -> None:
    if not (isinstance(lat, int | float) and isinstance(lng, int | float)):
        raise ValueError("coordinates must be numbers")
    if not (math.isfinite(lat) and math.isfinite(lng)):
        raise ValueError("coordinates must be finite")
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        raise ValueError("coordinates out of WGS84 range")


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    validate_coordinates(lat1, lng1)
    validate_coordinates(lat2, lng2)
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


def travel_minutes(distance_km: float, speed_kmph: float | None = None) -> int:
    speed = speed_kmph if speed_kmph is not None else get_settings().travel_speed_kmph
    if distance_km < 0 or speed <= 0:
        raise ValueError("distance must be >= 0 and speed > 0")
    return math.ceil(distance_km / speed * 60)


def dish_eta(prep_minutes: int, distance_km: float) -> int:
    return prep_minutes + travel_minutes(distance_km)


def cart_eta(prep_minutes: list[int], distance_km: float) -> int:
    if not prep_minutes:
        raise ValueError("cart ETA needs at least one line")
    return max(prep_minutes) + travel_minutes(distance_km)
