"""Finding things from Ian's own words (ADR-0030): a made-up but realistic PC, and hundreds of messy ways of asking.

None of Ian's real folder or file names are used (Ian, 2026-12-06). His two real failed requests are included in
spirit: "recording data" and "the manifest studio backups folder".

Pass marks (the plan): the right thing at least 95 times in 100; never confidently wrong; every search < 1 s
from the map.
"""
from __future__ import annotations

import random
import shutil
import tempfile
import time
import unittest
from pathlib import Path

import _paths  # noqa: F401

from jason.l4_action import findwords as fw
from jason.l4_action.namemap import NameMap
from jason.l7_governance import canon

TREE = [
    # (path under Home, is_dir)
    ("Documents/Claude/Projects/Manifest Studio/Backups/TP-7/TP-7 MTP Device/library/kick.wav", False),
    ("Documents/Claude/Projects/Manifest Studio/Backups/TP-7/TP-7 MTP Device/recordings/rec001.wav", False),
    ("Documents/Claude/Projects/Manifest Studio/Projects/Night Run/session.json", False),
    ("Documents/Claude/Projects/Manifest Studio/Exports/night run v2.wav", False),
    ("Documents/Claude/Projects/Truly/connections/manifest_studio/truly-connection.toml", False),
    ("Documents/Claude/Projects/Truly/data/eventlog/e1.ndjson", False),
    ("Documents/Claude/Projects/Storm/Presets/Warm Pad.preset", False),
    ("Documents/Claude/Projects/Spark Catcher/Ideas/idea-001.md", False),
    ("Documents/Budget 2026.xlsx", False),
    ("Documents/Budget 2025.xlsx", False),
    ("Documents/Car Insurance Policy.pdf", False),
    ("Documents/Resume Final.docx", False),
    ("Documents/Taxes/2025/W2 Form.pdf", False),
    ("Documents/Lease Agreement Apartment.pdf", False),
    ("Music/Recording Data/take1.wav", False),
    ("Music/Recording Data/take2.wav", False),
    ("Music/Raw Audio/field-noise.wav", False),
    ("Music/Mixes 2025/summer mix.mp3", False),
    ("Music/Beats/Lo-Fi Beats/beat 01.wav", False),
    ("Music/Sample Packs/Drum Kit Vol 2/snare.wav", False),
    ("Downloads/invoice_march_2026.pdf", False),
    ("Downloads/SparkCatcherSetup.exe", False),
    ("Downloads/Guitar Tabs/wonderwall.txt", False),
    ("Pictures/Vacation 2024/beach.jpg", False),
    ("Pictures/Screenshots/screen 1.png", False),
    ("Pictures/Profile Photos/me.png", False),
    ("Videos/Cinema Projects/Night Drive/rough cut.mp4", False),
    ("Videos/Wedding Video/full.mp4", False),
    ("Desktop/Tax Return 2025.pdf", False),
    ("Desktop/grocery list.txt", False),
    ("Desktop/Old Desktop Stuff/readme.txt", False),
]

# (what Ian might call it, the real path under Home)
TARGETS = [
    ("manifest studio backups", "Documents/Claude/Projects/Manifest Studio/Backups"),
    ("recording data", "Music/Recording Data"),
    ("raw audio", "Music/Raw Audio"),
    ("mixes 2025", "Music/Mixes 2025"),
    ("lo fi beats", "Music/Beats/Lo-Fi Beats"),
    ("drum kit vol 2", "Music/Sample Packs/Drum Kit Vol 2"),
    ("sample packs", "Music/Sample Packs"),
    ("budget 2026", "Documents/Budget 2026.xlsx"),
    ("car insurance policy", "Documents/Car Insurance Policy.pdf"),
    ("resume final", "Documents/Resume Final.docx"),
    ("lease agreement apartment", "Documents/Lease Agreement Apartment.pdf"),
    ("w2 form", "Documents/Taxes/2025/W2 Form.pdf"),
    ("invoice march 2026", "Downloads/invoice_march_2026.pdf"),
    ("spark catcher setup", "Downloads/SparkCatcherSetup.exe"),
    ("guitar tabs", "Downloads/Guitar Tabs"),
    ("vacation 2024", "Pictures/Vacation 2024"),
    ("screenshots", "Pictures/Screenshots"),
    ("profile photos", "Pictures/Profile Photos"),
    ("cinema projects", "Videos/Cinema Projects"),
    ("night drive", "Videos/Cinema Projects/Night Drive"),
    ("wedding video", "Videos/Wedding Video"),
    ("tax return 2025", "Desktop/Tax Return 2025.pdf"),
    ("grocery list", "Desktop/grocery list.txt"),
    ("old desktop stuff", "Desktop/Old Desktop Stuff"),
    ("storm presets", "Documents/Claude/Projects/Storm/Presets"),
    ("warm pad preset", "Documents/Claude/Projects/Storm/Presets/Warm Pad.preset"),
    ("spark catcher ideas", "Documents/Claude/Projects/Spark Catcher/Ideas"),
    ("manifest studio exports", "Documents/Claude/Projects/Manifest Studio/Exports"),
    ("tp-7 mtp device", "Documents/Claude/Projects/Manifest Studio/Backups/TP-7/TP-7 MTP Device"),
    ("night run project", "Documents/Claude/Projects/Manifest Studio/Projects/Night Run"),
    ("night run session", "Documents/Claude/Projects/Manifest Studio/Projects/Night Run/session.json"),
]

