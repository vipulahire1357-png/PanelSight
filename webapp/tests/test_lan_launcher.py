from unittest.mock import patch

from django.test import SimpleTestCase

from panelsight.lan_launcher import check_port, usable_addresses, validate_runtime, wait_until_ready


class LanLauncherTests(SimpleTestCase):
    def test_address_filter(self):
        self.assertEqual(
            usable_addresses(["127.0.0.1", "0.0.0.0", "::1", "224.0.0.1", "bad",
                              "192.168.1.2", "10.0.0.2", "192.168.1.2"]),
            ["10.0.0.2", "192.168.1.2"],
        )

    @patch("panelsight.lan_launcher.socket.socket")
    def test_port_conflict_is_actionable(self, socket_factory):
        socket_factory.return_value.__enter__.return_value.bind.side_effect = OSError("busy")
        with self.assertRaisesRegex(RuntimeError, "Port 8000.*netstat"):
            check_port()

    def test_missing_database_is_not_created(self):
        with self.assertRaisesRegex(RuntimeError, "Database not found"):
            validate_runtime({"PANEL_DB_PATH": "missing-panel-test-database.sqlite3"})

    def test_exited_server_is_not_reported_ready(self):
        class ExitedProcess:
            def poll(self):
                return 1

        with self.assertRaisesRegex(RuntimeError, "exited during startup"):
            wait_until_ready(ExitedProcess())
