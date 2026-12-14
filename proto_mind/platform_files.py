"""The file operations used by the core. Never replace the process-wide os module."""

import os
from pathlib import Path

if os.name == "nt":
    from proto_mind import windows_files as fcntl
    from proto_mind import windows_files as os
else:
    import fcntl as fcntl


def absolute_local(value: str) -> bool:
    """Local drive letters on Windows, absolute POSIX paths elsewhere."""
    if os.name != "nt":
        return value.startswith("/")
    return Path(value).is_absolute() and os.local_drive(value)
