"""The directory page as its editor sends it back."""

from typing import Literal

from pydantic import BaseModel, Field


class CardEdits(BaseModel):
    """Only what the user changed: a name a scan refreshed meanwhile is not theirs."""

    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=300)
    usage: str | None = Field(default=None, max_length=300)
    icon: str | None = Field(default=None, max_length=120)
    url: str | None = Field(default=None, max_length=500)


class CardDraft(CardEdits):
    """A card in its place. The fields above are read on a hand-made card only; others use ``edits``."""

    id: str = Field(min_length=1, max_length=64)
    kind: Literal["service", "device", "manual"]
    pinned: bool = False
    hidden: bool = False
    edits: CardEdits | None = None


class GroupDraft(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(max_length=80)
    collapsed: bool = False
    hidden: bool = False
    cards: list[CardDraft] = Field(default_factory=list, max_length=1000)


class DirectoryDraft(BaseModel):
    version: str = ""
    title: str = Field(default="", max_length=80)
    welcome: str = Field(default="", max_length=600)
    groups: list[GroupDraft] = Field(min_length=1, max_length=50)
