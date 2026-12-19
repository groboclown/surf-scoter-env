#SPDX:MIT
"""Snapshots of a tree of files, and the private store that keeps a fetch's.

A manifest lists each file's path from the top, its kind (`file`,
`executable` or `symlink`), the SHA-256 of its contents (a symlink's
target, for a symlink), its size, and a symlink's target.  Its id is the
SHA-256 of its canonical JSON: 64 hex digits, as the `changed-files`
report takes a commit id.

The store is the `file` VCS's state directory (`project-state: paths:
vcs-state-dir`), on your side: never mounted, private to you.

    blobs/SHA256            the contents a fetch kept, one file each
    fetched/LABEL.json      what a fetch found in the clone (`/` in LABEL is `%`)
    merge/LABEL/            a merge in progress (`workspace`)
    replaced/WHEN-LABEL/    your files a merge replaced or deleted
    lock                    held while the store changes

A fetch's files are copied here, so what you review is what you merge,
whatever the container does to the clone meanwhile.
"""
import contextlib
import hashlib
import json
import os
import stat
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path

from .. import fileutil, jdata
from ..err import SurfScoterErr
from ..vcs_files import OBJECT_ID, Kind
from ..verified import snapshot
from ..verified.store import canonical_json
from . import fsdir
from .ignore import Exclusions
from .walk import Item, Limits, Walk, walk

SCHEMA = "surf-scoter-file-vcs-manifest-1"
SHA256 = OBJECT_ID  # 40 or 64 hex digits; a manifest's are 64.
KINDS = (Kind.FILE, Kind.EXECUTABLE, Kind.SYMLINK)


class ManifestErr(SurfScoterErr):
    """A manifest, or the store, isn't what it should be."""


@dataclass(frozen=True)
class Entry:
    """A file in a manifest."""

    kind: Kind
    sha256: str
    size: int
    target: str | None = None

    def to_json(self) -> jdata.DictJsonData:
        """As JSON data."""
        found: jdata.DictJsonData = {"kind": str(self.kind), "sha256": self.sha256, "size": self.size}
        if self.target is not None:
            found["target"] = self.target
        return found

    @staticmethod
    def from_json(data: jdata.JsonData, where: str) -> "Entry":
        """Checked JSON data."""
        if not isinstance(data, dict) or not {"kind", "sha256", "size"} <= set(data) <= {
            "kind", "sha256", "size", "target",
        }:
            raise ManifestErr(f"{where}: must have `kind`, `sha256` and `size`")
        kind, sha, size, target = data["kind"], data["sha256"], data["size"], data.get("target")
        if kind not in KINDS:
            raise ManifestErr(f"{where}: `kind` must be one of {sorted(KINDS)}")
        if not isinstance(sha, str) or len(sha) != 64 or not SHA256.fullmatch(sha):
            raise ManifestErr(f"{where}: `sha256` isn't a SHA-256")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise ManifestErr(f"{where}: `size` isn't a size")
        if (kind == Kind.SYMLINK) != isinstance(target, str):
            raise ManifestErr(f"{where}: a symlink, and only a symlink, has a `target`")
        return Entry(Kind(kind), sha, size, target)


def entry_for(item: Item) -> Entry:
    """The manifest entry for a walked item."""
    return Entry(item.kind, hashlib.sha256(item.data).hexdigest(), len(item.data), item.target)


@dataclass(frozen=True)
class Manifest:
    """The files of a tree, by path from its top."""

    files: dict[str, Entry]

    @property
    def id(self) -> str:
        """The SHA-256 of its canonical JSON, in hex."""
        return hashlib.sha256(canonical_json(self.to_json())).hexdigest()

    def to_json(self) -> jdata.DictJsonData:
        """As JSON data."""
        return {"$schema": SCHEMA, "files": {rel: e.to_json() for rel, e in sorted(self.files.items())}}

    @staticmethod
    def from_json(data: jdata.JsonData, where: str) -> "Manifest":
        """Checked JSON data; every path must be a plain relative one."""
        if not isinstance(data, dict) or data.get("$schema") != SCHEMA or set(data) != {"$schema", "files"}:
            raise ManifestErr(f"{where}: not a `{SCHEMA}` manifest")
        files = data["files"]
        if not isinstance(files, dict):
            raise ManifestErr(f"{where}: `files` isn't a mapping")
        found: dict[str, Entry] = {}
        for rel, entry in files.items():
            try:
                snapshot.check_name(rel)
                snapshot.check_relative(rel)
            except snapshot.SnapshotErr as err:
                raise ManifestErr(f"{where}: {err}") from err
            found[rel] = Entry.from_json(entry, f"{where}: {rel}")
        return Manifest(found)


