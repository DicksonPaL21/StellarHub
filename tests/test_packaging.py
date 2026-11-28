"""What the installer and the build promise, checked from their sources: per-user by default, no update task made
at install time, a complete version resource and manifest on StellarHub.exe, and a compiled PyInstaller bootloader
in release builds."""
import os
import re
import sys
import unittest
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8-sig") as fh:
        return fh.read()


class Installer(unittest.TestCase):
    ISS = read("packaging", "StellarHub.iss")

    def test_installs_for_the_current_user_unless_the_user_chooses_otherwise(self):
        self.assertRegex(self.ISS, r"(?m)^PrivilegesRequired=lowest\s*$")
        self.assertRegex(self.ISS, r"(?m)^PrivilegesRequiredOverridesAllowed=dialog commandline\s*$")
        self.assertRegex(self.ISS, r"(?m)^DefaultDirName=\{autopf\}\\{#AppName\}\s*$")  # %LOCALAPPDATA%\Programs per user
        self.assertNotRegex(self.ISS, r"(?m)^UsePreviousPrivileges=no")  # an all-users install upgrades in place

    def test_the_installer_no_longer_creates_the_update_task(self):
        code = "\n".join(line for line in self.ISS.splitlines() if not line.lstrip().startswith((";", "{")))
        self.assertNotIn("--update-task", code)
        self.assertNotIn("schtasks", code)

    def test_what_stays(self):
        for needle in ("--admin-task", "--quit", "--uninstall-cleanup", "_internal.bak", "UninstallFilesDir={app}",
                       "/SELFUPDATE", "{param:SELFUPDATE|}"):
            self.assertIn(needle, self.ISS)


class InstallerLanguages(unittest.TestCase):
    """Every language both ways, read from the .iss itself: the wizard language -> the app's code (AppLangOf), the
    combo's row -> the code (AppLangAt, AppLangIndex's loop) and back, the combo's rows in that same order, each in its
    own name as Settings > Language shows it, and every wizard language with all the installer's own texts. A language
    added to one list and not another (an upgrade then switched the app to the wrong one) fails here."""
    ISS = Installer.ISS

    def _section(self, name):
        m = re.search(r"(?ms)^\[" + name + r"\]\n(.*?)(?=^\[)", self.ISS)
        self.assertIsNotNone(m, name)
        return m.group(1)

    def _function(self, name):
        m = re.search(r"(?ms)^function " + name + r"\b.*?^end;", self.ISS)
        self.assertIsNotNone(m, name)
        return m.group(0)

    def test_every_language_maps_both_ways(self):
        from stellarhub import i18n
        wizard = re.findall(r'(?m)^Name: "(\w+)"; MessagesFile:', self._section("Languages"))
        self.assertEqual(wizard[0], "english")
        of = dict(re.findall(r"WizardLanguage = '(\w+)' then Result := '(\w+)'", self._function("AppLangOf")))
        self.assertIn("else Result := 'en'", self._function("AppLangOf"))
        of["english"] = "en"
        self.assertEqual(sorted(of), sorted(wizard))                      # every wizard language, nothing else
        self.assertEqual(sorted(of.values()), sorted(i18n.CODES))         # onto the app's codes, one each

        at_src = self._function("AppLangAt")
        at = {int(i): c for i, c in re.findall(r"(\d+): Result := '(\w+)';", at_src)}
        self.assertRegex(at_src, r"else\s+Result := 'en'")
        at.setdefault(0, "en")
        n = len(i18n.CODES)
        self.assertEqual(sorted(at), list(range(n)))
        self.assertEqual(sorted(at.values()), sorted(i18n.CODES))
        loop = re.search(r"for I := 0 to (\d+) do", self._function("AppLangIndex"))
        self.assertEqual(int(loop.group(1)), n - 1)                      # AppLangIndex finds the last one too

        rows = re.findall(r"LangCombo\.Items\.Add\('([^']+)'\);", self.ISS)
        js = read("stellarhub", "ui", "js", "i18n.js")
        native = dict(re.findall(r"\['(\w+)', '([^']+)', '[^']+', '[\w-]+'\]", js))
        self.assertEqual(rows, [native[at[i]] for i in range(n)])        # row i is the language AppLangAt(i) names
        self.assertIn(", ".join(i18n.CODES) + ")", self.ISS)              # the /APPLANG list in the header

    def test_every_wizard_language_has_every_text(self):
        wizard = re.findall(r'(?m)^Name: "(\w+)"; MessagesFile:', self._section("Languages"))
        for sec in ("Messages", "CustomMessages"):
            keys = {}
            for lang, key in re.findall(r"(?m)^(\w+)\.(\w+)=", self._section(sec)):
                keys.setdefault(lang, set()).add(key)
            self.assertEqual(sorted(keys), sorted(wizard), sec)
            for lang in wizard:
                self.assertEqual(keys[lang], keys["english"], f"{sec}: {lang}")


class ExeResources(unittest.TestCase):
    def test_version_resource_is_complete(self):
        sys.path.insert(0, os.path.join(ROOT, "packaging"))
        import tempfile
        import make_assets
        old = make_assets.OUT
        make_assets.OUT = tempfile.mkdtemp()
        try:
            make_assets.version_file()
            with open(os.path.join(make_assets.OUT, "version_info.txt"), encoding="utf-8") as fh:
                text = fh.read()
        finally:
            make_assets.OUT = old
        for key in ("CompanyName", "FileDescription", "FileVersion", "InternalName", "LegalCopyright", "OriginalFilename",
                    "ProductName", "ProductVersion"):
            self.assertRegex(text, rf"StringStruct\('{key}', '[^']+'\)")

    def test_manifest(self):
        root = ET.parse(os.path.join(ROOT, "packaging", "StellarHub.manifest")).getroot()
        text = read("packaging", "StellarHub.manifest")
        self.assertEqual(root.find(".//{*}requestedExecutionLevel").get("level"), "asInvoker")
        self.assertGreaterEqual(len(root.findall(".//{*}supportedOS")), 5)
        self.assertIn("<dpiAware", text)
        self.assertIn("StellarHub.manifest", read("packaging", "StellarHub.spec"))


class Bootloader(unittest.TestCase):
    def test_release_builds_compile_it_and_fail_on_a_silent_fallback(self):
        ps1, yml = read("packaging", "build.ps1"), read(".github", "workflows", "build.yml")
        self.assertIn("PYINSTALLER_COMPILE_BOOTLOADER", ps1)
        self.assertIn("--no-binary", ps1)
        self.assertIn("STELLARHUB_COMPILE_BOOTLOADER", ps1)
        self.assertIn("vswhere", ps1)
        self.assertIn("check_bootloader.py", ps1)
        self.assertIn("STELLARHUB_REQUIRE_COMPILED_BOOTLOADER=1", yml)
        self.assertIn("STELLARHUB_COMPILE_BOOTLOADER=1", yml)
        self.assertIn("check_bootloader.py", yml)
        pinned = re.search(r'\$pyi = "pyinstaller==([\d.]+)"', ps1)
        self.assertTrue(pinned, "PyInstaller stays pinned to one exact version")


if __name__ == "__main__":
    unittest.main()
