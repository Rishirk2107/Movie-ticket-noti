"""Central BookMyShow city and region registry for ShowDrop."""

CITIES: list[dict[str, str]] = [
    {
        "name": "Chennai",
        "code": "CHEN",
        "slug": "chennai",
        "lat": "13.056",
        "lng": "80.206",
        "geohash": "tf3",
    },
    {
        "name": "Coimbatore",
        "code": "COIM",
        "slug": "coimbatore",
        "lat": "11.0168445",
        "lng": "76.9558321",
        "geohash": "t9y",
    },
    {
        "name": "Madurai",
        "code": "MADU",
        "slug": "madurai",
        "lat": "9.9252007",
        "lng": "78.1197754",
        "geohash": "t9z",
    },
    {
        "name": "Bengaluru",
        "code": "BANG",
        "slug": "bengaluru",
        "lat": "12.9715987",
        "lng": "77.5945627",
        "geohash": "tdr",
    },
    {
        "name": "Hyderabad",
        "code": "HYD",
        "slug": "hyderabad",
        "lat": "17.385044",
        "lng": "78.486671",
        "geohash": "tep",
    },
    {
        "name": "Mumbai",
        "code": "MUMBAI",
        "slug": "mumbai",
        "lat": "19.076",
        "lng": "72.8777",
        "geohash": "te7",
    },
    {
        "name": "Delhi-NCR",
        "code": "NCR",
        "slug": "national-capital-region-ncr",
        "lat": "28.6139",
        "lng": "77.209",
        "geohash": "ttn",
    },
    {
        "name": "Kochi",
        "code": "KOCH",
        "slug": "kochi",
        "lat": "9.9312328",
        "lng": "76.2673041",
        "geohash": "t9y",
    },
    {
        "name": "Pune",
        "code": "PUNE",
        "slug": "pune",
        "lat": "18.5204303",
        "lng": "73.8567437",
        "geohash": "tek",
    },
    {
        "name": "Kolkata",
        "code": "KOLK",
        "slug": "kolkata",
        "lat": "22.641",
        "lng": "88.411",
        "geohash": "tun",
    },
    {
        "name": "Ahmedabad",
        "code": "AHD",
        "slug": "ahmedabad",
        "lat": "23.0395677",
        "lng": "72.5660045",
        "geohash": "ts5",
    },
    {
        "name": "Chandigarh",
        "code": "CHD",
        "slug": "chandigarh",
        "lat": "30.7333148",
        "lng": "76.7794179",
        "geohash": "ttq",
    },
]

DEFAULT_REGION = CITIES[0]

_BY_CODE = {c["code"].upper(): c for c in CITIES}
_BY_NAME_OR_SLUG = {}
for _c in CITIES:
    _BY_NAME_OR_SLUG[_c["name"].lower()] = _c
    _BY_NAME_OR_SLUG[_c["slug"].lower()] = _c

# Common aliases
_BY_NAME_OR_SLUG["bangalore"] = _BY_CODE["BANG"]
_BY_NAME_OR_SLUG["delhi"] = _BY_CODE["NCR"]
_BY_NAME_OR_SLUG["delhi ncr"] = _BY_CODE["NCR"]
_BY_NAME_OR_SLUG["cochin"] = _BY_CODE["KOCH"]


def resolve_region(
    region_code: str | None = None,
    city: str | None = None,
) -> dict[str, str]:
    """
    Resolve a BookMyShow city/region entry by code, city name, or slug.
    Falls back to Chennai (CHEN) when neither matches.
    """
    if region_code:
        rc = region_code.strip().upper()
        if rc in _BY_CODE:
            return dict(_BY_CODE[rc])

    if city:
        cn = city.strip().lower()
        if cn in _BY_NAME_OR_SLUG:
            return dict(_BY_NAME_OR_SLUG[cn])

    return dict(DEFAULT_REGION)
