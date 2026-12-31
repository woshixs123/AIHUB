"""BuildKit retains verified wheels. Installation uses only hashed local paths."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import urlopen

try:
    from packaging.requirements import Requirement
    from packaging.tags import sys_tags
    from packaging.utils import parse_wheel_filename
except ImportError:  # python:slim ships pip
    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.tags import sys_tags
    from pip._vendor.packaging.utils import parse_wheel_filename

PYPI = "https://pypi.org/simple"


def filename(url):
    return unquote(urlsplit(url).path.split("/")[-1])


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = {}

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href")
        if tag == "a" and href:
            self.links[filename(href)] = href


def select(records, tags, environment=None):
    rank = {tag: i for i, tag in enumerate(tags)}
    for record in records:
        req = Requirement(record["spec"])
        if req.marker and not req.marker.evaluate(environment):
            continue
        candidates = []
        for url, digest in record["wheels"].items():
            name, version, _, compatible = parse_wheel_filename(filename(url))
            if name != req.name or version not in req.specifier:
                raise ValueError(f"Wrong wheel for {req}")
            match = compatible.intersection(rank)
            if match:
                candidates.append((min(rank[t] for t in match), url, digest))
        if not candidates:
            raise ValueError(f"No compatible wheel for {req}")
        _, url, digest = min(candidates)
        yield req.name, url, digest, record["registry"]


def verify(path, digest):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() == digest


def ensure(cache, index, name, url, digest, registry):
    path = cache / filename(url)
    if verify(path, digest):
        return path
    if registry == PYPI and index != PYPI:
        page = f"{index}/{name}/"
        links = Links()
        with urlopen(page, timeout=120) as response:
            links.feed(response.read().decode("utf-8"))
            href = links.links.get(path.name)
            if not href:
                raise ValueError(f"Mirror lacks {path.name}")
            url = urljoin(response.url, href)
        if urlsplit(url).scheme not in ("https", "http"):
            raise ValueError("Invalid wheel link")
    with tempfile.TemporaryDirectory(dir=cache) as work:
        temp = Path(work) / path.name
        with urlopen(url, timeout=120) as response, temp.open("wb") as dest:
            shutil.copyfileobj(response, dest, length=1024 * 1024)
        if not verify(temp, digest):
            raise ValueError(f"Invalid SHA256 for {path.name}")
        temp.replace(path)
    return path


def main():
    secret = Path("/run/secrets/python_index")
    index = (secret.read_text().strip() if secret.is_file() else "") or PYPI
    records = json.loads(Path("/input/production.json").read_text())
    with tempfile.TemporaryDirectory() as directory:
        requirements = Path(directory) / "install.txt"
        lines = []
        for item in select(records, sys_tags()):
            wheel = ensure(Path("/wheels"), index.rstrip("/"), *item)
            lines.append(f"{wheel} --hash={item[2]}")
        requirements.write_text("\n".join(lines) + "\n")
        subprocess.run(
            [
                "uv",
                "pip",
                "install",
                "--offline",
                "--no-index",
                "--no-cache",
                "--no-deps",
                "--require-hashes",
                "--python",
                sys.argv[1],
                "-r",
                requirements,
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
