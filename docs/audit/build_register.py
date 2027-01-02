"""Builds the audit register from GitHub and from reviews.py. Read-only towards GitHub.

    python3 build_register.py <clone of the repository> <folder with the 16 job logs of run 52831356388>

For every open pull request: exact head, every changed file, its content fetched ONE BY ONE from GitHub by its number and hashed again here,
the changed lines counted again from the full files, the reviews that looked at it and whether the file changed since, the tests that use it,
and how the test modules ended in the independent run. Nothing is estimated: what is not known is written as not known.
"""
import base64, concurrent.futures as cf, hashlib, json, re, subprocess, sys, time
from collections import Counter
from pathlib import Path

import reviews as R

REPO, OUT = "mikemitakidis/algotrading", Path(__file__).resolve().parent
CLONE, LOGS = sys.argv[1], Path(sys.argv[2])
PRS = [34, 36, 37, 38, 39, 40, 41, 42, 44, 45, 46, 47, 48, 49, 50, 51, 53, 54, 55, 56, 57, 58, 59, 60]
RUN = "https://github.com/%s/actions/runs/52831356388" % REPO
WEB = "https://github.com/%s" % REPO


def gh(path):
    for t in range(6):
        r = subprocess.run(["gh", "api", path], capture_output=True, text=True)
        if r.returncode == 0:
            return json.loads(r.stdout)
        time.sleep(3 * (t + 1))
    raise SystemExit("GitHub did not answer: " + path)


def git(*a, ok=True):
    r = subprocess.run(["git", "-C", CLONE, *a], capture_output=True)
    if r.returncode and ok:
        raise SystemExit("git %s: %s" % (a, r.stderr.decode()[:200]))
    return r.stdout if r.returncode == 0 else None


def blob_at(sha, path):
    r = git("rev-parse", "-q", "--verify", "%s:%s" % (sha, path), ok=False)
    return r.decode().strip() if r else None


def fetched(sha):
    """One file, by its number, straight from GitHub. True only if the bytes give the same number again."""
    b = gh("repos/%s/git/blobs/%s" % (REPO, sha))
    raw = base64.b64decode(b["content"])
    return len(raw) == b["size"] and hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest() == sha


def independent():
    """{commit: {module: (result, seconds text)}} from the 16 job logs."""
    out = {}
    for f in sorted(LOGS.glob("1635416*.log")):
        t = [re.sub(r"^\S+Z ", "", x) for x in f.read_text(errors="replace").splitlines()]
        k = [i for i, x in enumerate(t) if "git log -1 --format=%H" in x]
        sha = re.sub(r"[^0-9a-f]", "", t[k[-1] + 1])
        assert len(sha) == 40, f
        mods = {}
        for x in t:
            m = re.match(r"^(test_\w+)\s+(OK|FAIL\(rc=\d+\)|NO-TESTS)\s", x)
            if m:
                mods[m[1]] = m[2]
        n = int([re.search(r"modules=(\d+)", x)[1] for x in t if x.startswith("ISOLATED_RUN ")][0])
        assert len(mods) == n, (f, len(mods), n)
        out[sha] = dict(job=int(f.stem), modules=mods)
    assert len(out) == 16
    return out


def users(head, path, tests):
    """Test modules at this head that name the file: by import, by dotted name or by path."""
    p = Path(path)
    if path.startswith("test_"):
        return []
    if p.name == "__init__.py":
        keys = [str(p.parent).replace("/", ".") + "."]
    elif p.suffix == ".py":
        d = str(p.with_suffix("")).replace("/", ".")
        keys = [d, str(p), "from %s import" % d.rpartition(".")[0]]
    else:
        keys = [p.name]
    found = []
    for name, text in tests.items():
        if name == p.stem:
            continue
        hit = any(k in text for k in keys[:2])
        if not hit and len(keys) == 3 and keys[2] != "from  import":
            hit = re.search(r"from %s import [^\n]*\b%s\b" % (re.escape(d.rpartition(".")[0]), re.escape(p.stem)), text) is not None
        if hit and name not in ("test_m17_backtesting", "test_m18_ml"):
            found.append(name)
    return sorted(found)


