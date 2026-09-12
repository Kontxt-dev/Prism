from pydantic import BaseModel, Field


class ExtensionReleaseArtifact(BaseModel):
    provider: str
    filename: str
    size_bytes: int | None = None
    sha256: str | None = None
    download_url: str | None = None
    available: bool = False
    chrome_web_store_url: str | None = None


class ExtensionReleaseResponse(BaseModel):
    version: str
    released_at: str | None = None
    notes: str | None = None
    api_base: str | None = None
    artifacts: list[ExtensionReleaseArtifact] = Field(default_factory=list)
