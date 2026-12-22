"""English names for GCAT's state codes, for every country the site shows.

GCAT codes an organisation's state its own way: the letters on a car's plate for some (D is
Germany, J is Japan), ISO letters or an abbreviation of its own for others (BGN is Bulgaria, CYM
the Cayman Islands), and an I- in front for an international body, which it treats as a state.
Printed as they are, the codes told a reader nothing and stood in one column with names from the
curated seed.

The list holds the codes that were on the site on 2026-12-22, each checked against the
organisations that carry it, because GCAT's own table of codes could not be reached. A code that
is not here is shown as GCAT writes it. Add it below and the next build replaces it everywhere.
"""

from __future__ import annotations

COUNTRY_NAMES: dict[str, str] = {
    "AM": "Armenia",
    "AO": "Angola",
    "AR": "Argentina",
    "AT": "Austria",
    "AU": "Australia",
    "AZ": "Azerbaijan",
    "B": "Belgium",
    "BD": "Bangladesh",
    "BGN": "Bulgaria",
    "BH": "Bahrain",
    "BM": "Bermuda",
    "BO": "Bolivia",
    "BR": "Brazil",
    "BT": "Bhutan",
    "BW": "Botswana",
    "BY": "Belarus",
    "CA": "Canada",
    "CH": "Switzerland",
    "CL": "Chile",
    "CN": "China",
    "CO": "Colombia",
    "CYM": "Cayman Islands",
    "CZ": "Czech Republic",  # its Czechoslovak organisations too
    "D": "Germany",
    "DK": "Denmark",
    "DZ": "Algeria",
    "E": "Spain",
    "EC": "Ecuador",
    "EE": "Estonia",
    "EG": "Egypt",
    "ET": "Ethiopia",
    "F": "France",
    "FI": "Finland",
    "GH": "Ghana",
    "GR": "Greece",
    "GT": "Guatemala",
    "HK": "Hong Kong",
    "HR": "Croatia",
    "HU": "Hungary",
    "I": "Italy",
    "ID": "Indonesia",
    "IE": "Ireland",
    "IL": "Israel",
    "IN": "India",
    "IR": "Iran",
    "J": "Japan",
    "JO": "Jordan",
    "KE": "Kenya",
    "KP": "North Korea",
    "KR": "South Korea",
    "KW": "Kuwait",
    "KZ": "Kazakhstan",
    "L": "Luxembourg",
    "LK": "Sri Lanka",
    "LT": "Lithuania",
    "LV": "Latvia",
    "MA": "Morocco",
    "MC": "Monaco",
    "MD": "Moldova",
    "ME": "Montenegro",
    "MN": "Mongolia",
    "MU": "Mauritius",
    "MX": "Mexico",
    "MY": "Malaysia",
    "N": "Norway",
    "NG": "Nigeria",
    "NL": "Netherlands",
    "NP": "Nepal",
    "NZ": "New Zealand",
    "P": "Portugal",
    "PE": "Peru",
    "PG": "Papua New Guinea",
    "PH": "Philippines",
    "PK": "Pakistan",
    "PL": "Poland",
    "PR": "Puerto Rico",
    "PY": "Paraguay",
    "QA": "Qatar",
    "RO": "Romania",
    "RU": "Russia",
    "RW": "Rwanda",
    "S": "Sweden",
    "SA": "Saudi Arabia",
    "SG": "Singapore",
    "SI": "Slovenia",
    "SK": "Slovakia",
    "SU": "Soviet Union",
    "T": "Thailand",
    "TN": "Tunisia",
    "TR": "Türkiye",
    "TW": "Taiwan",
    "UA": "Ukraine",
    "UAE": "United Arab Emirates",
    "UG": "Uganda",
    "UK": "United Kingdom",
    "US": "United States",
    "UY": "Uruguay",
    "VE": "Venezuela",
    "VN": "Vietnam",
    "ZA": "South Africa",
    "ZW": "Zimbabwe",
    # International bodies: the space agency, its forerunner ESRO, the European Union and
    # EUMETSAT; NATO; Arabsat, which the Arab League's members own.
    "I-ESA": "Europe",
    "I-ESRO": "Europe",
    "I-EU": "Europe",
    "I-EUM": "Europe",
    "I-NATO": "NATO",
    "I-ARAB": "Arab League",
}


def country_name(code: str | None) -> str | None:
    """The name for a GCAT state code, the code itself when it is not listed (a name passes
    through the same way), and None for the blank and the "-" that GCAT uses for no value."""
    code = (code or "").strip()
    return COUNTRY_NAMES.get(code, code) if code not in ("", "-") else None
