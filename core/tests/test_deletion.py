"""Roadmap 51.156: deleting a parent never trips a CheckConstraint on MariaDB (core/deletion.py)."""
from django.apps import apps
from django.db import models
from django.test import SimpleTestCase, TestCase

from core.deletion import CASCADE_CHECKED


def _referenced(q):
    names = set()
    for child in q.children:
        if isinstance(child, tuple):
            names.add(child[0].split('__')[0])
        else:
            names |= _referenced(child)
    return names


class CheckedForeignKeysTests(SimpleTestCase):
    def test_nullable_cascade_keys_in_check_constraints_use_cascade_checked(self):
        """CASCADE nulls such a key before deleting the row on MariaDB/MySQL, which fails the check."""
        offenders, checked = [], 0
        for model in apps.get_models():
            names = set()
            for constraint in model._meta.constraints:
                if isinstance(constraint, models.CheckConstraint):
                    names |= _referenced(constraint.condition)
            for field in model._meta.concrete_fields:
                if field.many_to_one and field.null and field.name in names:
                    if field.remote_field.on_delete is models.CASCADE:
                        offenders.append(f'{model._meta.label}.{field.name}')
                    elif field.remote_field.on_delete is CASCADE_CHECKED:
                        checked += 1
        self.assertEqual(offenders, [], 'use on_delete=core.deletion.CASCADE_CHECKED')
        self.assertGreaterEqual(checked, 31)


class DeleteParentTests(TestCase):
    def test_deleting_a_user_deletes_its_access_assignments(self):
        from django.contrib.auth.models import User
        from core.models import Organization
        from tech_access.models import AccessAssignment, AccessPreset
        preset = AccessPreset.objects.create(name='Cascade checked preset')
        user = User.objects.create(username='cascade-checked-user')
        org = Organization.objects.create(name='Cascade Co', slug='cascade-co')
        AccessAssignment.objects.bulk_create([AccessAssignment(preset=preset, user=user, organization=org)])
        user.delete()
        self.assertFalse(AccessAssignment.objects.filter(user_id=user.pk).exists())
