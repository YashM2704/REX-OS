import unittest
from unittest import mock

from rex import typelibs


class Show(unittest.TestCase):
    def test_missing_object_name(self):
        for argv in (["--show"], ["--show", "--failed"], ["--show", " "]):
            with (self.subTest(argv=argv),
                  mock.patch("sys.argv", ["typelibs", *argv]),
                  mock.patch("sys.stdout"),
                  mock.patch("builtins.print") as out,
                  mock.patch.object(typelibs, "desktop_programs"),
                  mock.patch.object(typelibs, "scan", return_value=({}, [], [], 0)) as scan):
                typelibs.main()
            out.assert_called_once_with("Give an object name, for example python -m"
                                        " rex.typelibs --show Range")
            scan.assert_not_called()
