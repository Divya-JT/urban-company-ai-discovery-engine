"""Configuration errors shared by the local path and the retired LLM paths. Imports nothing."""


class LLMClientError(RuntimeError):
    """Base class for safe, non-sensitive provider errors."""


class LLMConfigurationError(LLMClientError):
    """The local configuration is incomplete or refuses the operation."""
