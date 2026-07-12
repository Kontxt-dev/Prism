from pydantic import BaseModel, Field


class AgentReleaseArtifact(BaseModel):
    platform: str
    arch: str | None = None
    filename: str
    size_bytes: int | None = None
    sha256: str | None = None
    download_url: str | None = None
    available: bool = False


class AgentReleaseResponse(BaseModel):
    version: str
    released_at: str | None = None
    notes: str | None = None
    artifacts: list[AgentReleaseArtifact] = Field(default_factory=list)
