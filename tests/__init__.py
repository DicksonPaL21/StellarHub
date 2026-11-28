import atexit
import os
import shutil
import tempfile

# Every temporary folder or file the tests make (tempfile.mkdtemp / mkstemp / TemporaryDirectory...) goes inside one
# folder for this run, removed when the run ends: tests that forget their own cleanup no longer leave folders behind
# in %TEMP% (hundreds had piled up). TEMP itself is unchanged, so the tests that use it (an 8.3 short path on CI) still
# see what they expect; only Python's tempfile default moves into the run folder, which sits inside it.
_RUN = tempfile.mkdtemp(prefix="stellarhub_tests_")
tempfile.tempdir = _RUN
atexit.register(shutil.rmtree, _RUN, True)

# The tests never write to C:\ProgramData\StellarHub: they use their own data folder.
os.environ.setdefault("STELLARHUB_DATA", os.path.join(_RUN, "stellarhub_testdata"))

# Engine messages are compared in English: pin the language whatever Windows uses.
os.environ.setdefault("STELLARHUB_LANG", "en")
