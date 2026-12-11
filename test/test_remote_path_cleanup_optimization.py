"""
Test for remote path cleanup optimization.

This test verifies that the cleanup_non_existing_directories() function
skips existence checks for remote storage paths to improve performance.

Run with: python -m pytest test/test_remote_path_cleanup_optimization.py -v
"""

import time
from unittest.mock import patch

from xefm.state_manager import XeFMStateManager
from xefm.path import Path


def test_remote_path_cleanup_optimization(tmp_path):
    """Test that remote paths are skipped during cleanup for performance."""

    print("Testing remote path cleanup optimization...")

    # Own database: the bare XeFMStateManager() opens the real shared ~/.xefm/state.db,
    # so cleanup would also walk whatever history another test (or a real XeFM
    # session) left there and the assertion on which paths were checked would
    # depend on run order.
    state_manager = XeFMStateManager(db_path=str(tmp_path / "state.db"))

    # Create test history with mix of local and remote paths
    test_history = [
        [time.time(), "/tmp/existing_local", "file1.txt"],
        [time.time(), "/tmp/non_existing_local", "file2.txt"],
        [time.time(), "s3://test-bucket/existing", "file3.txt"],
        [time.time(), "s3://test-bucket/non-existing", "file4.txt"],
    ]
    
    # Set up the test history
    state_manager.set_state("path_history_left", test_history, "test_instance")
    
    # Mock Path.exists() to track calls and simulate behavior
    exists_calls = []
    
    def mock_exists(self):
        path_str = str(self)
        exists_calls.append(path_str)
        # Simulate that only /tmp/existing_local exists
        return path_str == str(Path("/tmp/existing_local"))
    
    # Mock Path.is_remote() to identify remote paths
    def mock_is_remote(self):
        path_str = str(self)
        return path_str.startswith(('s3://', 'scp://', 'ftp://'))
    
    # Apply mocks
    with patch.object(Path, 'exists', mock_exists), \
         patch.object(Path, 'is_remote', mock_is_remote):
        
        # Run cleanup
        print("Running cleanup_non_existing_directories()...")
        result = state_manager.cleanup_non_existing_directories()
        
        assert result, "Cleanup should succeed"
        
        # Verify that exists() was only called for local paths
        print(f"exists() was called for: {exists_calls}")
        
        # Should only check existence of local paths (spelled natively: a
        # local Path uses \ on Windows)
        expected_exists_calls = [str(Path("/tmp/existing_local")),
                                 str(Path("/tmp/non_existing_local"))]
        assert set(exists_calls) == set(expected_exists_calls), \
            f"Expected exists() calls for {expected_exists_calls}, got {exists_calls}"
        
        # Verify the cleaned history
        cleaned_history = state_manager.get_state("path_history_left", [])
        print(f"Cleaned history has {len(cleaned_history)} entries")
        
        # Should have: existing local + all remote paths (skipped)
        expected_paths = [
            "/tmp/existing_local",  # Local path that exists
            "s3://test-bucket/existing",  # Remote path (skipped check)
            "s3://test-bucket/non-existing",  # Remote path (skipped check)
        ]
        
        actual_paths = [entry[1] for entry in cleaned_history]
        assert set(actual_paths) == set(expected_paths), \
            f"Expected paths {expected_paths}, got {actual_paths}"
        
        print("✓ Remote paths were preserved without existence checks")
        print("✓ Local non-existing paths were removed")
        print("✓ Local existing paths were preserved")


