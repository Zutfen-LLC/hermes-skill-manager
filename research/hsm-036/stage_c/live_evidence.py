"""Mandatory offline replay of the consumed Stage C campaign."""
from collections import Counter
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory

from oracle import HERE, canonical, sha
from verify import check_manifest
from live_adapter import admission, replay, row, witness_line
from campaign import b

SEAL = '4fdd8f8a7144ac0435a678a68002d183153175ae9af74d7ed88f7dcd8070c59e'
ADMISSION = 'a439f40e85c337261ad9e68df744ea1085c55251ad108d348d3ee23b2672df50'
ADAPTER = 'e86afff3cbf44336144b42eec23f23495b317155'
MEMBERS = {'admission.json', 'claim.json', 'content-scan.json', 'external-witness.txt', 'ledger.jsonl', 'witness.txt', 'report.json'}


def external_text(data, rows):
    head = f'HSM-036-C-EVAL-01 external dispatch witness (digests only).\n\nAdmission SHA-256: `{sha(data)}`'
    for item in rows:
        if item['type'] in {'armed', 'attempt', 'terminal'}:
            head += f"\n\n{item['seq']} {item['type']}: `{item['sha256']}`"
    return (head + '\n').encode('ascii')


def check(root=HERE/'live-result', seal=SEAL):
    if root.is_symlink() or not root.is_dir() or {p.name for p in root.iterdir()} != MEMBERS | {'SHA256SUMS'}:
        raise ValueError('live evidence member census')
    root = root.resolve(strict=True)
    check_manifest(root, root/'SHA256SUMS', seal, MEMBERS)
    data = (root/'admission.json').read_bytes()
    receipt = b.parse(data)
    if sha(data) != ADMISSION or receipt['adapter'] != ADAPTER or receipt['ci']['runs'] != [51908600802,51908600805]:
        raise ValueError('live admission identity')
    expected = admission(ADAPTER, receipt['hashes'], receipt['route'], receipt['isolation'], receipt['ci'])
    ledger = (root/'ledger.jsonl').read_bytes()
    rows = list(map(b.parse, ledger.splitlines()))
    actual = replay(data, expected, (root/'claim.json').read_bytes(), ledger, (root/'witness.txt').read_bytes())
    if actual != (root/'report.json').read_bytes():
        raise ValueError('live report differs from reconstructed bytes')
    if external_text(data, rows) != (root/'external-witness.txt').read_bytes():
        raise ValueError('externally anchored attempt evidence inconsistent')
    if Counter(r['type'] for r in rows) != dict(armed=1, reserve=9, attempt=9, invoke=9, settle=9, sealed=1, terminal=1):
        raise ValueError('incomplete consumed schedule')
    if b.parse((root/'content-scan.json').read_bytes()) != dict(credential_hits=0, credential_match_tested=True,
                                                              marker_hits=0, refused_replies=0):
        raise ValueError('sanitized evidence scan failed')
    return sha(actual)


class CorruptionControls(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for name in MEMBERS | {'SHA256SUMS'}:
            (self.root/name).write_bytes((HERE/'live-result'/name).read_bytes())

    def reseal(self):
        seal = b''.join(f'{sha((self.root/f).read_bytes())}  {f}\n'.encode('ascii') for f in sorted(MEMBERS))
        (self.root/'SHA256SUMS').write_bytes(seal)
        return sha(seal)

    def test_missing_and_modified_evidence(self):
        for name in sorted(MEMBERS):
            p = self.root/name
            raw = p.read_bytes()
            p.unlink()
            with self.assertRaises(ValueError):
                check(self.root)
            p.write_bytes(raw + b'!')
            with self.assertRaises(ValueError):
                check(self.root)
            p.write_bytes(raw)

    def test_resealed_contradictory_replay(self):
        fake = []
        p = self.root/'ledger.jsonl'
        for original in map(b.parse, p.read_bytes().splitlines()):
            if original['type'] == 'settle' and original['rid'].endswith('.03.answer'):
                original['verdict']['grades']['proxy'] = [True, 'accepted']
            fake.append(row(fake, original['type'], {k:v for k,v in original.items()
                                                     if k not in ('namespace','type','seq','previous','sha256')}))
        p.write_bytes(b''.join(map(canonical, fake)))
        (self.root/'witness.txt').write_bytes(b''.join(map(witness_line, fake)))
        (self.root/'external-witness.txt').write_bytes(external_text((self.root/'admission.json').read_bytes(), fake))
        with self.assertRaisesRegex(PermissionError, 'ledger drift'):
            check(self.root, self.reseal())

    def test_resealed_contradictory_external_witness(self):
        p = self.root/'external-witness.txt'
        p.write_bytes(p.read_bytes().replace(b'0 armed:', b'0 unarmed:'))
        with self.assertRaisesRegex(ValueError, 'externally anchored'):
            check(self.root, self.reseal())


if __name__ == '__main__':
    print('Stage C mandatory consumed live evidence replay passed; byte-identical report SHA-256:', check(), flush=True)
    unittest.main(verbosity=2)
