"""SSHPathImpl.mkdir(exist_ok=True) on a directory that is already there.

SFTP v3 has no "already exists" status, so OpenSSH's sftp-server answers mkdir
of an existing directory with a bare FAILURE, and SSHConnection logs that as an
error before mkdir finds the directory and returns. Copying into an existing
remote directory left an ERROR line in the log every time.
"""

import unittest
from unittest.mock import patch

from xefm.path import Path


class FakeConnection:
    def __init__(self, dirs):
        self.dirs = set(dirs)
        self.created = []
        self.attempts = []

    def stat(self, remote_path):
        if remote_path not in self.dirs:
            raise FileNotFoundError(remote_path)
        return {'is_dir': True}

    def create_directory(self, remote_path):
        self.attempts.append(remote_path)
        if remote_path in self.dirs:
            raise RuntimeError("Failed creating directory: Failure")
        self.created.append(remote_path)
        self.dirs.add(remote_path)


class TestSSHMkdir(unittest.TestCase):

    def _path(self, uri, conn):
        patcher = patch('xefm.ssh_config.SSHConfigParser')
        self.addCleanup(patcher.stop)
        patcher.start()
        path = Path(uri)
        path._impl._get_connection = lambda: conn
        return path

    def test_exist_ok_on_an_existing_directory_does_not_ask_the_server(self):
        conn = FakeConnection({'/data/local/tmp'})
        self._path('ssh://host/data/local/tmp', conn)._impl.mkdir(exist_ok=True)
        self.assertEqual(conn.attempts, [])

    def test_a_missing_directory_is_still_created(self):
        conn = FakeConnection({'/data'})
        self._path('ssh://host/data/new', conn)._impl.mkdir(exist_ok=True)
        self.assertEqual(conn.created, ['/data/new'])

    def test_without_exist_ok_an_existing_directory_still_fails(self):
        conn = FakeConnection({'/data'})
        with self.assertRaises(RuntimeError):
            self._path('ssh://host/data', conn)._impl.mkdir()


if __name__ == '__main__':
    unittest.main()
