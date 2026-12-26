"""ISO 4217 currency codes accepted for organizations and invoices (F-17).

Static on purpose: the list changes a few times a decade, and a fixed
set keeps validation independent of the host's locale data. Only codes
that money can be billed in are listed. Precious metals (XAU...),
bond units (XBA...), SDRs, fund codes (CHE, USN...) and the test and
"no currency" codes (XTS, XXX) are left out. A few recently withdrawn
codes (ANG, HRK, SLL, ZWL) stay so records already using them can still
be edited.
"""

ISO_4217_CODES = frozenset(
    """
    AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND
    BOB BRL BSD BTN BWP BYN BZD CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF
    DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD
    HNL HRK HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW
    KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU
    MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR
    PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL SOS SRD
    SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU
    UZS VED VES VND VUV WST XAF XCD XCG XOF XPF YER ZAR ZMW ZWG ZWL
    """.split()
)

CURRENCY_ERROR = "must be an ISO 4217 currency code, such as USD or EUR"


def normalize_currency(value: str | None) -> str:
    """Upper-cases and checks a currency code; raises ValueError if unknown."""
    normalized = (value or "").strip().upper()
    if normalized not in ISO_4217_CODES:
        raise ValueError(f"currency {CURRENCY_ERROR}")
    return normalized
