"""Domain errors that the CLI maps to stable exit codes."""

class InspectorError(RuntimeError):
    """Base class for expected operational errors."""

class PublicationError(InspectorError):
    """Publication integrity or consistency error."""

class Blocked(PublicationError):
    """Candidate did not satisfy its contract."""

class Stale(PublicationError):
    """Input identity or optimistic version does not match."""

class ContractError(InspectorError):
    """Input envelope has an invalid shape or physical type."""
