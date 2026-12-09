"""Named WGS84 points for the Tel Aviv simulator demo, and the user's map pin (ADR 0025)."""

import json
import math
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from skyhaul_contracts.eta import Point

AREA_FILE = Path("contracts/geo/demo-area.v1.json")
MAP_PIN = "map-pin"
"""The place ID of the point the user clicked. Valid only in the message that carries it."""
MAP_PIN_NAME = "the point you picked on the map"
CITIES = ("Tel Aviv", "Ramat Gan", "Givatayim")
# Quote marks people type inside Hebrew abbreviations (פלמ״ח, פלמ"ח) and names.
QUOTES = str.maketrans("", "", "\"'\u05f3\u05f4\u2019")


@dataclass(frozen=True)
class Place:
    name: str
    lat: float
    lon: float
    city: str
    aliases: tuple[str, ...] = ()
    # The Hebrew name first, then Hebrew aliases.
    hebrew: tuple[str, ...] = ()


# Real public landmarks, accurate to about 100 m. The demo-area contract bounds them, and the
# IDs are stable: memory, evals and the web may hold them. Never use the ID map-pin here.
PLACES = {
    "azrieli-towers": Place(
        "Azrieli Towers",
        32.0740,
        34.7912,
        "Tel Aviv",
        ("azrieli", "azrieli center"),
        ("מגדלי עזריאלי", "עזריאלי", "מרכז עזריאלי"),
    ),
    "sarona-market": Place(
        "Sarona Market", 32.0718, 34.7878, "Tel Aviv", ("sarona",), ("שוק שרונה", "שרונה")
    ),
    "tel-aviv-museum": Place(
        "Tel Aviv Museum of Art",
        32.0774,
        34.7869,
        "Tel Aviv",
        ("art museum",),
        ("מוזיאון תל אביב לאמנות", "מוזיאון תל אביב"),
    ),
    "hashalom-station": Place(
        "HaShalom Station",
        32.0734,
        34.7930,
        "Tel Aviv",
        ("hashalom",),
        ("תחנת השלום", "השלום", "תחנת רכבת השלום"),
    ),
    "savidor-station": Place(
        "Savidor Central Station",
        32.0837,
        34.7982,
        "Tel Aviv",
        ("savidor", "arlozorov"),
        ("תחנת סבידור מרכז", "סבידור", "ארלוזורוב"),
    ),
    "rabin-center": Place(
        "Yitzhak Rabin Center",
        32.1031,
        34.7999,
        "Tel Aviv",
        ("rabin center",),
        ("מרכז יצחק רבין", "מרכז רבין"),
    ),
    "eretz-israel-museum": Place(
        "Eretz Israel Museum",
        32.1028,
        34.7956,
        "Tel Aviv",
        ("muza",),
        ("מוזיאון ארץ ישראל", "מוזא"),
    ),
    "palmach-museum": Place(
        "Palmach Museum",
        32.1045,
        34.7992,
        "Tel Aviv",
        ("palmach",),
        ("מוזיאון הפלמ״ח", "הפלמ״ח"),
    ),
    "diamond-exchange": Place(
        "Diamond Exchange",
        32.0834,
        34.8011,
        "Ramat Gan",
        ("bursa",),
        ("הבורסה ליהלומים", "הבורסה", "בורסת היהלומים"),
    ),
    "givatayim-observatory": Place(
        "Givatayim Observatory",
        32.0697,
        34.8152,
        "Givatayim",
        ("observatory",),
        ("מצפה הכוכבים גבעתיים", "מצפה הכוכבים"),
    ),
    "menora-arena": Place(
        "Menora Mivtachim Arena",
        32.0611,
        34.7913,
        "Tel Aviv",
        ("menora arena", "yad eliyahu arena", "nokia arena"),
        ("היכל מנורה מבטחים", "היכל מנורה", "היכל יד אליהו", "היכל נוקיה"),
    ),
    "hatikva-market": Place(
        "Hatikva Market",
        32.0527,
        34.7904,
        "Tel Aviv",
        ("hatikva", "shuk hatikva"),
        ("שוק התקווה", "התקווה"),
    ),
    "toha-tower": Place(
        "ToHa Tower", 32.0728, 34.7965, "Tel Aviv", ("toha",), ("מגדל טוהא", "טוהא")
    ),
    "ichilov-hospital": Place(
        "Ichilov Hospital",
        32.0804,
        34.7902,
        "Tel Aviv",
        ("ichilov", "sourasky medical center", "tel aviv medical center"),
        ("בית החולים איכילוב", "איכילוב"),
    ),
    "kikar-hamedina": Place(
        "Kikar HaMedina",
        32.0869,
        34.7899,
        "Tel Aviv",
        ("hamedina square", "medina square"),
        ("כיכר המדינה",),
    ),
    "sportek": Place("Sportek", 32.0982, 34.7886, "Tel Aviv", (), ("ספורטק",)),
    "rosh-tzipor": Place(
        "Rosh Tzipor", 32.0986, 34.8057, "Tel Aviv", ("rosh zipor",), ("ראש ציפור",)
    ),
    "university-station": Place(
        "Tel Aviv University Station",
        32.1037,
        34.8046,
        "Tel Aviv",
        ("university station",),
        ("תחנת רכבת תל אביב אוניברסיטה", "תחנת האוניברסיטה"),
    ),
    "expo-tel-aviv": Place(
        "Expo Tel Aviv",
        32.1054,
        34.8084,
        "Tel Aviv",
        ("expo", "ganei hataarucha", "convention center"),
        ("אקספו תל אביב", "אקספו", "גני התערוכה"),
    ),
    "luna-park": Place("Luna Park", 32.1066, 34.8122, "Tel Aviv", (), ("לונה פארק",)),
    "yarkon-park": Place(
        "Yarkon Park",
        32.1030,
        34.8167,
        "Tel Aviv",
        ("ganei yehoshua", "hayarkon park", "park hayarkon"),
        ("פארק הירקון", "גני יהושע"),
    ),
    "ramat-gan-stadium": Place(
        "Ramat Gan Stadium",
        32.1003,
        34.8244,
        "Ramat Gan",
        ("national stadium",),
        ("אצטדיון רמת גן",),
    ),
    "ayalon-mall": Place("Ayalon Mall", 32.1005, 34.8267, "Ramat Gan", (), ("קניון איילון",)),
    "ramat-gan-city-hall": Place(
        "Ramat Gan City Hall",
        32.0826,
        34.8143,
        "Ramat Gan",
        ("ramat gan municipality",),
        ("עיריית רמת גן",),
    ),
    "moshe-aviv-tower": Place(
        "Moshe Aviv Tower",
        32.0834,
        34.8037,
        "Ramat Gan",
        ("city gate",),
        ("מגדל משה אביב",),
    ),
    "kfar-hamaccabiah": Place(
        "Kfar HaMaccabiah",
        32.0552,
        34.8270,
        "Ramat Gan",
        ("maccabiah village",),
        ("כפר המכביה",),
    ),
    "ramat-gan-national-park": Place(
        "Ramat Gan National Park",
        32.0496,
        34.8255,
        "Ramat Gan",
        ("national park", "park leumi"),
        ("הפארק הלאומי רמת גן", "הפארק הלאומי"),
    ),
    "ramat-gan-safari": Place(
        "Ramat Gan Safari",
        32.0457,
        34.8203,
        "Ramat Gan",
        ("safari", "zoo"),
        ("ספארי רמת גן", "הספארי"),
    ),
    "givatayim-mall": Place(
        "Givatayim Mall", 32.0665, 34.8106, "Givatayim", (), ("קניון גבעתיים",)
    ),
    "givatayim-theatre": Place(
        "Givatayim Theatre",
        32.0673,
        34.8042,
        "Givatayim",
        ("givatayim theater",),
        ("תיאטרון גבעתיים",),
    ),
}

