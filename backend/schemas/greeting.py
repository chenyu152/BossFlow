from pydantic import BaseModel, Field


class GreetingDraftSaveRequest(BaseModel):
    sourceKey: str
    editedText: str = ""
    status: str = "draft"


class GreetingPreflightRequest(BaseModel):
    sourceKey: str
    message: str = ""


class GreetingPrepareRequest(GreetingPreflightRequest):
    confirmed: bool = False


class GreetingAutoSendRequest(BaseModel):
    sourceKey: str
    message: str = ""
    usePlatformDefaultIfEmpty: bool = True
    allowExistingConversation: bool = False


class BatchAutoGreetingRequest(BaseModel):
    project: str
    jobIds: list[int] = Field(default_factory=list)
    sourceKeys: list[str] = Field(default_factory=list)
    sendCustomIfAvailable: bool = True
    skipCommunicated: bool = True
    minScore: float | None = None
    minDelaySeconds: int = Field(default=5, ge=1, le=120)
    maxDelaySeconds: int = Field(default=10, ge=1, le=180)
    maxBatchSize: int = Field(default=40, ge=1, le=150)
    headless: bool = False
