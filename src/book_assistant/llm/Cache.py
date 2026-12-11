#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""
Cache.py — A local cache of answers: one JSON file per request, named after a hash of everything that can change the
answer.
"""

import hashlib
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from book_assistant.Commons import warning


def hash_key(payload: dict[str, Any]) -> str:
    """A hash of *payload* (JSON-serialisable), to be used as a cache key."""
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class JsonCache:
    """JSON objects stored as files in *folder*, in subfolders named after the first two characters of the key."""

    def __init__(self, folder: Path):
        self._folder = folder

    def path(self, key: str) -> Path:
        return self._folder / key[:2] / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        """The object stored with *key*, or None if there is none or it can't be read."""
        path = self.path(key)
        if not path.is_file():
            return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("not an object")
            return data
        except ValueError as e:
            warning(f"Ignoring a corrupted cache entry ({e}): {path}")
            return None

    def put(self, key: str, data: dict[str, Any], model: str) -> None:
        """Store *data* with *key*, adding the model and the creation time."""
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        with open(temp, "w", encoding="utf-8") as f:
            json.dump({"model": model, "created": datetime.now().astimezone().isoformat(timespec="seconds"), **data},
                      f, ensure_ascii=False, indent=1)
        temp.replace(path)                          # atomic: a concurrent reader never sees a partial file