def main():
    ind, prs = independent(), {n: gh("repos/%s/pulls/%d" % (REPO, n)) for n in PRS}
    files = {n: [f for p in (1, 2) for f in gh("repos/%s/pulls/%d/files?per_page=100&page=%d" % (REPO, n, p))] for n in PRS}
    for n in PRS:
        assert prs[n]["state"] == "open" and prs[n]["draft"] and len(files[n]) == prs[n]["changed_files"], n
        git("cat-file", "-e", prs[n]["head"]["sha"])
    shas = sorted({f["sha"] for fs in files.values() for f in fs if f["status"] != "removed"})
    with cf.ThreadPoolExecutor(4) as ex:
        same = dict(zip(shas, ex.map(fetched, shas)))
    assert all(same.values()), "a file does not match its number"
    heads = {n: prs[n]["head"]["sha"] for n in PRS}
    parts = [n for n in PRS if n not in (50, 51, 53, 54, 55, 56, 57, 58, 59, 60)]           # what #50 is made of
    reg = []
    for n in PRS:
        head, base = heads[n], git("merge-base", heads[n], prs[n]["base"]["sha"]).decode().strip()
        tests = {Path(x).stem: git("show", "%s:%s" % (head, x)).decode() for x in git("ls-tree", "--name-only", head).decode().split() if re.match(r"test_\w+\.py$", x)}
        stat = {x.split("\t")[2]: x.split("\t")[:2] for x in git("diff", "--numstat", "--no-renames", base, head).decode().splitlines()}
        ran = ind.get(head)
        old = None if ran else next(((r, s) for s, r in ind.items() if s.startswith(TESTED.get(n, "-"))), None)
        job, tested = (ran, head) if ran else (old if old else (None, None))
        rows = []
        for f in files[n]:
            p = f["filename"]
            added, deleted = map(int, stat[p])
            assert blob_at(head, p) == f["sha"] and ((added, deleted) == (f["additions"], f["deletions"]) or f.get("patch") is None and f["additions"] + f["deletions"] == 0), (n, p)
            seen = []
            for q, sha, link, how, _ in R.REVIEWS:
                for kind, ps in how.items():
                    if p in ps and (q == n or n == 50 and q in parts):
                        b = blob_at(sha, p)
                        assert b, (q, sha, p)
                        seen.append(dict(pr=q, commit=git("rev-parse", sha).decode().strip(), how=kind, link=link, same_content=b == f["sha"]))
            src = [q for q in parts if blob_at(heads[q], p) == f["sha"] and p in {x["filename"] for x in files[q]}] if n == 50 else None
            now = {s["how"] for s in seen if s["same_content"]}
            state = "A" if "full" in now else "B" if "part" in now else "C" if seen else "D"
            res = None
            if p.startswith("test_") and p.endswith(".py"):
                m = job["modules"].get(Path(p).stem) if job else None
                res = dict(module=Path(p).stem, result=m, same_content=bool(job) and blob_at(tested, p) == f["sha"]) if m else None
            rows.append(dict(path=p, status=f["status"], added=added, deleted=deleted, blob=f["sha"], url="%s/blob/%s/%s" % (WEB, head, p), patch_shown_by_github=f.get("patch") is not None,
                             retrieved_and_hash_equal=same[f["sha"]], comes_from=src, reviews=seen, review_state=state, used_by_tests=users(head, p, tests), independent=res,
                             tested_content_same=None if not job else blob_at(tested, p) == f["sha"]))
        reg.append(dict(pr=n, title=prs[n]["title"], head=head, base_branch=prs[n]["base"]["ref"], base=base, files=rows,
                        independent=None if not job else dict(run=RUN, job=job["job"], tested=tested, head_is_tested=tested == head, modules=len(job["modules"]), failed=sorted(k for k, v in job["modules"].items() if v.startswith("FAIL")))))
    write(reg)


TESTED = {44: "5dd7d21", 50: "37630b0", 51: "b9da4c6", 53: "72e5fcd"}
STATE = {"A": "read completely, unchanged since", "B": "looked at in part, unchanged since", "C": "looked at earlier, **changed since** (or only its checksum)", "D": "**not named in any review**"}


