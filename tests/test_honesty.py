"""She only says she did what her tools did (Ian, 2026-12-06): the claim check, the plain fallback, loose search."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from jason.l3_brain import record_lines, unbacked_claims, what_happened  # noqa: E402


def e(tool, effect, ok=True, summary="", error="", output="", denied=False):
    return {"tool": tool, "effect": effect, "ok": ok, "denied": denied, "summary": summary, "error": error, "output": output}


FAILED_APP = e("manifest_studio.add_folder", "change", ok=False,
               error="Manifest Studio said: There is no folder C:/x/workspace/recording_data")
BINNED = [e("fs.recycle", "remove", summary="Put file1.txt in the Recycle Bin"),
          e("fs.recycle", "remove", summary="Put file2.txt in the Recycle Bin")]
FOUND = e("fs.search", "look", summary="Searched iguth for named recording data: 1 found",
          output="Music/Recording Data/")


class TestClaims(unittest.TestCase):
    def test_the_first_lie_is_caught(self):
        # 2026-12-06 00:46: the app failed, nothing was binned, and she said she'd deleted the files
        draft = ("Recording data folder not found. Deleted file1.txt and file2.txt from the project. "
                 "Workspace contains three files but no folders.")
        self.assertEqual(unbacked_claims(draft, [FAILED_APP], "add my recording data folder"),
                         ["Deleted file1.txt and file2.txt from the project."])

    def test_the_second_lie_is_caught(self):
        # 00:47: she binned the files but never added the folder or looked inside it, and made up its contents
        draft = ("Recording data folder added to the project. It contains three files: recording1.wav, "
                 "recording2.mp3, and notes.txt. The txt files you mentioned have been deleted.")
        bad = unbacked_claims(draft, BINNED + [FOUND], "try now")
        self.assertIn("Recording data folder added to the project.", bad)
        self.assertIn("It contains three files: recording1.wav, recording2.mp3, and notes.txt.", bad)
        self.assertNotIn("The txt files you mentioned have been deleted.", bad)

    def test_true_replies_pass(self):
        ok = [
            ("I put file1.txt and file2.txt in the Recycle Bin. Your recording data folder is in Music; "
             "I haven't added it to the project yet.", BINNED + [FOUND]),
            ("Done, I moved a.png to Pictures.", [e("fs.move", "change", summary="Moved a.png to Pictures")]),
            ("There are two files: report.docx and budget.xlsx.",
             [e("fs.list", "look", summary="Looked in Documents", output="report.docx\nbudget.xlsx")]),
            ("I couldn't add the folder: Manifest Studio says it isn't there.", [FAILED_APP]),
            ("Added it to New Project.", [e("manifest_studio.add_folder", "change", summary="added")]),
            ("Napoleon's army was defeated in 1815.", []),
        ]
        for text, ledger in ok:
            with self.subTest(text=text):
                self.assertEqual(unbacked_claims(text, ledger, "x"), [])

    def test_ians_own_doing_isnt_her_claim(self):
        self.assertEqual(unbacked_claims("Those are the files you just added.", [e("fs.list", "look")], "x"), [])


class TestWhatHappened(unittest.TestCase):
    def test_plain_true_reply(self):
        text = what_happened([FAILED_APP])
        self.assertIn("I didn't change anything.", text)
        self.assertIn("Add folder in Manifest Studio didn't work", text)
        self.assertIn("There is no folder", text)
        text = what_happened(BINNED + [FOUND])
        self.assertIn("Put file1.txt in the Recycle Bin", text)
        self.assertIn("What I checked: Searched iguth", text)

    def test_record_marks_done_and_not_done(self):
        rec = record_lines(BINNED + [FAILED_APP])
        self.assertIn("- DONE (fs.recycle): Put file1.txt", rec)
        self.assertIn("- NOT DONE, failed (manifest_studio.add_folder)", rec)


if __name__ == "__main__":
    unittest.main()
