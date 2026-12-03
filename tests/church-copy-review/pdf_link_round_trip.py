"""Render a synthetic PDF QR, then run real parsing with fake web responses."""
import io
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import pymupdf
from PIL import Image
import zxingcpp


def run(bundle):
    sys.path.insert(0, str(bundle / "engine"))
    from copyreview import core, public_links

    with tempfile.TemporaryDirectory(prefix="ccr-pdf-links-") as tmp:
        root = Path(tmp).resolve()
        file = root / "link-review.pdf"
        qr = zxingcpp.create_barcode("https://public.example/qr",
                                     zxingcpp.BarcodeFormat.QRCode)
        png = io.BytesIO()
        Image.fromarray(zxingcpp.write_barcode_to_image(qr, scale=8)).save(png, format="PNG")
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((72, 72), "Details at https://public.example/flyer")
            page.insert_image(pymupdf.Rect(72, 90, 250, 268), stream=png.getvalue())
            doc.save(file)
        network = []
        def head(dest, addresses, deadline):
            network.append(dest.path_query)
            return 404, None
        with patch.dict(os.environ, {"COPY_REVIEW_DATA": str(root / "engine")}), \
             patch.object(public_links, "_addresses", return_value=()), \
             patch.object(public_links, "_head", side_effect=head):
            result = core.prepare(str(file), str(root))
        assert sorted(network) == ["/flyer", "/qr"], network
        assert result["link_verification"]["status"] == "checked", result["link_verification"]
        assert {"LNK-2", "QR-1"} <= {f["rule_id"] for f in result["engine_findings"]}, result["engine_findings"]
        print("PDF text -> automatic link check; real QR decode -> automatic QR check; both report broken.")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
