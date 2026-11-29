class HelpLifePlusError(Exception):
    """Base domain exception."""


class ConfigurationError(HelpLifePlusError):
    pass


class MemberIneligible(HelpLifePlusError):
    pass


class NoActiveStage(HelpLifePlusError):
    pass


class NoEligibleFIFOTarget(HelpLifePlusError):
    pass


class IdempotencyConflict(HelpLifePlusError, ValueError):
    """An existing transaction identity was reused for a different request."""
