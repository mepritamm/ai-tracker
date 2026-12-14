"""Server-owned tier classification and picker/launch contract."""
from unittest import mock

from aitracker import accounts, config, models
from tests.test_models import _Wrappers, MIX_TEXT, YAML_TEXT


class TestModelTiers(_Wrappers):
    def test_tier_contract(self):
        with mock.patch.object(accounts, 'openrouter_tiers', return_value={}):
            for family in ('opus', 'sonnet', 'haiku', 'fable'):
                self.assertEqual(models.tier_of('claude-%s-5-5' % family), family)
            self.assertEqual(models.tier_of('anthropic/claude-sonnet-5.5'), 'sonnet')
            self.assertIsNone(models.tier_of('moonshotai/kimi-k3'))
            with mock.patch.object(accounts, 'openrouter_tiers', return_value={'vendor/unknown': 'fable'}):
                self.assertEqual(models.tier_of('vendor/unknown'), 'fable')
            config.MIX_WRAPPER = 'claude'
            config.MIX_ROLES = 'opus=claude-haiku-5-5\nimplementer=claude-sonnet-5-5'
            with mock.patch.object(models, 'discover', return_value=[]):
                data = models.api_models()
            self.assertEqual([r['label'] for r in data['roles']], ['Supervisor', 'Opus-tier', 'Sonnet-tier', 'Haiku-tier', 'Fable-tier'])
            self.assertEqual(sorted(r['env'] for r in data['roles']), sorted(v[0] for v in models.CLAUDE_ENV.values()))
            for role in data['roles']:
                self.assertIn(role['env'], role['hint'])
                self.assertIn('tier', role)
            plain = data['wrappers'][0]
            for role, family in [('opus', 'opus'), ('implementer', 'sonnet'), ('cheap', 'haiku'), ('reviewer', 'fable')]:
                self.assertEqual(plain['servable_by_role'][role], [next(i for i in models.ANTHROPIC_MODELS if family in i)])
            self.assertEqual(plain['servable_by_role']['main'], list(models.ANTHROPIC_MODELS))
            with self.assertRaisesRegex(models.ModelError, 'Sonnet-tier.*Opus-tier'):
                models.validate('claude', {'implementer': 'claude-opus-5-5'})
            self.assertEqual(models._default_launch(), ('claude', {'implementer': 'claude-sonnet-5-5'}))
            conflict = data['role_conflicts']['claude'][0]
            self.assertEqual((conflict['label'], conflict['choices']), ('Opus-tier', ['claude-opus-5-5']))
            self.assertTrue(models.blocked_new_roles('cheap=claude-opus-5-5'))
            config.MIX_ROLES = 'cheap=claude-opus-5-5'
            self.assertFalse(models.blocked_new_roles(config.MIX_ROLES))
            models.record_session('tier-session', 'claude', {'cheap': 'claude-haiku-5-5'}, '')
            self.assertEqual(models.session_mix('tier-session')['labels'], {'cheap': 'Haiku-tier'})
            self.yaml('claude-mix', YAML_TEXT)
            path = self.wrapper('claude-mix', MIX_TEXT)
            entry = models.wrapper_entry(path)
            models._SCAN['list'] = [entry]
            cats = {c['id']: c for c in models.catalog([entry])}
            tiers = models._servable_tiers(entry, cats, {})
            by = models._servable_by_role(entry, models._servable(entry, cats), tiers)
            self.assertIn('or-high', by['main'])
            self.assertNotIn('or-high', by['opus'])
            models.validate(path, {'implementer': 'or-high'})
            tiers = models._servable_tiers(entry, cats, {'moonshotai/kimi-k3': 'sonnet'})
            by = models._servable_by_role(entry, models._servable(entry, cats), tiers)
            self.assertIn('or-high', by['implementer'])
            self.assertNotIn('or-high', by['opus'])
