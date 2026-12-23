import unittest

from crate_release import bump_version, recipe_identity


class CrateReleaseTests(unittest.TestCase):
    def test_bump_does_not_change_recipe(self):
        manifest = '[package]\nname = "libjs-sys"\nversion = "0.1.9"\n'
        updated = bump_version(manifest)
        self.assertIn('version = "0.1.10"', updated)
        inputs = "a" * 64
        self.assertEqual(recipe_identity(manifest, inputs), recipe_identity(updated, inputs))
        self.assertNotEqual(recipe_identity(manifest, inputs), recipe_identity(updated, "b" * 64))
        self.assertNotEqual(recipe_identity(manifest, inputs), recipe_identity(updated + 'links = "libjs"\n', inputs))