def test_performance_improvement(tmp_path):
    """Test that remote path cleanup is significantly faster."""

    print("\nTesting performance improvement...")

    state_manager = XeFMStateManager(db_path=str(tmp_path / "state.db"))

    # Create history with many remote paths
    large_history = []
    for i in range(20):  # Reduced for faster testing
        large_history.append([time.time(), f"s3://bucket/path{i}", f"file{i}.txt"])
    
    state_manager.set_state("path_history_left", large_history, "test_instance")
    
    # Mock slow network exists() calls
    def slow_exists(self):
        time.sleep(0.01)  # Simulate slow network call
        return True
    
    def mock_is_remote(self):
        return str(self).startswith('s3://')
    
    # Test with optimization (should be fast)
    start_time = time.time()
    with patch.object(Path, 'exists', slow_exists), \
         patch.object(Path, 'is_remote', mock_is_remote):
        
        result = state_manager.cleanup_non_existing_directories()
        
    elapsed_time = time.time() - start_time
    
    assert result, "Cleanup should succeed"
    print(f"Cleanup with optimization took {elapsed_time:.2f} seconds")
    
    # Should be fast (under 0.2 seconds) because remote paths are skipped
    assert elapsed_time < 0.2, f"Cleanup took too long: {elapsed_time:.2f}s"
    
    # Verify all remote paths are still there
    cleaned_history = state_manager.get_state("path_history_left", [])
    assert len(cleaned_history) == 20, f"Expected 20 entries, got {len(cleaned_history)}"
    
    print("✓ Performance optimization working - remote paths skipped")


def test_remote_entries_do_not_load_their_backend(tmp_path):
    """#1058: an s3:// entry is kept without building its Path, which would
    import boto3. The scheme's factory must not run."""
    from xefm import path_schemes

    def refuse(uri):
        raise AssertionError(f"backend built for {uri}")

    state_manager = XeFMStateManager(db_path=str(tmp_path / "state.db"))
    history = [[time.time(), "s3://bucket/dir", "a.txt"],
               [time.time(), "ssh://host/dir", "b.txt"],
               [time.time(), "archive://s3://bucket/x.zip#sub", "c.txt"]]
    state_manager.set_state("path_history_left", history, "test_instance")

    entries = path_schemes._schemes
    with patch.dict(entries["s3"], factory=refuse), \
         patch.dict(entries["ssh"], factory=refuse), \
         patch.dict(entries["archive"], factory=refuse):
        assert state_manager.cleanup_non_existing_directories()

    kept = [e[1] for e in state_manager.get_state("path_history_left", [])]
    assert kept == [e[1] for e in history]


def test_existence_probe():
    from xefm.state_manager import _existence_probe

    assert _existence_probe("s3://bucket/dir") is None
    assert _existence_probe("ssh://host/dir") is None
    assert _existence_probe("archive://s3://bucket/x.zip#a/b") is None
    assert _existence_probe("archive://archive://ssh://h/o.zip#i.zip#d") is None
    assert _existence_probe("/home/user/dir") == "/home/user/dir"
    assert _existence_probe("C:\\Users\\me") == "C:\\Users\\me"
    assert _existence_probe("archive:///home/user/x.zip#sub") == "/home/user/x.zip"
    assert _existence_probe("archive://archive:///tmp/o.zip#i.zip#d") == "/tmp/o.zip"


def test_an_archive_entry_is_kept_without_opening_the_archive(tmp_path):
    """#1058: only the archive file's existence is checked. Opening it took
    0.4 s for a zip on OneDrive. The entry stays even though the folder inside
    does not exist, since the archive is never read."""
    import zipfile
    from xefm import path_schemes

    archive = tmp_path / "kept.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("present/a.txt", "x")
    uri = f"archive://{archive.as_posix()}#no-such-folder"

    def refuse(uri):
        raise AssertionError(f"archive opened for {uri}")

    state_manager = XeFMStateManager(db_path=str(tmp_path / "state.db"))
    state_manager.set_state("path_history_left", [[time.time(), uri, "a.txt"]],
                            "test_instance")
    with patch.dict(path_schemes._schemes["archive"], factory=refuse):
        assert state_manager.cleanup_non_existing_directories()
    assert [e[1] for e in state_manager.get_state("path_history_left", [])] == [uri]


def test_archive_in_a_missing_local_file_is_removed(tmp_path):
    """An archive entry whose archive file is local is still checked, so one
    that was deleted leaves the history as before."""
    state_manager = XeFMStateManager(db_path=str(tmp_path / "state.db"))
    gone = (tmp_path / "gone.zip").as_posix()
    history = [[time.time(), f"archive://{gone}#sub", "a.txt"]]
    state_manager.set_state("path_history_left", history, "test_instance")

    assert state_manager.cleanup_non_existing_directories()
    assert state_manager.get_state("path_history_left", []) == []
