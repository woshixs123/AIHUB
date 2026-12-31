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
    assert f"## [{server.VERSION}]" in body["markdown"]
    assert (
        await client.get("changelog", headers={"if-none-match": first.headers["etag"]})
    ).status_code == 304
    assert (await client.get("changelog?page=0")).status_code == 422
    assert (await client.get("changelog?page_size=11")).status_code == 422
    assert (await client.get(f"changelog?page={body['pages'] + 1}")).status_code == 404


async def test_changelog_languages_match_across_pages(client):
    first = await client.get("changelog", headers={"X-Locale": "en-US"})
    assert first.json()["markdown"].startswith("# Changelog")
    pattern = r"^## \[([^\]]+)\] - (\d{4}-\d{2}-\d{2})"
    for page in range(1, first.json()["pages"] + 1):
        en = await client.get(f"changelog?lang=en&page={page}")
        zh = await client.get(
            f"changelog?lang=zh&page={page}",
            headers={"If-None-Match": en.headers["etag"], "X-Locale": "en"},
        )
        assert zh.status_code == 200
        assert zh.json()["pages"] == en.json()["pages"]
        assert zh.headers["content-language"] == "zh"
        assert en.headers["content-language"] == "en"
        assert re.findall(pattern, en.json()["markdown"], re.M) == re.findall(
            pattern, zh.json()["markdown"], re.M
        )
        assert not re.search(r"[\u4e00-\u9fff]", en.json()["markdown"])


@pytest.mark.parametrize(
    ("lang", "title"), [("zh", "许可与开源致谢"), ("en", "License and Acknowledgements")]
)
async def test_license_is_compact_and_readable(client, lang, title):
    response = await client.get("license", params={"lang": lang})
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert "attachment" not in response.headers.get("content-disposition", "")
    text = response.text
    assert text.startswith("# AIHUB " + title)
    assert response.headers["content-language"] == lang
    assert len(text.splitlines()) <= 64
    assert len(response.content) <= 5 * 1024
    assert max(map(len, text.splitlines())) <= 200
    assert "THIRD_PARTY_NOTICES.txt" not in text
    assert (await client.get("license/", headers={"X-Locale": lang})).content == response.content
    for term in (
        "woshixs",
        "Intel Corporation",
        "CVAT.ai Corporation",
        "Permission is hereby granted, free of charge",
        "BSD 3-Clause License",
        "All rights reserved.",
        "Trent J. Bradberry",
        "Sebastián Ramírez",
        "MIT License",
        "iterative-stratification",
        "Ultralytics",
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
