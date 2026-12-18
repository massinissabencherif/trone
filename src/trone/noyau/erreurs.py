"""Erreurs typées et codes stables du noyau du Trône."""

from __future__ import annotations

from typing import Any


class ErreurTrone(Exception):
    """Exception métier du noyau avec code stable sérialisable en JSON."""

    def __init__(self, code: str, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }
