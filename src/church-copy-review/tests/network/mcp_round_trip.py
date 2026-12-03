"""Exercise the real MCP engine on synthetic Word/PDF, with no accounts or links."""
import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

import docx
import pymupdf as fitz
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SAMPLE = ("Join us for Family Night on Friday, March 6, 2026 at 6:30PM in the gym.",
          "Read Roamns 5:8 before you come, and bring a friend.")


def fixtures(folder):
    word = folder / "Word sample.docx"
    d = docx.Document()
    for line in SAMPLE:
        d.add_paragraph(line)
    d.save(word)
    pdf = folder / "PDF sample.pdf"
    with fitz.open() as d:
        page = d.new_page()
        for ix, line in enumerate(SAMPLE):
            page.insert_text((72, 72 + ix * 22), line)
        d.save(pdf)
    return [word, pdf]


def assert_annotated(path):
    if path.suffix.lower() == ".docx":
        with ZipFile(path) as d:
            assert b"<w:comment " in d.read("word/comments.xml"), path
    else:
        with fitz.open(path) as d:
            assert any(list(p.annots() or ()) for p in d), path


async def run(bundle, with_launcher):
    with tempfile.TemporaryDirectory(prefix="ccr-roundtrip-") as tmp:
        folder = Path(tmp).resolve() / "Workspace"
        folder.mkdir()
        env = {"COPY_REVIEW_DATA": str(Path(tmp) / "engine"), "HOME": tmp,
               "USERPROFILE": tmp, "PYTHONDONTWRITEBYTECODE": "1"}
        if "VALE_BIN" in os.environ:
            env["VALE_BIN"] = os.environ["VALE_BIN"]
        if with_launcher:
            for key in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY",
                        "https_proxy", "http_proxy", "no_proxy",
                        "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE"):
                if key in os.environ:
                    env[key] = os.environ[key]
        script = bundle / ("server/launch.js" if with_launcher else "engine/server.py")
        server = StdioServerParameters(command="node" if with_launcher else sys.executable,
                                      args=[str(script)], env=env, cwd=tmp)
        async with stdio_client(server) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert {"setup_check", "house_style", "review_prepare", "review_finish", "change_list"} <= {
                    t.name for t in tools.tools
                }

                async def call(name, **kwargs):
                    response = await session.call_tool(name, {"workspace": str(folder), **kwargs},
                                                       read_timeout_seconds=180)
                    assert not response.is_error, (name, response)
                    result = response.structured_content or json.loads(response.content[0].text)
                    result = result.get("result", result)
                    assert result.get("status") not in {"error", "problems", "retry", "engine_unavailable"}, (name, result)
                    return result

                assert (await call("setup_check"))["status"] == "ok"
                incomplete = folder / "House Style"
                incomplete.mkdir()
                sentinel = incomplete / "names.yaml"
                sentinel.write_text("retained: true\n", encoding="utf-8")
                refused = await session.call_tool("house_style", {
                    "workspace": str(folder), "install_starter": True,
                })
                payload = refused.structured_content or json.loads(refused.content[0].text)
                assert payload.get("result", payload)["status"] == "error", payload
                assert sentinel.read_text(encoding="utf-8") == "retained: true\n"
                sentinel.unlink()
                incomplete.rmdir()
                house = await call("house_style", install_starter=True, details={"name": "Example Church"})
                assert house["own_folder"] and (folder / "House Style" / "profile.yaml").is_file(), house
                for file in fixtures(folder / "Submissions"):
                    prep = await call("review_prepare", file_path=str(file))
                    assert {"TIM-1", "SCR-5"} <= {f["rule_id"] for f in prep["engine_findings"]}, prep
                    assert prep["link_verification"]["status"] == "no_targets_detected", prep
                    denied = await session.call_tool("review_finish", {
                        "workspace": str(folder), "doc_id": prep["doc_id"], "mode": "submission",
                        "submission_key": "outlook-reserved", "sender": "example@example.test",
                    })
                    payload = denied.structured_content or json.loads(denied.content[0].text)
                    assert payload.get("result", payload)["status"] == "error", payload
                    review = await call("review_finish", doc_id=prep["doc_id"])
                    annotated = Path(review["review_copy"])
                    assert folder / "Review" in annotated.parents, annotated
                    assert_annotated(annotated)
                    changes = await call("change_list", review_copy_path=str(annotated))
                    assert Path(changes["change_list_file"]).is_file() and changes["change_list"], changes
                    print(f"{file.suffix}: review, annotation and change-list passed", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("bundle", type=Path)
    cli.add_argument("--launch-with-node", action="store_true")
    args = cli.parse_args()
    asyncio.run(run(args.bundle.resolve(), args.launch_with_node))