PLACE_CHOICES = "\n".join(
    [
        "I can only fly to these places, or to a point you pick with Pick on map:",
        *(
            f"{city}: " + ", ".join(place.name for place in PLACES.values() if place.city == city)
            for city in CITIES
        ),
    ]
)


def _normal(text: str) -> str:
    return " ".join(text.casefold().translate(QUOTES).split())


def _names() -> dict[str, str]:
    names: dict[str, str] = {}
    for key, place in PLACES.items():
        for name in (key, place.name, *place.aliases, *place.hebrew):
            names.setdefault(_normal(name), key)
    return names


NAMES = _names()


def place_id(name: str) -> str | None:
    """The catalog ID for a name or alias, in English or Hebrew. "the" and the Hebrew "to"
    (a leading ל, as in לשרונה) are dropped when the rest is a name."""
    normalized = _normal(name)
    candidates = (normalized, normalized.removeprefix("the "), normalized.removeprefix("ל"))
    return next((NAMES[text] for text in candidates if text in NAMES), None)


@cache
def demo_area() -> dict[str, float]:
    """The demo area bounds. The file is read from the working directory, like the actions
    schema: the repository root in tests, /app in the image."""
    bounds = json.loads(AREA_FILE.read_text())["bounds"]
    return {key: float(bounds[key]) for key in ("lat_min", "lat_max", "lon_min", "lon_max")}


def in_demo_area(point: Point) -> bool:
    """Bounds inclusive, as in the contract. NaN and infinity are never inside."""
    area = demo_area()
    return (
        math.isfinite(point.lat)
        and math.isfinite(point.lon)
        and area["lat_min"] <= point.lat <= area["lat_max"]
        and area["lon_min"] <= point.lon <= area["lon_max"]
    )
