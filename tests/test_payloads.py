import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import payloads


class PayloadCatalogTest(unittest.TestCase):
    def test_refresh_failure_preserves_catalog_and_timestamp(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(payloads, 'DATA', root), patch.object(payloads, 'FILE', root / 'payloads.json'):
                with patch.object(payloads, '_request', return_value={'items': [{'id': 'one', 'name': 'One'}]}):
                    payloads.refresh({'ip': 'mock'})
                expected = payloads.list_saved()
                stamp = payloads.last_refresh()
                self.assertTrue(stamp)
                with patch.object(payloads, '_request', side_effect=RuntimeError('offline')):
                    with self.assertRaises(RuntimeError):
                        payloads.refresh({'ip': 'mock'})
                self.assertEqual(payloads.list_saved(), expected)
                self.assertEqual(payloads.last_refresh(), stamp)
