"""
The list of country names we recognise, and their three-letter codes.

WHAT THIS IS FOR
Two things. It lets the source-list checker say "you wrote Chnia, did you
mean China?" without needing the database, and it gives each country a
stable three-letter code so we never end up filing the same country twice
under two spellings.

IF A COUNTRY IS MISSING
That is not a problem and nothing breaks. A name we do not recognise is
still accepted -- you get a note asking you to double-check the spelling,
and it is added to the database with a code worked out from its name. The
list below exists to catch typos, not to limit which countries you may
track.

Codes are the standard three-letter ones (ISO 3166-1) so they match what
other datasets use.
"""

# name -> three-letter code
KNOWN_COUNTRIES = {
    "Afghanistan": "AFG",
    "Albania": "ALB",
    "Algeria": "DZA",
    "Angola": "AGO",
    "Argentina": "ARG",
    "Armenia": "ARM",
    "Australia": "AUS",
    "Austria": "AUT",
    "Azerbaijan": "AZE",
    "Bahrain": "BHR",
    "Bangladesh": "BGD",
    "Belarus": "BLR",
    "Belgium": "BEL",
    "Bolivia": "BOL",
    "Bosnia and Herzegovina": "BIH",
    "Brazil": "BRA",
    "Bulgaria": "BGR",
    "Burkina Faso": "BFA",
    "Cambodia": "KHM",
    "Cameroon": "CMR",
    "Canada": "CAN",
    "Chad": "TCD",
    "Chile": "CHL",
    "China": "CHN",
    "Colombia": "COL",
    "Croatia": "HRV",
    "Cuba": "CUB",
    "Cyprus": "CYP",
    "Czechia": "CZE",
    "Democratic Republic of the Congo": "COD",
    "Denmark": "DNK",
    "Ecuador": "ECU",
    "Egypt": "EGY",
    "Estonia": "EST",
    "Ethiopia": "ETH",
    "Finland": "FIN",
    "France": "FRA",
    "Georgia": "GEO",
    "Germany": "DEU",
    "Ghana": "GHA",
    "Greece": "GRC",
    "Hungary": "HUN",
    "Iceland": "ISL",
    "India": "IND",
    "Indonesia": "IDN",
    "Iran": "IRN",
    "Iraq": "IRQ",
    "Ireland": "IRL",
    "Israel": "ISR",
    "Italy": "ITA",
    "Japan": "JPN",
    "Jordan": "JOR",
    "Kazakhstan": "KAZ",
    "Kenya": "KEN",
    "Kuwait": "KWT",
    "Kyrgyzstan": "KGZ",
    "Laos": "LAO",
    "Latvia": "LVA",
    "Lebanon": "LBN",
    "Libya": "LBY",
    "Lithuania": "LTU",
    "Malaysia": "MYS",
    "Mali": "MLI",
    "Mexico": "MEX",
    "Moldova": "MDA",
    "Mongolia": "MNG",
    "Montenegro": "MNE",
    "Morocco": "MAR",
    "Mozambique": "MOZ",
    "Myanmar": "MMR",
    "Netherlands": "NLD",
    "New Zealand": "NZL",
    "Niger": "NER",
    "Nigeria": "NGA",
    "North Korea": "PRK",
    "North Macedonia": "MKD",
    "Norway": "NOR",
    "Oman": "OMN",
    "Pakistan": "PAK",
    "Panama": "PAN",
    "Peru": "PER",
    "Philippines": "PHL",
    "Poland": "POL",
    "Portugal": "PRT",
    "Qatar": "QAT",
    "Romania": "ROU",
    "Russia": "RUS",
    "Saudi Arabia": "SAU",
    "Senegal": "SEN",
    "Serbia": "SRB",
    "Singapore": "SGP",
    "Slovakia": "SVK",
    "Slovenia": "SVN",
    "Somalia": "SOM",
    "South Africa": "ZAF",
    "South Korea": "KOR",
    "South Sudan": "SSD",
    "Spain": "ESP",
    "Sri Lanka": "LKA",
    "Sudan": "SDN",
    "Sweden": "SWE",
    "Switzerland": "CHE",
    "Syria": "SYR",
    "Taiwan": "TWN",
    "Tajikistan": "TJK",
    "Tanzania": "TZA",
    "Thailand": "THA",
    "Tunisia": "TUN",
    "Turkey": "TUR",
    "Turkmenistan": "TKM",
    "Uganda": "UGA",
    "Ukraine": "UKR",
    "United Arab Emirates": "ARE",
    "United Kingdom": "GBR",
    "United States": "USA",
    "Uruguay": "URY",
    "Uzbekistan": "UZB",
    "Venezuela": "VEN",
    "Vietnam": "VNM",
    "Yemen": "YEM",
    "Zambia": "ZMB",
    "Zimbabwe": "ZWE",
}

# Other names people genuinely write for the same place. Mapped to the
# spelling above so the same country never ends up filed twice.
#
# This matters more than it looks: "PRC" and "China" arriving as two
# separate countries would split one country's history into two halves,
# and nothing downstream would notice.
ALSO_KNOWN_AS = {
    "prc": "China",
    "people's republic of china": "China",
    "peoples republic of china": "China",
    "mainland china": "China",
    "usa": "United States",
    "us": "United States",
    "u.s.": "United States",
    "united states of america": "United States",
    "america": "United States",
    "uk": "United Kingdom",
    "britain": "United Kingdom",
    "great britain": "United Kingdom",
    "russian federation": "Russia",
    "dprk": "North Korea",
    "korea, north": "North Korea",
    "republic of korea": "South Korea",
    "korea, south": "South Korea",
    "rok": "South Korea",
    "roc": "Taiwan",
    "uae": "United Arab Emirates",
    "drc": "Democratic Republic of the Congo",
    "burma": "Myanmar",
    "czech republic": "Czechia",
    "turkiye": "Turkey",
    "türkiye": "Turkey",
    "persia": "Iran",
    "holland": "Netherlands",
}


def standard_name(written: str):
    """Turns whatever someone typed into the spelling we file under.

    Returns nothing if we do not recognise it at all -- which is not an
    error, just a prompt to check the spelling.
    """
    if not written:
        return None
    text = str(written).strip()
    lowered = text.lower()

    for name in KNOWN_COUNTRIES:
        if name.lower() == lowered:
            return name

    for name, code in KNOWN_COUNTRIES.items():
        if code.lower() == lowered:
            return name

    return ALSO_KNOWN_AS.get(lowered)


def code_for(name: str) -> str:
    """The three-letter code for a country, inventing one if we must.

    An invented code is marked by starting with an X, which is the range
    the standard leaves free for exactly this. That way a made-up code is
    always recognisable as made-up, and can be corrected later without
    anyone wondering whether it was official.
    """
    standard = standard_name(name)
    if standard:
        return KNOWN_COUNTRIES[standard]

    letters = "".join(c for c in str(name).upper() if c.isalpha())
    return ("X" + letters[:2]).ljust(3, "X")[:3]


def closest_matches(written: str, how_many: int = 3) -> list:
    """Names close enough to be a likely typo. Powers "did you mean...".

    Only returns genuinely close ones. A long list of vague suggestions
    is worse than none, because it buries the likely answer.
    """
    import difflib

    if not written:
        return []

    candidates = list(KNOWN_COUNTRIES) + [name.title() for name in ALSO_KNOWN_AS]
    return difflib.get_close_matches(
        str(written).strip(), candidates, n=how_many, cutoff=0.75
    )
