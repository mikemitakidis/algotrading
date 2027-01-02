"""Proof that the OPERATOR approved exactly this step, once. Verified offline with his signature.

The shared copy for everything under ``bot`` and ``tools``. Pull requests #54 and #55 still carry their own; when they are merged they use this one.

Why not a GitHub comment: the operator and both assistants write under the same GitHub account. A comment therefore shows what was
recorded, not who approved it. An address of a comment shows even less.

How: the operator has a private key with a passphrase on his own computer, never on the server and never in this repository. He signs
a short text that names the step, the exact things it is for (checksums of the files, or one order), a time window and a number.
        ssh-keygen -Y sign -f <his key> -n algo-trader-approval approval.txt        (makes approval.txt.sig)
``check`` accepts the text only if every character is the one expected here, the time fits, and ``ssh-keygen`` confirms the signature with
the public key below. ``use_once`` then marks the number as used, before anything else happens. Any doubt refuses.

OPERATOR_KEY is the public half of the key that the operator made himself and handed over on 2 January 2027. Its fingerprint:
        SHA256:+m6WyHk9LbaFkdvNMBhDdGfbtLDRCUTTDwBnXfsTBms
He compares it on his own computer with ``ssh-keygen -lf algo_operator.pub``. The key approves nothing by itself: each step still needs its own signed
text. It counts on the server only after this change has been reviewed, merged and deployed. Empty or damaged = EVERYTHING IS REFUSED.
What this cannot do: protect against somebody who can change these files on the server. The launcher pins their checksums.
"""
import os
import re
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone

OPERATOR_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDXp4anitH0elAyEDAr0urAmJxGEiGrBX+mXwIIWfGlv"                   # the public half, nothing else
NAMESPACE = "algo-trader-approval"
LONGEST = timedelta(hours=48)
TOOL = "/usr/bin/ssh-keygen"


class NotApproved(ValueError):
    """The message is one of this file's own texts and quotes nothing."""


def text(step, number, valid_from, valid_until, subject):
    """The exact text to sign. ``subject``: {name: value}, what the approval is for."""
    fields = [("step", step), ("number", number), ("valid-from", valid_from), ("valid-until", valid_until)] + sorted(subject.items())
    for k, v in fields:
        if not re.fullmatch(r"[a-z0-9_.-]{1,60}", k, re.A) or not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_.:+/-]{1,200}", v, re.A):
            raise NotApproved("the text of the approval has a form that is not allowed")
    return "I approve ONE execution of this step of the algo-trader project, and nothing else.\n" + "".join("%s: %s\n" % f for f in fields)


def _time(v):
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", v, re.A):
        raise NotApproved("the time window cannot be read")
    try:
        return datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise NotApproved("the time window cannot be read") from None


def _small(path):
    try:
        with open(path, "rb") as f:
            data = f.read(10001)
    except (OSError, TypeError, ValueError):
        raise NotApproved("the approval or its signature is missing") from None
    if len(data) > 10000:
        raise NotApproved("the approval or its signature is too long")
    return data


def read(path):
    """The signed text and its signature (``path`` + ".sig"), as bytes, to be kept with what they allowed."""
    return _small(path), _small(str(path) + ".sig")


def check(path, *, step, subject, now=None):
    """Returns the number of the approval. The signature is expected in ``path`` + ".sig"."""
    return verify(*read(path), step=step, subject=subject, now=now)


def verify(signed, signature, *, step, subject, now=None, later=False):
    """The same for bytes. ``later``: only whether it WAS the operator's approval of exactly this; its time may be over."""
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]{68}", OPERATOR_KEY, re.A):
        raise NotApproved("no key of the operator has been entered yet")
    got = dict(re.findall(r"^(number|valid-from|valid-until): (\S+)$", signed.decode("ascii", "replace"), re.M | re.A))
    if len(got) != 3 or not re.fullmatch(r"[A-Za-z0-9-]{8,40}", got["number"], re.A):
        raise NotApproved("the approval is not complete")
    if signed != text(step, got["number"], got["valid-from"], got["valid-until"], subject).encode("ascii"):
        raise NotApproved("the approval is for something else")
    now, start, end = now or datetime.now(timezone.utc), _time(got["valid-from"]), _time(got["valid-until"])
    if not timedelta(0) < end - start <= LONGEST or not (later or start <= now <= end):
        raise NotApproved("the approval is not valid now")
    with tempfile.TemporaryDirectory() as d:
        keys, sig = os.path.join(d, "keys"), os.path.join(d, "sig")
        with open(keys, "w", encoding="ascii") as f:
            f.write('operator namespaces="%s" %s\n' % (NAMESPACE, OPERATOR_KEY))
        with open(sig, "wb") as f:
            f.write(signature)
        try:
            r = subprocess.run([TOOL, "-Y", "verify", "-f", keys, "-I", "operator", "-n", NAMESPACE, "-s", sig], input=signed, capture_output=True, timeout=30, env={"LC_ALL": "C"})
        except (OSError, subprocess.SubprocessError):
            raise NotApproved("the signature could not be checked") from None
    if r.returncode != 0:
        raise NotApproved("the signature is not the operator's")
    return got["number"]


def use_once(store, number):
    """Mark the approval as used. A second use is refused, also after a crash."""
    try:
        if not os.path.isdir(store):
            os.makedirs(store, mode=0o700)
    except OSError:
        raise NotApproved("the use of the approval could not be recorded") from None
    try:
        os.close(os.open(os.path.join(store, number), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        d = os.open(store, os.O_RDONLY)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    except FileExistsError:
        raise NotApproved("this approval has been used already") from None
    except OSError:
        raise NotApproved("the use of the approval could not be recorded") from None
