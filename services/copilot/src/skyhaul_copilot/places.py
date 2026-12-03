"""Named WGS84 points for the Tel Aviv simulator demo."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Place:
    name: str
    lat: float
    lon: float
    aliases: tuple[str, ...] = ()


# Points represent landmarks in the simulated map. The demo-area contract bounds them.
PLACES = {
    "azrieli-towers": Place("Azrieli Towers", 32.0740, 34.7912, ("azrieli", "azrieli center")),
    "sarona-market": Place("Sarona Market", 32.0718, 34.7878, ("sarona",)),
    "tel-aviv-museum": Place("Tel Aviv Museum of Art", 32.0774, 34.7869, ("art museum",)),
    "hashalom-station": Place("HaShalom Station", 32.0734, 34.7930, ("hashalom",)),
    "savidor-station": Place("Savidor Central Station", 32.0837, 34.7982, ("savidor",)),
    "rabin-center": Place("Yitzhak Rabin Center", 32.1031, 34.7999, ("rabin center",)),
    "eretz-israel-museum": Place("Eretz Israel Museum", 32.1028, 34.7956, ("muza",)),
    "palmach-museum": Place("Palmach Museum", 32.1045, 34.7992, ("palmach",)),
    "diamond-exchange": Place("Diamond Exchange", 32.0834, 34.8011, ("bursa",)),
    "givatayim-observatory": Place("Givatayim Observatory", 32.0697, 34.8152, ("observatory",)),
}

PLACE_CHOICES = (
    "I can only fly to these places: " + ", ".join(place.name for place in PLACES.values()) + "."
)


def place_id(name: str) -> str | None:
    normalized = name.casefold()
    return next(
        (
            key
            for key, place in PLACES.items()
            if normalized in (key, place.name.casefold(), *place.aliases)
        ),
        None,
    )
