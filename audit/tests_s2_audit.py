"""Security audit 2026-12-15, item 7: reordering is detected, and external
checkpoints expose a history rewrite that the server-side verification cannot
(an attacker holding the audit key re-seals the chain so it verifies)."""
import io
import json
import os
import tempfile

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from audit import chain
from audit.models import AuditChainState, AuditLog


def _log(n, start=0):
    return [AuditLog.objects.create(action='update', username='u', description=f'entry {start + i}')
            for i in range(n)]


class ReorderTests(TestCase):

    def test_swapped_sequence_numbers_are_detected(self):
        rows = _log(4)
        chain.seal()
        a, b = AuditLog.objects.get(pk=rows[1].pk), AuditLog.objects.get(pk=rows[2].pk)
        AuditLog.objects.filter(pk=a.pk).update(chain_seq=-1)
        AuditLog.objects.filter(pk=b.pk).update(chain_seq=a.chain_seq)
        AuditLog.objects.filter(pk=a.pk).update(chain_seq=b.chain_seq)
        ok, problems = chain.verify()
        self.assertFalse(ok, problems)

    def test_swapped_contents_are_detected(self):
        rows = _log(4)
        chain.seal()
        AuditLog.objects.filter(pk=rows[1].pk).update(description='entry 2')
        AuditLog.objects.filter(pk=rows[2].pk).update(description='entry 1')
        ok, problems = chain.verify()
        self.assertFalse(ok)
        self.assertIn('#2', problems[0])

    def test_swapped_seals_are_detected(self):
        rows = _log(4)
        chain.seal()
        a, b = AuditLog.objects.get(pk=rows[1].pk), AuditLog.objects.get(pk=rows[2].pk)
        AuditLog.objects.filter(pk=a.pk).update(chain_mac=b.chain_mac)
        AuditLog.objects.filter(pk=b.pk).update(chain_mac=a.chain_mac)
        self.assertFalse(chain.verify()[0])


def _reseal_from(seq):
    """What an attacker holding the database *and* the audit key can do:
    rewrite entries from `seq` on and re-seal them so the server verifies."""
    kid, key = chain.current_key()
    state = AuditChainState.get()
    prev = (AuditLog.objects.filter(chain_seq=seq - 1).values_list('chain_mac', flat=True).first()
            if seq > 1 else state.base_mac)
    last = prev
    for row in AuditLog.objects.filter(chain_seq__gte=seq).order_by('chain_seq'):
        row.chain_kid = kid
        row.chain_mac = chain._mac(key, prev, row)
        AuditLog.objects.filter(pk=row.pk).update(chain_mac=row.chain_mac, chain_kid=kid)
        prev = last = row.chain_mac
    AuditChainState.objects.filter(pk=state.pk).update(head_mac=last)


class CheckpointTests(TestCase):

    def test_checkpoint_holds_no_key_and_verifies_while_intact(self):
        _log(3)
        cp = chain.checkpoint()
        self.assertEqual((cp['format'], cp['seq']), (chain.CHECKPOINT_FORMAT, 3))
        self.assertEqual(len(cp['mac']), 64)
        _, key = chain.current_key()
        self.assertNotIn(key.hex(), json.dumps(cp))
        _log(2, start=3)
        chain.seal()
        self.assertEqual(chain.verify_checkpoint(cp), (True, []))

    def test_rewrite_with_the_key_passes_verify_but_not_the_checkpoint(self):
        rows = _log(5)
        cp = chain.checkpoint()
        AuditLog.objects.filter(pk=rows[1].pk).update(description='rewritten by an administrator')
        self.assertFalse(chain.verify()[0])
        _reseal_from(2)
        self.assertTrue(chain.verify()[0])                    # the server alone cannot tell
        ok, problems = chain.verify_checkpoint(cp)
        self.assertFalse(ok)
        self.assertIn('rewritten', problems[0])

    def test_truncation_or_rollback_after_the_checkpoint_is_detected(self):
        rows = _log(4)
        cp = chain.checkpoint()
        AuditLog.objects.filter(pk__in=[r.pk for r in rows[2:]]).delete()
        AuditChainState.objects.filter(pk=1).update(
            head_seq=2, head_mac=AuditLog.objects.get(pk=rows[1].pk).chain_mac)
        self.assertTrue(chain.verify()[0])                    # consistent, but shorter
        ok, problems = chain.verify_checkpoint(cp)
        self.assertFalse(ok)
        self.assertIn('ends at #2', problems[0])

    def test_malformed_checkpoint_is_not_verified(self):
        self.assertFalse(chain.verify_checkpoint({'seq': 1})[0])
        self.assertFalse(chain.verify_checkpoint({'format': chain.CHECKPOINT_FORMAT, 'seq': 'x'})[0])

    def test_command_writes_and_checks_a_checkpoint(self):
        rows = _log(3)
        d = tempfile.mkdtemp()
        path = os.path.join(d, 'cp.json')
        out = io.StringIO()
        call_command('audit_chain', 'checkpoint', '--out', path, stdout=out)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(out.getvalue())['seq'], 3)
        call_command('audit_chain', 'verify-checkpoint', path, stdout=io.StringIO())
        AuditLog.objects.filter(pk=rows[0].pk).update(description='changed')
        _reseal_from(1)
        with self.assertRaises(CommandError):
            call_command('audit_chain', 'verify-checkpoint', path, stdout=io.StringIO())
        with self.assertRaises(FileExistsError):   # never overwrites a kept checkpoint
            call_command('audit_chain', 'checkpoint', '--out', path, stdout=io.StringIO())
