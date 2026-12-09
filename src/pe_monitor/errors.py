"""Errors raised for bad user input."""


class InputError(ValueError):
    """Input files or parameters are invalid.

    Kept separate from ``ValueError`` so the CLI can turn exactly this class
    into exit code 2 while genuine programming errors still surface with a
    traceback.
    """


class FundingShortfall(InputError):
    """The LBO projection needs cash that no source in the deal file provides.

    Raised when a year's cash balance would go negative after the revolver (if
    any) is fully drawn. It is an :class:`InputError` because the remedy is in
    the deal file: less debt, slower amortisation, a larger revolver or more
    cash at close. Returns computed past this point would assume a free,
    unlimited overdraft, so none are produced.
    """
