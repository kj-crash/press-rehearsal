import os
import unittest
from pathlib import Path
from unittest.mock import patch

import pairing
import prkey


class SettingsTests(unittest.TestCase):
    def test_prkey_data_uses_named_setting(self):
        with patch.dict(os.environ, {"PRKEY_DATA": "/new"}, clear=True):
            self.assertEqual(prkey.data_directory(), Path("/new"))

    @patch.dict(os.environ, {}, clear=True)
    def test_helpers_use_prkey_socket_or_explicit_override(self):
        for action in ("pair", "wake", "recover"):
            with self.subTest(action=action):
                preferred = Path(f"/run/prkey-{action}.sock")
                self.assertEqual(prkey.helper_socket(action), preferred)
                with patch.dict(os.environ, {f"PRKEY_{action.upper()}_SOCKET": "/custom.sock"}):
                    self.assertEqual(prkey.helper_socket(action), Path("/custom.sock"))

    @patch.dict(os.environ, {"PRKEY_PAIR_SOCKET": "/custom.sock"}, clear=True)
    def test_pairing_availability_and_connection_use_the_same_socket(self):
        with patch.object(Path, "is_socket", autospec=True, return_value=True) as is_socket:
            self.assertTrue(pairing.available())
            is_socket.assert_called_once_with(Path("/custom.sock"))
        with patch.object(pairing.socket, "socket") as make_socket:
            channel = make_socket.return_value
            channel.connect.side_effect = OSError("mock connection")
            with self.assertRaises(ValueError):
                pairing.Pairing().start("")
            channel.connect.assert_called_once_with("/custom.sock")
            channel.close.assert_called_once()

    @patch.dict(os.environ, {"PRKEY_RADIO_SOCKET": "/prkey-radio.sock"}, clear=True)
    def test_radio_setting_uses_named_override(self):
        self.assertEqual(prkey.radio_socket(), "/prkey-radio.sock")
