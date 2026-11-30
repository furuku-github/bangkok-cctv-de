"""Mirror the local share folder ($SHARE_DIR) to Pond's Google Drive through a service account.

Enabled when GDRIVE_SA_KEY (key json path) and SHARE_DRIVE_FOLDER_ID (the shared root folder) are set;
otherwise publishing stays local-only.

Constraint (verified 2026-11-17): a service account has no Drive storage quota, so it cannot *create*
files in a personal My Drive (403 storageQuotaExceeded). It can *update* files Pond owns. So every
published path needs a placeholder Pond uploaded once by hand; `sync_up` then overwrites its content
(a new revision: readers never see half a file). Missing placeholders fail the whole sync up front.

    python -m src.gdrive status      # list which share files exist on Drive and whether they match local
"""
from __future__ import annotations

import hashlib
import mimetypes
import os
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Protocol

from src import config

FOLDER_MIME = "application/vnd.google-apps.folder"
SCOPES = ["https://www.googleapis.com/auth/drive"]


class MissingPlaceholders(RuntimeError):
    def __init__(self, paths: list[str]):
        self.paths = paths
        super().__init__(
            "Service account cannot create files in a personal Drive. Upload these once by hand into the "
            f"shared folder (same sub-folders), then re-run: {', '.join(paths)}")


@dataclass(frozen=True)
class RemoteFile:
    id: str
    name: str
    is_folder: bool
    md5: str | None = None
    size: int | None = None


class DriveClient(Protocol):
    def children(self, folder_id: str) -> list[RemoteFile]: ...
    def update(self, file_id: str, local: Path) -> RemoteFile: ...
    def download(self, file_id: str, dest: Path) -> None: ...


# ---------------------------------------------------------------- config
def key_path() -> Path | None:
    p = os.environ.get("GDRIVE_SA_KEY")
    return Path(p).expanduser() if p else None


def root_folder_id() -> str | None:
    return os.environ.get("SHARE_DRIVE_FOLDER_ID") or None


def enabled() -> bool:
    key = key_path()
    return bool(key and root_folder_id() and key.exists())


# ---------------------------------------------------------------- real client
class GoogleDriveClient:
    def __init__(self, key: Path):
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        creds = service_account.Credentials.from_service_account_file(str(key), scopes=SCOPES)
        self._svc = build("drive", "v3", credentials=creds, cache_discovery=False)

    @staticmethod
    def _to_remote(f: dict) -> RemoteFile:
        return RemoteFile(f["id"], f["name"], f["mimeType"] == FOLDER_MIME, f.get("md5Checksum"),
                          int(f["size"]) if f.get("size") else None)

    def children(self, folder_id: str) -> list[RemoteFile]:
        out, token = [], None
        while True:
            resp = self._svc.files().list(
                q=f"'{folder_id}' in parents and trashed=false", pageToken=token, pageSize=200,
                fields="nextPageToken, files(id,name,mimeType,md5Checksum,size)").execute()
            out += [self._to_remote(f) for f in resp.get("files", [])]
            token = resp.get("nextPageToken")
            if not token:
                return out

    def update(self, file_id: str, local: Path) -> RemoteFile:
        from googleapiclient.http import MediaFileUpload

        mime = mimetypes.guess_type(local.name)[0] or "application/octet-stream"
        media = MediaFileUpload(str(local), mimetype=mime, resumable=local.stat().st_size > 5_000_000)
        f = self._svc.files().update(fileId=file_id, media_body=media,
                                     fields="id,name,mimeType,md5Checksum,size").execute()
        return self._to_remote(f)

    def download(self, file_id: str, dest: Path) -> None:
        from googleapiclient.http import MediaIoBaseDownload

        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        with tmp.open("wb") as fh:
            dl = MediaIoBaseDownload(fh, self._svc.files().get_media(fileId=file_id))
            done = False
            while not done:
                _, done = dl.next_chunk()
        tmp.replace(dest)


def client() -> DriveClient:
    if not enabled():
        raise RuntimeError("Drive sync disabled: set GDRIVE_SA_KEY (existing file) and SHARE_DRIVE_FOLDER_ID")
    return GoogleDriveClient(key_path())


# ---------------------------------------------------------------- path logic (pure, tested with a fake client)
def md5_of(path: Path) -> str:
    h = hashlib.md5()  # noqa: S324 - matches Drive's md5Checksum, not used for security
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve(drive: DriveClient, root_id: str, rel: str) -> RemoteFile | None:
    """Find `a/b/c.parquet` under root by walking names; None if any part is missing."""
    *dirs, name = PurePosixPath(rel).parts
    folder = root_id
    for d in dirs:
        hit = next((c for c in drive.children(folder) if c.is_folder and c.name == d), None)
        if hit is None:
            return None
        folder = hit.id
    files = [c for c in drive.children(folder) if not c.is_folder and c.name == name]
    if len(files) > 1:
        raise RuntimeError(f"{len(files)} files named {rel!r} on Drive; delete the duplicates")
    return files[0] if files else None


def sync_up(local_root: Path, rels: list[str], drive: DriveClient | None = None,
            root_id: str | None = None) -> dict[str, RemoteFile]:
    """Overwrite each Drive placeholder with the local file. All placeholders are checked before any upload."""
    drive = drive or client()
    root_id = root_id or root_folder_id()
    targets = {rel: resolve(drive, root_id, rel) for rel in rels}
    missing = sorted(rel for rel, f in targets.items() if f is None)
    if missing:
        raise MissingPlaceholders(missing)
    out = {}
    for rel, remote in targets.items():
        local = local_root / rel
        if remote.md5 == md5_of(local):
            out[rel] = remote  # unchanged: skip the upload
            continue
        out[rel] = drive.update(remote.id, local)
        if out[rel].md5 and out[rel].md5 != md5_of(local):
            raise RuntimeError(f"md5 mismatch after uploading {rel}")
    return out


def remote_status(local_root: Path, rels: list[str], drive: DriveClient | None = None,
                  root_id: str | None = None) -> dict[str, str]:
    """rel -> "ok" | "stale" | "missing" (missing = no placeholder on Drive)."""
    drive = drive or client()
    root_id = root_id or root_folder_id()
    out = {}
    for rel in rels:
        remote = resolve(drive, root_id, rel)
        local = local_root / rel
        if remote is None:
            out[rel] = "missing"
        else:
            out[rel] = "ok" if local.exists() and remote.md5 == md5_of(local) else "stale"
    return out


def fetch(rel: str, dest: Path, drive: DriveClient | None = None, root_id: str | None = None) -> bool:
    """Download rel from Drive to dest. False if it is not on Drive."""
    drive = drive or client()
    remote = resolve(drive, root_id or root_folder_id(), rel)
    if remote is None:
        return False
    if not (dest.exists() and remote.md5 == md5_of(dest)):
        drive.download(remote.id, dest)
    return True


if __name__ == "__main__":
    from src import share

    if not sys.argv[1:] or sys.argv[1] != "status" or sys.argv[2:] not in ([], ["silver"], ["gold"]):
        sys.exit("usage: python -m src.gdrive status [silver|gold]")
    layer = sys.argv[2] if len(sys.argv) > 2 else None
    for rel, state in remote_status(config.share_dir(), share.published_paths(layer)).items():
        print(f"{state:8} {rel}")
