"""test_m21_operator_key.py: the operator's registered public key (2 January 2027). EVIDENCE CLASS: OFFLINE.

Nobody can show here that HE can sign with it: that takes his private half, which is only on his computer. What is shown: exactly this key is entered,
it is well formed, and nobody else's signature passes.
"""
from __future__ import annotations

import base64
import hashlib
import re
import struct
import unittest

import _test_isolation  # noqa: E402
_test_isolation.install()

import _test_operator as O  # noqa: E402
from bot import operator_approval as A  # noqa: E402

FINGERPRINT = "SHA256:+m6WyHk9LbaFkdvNMBhDdGfbtLDRCUTTDwBnXfsTBms"


class TheKey(unittest.TestCase):
    def test_it_is_exactly_the_registered_one(self):
        self.assertRegex(A.OPERATOR_KEY, r"\Assh-ed25519 [A-Za-z0-9+/]{68}\Z")                        # no comment: it would name a computer
        b = base64.b64decode(A.OPERATOR_KEY.split()[1], validate=True)
        self.assertEqual((struct.unpack(">I", b[:4])[0], b[4:15], struct.unpack(">I", b[15:19])[0], len(b)), (11, b"ssh-ed25519", 32, 51))
        self.assertEqual("SHA256:" + base64.b64encode(hashlib.sha256(b).digest()).decode().rstrip("="), FINGERPRINT)
        self.assertEqual(re.findall(r"SHA256:\S+", A.__doc__), [FINGERPRINT])

    def test_nobody_elses_signature_passes(self):
        for who in ("operator", "somebody"):                                                         # both are keys of the tests
            _, text, sig = O.sign("step", {"a": "b"}, who=who)
            with self.assertRaisesRegex(A.NotApproved, "the signature is not the operator's"):
                A.verify(text, sig, step="step", subject={"a": "b"})

    def test_the_key_alone_approves_nothing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d, self.assertRaises(A.NotApproved):
            A.check(d + "/approval.txt", step="step", subject={})


if __name__ == "__main__":
    unittest.main()
