"""F03 standalone regressions; no native Hermes dependency."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from profile_guidance import ProfileGuidanceCases


class NativeGuidanceTests(ProfileGuidanceCases, unittest.TestCase):
    pass
