from math import asin, cos, radians, sin, sqrt

# Default starting point: Northeastern University (360 Huntington Ave)
DEFAULT_ORIGIN = {"lat": 42.33983, "lng": -71.08918, "label": "Northeastern University"}

PLACES = [
    DEFAULT_ORIGIN,
    {"lat": 42.35043, "lng": -71.10582, "label": "Boston University"},
    {"lat": 42.34982, "lng": -71.07858, "label": "Back Bay / Copley"},
    {"lat": 42.33307, "lng": -71.10215, "label": "Mission Hill"},
    {"lat": 42.30943, "lng": -71.11496, "label": "Jamaica Plain"},
    {"lat": 42.35554, "lng": -71.06044, "label": "Downtown Crossing"},
]


def miles(a_lat, a_lng, b_lat, b_lng):
    """Great-circle distance in miles."""
    a_lat, a_lng, b_lat, b_lng = map(radians, (a_lat, a_lng, b_lat, b_lng))
    h = sin((b_lat - a_lat) / 2) ** 2 + cos(a_lat) * cos(b_lat) * sin((b_lng - a_lng) / 2) ** 2
    return 3958.8 * 2 * asin(sqrt(h))
