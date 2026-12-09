"""Errors raised for bad user input."""


class InputError(ValueError):
    """Input files or parameters are invalid.

    Kept separate from ``ValueError`` so the CLI can turn exactly this class
    into exit code 2 while genuine programming errors still surface with a
    traceback.
    """
