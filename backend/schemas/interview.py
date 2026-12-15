from pydantic import BaseModel


class InterviewPrepRequest(BaseModel):
    sourceKey: str
    userNotes: str = ""


class InterviewStoryPayload(BaseModel):
    title: str = ""
    theme: str = ""
    source: str = ""
    tags: list[str] = []
    rawNote: str = ""
    format: str = "freeform"
    structureStatus: str = "needs_structuring"
    situation: str = ""
    task: str = ""
    action: str = ""
    result: str = ""
    reflection: str = ""


class StoryBankSaveRequest(BaseModel):
    project: str = ""
    stories: list[InterviewStoryPayload]


class InterviewStoryDraftPayload(InterviewStoryPayload):
    draftId: str = ""
    status: str = "needs_confirmation"
    sourceKey: str = ""
    sourceLabel: str = ""
    prepPath: str = ""
    createdAt: str = ""
    updatedAt: str = ""
    promotedAt: str = ""
    promotedStoryId: str = ""
    sourceType: str = ""
    sessionId: str = ""
    questionIds: list[str] = []
    rawAnswerSnapshot: list[dict] = []
    assisted: bool = False
    missingFields: list[str] = []
    contradictionFlags: list[str] = []
    linkedRequirementIds: list[str] = []
    extractionConfidence: float = 0.0


class StoryDraftsSaveRequest(BaseModel):
    project: str = ""
    drafts: list[InterviewStoryDraftPayload]


class StoryDraftPromoteRequest(BaseModel):
    project: str = ""
    draftId: str
    draft: InterviewStoryDraftPayload


class MemorySettingsSaveRequest(BaseModel):
    vaultDir: str = ""


class MemoryNoteCreateRequest(BaseModel):
    project: str = ""
    title: str = ""
    body: str = ""
    kind: str = "project_story"
    company: str = ""
    role: str = ""
    tags: list[str] = []
    capabilities: list[str] = []
    autoExtract: bool = False


class MemoryNoteUpdateRequest(BaseModel):
    project: str = ""
    title: str | None = None
    body: str | None = None
    kind: str | None = None
    company: str | None = None
    role: str | None = None
    tags: list[str] | None = None
    capabilities: list[str] | None = None
