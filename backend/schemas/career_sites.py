from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


CareerConnectorType = Literal["auto", "tencent", "feishu", "moka", "browser"]


class CareerSiteUpsertRequest(BaseModel):
    project: Optional[str] = None
    id: str = ""
    name: str = Field(..., min_length=1, max_length=64)
    company: str = Field(..., min_length=1, max_length=40)
    connector: CareerConnectorType = "auto"
    listUrl: str = Field(..., min_length=8, max_length=1000)
    enabled: bool = True
    useDirectionKeywords: bool = True
    useDirectionCities: bool = True
    maxItemsPerSync: int = Field(default=30, ge=5, le=150)


class CareerSiteSyncRequest(BaseModel):
    project: Optional[str] = None
    siteIds: list[str] = Field(default_factory=list)
    headless: bool = True


class CareerSiteScheduleUpdateRequest(BaseModel):
    project: Optional[str] = None
    enabled: bool = False
    mode: Literal["daily_time", "interval_hours"] = "daily_time"
    timeOfDay: str = "09:00"
    intervalHours: int = Field(default=12, ge=1, le=168)


class OfficialApplyOpenRequest(BaseModel):
    project: Optional[str] = None
    jobId: Optional[int] = None
    sourceKey: str = ""
    url: str = ""
    recheckOnly: bool = False


class OfficialApplyAiFillRequest(BaseModel):
    project: Optional[str] = None
    jobId: Optional[int] = None
    sourceKey: str = ""