def write(reg):
    (OUT / "register.json").write_text(json.dumps(dict(repository=REPO, main="963bb893c81c2482a08d78a11b1aafe98f542b51", review_states=STATE, pull_requests=reg, findings=[dict(zip(("id", "pr", "at", "source", "finding", "answer", "state"), x)) for x in R.FINDINGS]), indent=1) + "\n")
    for r in reg:
        n, L = r["pr"], []
        L += ["# Pull request #%d" % n, "", r["title"], "", "- **Head:** `%s`" % r["head"], "- **Compared with:** `%s` (branch `%s`)" % (r["base"], r["base_branch"]), "- **Files:** %d, all fetched one by one and hashed again; changed lines counted from the full files" % len(r["files"])]
        i = r["independent"]
        if i is None:
            L += ["- **Independent run:** none. This pull request was not in the run of 30 December"]
        else:
            L += ["- **Independent run:** [job %d](%s/job/%d), **not passed**. %d modules, failed: %d. Tested commit `%s`%s" % (i["job"], i["run"], i["job"], i["modules"], len(i["failed"]), i["tested"], "" if i["head_is_tested"] else ", **not the present head**")]
        if n in R.SERVER:
            L += ["- **On the server:** " + R.SERVER[n]]
        revs = [x for x in R.REVIEWS if x[0] == n]
        L += ["", "## Reviews", ""] + (["| Commit | Extent and result, in short | Where |", "|---|---|---|"] + ["| `%s` | %s | %s |" % (s[:12], t, "[link](%s)" % l if l.startswith("http") else l) for _, s, l, _, t in revs] if revs else ["None."])
        fnd = [x for x in R.FINDINGS if x[1] == n]
        L += ["", "## Findings", ""] + (["| No. | At | Finding | Answer | State |", "|---|---|---|---|---|"] + ["| [%s](%s) | `%s` | %s | %s | %s |" % (a, s, at, f, an, st) if s.startswith("http") else "| %s | `%s` | %s (%s) | %s | %s |" % (a, at, f, s.split(";")[0], an, st) for a, _, at, s, f, an, st in fnd] if fnd else ["None recorded."])
        L += ["", "## Files", "", "Review: **A** %(A)s · **B** %(B)s · **C** %(C)s · **D** %(D)s" % STATE, "", "Independent: result of this test module, only if the tested file is the present one. \"differs\" = another version was tested.", ""]
        L += ["| File | Change | Content | Review | %sTests that use it | Independent |" % ("From | " if n == 50 else ""), "|---|---|---|---|%s---|---|" % ("---|" if n == 50 else "")]
        for f in r["files"]:
            t, x = f["used_by_tests"], f["independent"]
            got = "" if not x else ("differs" if not x["same_content"] else "ok" if x["result"] == "OK" else "**failed**" if x["result"].startswith("FAIL") else "no tests in it")
            if not got and i is not None and not f["tested_content_same"]:
                got = "differs"
            c = dict(R_=" ".join("[%s](%s)" % (s["commit"][:7], s["link"]) if s["link"].startswith("http") else s["commit"][:7] for s in f["reviews"]))
            L += ["| [%s](%s)%s | %s +%d −%d | `%s` | **%s** %s | %s%s | %s |" % (f["path"], f["url"], "" if f["patch_shown_by_github"] else " ¹", f["status"], f["added"], f["deleted"], f["blob"][:10], f["review_state"], c["R_"],
                                                                                   ("%s | " % (" ".join("#%d" % q for q in f["comes_from"]) or "**only here**")) if n == 50 else "", ", ".join(t[:4]) + (" and %d more" % (len(t) - 4) if len(t) > 4 else "") or ("" if f["path"].startswith("test_") else "none by name"), got)]
        if any(not f["patch_shown_by_github"] for f in r["files"]):
            L += ["", "¹ GitHub does not show the change of this file in the list of the pull request. It gives neither the text nor the number of lines. It was fetched completely, by its number, and its lines were counted here."]
        (OUT / ("PR_%d.md" % n)).write_text("\n".join(L) + "\n")
    readme(reg)
    for r in reg:
        c = Counter(f["review_state"] for f in r["files"])
        print(r["pr"], r["head"][:8], len(r["files"]), dict(c), None if not r["independent"] else (r["independent"]["head_is_tested"], len(r["independent"]["failed"])), sum(not f["patch_shown_by_github"] for f in r["files"]))


def group(path):
    return next((g for g, p in R.ORDER if re.match(p, path)), R.ORDER[-1][0])


