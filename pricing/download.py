"""Resumable, revision-pinned download of the original Drom archive."""

import argparse
import hashlib
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path


REPO = "zavzyatiy/cars_from_drom.ru_archive_2007-2025"
FILENAME = "drom_archive_2007-2025_full_27-07-2025.csv"
DEFAULT_DATA = Path("output/pricing/data")


def get_json(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return json.load(response)


def download(directory=DEFAULT_DATA):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    metadata_path = directory / "source.json"
    if metadata_path.exists():
        meta = json.loads(metadata_path.read_text(encoding="utf-8"))
    else:
        info = get_json(f"https://huggingface.co/api/datasets/{REPO}")
        revision = info["sha"]
        files = get_json(f"https://huggingface.co/api/datasets/{REPO}/tree/{revision}")
        entry = next(item for item in files if item["path"] == FILENAME)
        meta = {"repo": REPO, "revision": revision, "filename": FILENAME,
                "size": entry["size"], "sha256": entry.get("lfs", {}).get("oid"),
                "license": "lgpl-3.0", "source_url": f"https://huggingface.co/datasets/{REPO}"}
        metadata_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    target = directory / FILENAME
    if target.exists() and target.stat().st_size == meta["size"]:
        print(f"Archive already downloaded: {target}", flush=True)
        return target
    partial = target.with_suffix(".csv.part")
    for attempt in range(8):
        offset = partial.stat().st_size if partial.exists() else 0
        try:
            url = (f'https://huggingface.co/datasets/{REPO}/resolve/{meta["revision"]}/'
                   f'{urllib.parse.quote(FILENAME)}?download=true&offset={offset}')
            headers = {"Range": f"bytes={offset}-"} if offset else {}
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as response:
                if offset and response.status != 206:
                    raise ValueError("Server refused partial download; existing partial file retained")
                if offset and not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                    raise ValueError("Unexpected resume position")
                with partial.open("ab" if offset else "wb") as stream:
                    last_report = time.monotonic()
                    while chunk := response.read(4 * 1024 * 1024):
                        stream.write(chunk)
                        offset += len(chunk)
                        if time.monotonic() - last_report >= 15:
                            print(f"Downloaded {offset / 1e9:.2f}/{meta['size'] / 1e9:.2f} GB", flush=True)
                            last_report = time.monotonic()
            if partial.stat().st_size != meta["size"]:
                raise OSError("Incomplete response")
            digest = hashlib.sha256()
            with partial.open("rb") as stream:
                while chunk := stream.read(8 * 1024 * 1024):
                    digest.update(chunk)
            actual = digest.hexdigest()
            if meta.get("sha256") and actual != meta["sha256"]:
                raise ValueError("SHA256 mismatch; partial file retained for inspection")
            meta["verified_sha256"] = actual
            metadata_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            partial.replace(target)
            print(f"Verified archive: {target}", flush=True)
            return target
        except (OSError, TimeoutError) as error:
            if attempt == 7:
                raise
            print(f"Download interrupted ({type(error).__name__}); resuming in 3 seconds", flush=True)
            time.sleep(3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, default=DEFAULT_DATA)
    download(parser.parse_args().directory)
