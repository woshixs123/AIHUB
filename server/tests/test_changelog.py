import json
import re

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from starlette.requests import Request

from app.api.v1 import server
from app.services import changelog


@pytest.fixture
async def client():
    app = FastAPI()
    app.include_router(server.router, prefix="/api")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test/api/server/"
    ) as api:
        yield api


async def test_pages_and_notices(client):
    first = await client.get("changelog")
    assert first.status_code == 200
    body = first.json()
    assert len(re.findall(r"^## \[", body["markdown"], re.M)) == 10
    assert "0.1.0beta" in body["markdown"]
    assert (
        await client.get("changelog", headers={"if-none-match": first.headers["etag"]})
    ).status_code == 304
    assert (await client.get("changelog?page=0")).status_code == 422
    assert (await client.get("changelog?page_size=11")).status_code == 422
    assert (await client.get(f"changelog?page={body['pages'] + 1}")).status_code == 404
    assert (await client.get("changelog/reports/0.0.11beta-validation.md")).status_code == 200
    assert (await client.get("changelog/reports/README.md")).status_code == 404
    text = (await client.get("license")).text
    for term in (
        "woshixs",
        "Intel Corporation",
        "Trent J. Bradberry",
        "Sebastián Ramírez",
        "GNU AFFERO",
        "SAM 2",
        "Apache License",
    ):
        assert term in text


def test_large_utf8_and_replacement(tmp_path):
    path = tmp_path / "CHANGELOG.md"
    content = "## [v1]\n" + "分段测试🎉" * 15000 + "\n## [v0]\n- test"
    path.write_bytes(content.encode())
    request = Request({"type": "http", "headers": []})

    def page(n):
        return changelog.read_page(path, request, n, 10)

    first = page(1)
    total = json.loads(first.body)["pages"]
    assert total > 2
    chunks = [json.loads(page(i).body)["markdown"] for i in range(1, total + 1)]
    assert max(len(c.encode()) for c in chunks) <= changelog.PAGE_BYTES
    assert "".join(chunks) == content
    path.write_bytes(b"## [v2]\n~~~\n## [example]\n~~~\n## [v1]\n")
    replacement = changelog.read_page(path, request, 1, 1)
    assert json.loads(replacement.body)["pages"] == 2
    assert page(1).headers["etag"] != first.headers["etag"]
    path.unlink()
    with pytest.raises(HTTPException) as caught:
        page(1)
    assert caught.value.status_code == 404
