import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import remote_config
import keyboard_service


class TvBadgePreferences(unittest.TestCase):
    def test_legacy_preferences_keep_ps_settings_and_get_tv_defaults(self):
        ps = {'bluetooth': False, 'console': True, 'hen': True}
        result = remote_config.normalize({'health': ps})
        self.assertEqual(result['health'], ps)
        self.assertEqual(result['tv_health'], {'bluetooth': True, 'console': False, 'hen': False})

    def test_tv_and_ps_preferences_round_trip_independently(self):
        ps = {'bluetooth': False, 'console': True, 'hen': True}
        tv = {'bluetooth': True, 'console': True, 'hen': False}
        with tempfile.TemporaryDirectory() as temp, patch.object(remote_config, 'FILE', Path(temp) / 'remote.json'):
            remote_config.save({'health': ps, 'tv_health': tv})
            stored = remote_config.read()
            self.assertEqual(stored['health'], ps)
            self.assertEqual(stored['tv_health'], tv)
            self.assertEqual(remote_config.normalize(stored)['tv_health'], tv)

    def test_tv_and_ps_preferences_are_preserved_by_backup_restore(self):
        ps = {'bluetooth': False, 'console': True, 'hen': True}
        tv = {'bluetooth': True, 'console': True, 'hen': False}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(remote_config, 'FILE', root / 'remote.json'), \
                 patch.object(keyboard_service, 'RECOVERY', root / 'recovery'), \
                 patch.object(keyboard_service, '_macro_names', return_value=[]), \
                 patch.object(keyboard_service.payloads, 'list_saved', return_value=[]), \
                 patch.object(keyboard_service.setup_ui, 'read', return_value={}), \
                 patch.object(keyboard_service.macros, 'reliability_keys', return_value=[]), \
                 patch.object(keyboard_service, '_hen_settings', return_value={'enabled': False}):
                remote_config.save({'health': ps, 'tv_health': tv})
                backup = keyboard_service._backup_payload()
                self.assertEqual(backup['settings']['remote']['tv_health'], tv)
                backup['settings'] = {'remote': backup['settings']['remote']}
                remote_config.save({})
                with patch.object(keyboard_service, '_backup_payload', return_value={}):
                    keyboard_service._restore_backup(backup)
                restored = remote_config.read()
                self.assertEqual(restored['health'], ps)
                self.assertEqual(restored['tv_health'], tv)


if __name__ == '__main__':
    unittest.main()