def readme(reg):
    by, one = {r["pr"]: r for r in reg}, {}
    for r in reg:
        for f in r["files"]:
            one.setdefault((f["path"], f["blob"]), []).append((r["pr"], f))
    best = {k: min(f["review_state"] for _, f in v) for k, v in one.items()}
    first = lambda k: next(((n, f) for n, f in one[k] if n != 50), one[k][0])                      # noqa: E731
    n50 = by[50]["files"]
    hidden = [f for f in n50 if not f["patch_shown_by_github"]]
    code = [k for k in best if not k[0].startswith("test_") and not k[0].endswith(".md")]
    c, cc = Counter(best.values()), Counter(best[k] for k in code)
    seen_head = [r["pr"] for r in reg if any(x[0] == r["pr"] and git("rev-parse", x[1]).decode().strip() == r["head"] for x in R.REVIEWS)]
    L = ["# Audit register of all open pull requests", "", "**State:** 2 January 2027. `main` is `963bb893c81c2482a08d78a11b1aafe98f542b51`. %d open drafts, nothing merged. Requested by the owner on 31 December." % len(reg), "",
         "**Result: the audit is not complete.** The open pull requests hold %d different file versions (a file that several of them change counts once per version)." % len(best), "",
         "| | All files | Code, scripts and settings (no tests, no documents) |", "|---|---|---|"]
    L += ["| **%s** %s | %d | %d |" % (k, STATE[k], c[k], cc[k]) for k in "ABCD"]
    L += ["", "**B is no complete reading either.** `bot/risk_authority/engine.py`, which decides about every order, is only B in its final form.", "",
          "No complete test run by somebody else has passed yet: the one of 30 December failed in all 16 jobs.", "",
          "A file counts as looked at only if a review **names or describes it**. Reviews that speak of \"the changed files\" in general may have covered more; that cannot be proven and is not counted.", "",
          "## Pull requests", "", "| PR | Head | Files | A | B | C | D | Present head reviewed? | Independent run | Author's own full run (not independent) |", "|---|---|---|---|---|---|---|---|---|---|"]
    for r in reg:
        n, x, i, a = r["pr"], Counter(f["review_state"] for f in r["files"]), r["independent"], R.AUTHOR.get(r["pr"])
        run = "not in the run" if i is None else "failed, %d of %d modules%s" % (len(i["failed"]), i["modules"], "" if i["head_is_tested"] else "; older commit")
        own = "none, document only" if a is None else "%d modules, %d failed%s" % (a[1], a[2], "" if r["head"].startswith(a[0]) else " at `%s`" % a[0])
        L += ["| [#%d](PR_%d.md) | `%s` | %d | %d | %d | %d | %d | %s | %s | %s |" % (n, n, r["head"], len(r["files"]), x["A"], x["B"], x["C"], x["D"], "yes, see page" if n in seen_head else "**no**", run, own)]
    L += ["", "Each page lists every file with its number, the reviews, the tests that use it and the independent result. The same data for machines: `register.json`.", "",
          "## Pull request #50: the 23 files that GitHub leaves out", "",
          "GitHub shows %d of %d changes. For the other %d it shows no text and reports **0 changed lines**; in truth they have %d. The total at the top of the pull request is right (21,591 lines added), but the list adds up to only %d." % (len(n50) - len(hidden), len(n50), len(hidden), sum(f["added"] for f in hidden), sum(f["added"] for f in n50 if f["patch_shown_by_github"])), "",
          "All 94 files were fetched one by one and their numbers calculated again: all equal. **%d of the 94 are identical to a file in one of the smaller pull requests**, where the change can be read. The rest exist only in #50: %s." % (sum(bool(f["comes_from"]) for f in n50), ", ".join("`%s`" % f["path"] for f in n50 if not f["comes_from"])), "",
          "| Left out by GitHub | Lines | Read it in | Review |", "|---|---|---|---|"]
    L += ["| [%s](%s) | +%d −%d | %s | %s |" % (f["path"], f["url"], f["added"], f["deleted"], " ".join("#%d" % q for q in f["comes_from"]), f["review_state"]) for f in hidden]
    L += ["", "## What still has to be read", "", "Proposed order: the closer to orders, limits and keys, the earlier. **C** = changed since the review, **D** = not named in any review.", ""]
    must = [f for f in n50 if f["path"] in R.TEN]
    head50, read = R.AUTHOR_READ
    assert head50 == by[50]["head"] and set(read) == set(R.TEN), "the reading is for another commit"
    L += ["**First, for the merge of #50:** these %d files decide about orders, limits, start and stop. Together %d added lines, in their final form." % (len(must), sum(f["added"] for f in must)), "", "| File | Lines | State | Change to read |", "|---|---|---|---|"]
    L += ["| [%s](%s) | +%d −%d | %s | %s |" % (f["path"], f["url"], f["added"], f["deleted"], f["review_state"], " ".join("#%d" % r["pr"] for r in reg if r["pr"] < 50 and f["path"] in {x["path"] for x in r["files"]})) for f in must]
    L += ["", "### Reading of these ten files", "", "ChatGPT read them **in part** on 31 December ([review](%s)) and asked that none of them be set to A. The author has read them line by line at `%s`. **That is not independent and changes no state.**" % (R.I3 % 8260817047, head50[:12]), "",
          "| File | Lines read by the author | Not read | Result |", "|---|---|---|---|"]
    L += ["| `%s` | %s | %s | %s |" % (p, *read[p]) for p in R.TEN]
    more = R.AUTHOR_READ_MORE
    assert more[0] == by[50]["head"], "the reading is for another commit"
    L += ["", "**Further files, read line by line by the author** at the same commit (1 and 2 January). Not independent either.", "", "| File | Lines read | Result |", "|---|---|---|"]
    L += ["| `%s` | %s | %s |" % (p, *v) for p, v in more[1].items()]
    L += ["", "Proof of every finding, on the real code and offline: `repro/findings_2026_12_31.py`, output in `repro/findings_2026_12_31.txt`. A50-8 and A50-9: the tests named `Today` in `test_m21_a50_protected_proposals.py` of #56. R56-1 to R56-8, A50-10, R56b-1 to R56b-5 and A50-12: the commits of #56 that contain only failing tests (`9e152c6`, `c1d68f2`, `e4047ee`, `d3b7fcf`).", ""]
    for g, _ in R.ORDER:
        todo = sorted((k for k in best if best[k] in "CD" and group(k[0]) == g), key=lambda k: k[0])
        if g.startswith(("6", "7")):
            L += ["**%s:** %d, see the pages." % (g, len(todo)), ""]
            continue
        L += ["**%s** (%d)" % (g, len(todo)), "", "| File | In | Lines | State |", "|---|---|---|---|"]
        for k in todo:
            n, f = first(k)
            L += ["| [%s](%s) | #%d | +%d −%d | %s |" % (k[0], f["url"], n, f["added"], f["deleted"], best[k])]
        L += [""]
    openf = [x for x in R.FINDINGS if "**open" in x[6] or "not reviewed" in x[6] or "no review" in x[6] or "not run independently" in x[6]]
    L += ["## Findings that are not finished", "", "| No. | PR | Finding | Answer | State |", "|---|---|---|---|---|"] + ["| %s | %s | %s | %s | %s |" % (a, "#%d" % n if n else "main", f, an, st) for a, n, _, _, f, an, st in openf]
    L += ["", "All %d findings are on the pages." % len(R.FINDINGS), "", "## The independent run of 30 December", "",
          "[Run 52831356388](%s), 16 jobs, **all failed**. 1,298 of the 1,300 failing tests failed because of empty settings in the workflow file, two because of a test that read the machine's own folders. The results per module are recorded because they are real; **they are no acceptance**." % RUN, "",
          "- Not in that run: #48 (a document), #54, #55, #56 to #60.", "- An older commit was tested for: %s." % ", ".join("#%d" % r["pr"] for r in reg if r["independent"] and not r["independent"]["head_is_tested"]),
          "- A second run needs the owner's approval. None is given. The corrected text is `independent-suite.yml.example`; `check_suite_definition.py` checks it offline.", "", "## Limits of this register", "",
          "- The author of the code built it. Please check it by sample; `build_register.py` builds it again from GitHub.",
          "- \"Tests that use it\" means that a test names the file. It does not say how well it is tested.",
          "- Reviews from chat are recorded only where the owner passed them on. **The last versions of #34 and #36 to #40 were approved in chat by 29 December; GitHub holds no text of those reviews**, so their files count as D or C.",
          "- **A comment on GitHub does not prove who approved something:** the operator and both assistants write under the same account.",
          "- `reviews.py` is kept by hand. A review that is missing there makes the picture worse than it is, never better."]
    (OUT / "README.md").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    if len(sys.argv) > 3 and sys.argv[3] == "--text-only":
        write(json.loads((OUT / "register.json").read_text())["pull_requests"])
    else:
        main()