def scan(root: Path, exclusions: Exclusions | None, limits: Limits, record: Walk) -> Manifest:
    """The manifest of the tree at `root`, read without keeping its contents (your project's side)."""
    with fsdir.open_root(root) as top:
        return Manifest({item.rel: entry_for(item) for item in walk(top, exclusions, limits, record)})


def label_file_name(label: str) -> str:
    """A label as one file name: `/` becomes `%`, which a label can't hold."""
    if not label or "%" in label or label.startswith(".") or "\\" in label or "\0" in label:
        raise ManifestErr(f"{label!a}: not a label")
    return label.replace("/", "%")


class Store:
    """The `file` VCS's private state directory."""

    BLOBS = "blobs"
    FETCHED = "fetched"
    MERGE = "merge"
    REPLACED = "replaced"

    def __init__(self, root: Path) -> None:
        if not root.is_absolute():
            raise ManifestErr(f"{root}: the state directory must be an absolute path")
        self.root = fileutil.private_dir(root, [])
        for part in (self.BLOBS, self.FETCHED, self.MERGE, self.REPLACED):
            fileutil.private_dir(root, [part])

    @contextlib.contextmanager
    def locked(self) -> Generator[None]:
        """Hold the store's lock."""
        with fileutil.exclusive_lock(self.root / "lock"):
            yield

    # -- blobs

    def put(self, data: bytes) -> str:
        """Keep `data`; its SHA-256."""
        sha = hashlib.sha256(data).hexdigest()
        if not os.path.lexists(self.root / self.BLOBS / sha):
            fileutil.write_private(self.root, [self.BLOBS, sha], data)
        return sha

    def get(self, entry: Entry) -> bytes:
        """The contents of `entry`, checked against its hash and size."""
        with fsdir.open_root(self.root / self.BLOBS) as blobs:
            try:
                data, _ = blobs.read(entry.sha256, entry.size)
            except (fsdir.FsDirErr, OSError) as err:
                raise ManifestErr(f"the store has no good copy of {entry.sha256}: {err}") from err
        if len(data) != entry.size or hashlib.sha256(data).hexdigest() != entry.sha256:
            raise ManifestErr(f"the store's copy of {entry.sha256} isn't what was kept")
        return data

    # -- fetched snapshots

    def fetched_path(self, label: str) -> Path:
        """Where the label's fetched manifest is kept."""
        return self.root / self.FETCHED / (label_file_name(label) + ".json")

    def save_fetched(self, label: str, manifest: Manifest) -> None:
        """Keep `manifest` as the label's fetch, in place of any before it."""
        data = json.dumps(manifest.to_json(), sort_keys=True, indent=1).encode("ascii")
        fileutil.write_private(self.root, [self.FETCHED, label_file_name(label) + ".json"], data)

    def load_fetched(self, label: str) -> Manifest | None:
        """The label's fetch; None when there's none."""
        path = self.fetched_path(label)
        if not os.path.lexists(path):
            return None
        with fsdir.open_root(path.parent) as directory:
            try:
                data, _ = directory.read(path.name, 256 * 1024 * 1024)
            except (fsdir.FsDirErr, OSError) as err:
                raise ManifestErr(f"{path}: can't be read: {err}") from err
        try:
            value = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise ManifestErr(f"{path}: not JSON ({err})") from err
        return Manifest.from_json(value, str(path))

    def gc(self) -> int:
        """Remove the blobs no fetched manifest names; how many went."""
        wanted: set[str] = set()
        for name in os.listdir(self.root / self.FETCHED):
            if name.endswith(".json"):
                found = self.load_fetched(name[:-5].replace("%", "/"))
                if found is not None:
                    wanted.update(e.sha256 for e in found.files.values())
        removed = 0
        for name in os.listdir(self.root / self.BLOBS):
            path = self.root / self.BLOBS / name
            if name not in wanted and stat.S_ISREG(os.lstat(path).st_mode):
                os.unlink(path)
                removed += 1
        return removed

    def workspace(self, label: str) -> Path:
        """Where the label's merge workspace goes."""
        return self.root / self.MERGE / label_file_name(label)
