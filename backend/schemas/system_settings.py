from typing import Optional

from pydantic import BaseModel, Field


class LlmSettingsUpdate(BaseModel):
    profileId: Optional[str] = Field(default=None, max_length=100)
    name: str = Field(default="", max_length=120)
    apiKey: str = Field(default="", max_length=1000)
    apiBase: str = Field(default="", max_length=500)
    model: str = Field(default="", max_length=200)
    activate: Optional[bool] = Field(default=None)


class LlmProfileCreate(BaseModel):
    name: str = Field(default="", max_length=120)
    apiKey: str = Field(default="", max_length=1000)
    apiBase: str = Field(default="", max_length=500)
    model: str = Field(default="", max_length=200)
    activate: bool = Field(default=True)


class LlmRoleAssignmentUpdate(BaseModel):
    activeProfileId: Optional[str] = Field(default=None, max_length=100)
    extractionProfileId: Optional[str] = Field(default=None, max_length=100)