FRAMES = ["{}", "the {} folder", "can you find {}", "where is my {}", "open the {} file", "locate {} please",
          "find the {} thing"]


def _typo(word: str, rnd: random.Random) -> str:
    if len(word) < 5 or word.isdigit():
        return word
    i = rnd.randrange(1, len(word) - 2)
    if rnd.random() < 0.5:
        return word[:i] + word[i + 1] + word[i] + word[i + 2:]     # two letters swapped
    return word[:i] + word[i + 1:]                                   # a letter dropped


def phrasings(base: str, rnd: random.Random) -> list[str]:
    words = base.split()
    out = {base, base.upper(), "_".join(words), "-".join(words), "".join(words) if len(words) == 2 else base}
    if len(words) > 1:
        out.add(" ".join(reversed(words)))
        sh = words[:]
        rnd.shuffle(sh)
        out.add(" ".join(sh))
    for _ in range(3):                                               # one misspelled word
        k = rnd.randrange(len(words))
        out.add(" ".join(_typo(w, rnd) if j == k else w for j, w in enumerate(words)))
    if len(words) >= 3:                                              # one word left out, and "X in Y"
        out.add(" ".join(words[1:]))
        out.add(f"{words[-1]} in {' '.join(words[:-1])}")
    if len(words) >= 2:                                              # two misspellings at once
        out.add(" ".join(_typo(w, rnd) for w in words))
    long = [w for w in words if len(w) >= 6 and not w.isdigit()]
    if long:                                                         # a shortened word
        out.add(" ".join(w[:4] if w == long[0] else w for w in words))
    return [rnd.choice(FRAMES).format(p) for p in sorted(out)]


class FakePlaces:
    def __init__(self, home):
        self.home = home

    def listing(self):
        return [{"path": canon(self.home), "level": "look"}]


class FakeGov:
    def __init__(self, home):
        self.places = FakePlaces(home)

    def off_limits(self, p):
        return False

    def own_folder_locked(self, p):
        return False


class FindWordsCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.home = cls.tmp / "Home"
        for rel, is_dir in TREE:
            p = cls.home / rel
            if is_dir:
                p.mkdir(parents=True, exist_ok=True)
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x")
        rnd = random.Random(7)                                       # noise: everyday clutter
        clutter = ["IMG", "track", "untitled", "New folder", "copy of", "final", "draft", "notes", "export", "temp"]
        for n in range(1500):
            d = cls.home / rnd.choice(["Downloads", "Pictures", "Music", "Documents", "Desktop"]) / \
                f"{rnd.choice(clutter)} {n // 40}"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{rnd.choice(clutter)}_{n:04d}.{rnd.choice(['jpg', 'wav', 'txt', 'pdf', 'mp3'])}").write_text("x")
        cls.gov = FakeGov(cls.home)
        cls.map = NameMap(cls.tmp / "namemap.sqlite", cls.gov)
        cls.map.build()

    @classmethod
    def tearDownClass(cls):
        cls.map.db.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _run(self, use_map: bool):
        rnd = random.Random(11)
        total = right = asked = wrong = 0
        misses, slow = [], 0.0
        folder = str(self.home)
        if not use_map:
            saved, self.map.mapped = self.map.mapped, {}
        try:
            for base, rel in TARGETS:
                want = canon(self.home / rel)
                for text in phrasings(base, rnd):
                    t0 = time.perf_counter()
                    res = self.map.search(text, [folder])
                    slow = max(slow, time.perf_counter() - t0)
                    v = res["verdict"]
                    total += 1
                    if v.kind == "one" and v.best[0][1] == want:
                        right += 1
                    elif v.kind == "choose" and any(p == want for _s, p in v.best):
                        asked += 1
                    else:
                        wrong += v.kind == "one"
                        misses.append((text, v.kind, [p.split("/Home/")[-1] for _s, p in v.best[:3]]))
        finally:
            if not use_map:
                self.map.mapped = saved
        return total, right, asked, wrong, misses, slow

    def test_hundreds_of_messy_requests_from_the_map(self):
        total, right, asked, wrong, misses, slow = self._run(use_map=True)
        self.assertGreaterEqual(total, 200)
        self.assertGreaterEqual(right / total, 0.95, f"{right}/{total} right; misses: {misses[:15]}")
        self.assertLessEqual(wrong, total // 100, f"confidently wrong: {[m for m in misses if m[1] == 'one']}")
        self.assertLess(slow, 1.0, "every search from the map is under a second")

    def test_the_live_walk_scores_the_same_way(self):
        total, right, asked, wrong, misses, _ = self._run(use_map=False)
        self.assertGreaterEqual(right / total, 0.95, f"{right}/{total}; misses: {misses[:15]}")

    def test_his_two_real_requests(self):
        for text, rel in [("can you locate the manifest studio backups folder",
                           "Documents/Claude/Projects/Manifest Studio/Backups"),
                          ("manifest_studio_backups", "Documents/Claude/Projects/Manifest Studio/Backups"),
                          ("add recording data folder to that project", "Music/Recording Data"),
                          ("recording_data", "Music/Recording Data")]:
            v = self.map.search(text, [str(self.home)])["verdict"]
            self.assertEqual((v.kind, v.best[0][1]), ("one", canon(self.home / rel)), text)

    def test_a_parent_never_wins_because_it_holds_part_of_the_words(self):
        q = fw.parse("manifest studio backups")
        base = str(self.home)
        inner = fw.score(q, canon(self.home / "Documents/Claude/Projects/Manifest Studio/Backups"), True, base)
        parent = fw.score(q, canon(self.home / "Documents/Claude/Projects/Manifest Studio"), True, base)
        other = fw.score(q, canon(self.home / "Documents/Claude/Projects/Truly/connections/manifest_studio"), True, base)
        self.assertGreater(inner - max(parent, other), fw.GAP)

    def test_nothing_that_fits_is_said_plainly(self):
        v = self.map.search("quarterly marketing deck", [str(self.home)])["verdict"]
        self.assertEqual(v.kind, "none")

    def test_two_real_twins_ask_ian(self):
        v = self.map.search("budget", [str(self.home)])["verdict"]
        self.assertEqual(v.kind, "choose")
        self.assertEqual(len(v.best), 2)

    def test_word_matching_rules(self):
        m = fw.word_match
        self.assertEqual(m("recording", "recording"), 1.0)
        self.assertGreater(m("recrding", "recording"), 0.7)       # a dropped letter
        self.assertGreater(m("reocrding", "recording"), 0.7)      # two letters swapped
        self.assertGreater(m("backup", "backups"), 0.9)           # plural
        self.assertGreater(m("rec", "recording"), 0.6)            # shortened
        self.assertEqual(m("2025", "2026"), 0.0)                  # numbers are exact
        self.assertEqual(fw.parse("the Manifest_Studio-backups folder").tokens, ["manifest", "studio", "backups"])
        self.assertEqual(fw.words_of("RawAudio"), ["raw", "audio"])

    def test_chatty_words_are_not_name_words(self):
        self.assertEqual(fw.parse("Hey Truly can you find my backup documents file manifest?").tokens,
                         ["backup", "documents", "manifest"])

    def test_a_date_windows_cant_show_never_breaks_a_listing(self):
        from jason.l4_action.files import _when
        self.assertEqual(_when(1e20), "date unknown")       # files from a TP-7 backup, 2026-12-06

    def test_the_map_keeps_up_with_changes(self):
        new = self.home / "Music" / "Brand New Session"
        new.mkdir()
        self.map.touch(str(new))
        v = self.map.search("brand new session", [str(self.home)])["verdict"]
        self.assertEqual(v.best[0][1], canon(new))
        new.rmdir()
        v = self.map.search("brand new session", [str(self.home)])["verdict"]
        self.assertNotEqual(v.kind, "one", "something that's gone is never offered")


if __name__ == "__main__":
    unittest.main()
