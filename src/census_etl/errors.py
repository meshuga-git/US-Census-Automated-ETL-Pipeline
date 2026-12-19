"""Define actionable errors for configuration, acquisition, and storage."""


class CensusETLError(Exception):
    """Report an expected failure that the CLI can display without a traceback."""


class ConfigurationError(CensusETLError):
    """Report invalid or unsupported user configuration."""


class AcquisitionError(CensusETLError):
    """Report a failed or unauthorized source acquisition."""


class ValidationError(CensusETLError):
    """Report source content that violates the expected interface."""


class ArchiveError(CensusETLError):
    """Report an archive integrity or persistence failure."""
