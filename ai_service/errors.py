class OrchestrationError(RuntimeError):
    code = "orchestration_error"


class ModelError(OrchestrationError):
    code = "model_error"


class NetworkError(OrchestrationError):
    code = "network_error"
