"""The one change of protected files that waits for the operator: five patches, twelve files and one new file (M21, January 2027).

TEST-ONLY helper. It writes nothing into the repository and opens no connection; it reads files and git objects and applies the patches to
copies in a temporary folder.

Before the change the tests of the proposals compare "today" with "today + patch". Once the patches are in the files, "today" is gone and the
same tests would fail for no reason, and the guards for protected files would refuse the change. So the contents before and after are
recorded here, file by file, and every test can ask for both whichever state the repository is in:

    state()          "before", "after", or "mixed" when a file is neither: then a test fails
    content(rel, 0)  the file before the change, from git
    content(rel, 1)  the file after all five patches: from the repository if they are in, otherwise from a copy

``python3 _protected_transition.py`` prints the table again after a patch has changed.
"""
from __future__ import annotations

import functools
import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent
PATCHES = (                                                                     # in this order: the second one is written on top of the first
    "docs/research/a50_protected_changes/engine.patch.txt",
    "docs/research/a50_protected_changes/m14_drawdown.patch.txt",
    "docs/research/a50_protected_changes/session.patch.txt",                     # A51-1, on top of the second one
    "docs/research/a50_protected_changes/dashboard.patch.txt",
    "docs/research/m14_short_exposure/proposed_change.patch.txt",
)
FILES = {                                                                       # file -> (git blob before, git blob after)
    "bot/risk_authority/dashboard_read.py":              ("8b39c45f9efed3b6abc6657dfbbb8e0d777c7d88", "ba57e0b27401dde2dcb668eb93ead5fc4693814b"),
    "bot/risk_authority/engine.py":                      ("080898e4b30136152fdb4288e7602511f842a76d", "f21925232eeb6ba358cc8d54179b79f7618591e4"),
    "bot/risk_authority/exposure_reading.py":            ("d98ac4234906886505ff7ae7f6244d1d95d9d57c", "2dcea7ce9da567beade38d78ad937956a2645d3d"),
    "bot/risk_authority/ibkr_paper_reader.py":           ("887efd4fbe960fd358768722edecefd94caa291e", "644758d4d94330dc85b71e7328b65313b984aecc"),
    "bot/risk_authority/ingest.py":                      ("e5d42d7e707536e3ea53b15d0c9023994381ae7f", "368c69468769821e038c96c1e20e5b63c8fc3474"),
    "bot/risk_authority/ingest_etoro_exposure.py":       ("0eeebea885fc51594f19bd36843c54ee81f92d50", "a21f87d5f82d8d1c5c2db9d3b62cd890370ceab3"),
    "bot/risk_authority/ingest_exposure.py":             ("445a33e4713ae32836fcb9a06933909df824ae39", "065b440fb3293165f78fea80b29f3951d0215a48"),
    "bot/risk_authority/ingest_ibkr.py":                 ("15dc7c9cb6bb88073408973c02a1d8a34d4eee84", "1dac35ff7054543f826c0ce6721a824701860a50"),
    "bot/risk_authority/ingest_ibkr_exposure.py":        ("f0c8b77b088882962b7aaa618ba1931549ebc164", "8618e0f4bd10c8325619619309710df7add24e02"),
    "bot/risk_authority/paper_drawdown.py":              (None, "047249789fae22b8632c0287f91818a13b625e09"),
    "bot/risk_authority/snapshot.py":                    ("f5e0b1eed05e83927fa67f5a8f30fec3a83d0038", "fb00f4d2177f88eeae1e23d611dba4ed3c235be0"),
    "dashboard/app.py":                                  ("44f890223538e4b74c40f3e09db7aff1eadac309", "a87d1c1e9c67f156894af3010d1544fb205efe82"),
    "tools/ingest_exposure_state.py":                    ("c9f04c4aa28ebfb73c253a689146864a9d40285b", "d684d89fd148e5075f626150948650e93308b89f"),
}


def blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def now(rel, repo=REPO):
    f = repo / rel
    return blob(f.read_bytes()) if f.is_file() else None


def state(repo=REPO):
    have = [now(rel, repo) for rel in FILES]
    for i, name in enumerate(("before", "after")):
        if have == [v[i] for v in FILES.values()]:
            return name
    return "mixed"


def before(rel, repo=REPO):
    """The bytes before the change, or None for the file that is new."""
    b = FILES[rel][0]
    return None if b is None else subprocess.run(["git", "cat-file", "blob", b], cwd=repo, check=True, capture_output=True, timeout=20).stdout


def apply(root, patches=PATCHES, repo=REPO):
    for p in patches:
        subprocess.run(["git", "apply", "--unsafe-paths", str(repo / p)], cwd=root, check=True, capture_output=True, timeout=60,
                       env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(Path(root).parent)))


@functools.lru_cache(maxsize=None)
def built(repo=REPO, patches=PATCHES):
    """{file: bytes} of the patches on the files before the change. Nothing is taken from the files as they are now."""
    root = Path(tempfile.mkdtemp(prefix="transition_"))
    try:
        for rel, (old, _) in FILES.items():
            if old is not None:
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_bytes(before(rel, repo))
        apply(root, patches, repo)
        return {str(f.relative_to(root)): f.read_bytes() for f in sorted(root.rglob("*")) if f.is_file()}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def content(rel, after, repo=REPO, alone=None):
    """``alone``: as long as the change is not made, only these patches. For a test that loads one file beside the repository's others, which do
    not know the other patches yet. Once the change is made it gets the final file like everybody else."""
    if not after:
        return before(rel, repo)
    return (repo / rel).read_bytes() if state(repo) == "after" else built(repo, alone or PATCHES)[rel]


if __name__ == "__main__":
    for rel, data in built().items():
        old = FILES.get(rel, (None,))[0]
        print("    %-52s (%s, %s)," % ('"%s":' % rel, '"%s"' % old if old else "None", '"%s"' % blob(data)))
