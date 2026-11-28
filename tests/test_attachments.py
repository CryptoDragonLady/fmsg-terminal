"""Network-free attachment download safety tests."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fmsg_core import FmsgError
from fmsg_attachments import download_attachment


class FakeClient:
    def __init__(self, *, error=None, before_write=None):
        self.calls = []
        self.error = error
        self.before_write = before_write

    async def invoke(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.before_write:
            await self.before_write()
        if self.error:
            raise self.error
        Path(args[-1]).write_bytes(b"attachment\x00bytes")
        return "saved"


class AttachmentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    async def test_success_saves_exact_bytes_and_does_not_use_remote_name_as_path(self):
        client = FakeClient()
        output = self.folder / "chosen name.dat"
        saved = await download_attachment(client, 123, "-odd [name].dat", output)
        self.assertEqual(saved, output)
        self.assertEqual(output.read_bytes(), b"attachment\x00bytes")
        args, kwargs = client.calls[0]
        self.assertEqual(args[:4], ("get-attach", "--", "123", "-odd [name].dat"))
        self.assertEqual(kwargs, {})
        self.assertNotEqual(Path(args[-1]), output)
        self.assertEqual(list(self.folder.iterdir()), [output])

    async def test_existing_destination_not_overwritten_or_downloaded(self):
        target = self.folder / "important"
        target.write_bytes(b"existing")
        client = FakeClient()
        with self.assertRaises(FileExistsError):
            await download_attachment(client, 1, "name", target)
        self.assertEqual(target.read_bytes(), b"existing")
        self.assertFalse(client.calls)

    async def test_destination_created_during_download_is_not_replaced(self):
        target = self.folder / "race"
        async def concurrent_create():
            target.write_bytes(b"created by another process")
        with self.assertRaises(FileExistsError):
            await download_attachment(FakeClient(before_write=concurrent_create), 1, "name", target)
        self.assertEqual(target.read_bytes(), b"created by another process")
        self.assertEqual(list(self.folder.iterdir()), [target])

    async def test_existing_symlink_is_not_followed_even_if_dangling(self):
        target = self.folder / "link"
        try:
            target.symlink_to(self.folder / "absent")
        except OSError as exc:
            self.skipTest("Symlink creation unavailable: " + str(exc))
        with self.assertRaises(FileExistsError):
            await download_attachment(FakeClient(), 1, "name", target)
        self.assertTrue(target.is_symlink())
        self.assertFalse((self.folder / "absent").exists())

    async def test_cli_failure_removes_private_staging_directory(self):
        with self.assertRaisesRegex(FmsgError, "server refused"):
            await download_attachment(FakeClient(error=FmsgError("server refused")), 1, "name", self.folder / "out")
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_cancel_removes_staging_without_creating_output(self):
        started = asyncio.Event()
        async def pause():
            started.set()
            await asyncio.Event().wait()
        task = asyncio.create_task(download_attachment(FakeClient(before_write=pause), 1, "name", self.folder / "out"))
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_final_creation_error_keeps_destination_absent(self):
        output = self.folder / "out"
        with patch("fmsg_attachments.os.link", side_effect=OSError("hard links unsupported")):
            with self.assertRaisesRegex(FmsgError, "hard links unsupported"):
                await download_attachment(FakeClient(), 1, "name", output)
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_remote_path_components_are_rejected(self):
        for bad in ("../secret", "sub/file", "..\\secret", ".", "..", "bad\x00name", ""):
            with self.subTest(filename=bad):
                with self.assertRaises(ValueError):
                    await download_attachment(FakeClient(), 1, bad, self.folder / "out")
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_failed_download_cannot_supply_symlink_as_payload(self):
        secret = self.folder / "secret"
        secret.write_bytes(b"sensitive")
        class MaliciousClient:
            async def invoke(inner, *args, **kwargs):
                try:
                    Path(args[-1]).symlink_to(secret)
                except OSError as exc:
                    self.skipTest("Symlink creation unavailable: " + str(exc))
        with self.assertRaises(FmsgError):
            await download_attachment(MaliciousClient(), 1, "name", self.folder / "out")
        self.assertFalse((self.folder / "out").exists())
        self.assertEqual(secret.read_bytes(), b"sensitive")


if __name__ == "__main__":
    unittest.main()
