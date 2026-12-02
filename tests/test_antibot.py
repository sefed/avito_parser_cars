import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from antibot import configure_context
from avito import ParseError


class StealthTests(unittest.TestCase):
    def test_configuration_preserves_native_fingerprint(self):
        factory = MagicMock()
        module = SimpleNamespace(Stealth=factory, ALL_EVASIONS_DISABLED_KWARGS={
            "navigator_user_agent": False, "navigator_platform": False,
            "webgl_vendor": False, "navigator_hardware_concurrency": False,
        })
        context = MagicMock()
        with patch.dict(sys.modules, {"playwright_stealth": module}):
            configure_context(context)
        factory.return_value.apply_stealth_sync.assert_called_once_with(context)
        options = factory.call_args.kwargs
        self.assertEqual(options["navigator_languages_override"], ("ru-RU", "ru"))
        for key in module.ALL_EVASIONS_DISABLED_KWARGS:
            self.assertFalse(options[key])

    def test_missing_dependency_is_actionable(self):
        with patch.dict(sys.modules, {"playwright_stealth": None}):
            with self.assertRaisesRegex(ParseError, "pip install"):
                configure_context(MagicMock())


if __name__ == "__main__":
    unittest.main()
