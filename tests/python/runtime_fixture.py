"""Isolate in-process and subprocess fleet operations from the caller's data."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import runtime_paths


class IsolatedFleetTestCase(unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        directory = tempfile.TemporaryDirectory(prefix="00bot-test-data-")
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, {"ZEROBOT_DATA_DIR": directory.name})
        env.start()
        self.addCleanup(env.stop)
        layout = patch.object(runtime_paths, "data", runtime_paths.DataPaths(Path(directory.name).resolve()))
        layout.start()
        self.addCleanup(layout.stop)
