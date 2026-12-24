"""Run:  python -m unittest discover tests"""
import unittest
import winreg
from unittest import mock

from rex import discover
from rex.discover import Program
from rex.typelibs import Library, owner


class MissingLocation(unittest.TestCase):
    def test_missing_location_is_reported_and_the_rest_is_still_read(self):
        # HKEY_USERS really has no Uninstall key, so Windows itself raises the error.
        fake = ("NOT-THERE", winreg.HKEY_USERS, 0)
        with mock.patch.object(discover, "HIVES", [fake, *discover.HIVES]):
            programs, _, missing = discover.desktop_programs()
        self.assertEqual([label for label, _ in missing], ["NOT-THERE"])
        self.assertEqual(programs, discover.desktop_programs()[0])
        self.assertTrue(programs)


class Owner(unittest.TestCase):
    def lib(self, path):
        return Library("{X}", "1.0", "0", "x", path)

    def program(self, name, path, part=False):
        return Program("HKLM", name, name, "1", "", path, part)

    def test_picks_the_deepest_folder_and_never_a_similar_name(self):
        office = self.program("Office", "C:\\Apps\\Office\\")
        excel = self.program("Excel", "C:\\Apps\\Office\\Excel")
        root = self.program("Bad", "C:\\")
        programs = [root, office, excel, self.program("None", "")]
        self.assertIs(owner(self.lib("c:\\apps\\office\\excel\\x.tlb"), programs), excel)
        self.assertIs(owner(self.lib("C:\\Apps\\Office\\y.tlb"), programs), office)
        self.assertIsNone(owner(self.lib("C:\\Apps\\Office2\\y.tlb"), programs))


if __name__ == "__main__":
    unittest.main()
