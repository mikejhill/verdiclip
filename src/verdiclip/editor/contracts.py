"""Shared host values and owner interface, independent of concrete windows."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final, Protocol

from PySide6.QtCore import QPoint, SignalInstance
from PySide6.QtWidgets import QMenu, QWidget

from verdiclip.document.admission import CaptureProvenance
from verdiclip.editor.page import DocumentPage, DocumentRecord

# In the Window menu only while an image has no window to be seen in
RECOVER_TEXT: Final = "Show images that failed to open"


def recover_hint() -> str:
    """Say how to show an image that has no window."""
    return f"To try again, choose Window > {RECOVER_TEXT}."


@dataclass(frozen=True, slots=True)
class EditorOptions:
    """How an editor window presents its document."""

    title: str = ""
    source_path: Path | None = None
    confirm_close: bool = True
    # Keep the window open, empty, after its last tab closes
    keep_open_when_empty: bool = False
    # Size the window's controls for a finger, for as long as it is open
    large_controls: bool = False
    provenance: CaptureProvenance | None = None
    # When the image was made, for files without capture provenance
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class CloseApproval:
    """Approve one exact content state, never a mutable active-tab position."""

    page: DocumentPage
    state_id: int

    @property
    def current(self) -> bool:
        """Refuse new edits or output leases created after the decision."""
        record = self.page.record
        return (
            record.session.history.state_id == self.state_id
            and not record.operations
            and not record.jobs.blocks_close
        )


class WorkspaceOwner[HostT](Protocol):
    """Services used by a host/transaction, without importing its concrete owner."""

    @property
    @abstractmethod
    def parking(self) -> QWidget:
        """Retain views through host detachment and rollback."""

    @property
    @abstractmethod
    def transferring(self) -> bool:
        """Prevent reentrant structural changes while ownership is staged."""

    @property
    @abstractmethod
    def windows(self) -> tuple[HostT, ...]:
        """Expose registered presentation hosts."""

    @property
    @abstractmethod
    def documents(self) -> tuple[DocumentRecord, ...]:
        """Retain admitted documents independently of visible hosts."""

    @property
    @abstractmethod
    def transfer_failed(self) -> SignalInstance:
        """Report recoverable ownership/presentation failures."""

    @abstractmethod
    def register_window(self, window: HostT) -> None:
        """Register a constructed host without presenting it."""

    @abstractmethod
    def register_page(self, page: DocumentPage) -> None:
        """Own one retained view and its document."""

    @abstractmethod
    def forget_window(self, window: HostT) -> None:
        """Remove an approved empty host."""

    @abstractmethod
    def activated(self, window: HostT) -> None:
        """Record an actual host activation."""

    @abstractmethod
    def host_of(self, identifier: str) -> HostT | None:
        """Find presentation by stable document identity."""

    @property
    @abstractmethod
    def needs_recovery(self) -> bool:
        """True while an open image could not be shown in any window."""

    @abstractmethod
    def recover_retained(self) -> bool:
        """Retry retained presentation without recreating documents."""

    @abstractmethod
    def dispose_document(self, page: DocumentPage) -> None:
        """Dispose only a document with a current close approval."""

    @abstractmethod
    def close_documents(
        self,
        entries: tuple[tuple[HostT, tuple[CloseApproval, ...]], ...],
        can_commit: Callable[[], bool] | None = None,
    ) -> bool:
        """Stage and validate all selected pages before disposal."""

    @abstractmethod
    def close_all(self, can_commit: Callable[[], bool] | None = None) -> bool:
        """Apply the same save/cancel policy to all retained work."""

    @abstractmethod
    def move(
        self,
        source: HostT,
        page: DocumentPage,
        target: HostT | None = None,
        index: int | None = None,
        position: QPoint | None = None,
    ) -> bool:
        """Reorder or transfer a retained page atomically."""

    @abstractmethod
    def show_tab_menu(
        self, source: HostT, page: DocumentPage, position: object
    ) -> None:
        """Expose structural actions through the keyboard-accessible menu."""

    @abstractmethod
    def populate_window_menu(self, menu: QMenu, source: HostT) -> None:
        """Populate destinations from current ownership."""
