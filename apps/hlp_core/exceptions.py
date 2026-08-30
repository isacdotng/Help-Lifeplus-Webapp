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
