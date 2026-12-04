class OrchestrationError(RuntimeError):
    code = "orchestration_error"


class ModelError(OrchestrationError):
    code = "model_error"


class NetworkError(OrchestrationError):
    code = "network_error"


class RuntimeStateError(OrchestrationError):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
