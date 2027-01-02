"""Currency shown next to collection prices (#1100).

A collection price is stored as a bare number, so the currency is only a
display choice: changing it relabels the numbers and never converts them.
"""

import re
from decimal import Decimal

from django.utils.formats import number_format
from django.utils.translation import get_language_from_request, trans_real

AUTO = "auto"
DEFAULT_CURRENCY = "USD"

# code: (symbol, symbol goes after the number, decimal places)
CURRENCIES = {
    "USD": ("$", False, 2),
    "EUR": ("€", False, 2),
    "GBP": ("£", False, 2),
    "CAD": ("CA$", False, 2),
    "AUD": ("A$", False, 2),
    "NZD": ("NZ$", False, 2),
    "JPY": ("¥", False, 0),
    "CNY": ("CN¥", False, 2),
    "KRW": ("₩", False, 0),
    "INR": ("₹", False, 2),
    "BRL": ("R$", False, 2),
    "MXN": ("MX$", False, 2),
    "CHF": ("CHF", False, 2),
    "SEK": ("kr", True, 2),
    "NOK": ("kr", True, 2),
    "DKK": ("kr", True, 2),
    "PLN": ("zł", True, 2),
    "CZK": ("Kč", True, 2),
    "ZAR": ("R", False, 2),
    "SGD": ("S$", False, 2),
    "HKD": ("HK$", False, 2),
}

_EURO_REGIONS = [
    "AT",
    "BE",
    "CY",
    "DE",
    "EE",
    "ES",
    "FI",
    "FR",
    "GR",
    "HR",
    "IE",
    "IT",
    "LT",
    "LU",
    "LV",
    "MT",
    "NL",
    "PT",
    "SI",
    "SK",
]
REGION_CURRENCY = {
    **dict.fromkeys(_EURO_REGIONS, "EUR"),
    "US": "USD",
    "GB": "GBP",
    "CA": "CAD",
    "AU": "AUD",
    "NZ": "NZD",
    "JP": "JPY",
    "CN": "CNY",
    "KR": "KRW",
    "IN": "INR",
    "BR": "BRL",
    "MX": "MXN",
    "CH": "CHF",
    "SE": "SEK",
    "NO": "NOK",
    "DK": "DKK",
    "PL": "PLN",
    "CZ": "CZK",
    "ZA": "ZAR",
    "SG": "SGD",
    "HK": "HKD",
}

# Used when the browser names a language but no country ("de", not "de-AT").
LANGUAGE_CURRENCY = {"de": "EUR", "fr": "EUR", "es": "EUR"}


def choices():
    """Return (code, label) pairs for the preference dropdown."""
    return [
        (code, code if symbol == code else f"{code} ({symbol})")
        for code, (symbol, _, _) in CURRENCIES.items()
    ]


def _region_subtag(tag):
    """Return the known region of a language tag, or None.

    The region is not always last: "de-CH-1996" has a variant after it and
    "en-GB-u-ca-gregory" an extension. A single-letter subtag starts an
    extension or private use section, so the search stops there.
    """
    for part in tag.replace("_", "-").upper().split("-")[1:]:
        if len(part) == 1:
            return None
        if part.isalpha() and part in REGION_CURRENCY:
            return part
    return None


def regional_currency(request):
    """Guess a currency from the browser's languages, then the UI language."""
    if request is None:
        return DEFAULT_CURRENCY
    header = request.META.get("HTTP_ACCEPT_LANGUAGE", "")
    for tag, _quality in trans_real.parse_accept_lang_header(header):
        region = _region_subtag(tag)
        if region in REGION_CURRENCY:
            return REGION_CURRENCY[region]
    language = get_language_from_request(request).split("-")[0]
    return LANGUAGE_CURRENCY.get(language, DEFAULT_CURRENCY)


def resolve_currency(user, request=None):
    """Return the currency code to show: the user's choice, else the region's."""
    chosen = getattr(user, "currency", AUTO)
    if chosen in CURRENCIES:
        return chosen
    return regional_currency(request)


# Languages that write a decimal comma. Any other language keeps the currency's
# own style above, which is how every price was shown before #2717.
_COMMA_LANGUAGES = {
    "bg", "ca", "cs", "da", "de", "el", "es", "fi", "fr", "hr", "hu", "it",
    "lt", "lv", "nb", "nl", "no", "pl", "pt", "ro", "ru", "sk", "sl", "sv", "uk",
}
# Regions of those languages that write a decimal point.
_POINT_REGIONS = {"CH", "LI"}
_POINT_SPANISH_REGIONS = {
    "DO", "GT", "HN", "MX", "NI", "PA", "PE", "PR", "SV", "US",
}
_NO_BREAK_SPACE = "\xa0"
_REGION_LENGTH = 2


def price_locale(user, request=None):
    """Return the language tag prices are written for.

    A chosen interface language wins; the browser's tag for that same language
    supplies the country. On "auto" the browser's first language is used.
    """
    header = request.META.get("HTTP_ACCEPT_LANGUAGE", "") if request else ""
    tags = [
        tag
        for tag, _quality in trans_real.parse_accept_lang_header(header)
        if tag != "*"
    ]
    chosen = getattr(user, "ui_language", AUTO)
    if not chosen or chosen == AUTO:
        return tags[0] if tags else "en"
    return next(
        (tag for tag in tags if tag.split("-")[0].lower() == chosen),
        chosen,
    )


def price_format(code, locale="en"):
    """Return how to write a price: symbol, its side, separator and decimals."""
    symbol, after, places = CURRENCIES[code]
    style = {
        "symbol": symbol,
        "after": after,
        "space": " " if after else "",
        "decimal": ".",
        "places": places,
    }
    language = locale.split("-")[0].lower()
    region = _region_of(locale)
    if language not in _COMMA_LANGUAGES or region in _POINT_REGIONS:
        return style
    if language == "es" and region in _POINT_SPANISH_REGIONS:
        return style
    symbol_first = (
        language == "nl"
        or (language, region) in {("pt", "BR"), ("de", "AT")}
        or (language == "es" and region not in (None, "ES"))
    )
    return {
        **style,
        "after": not symbol_first,
        "space": _NO_BREAK_SPACE,
        "decimal": ",",
    }


def _region_of(locale):
    """Return the two-letter region of a language tag, or None."""
    for part in locale.split("-")[1:]:
        if len(part) == 1:
            return None
        if len(part) == _REGION_LENGTH and part.isalpha():
            return part.upper()
    return None


def viewer_price_format(user, request=None):
    """Return the price style for this viewer's currency and language."""
    return price_format(resolve_currency(user, request), price_locale(user, request))


def format_price(amount, code, locale="en"):
    """Format a price with the currency symbol and the currency's decimals."""
    style = price_format(code, locale)
    number = number_format(
        Decimal(amount), decimal_pos=style["places"], use_l10n=False,
    ).replace(".", style["decimal"])
    parts = [number, style["symbol"]] if style["after"] else [style["symbol"], number]
    return style["space"].join(parts)


def normalize_price_input(value):
    """Turn a typed decimal comma ("9,99", "1.299,00") into a decimal point.

    Only an unambiguous comma price is rewritten; anything else is returned
    as typed, for the field's own validation to accept or reject.
    """
    if not isinstance(value, str):
        return value
    text = value.strip()
    if re.fullmatch(r"-?(\d+|\d{1,3}(\.\d{3})+),\d{1,2}", text):
        return text.replace(".", "").replace(",", ".")
    return value
