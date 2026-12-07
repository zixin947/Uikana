from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator


class EmbeddingRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    provider: Literal["online", "local"]
    base_url: str | None = Field(default=None, alias="baseUrl", repr=False)
    model: str
    dimensions: int = Field(ge=1, le=65_536)
    api_key: SecretStr | None = Field(default=None, alias="apiKey", repr=False)
    proxy_url: SecretStr | None = Field(default=None, alias="proxyUrl", repr=False)
    batch_size: int = Field(default=64, alias="batchSize", ge=1, le=256)
    timeout_seconds: float = Field(default=30, alias="timeoutSeconds", gt=0, le=300)

    @model_validator(mode="after")
    def validate_supported_runtime(self) -> "EmbeddingRuntimeInternalIn":
        if self.provider == "local":
            raise ValueError("当前版本尚无已验证的本地 Embedding 模型。")
        if not self.base_url or self.api_key is None:
            raise ValueError("在线 Embedding 配置不完整。")
        return self
