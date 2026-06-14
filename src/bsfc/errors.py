"""Exception hierarchy for Baxters Smart File Cabinet."""


class BSFCError(Exception):
    """Base exception for all BSFC errors."""


class IntakeError(BSFCError):
    """Raised when file classification fails."""

    def __init__(self, file_path: str, reason: str) -> None:
        self.file_path = file_path
        self.reason = reason
        super().__init__(f"Intake error for '{file_path}': {reason}")


class LoaderError(BSFCError):
    """Raised when a loader cannot extract metadata."""

    def __init__(self, file_path: str, loader_type: str, reason: str) -> None:
        self.file_path = file_path
        self.loader_type = loader_type
        self.reason = reason
        super().__init__(f"Loader '{loader_type}' error for '{file_path}': {reason}")


class MetadataError(BSFCError):
    """Raised when metadata normalization or validation fails."""

    def __init__(self, file_path: str, reason: str) -> None:
        self.file_path = file_path
        self.reason = reason
        super().__init__(f"Metadata error for '{file_path}': {reason}")


class DuplicateError(BSFCError):
    """Raised when duplicate resolution encounters an unrecoverable issue."""

    def __init__(self, file_path: str, reason: str) -> None:
        self.file_path = file_path
        self.reason = reason
        super().__init__(f"Duplicate error for '{file_path}': {reason}")


class QuarantineError(BSFCError):
    """Raised when a file cannot be moved to quarantine."""

    def __init__(self, file_path: str, target: str, reason: str) -> None:
        self.file_path = file_path
        self.target = target
        self.reason = reason
        super().__init__(f"Quarantine error moving '{file_path}' to '{target}': {reason}")


class ComfyUIError(BSFCError):
    """Raised when ComfyUI server communication fails."""

    def __init__(self, endpoint: str, reason: str) -> None:
        self.endpoint = endpoint
        self.reason = reason
        super().__init__(f"ComfyUI error at '{endpoint}': {reason}")


class StateError(BSFCError):
    """Raised when system state file is corrupt or unreadable."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"State error: {reason}")
