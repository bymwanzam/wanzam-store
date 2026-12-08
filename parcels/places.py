"""Where towns are, so the tracking map can show a parcel without calling an outside geocoding service.

Coordinates are town centres (good to about a kilometre), which is all the map needs. Add a town here
if riders often type one that is missing; a hub's own coordinates (set in the admin) always win.
"""
import re
from decimal import Decimal

# Town or neighbourhood -> (latitude, longitude)
PLACES = {
    # Greater Accra
    "accra": (5.6037, -0.1870), "accra central": (5.5490, -0.2080), "osu": (5.5560, -0.1820),
    "east legon": (5.6350, -0.1610), "legon": (5.6508, -0.1870), "madina": (5.6685, -0.1657),
    "adenta": (5.7090, -0.1660), "achimota": (5.6127, -0.2287), "lapaz": (5.6060, -0.2510),
    "kaneshie": (5.5667, -0.2333), "dansoman": (5.5500, -0.2667), "circle": (5.5700, -0.2150),
    "spintex": (5.6330, -0.1050), "teshie": (5.5833, -0.1000), "nungua": (5.6010, -0.0770),
    "tema": (5.6698, -0.0166), "ashaiman": (5.6948, -0.0329), "weija": (5.5620, -0.3370),
    "kasoa": (5.5342, -0.4168), "dodowa": (5.8828, -0.0980), "prampram": (5.7167, 0.1167),
    "ada": (5.7833, 0.6333), "ada foah": (5.7833, 0.6333), "amasaman": (5.7020, -0.3000),
    "kwabenya": (5.6820, -0.2420), "dome": (5.6500, -0.2333), "airport": (5.6050, -0.1710),
    # Ashanti
    "kumasi": (6.6885, -1.6244), "adum": (6.6930, -1.6240), "ejisu": (6.7240, -1.4700),
    "obuasi": (6.2023, -1.6662), "mampong": (7.0627, -1.4001), "konongo": (6.6167, -1.2167),
    "bekwai": (6.4500, -1.5833), "offinso": (7.0333, -1.6667), "ejura": (7.3833, -1.3667),
    # Northern regions
    "tamale": (9.4008, -0.8393), "yendi": (9.4428, -0.0099), "savelugu": (9.6244, -0.8253),
    "salaga": (8.5500, -0.5167), "damongo": (9.0833, -1.8167), "bole": (9.0333, -2.4833),
    "nalerigu": (10.5274, -0.3698), "walewale": (10.3500, -0.8000), "bolgatanga": (10.7856, -0.8514),
    "bawku": (11.0616, -0.2417), "navrongo": (10.8940, -1.0921), "wa": (10.0601, -2.5099),
    "tumu": (10.8833, -1.9833), "lawra": (10.6500, -2.9000),
    # Middle belt
    "kintampo": (8.0563, -1.7306), "techiman": (7.5862, -1.9381), "sunyani": (7.3349, -2.3123),
    "berekum": (7.4534, -2.5840), "dormaa ahenkro": (7.2833, -2.8667), "wenchi": (7.7392, -2.1046),
    "nkoranza": (7.5667, -1.7000), "atebubu": (7.7500, -0.9833), "goaso": (6.8036, -2.5172),
    "bechem": (7.0833, -2.0333), "dambai": (8.0700, 0.1800),
    # Eastern and Volta
    "koforidua": (6.0941, -0.2591), "nkawkaw": (6.5508, -0.7660), "nsawam": (5.8089, -0.3503),
    "suhum": (6.0400, -0.4500), "akim oda": (5.9264, -0.9858), "oda": (5.9264, -0.9858),
    "kibi": (6.1667, -0.5500), "somanya": (6.1000, -0.0167), "aburi": (5.8481, -0.1748),
    "akosombo": (6.2900, 0.0500), "ho": (6.6008, 0.4713), "hohoe": (7.1519, 0.4736),
    "kpando": (6.9958, 0.2939), "keta": (5.9179, 0.9879), "aflao": (6.1167, 1.1833),
    # Central and Western
    "cape coast": (5.1053, -1.2466), "elmina": (5.0847, -1.3509), "winneba": (5.3511, -0.6231),
    "agona swedru": (5.5333, -0.7000), "swedru": (5.5333, -0.7000), "mankessim": (5.2667, -1.0167),
    "saltpond": (5.2091, -1.0606), "assin fosu": (5.7000, -1.2833), "dunkwa": (5.9667, -1.7833),
    "takoradi": (4.8845, -1.7554), "sekondi": (4.9340, -1.7137), "tarkwa": (5.3018, -1.9930),
    "prestea": (5.4333, -2.1500), "axim": (4.8667, -2.2333), "sefwi wiawso": (6.2158, -2.4850),
    "bibiani": (6.4647, -2.3192), "enchi": (5.8167, -2.8167),
}

# Region -> its capital, used when the town isn't known.
REGION_CENTRES = {
    "ahafo": PLACES["goaso"], "ashanti": PLACES["kumasi"], "bono": PLACES["sunyani"],
    "bono east": PLACES["techiman"], "central": PLACES["cape coast"], "eastern": PLACES["koforidua"],
    "greater accra": PLACES["accra"], "north east": PLACES["nalerigu"], "northern": PLACES["tamale"],
    "oti": PLACES["dambai"], "savannah": PLACES["damongo"], "upper east": PLACES["bolgatanga"],
    "upper west": PLACES["wa"], "volta": PLACES["ho"], "western": PLACES["takoradi"],
    "western north": PLACES["sefwi wiawso"],
}

# Longest names first, so "east legon" wins over "legon" and "accra central" over "accra".
_NAMES = sorted(PLACES, key=len, reverse=True)


def _clean(text):
    return re.sub(r"[^a-z ]+", " ", (text or "").lower()).strip()


def locate(text, region=""):
    """(lat, lng) for a town name or a phrase that contains one ("Kumasi hub", "near Kintampo"), else the
    region's capital, else None."""
    words = f" {' '.join(_clean(text).split())} "
    if words.strip():
        for name in _NAMES:
            if f" {name} " in words:
                return PLACES[name]
    return REGION_CENTRES.get(_clean(region))


def as_point(lat, lng):
    """A (lat, lng) pair of floats from stored decimals, or None."""
    if lat is None or lng is None:
        return None
    return float(Decimal(lat)), float(Decimal(lng))
