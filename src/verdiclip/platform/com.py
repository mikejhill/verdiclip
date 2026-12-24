"""The few COM calls VerdiClip makes, through ctypes."""

from __future__ import annotations

import ctypes
import uuid
from typing import Final

_CLSCTX_INPROC_SERVER: Final = 0x1
_QUERY_INTERFACE: Final = 0
_RELEASE: Final = 2


class Guid(ctypes.Structure):
    """A COM GUID in its native memory layout."""

    _fields_ = (("data", ctypes.c_ubyte * 16),)

    @classmethod
    def parse(cls, text: str) -> Guid:
        """Return the GUID for its canonical string form."""
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class ComObject:
    """A raw COM interface pointer with typed vtable calls."""

    def __init__(self, pointer: ctypes.c_void_p) -> None:
        self._pointer = pointer

    @classmethod
    def create(cls, clsid: str, iid: str) -> ComObject:
        """Return interface ``iid`` of a new ``clsid`` object (Windows only).

        COM must already be initialized on this thread.
        """
        create = ctypes.WinDLL("ole32").CoCreateInstance
        create.argtypes = (
            ctypes.POINTER(Guid),
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(Guid),
            ctypes.POINTER(ctypes.c_void_p),
        )
        create.restype = ctypes.HRESULT
        pointer = ctypes.c_void_p()
        create(
            ctypes.byref(Guid.parse(clsid)),
            None,
            _CLSCTX_INPROC_SERVER,
            ctypes.byref(Guid.parse(iid)),
            ctypes.byref(pointer),
        )
        return cls(pointer)

    def call(
        self, slot: int, argtypes: tuple[type[ctypes._CData], ...], *args: object
    ) -> int:
        """Call vtable ``slot``; failing HRESULTs raise ``OSError``."""
        vtable = ctypes.cast(
            self._pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
        ).contents
        prototype = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)
        return int(prototype(vtable[slot])(self._pointer, *args))

    def query(self, iid: str) -> ComObject:
        """Return another interface of the same object."""
        result = ctypes.c_void_p()
        self.call(
            _QUERY_INTERFACE,
            (ctypes.POINTER(Guid), ctypes.POINTER(ctypes.c_void_p)),
            ctypes.byref(Guid.parse(iid)),
            ctypes.byref(result),
        )
        return ComObject(result)

    def obtain(
        self,
        slot: int,
        iid: str,
        argtypes: tuple[type[ctypes._CData], ...] = (),
        *args: object,
    ) -> ComObject:
        """Return the ``iid`` object that vtable ``slot`` hands out."""
        result = ctypes.c_void_p()
        self.call(
            slot,
            (*argtypes, ctypes.POINTER(Guid), ctypes.POINTER(ctypes.c_void_p)),
            *args,
            ctypes.byref(Guid.parse(iid)),
            ctypes.byref(result),
        )
        return ComObject(result)

    def release(self) -> None:
        """Drop this reference."""
        vtable = ctypes.cast(
            self._pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
        ).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[_RELEASE])(
            self._pointer
        )
