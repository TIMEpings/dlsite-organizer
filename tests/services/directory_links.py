"""Real directory links for testing replacement and path occupancy."""

import os
import subprocess
from pathlib import Path


def make_directory_link(path: Path, target: Path) -> None:
    if os.name == 'nt':
        # cmd emits its console code page even when Python runs in UTF-8 mode.
        result = subprocess.run(
            ['cmd', '/c', 'mklink', '/J', str(path), str(target)],
            capture_output=True, timeout=10,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert path.is_junction()
    else:
        path.symlink_to(target, target_is_directory=True)
        assert path.is_symlink()
