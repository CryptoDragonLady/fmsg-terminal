"""Safe, explicit attachment downloads through the existing fmsg executable."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import tempfile

from fmsg_core import FmsgError


async def download_attachment(client, message_id: int, filename: str, destination: str | os.PathLike) -> Path:
    """Download one attachment without replacing an existing destination.

    ``filename`` identifies the remote attachment and is never used to choose
    a local path. ``destination`` is an explicit file path, absolute or relative
    to the current working directory. The returned path is absolute.

    A private directory is created on the destination filesystem; after the CLI
    finishes, an exclusive hard link publishes the completed file atomically.
    Filesystems that do not support hard links fail safely rather than falling
    back to a possibly overwriting rename or exposing a partial file.
    """
    if isinstance(message_id, bool) or not str(message_id).isdigit() or int(message_id) < 1:
        raise ValueError("A positive message ID is required.")
    if (not isinstance(filename, str) or not filename or filename in {".", ".."}
            or "/" in filename or "\\" in filename
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in filename)):
        raise ValueError("The attachment name must be a single filename without control characters.")

    # abspath normalizes relative paths without following the final component:
    # an existing (even dangling) symlink must remain an existing destination.
    output = Path(os.path.abspath(os.path.expanduser(os.fspath(destination))))
    if os.path.lexists(output):
        raise FileExistsError(f"Destination already exists: {output}")

    try:
        with tempfile.TemporaryDirectory(prefix=".fmsg-download-", dir=output.parent) as staging:
            payload = Path(staging) / "payload"
            # The separator prevents a remote name beginning with '-' from
            # becoming an fmsg CLI option. The arguments never pass a shell.
            await client.invoke("get-attach", "--", str(message_id), filename, str(payload))
            try:
                info = payload.lstat()
            except FileNotFoundError as exc:
                raise FmsgError("The CLI completed without creating the downloaded file.") from exc
            if not stat.S_ISREG(info.st_mode):
                raise FmsgError("The downloaded attachment was not a regular file.")
            try:
                # link() fails atomically if any destination entry appeared in
                # the meantime, including a dangling symbolic link.
                os.link(payload, output, follow_symlinks=False)
            except FileExistsError as exc:
                raise FileExistsError(f"Destination already exists: {output}") from exc
    except FileExistsError:
        raise
    except FmsgError:
        raise
    except OSError as exc:
        raise FmsgError(f"Could not save attachment to {output}: {exc}") from exc
    return output
