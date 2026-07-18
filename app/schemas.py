"""Pydantic request/response schemas."""
from typing import Literal

from pydantic import BaseModel, Field


class Message(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str


class TranscriptIn(BaseModel):
    """Accepts {"messages": [...]} or {"text": "..."} (wrapped into one user message)."""

    messages: list[Message] | None = None
    text: str | None = None
    metadata: dict = Field(default_factory=dict)

    def normalized(self) -> dict:
        if self.messages:
            msgs = [m.model_dump() for m in self.messages]
        elif self.text and self.text.strip():
            msgs = [{"role": "user", "content": self.text}]
        else:
            raise ValueError("Provide 'messages' (non-empty) or 'text'.")
        return {"messages": msgs, "metadata": self.metadata}


class TranscriptOut(BaseModel):
    id: str
    memory_status: str
    created_at: str
    content: dict | None = None


class LsEntry(BaseModel):
    name: str
    type: Literal["file", "directory"]
    size: int | None = None
    updated_at: str | None = None


class GrepMatch(BaseModel):
    file: str
    line_number: int
    line: str
