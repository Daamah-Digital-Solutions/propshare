"""Countries as ISO 3166-1 alpha-2 codes (the 249 officially assigned).

A user's country of residence is stored as its code, never as a typed name, so reports can
count by country without guessing at spellings. The site shows each code's name in the
reader's language (``Intl.DisplayNames``), so no name list is kept here.
"""

from __future__ import annotations

from app.core.errors import AppError

ISO_ALPHA2: frozenset[str] = frozenset(
    """
    AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ
    BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM
    DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS
    GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN
    KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ
    MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM
    PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV
    SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI
    VN VU WF WS YE YT ZA ZM ZW
    """.split()
)


def country_code(value: str) -> str:
    """The upper-case ISO alpha-2 code for ``value``, or INVALID_COUNTRY (422)."""
    code = (value or "").strip().upper()
    if code not in ISO_ALPHA2:
        raise AppError(
            "INVALID_COUNTRY",
            "Choose a country from the list.",
            status_code=422,
            details={"country": value},
        )
    return code
