"""Copy the pinned CKIP name NER model into the project's own model bucket, with its licence.

The backend (rag_core.core.name_ner) downloads these files from the bucket when an instance
first needs them, so serving never depends on Hugging Face. Run from the project root:

    uv run python scripts/upload_name_ner_model.py            # plan: download and verify only
    uv run python scripts/upload_name_ner_model.py --apply    # also upload

The files are copied unmodified. GPL-3.0 requires that whoever distributes them also passes on
the licence and the author attribution, so LICENSE and NOTICE.md are uploaded alongside them.
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import tempfile
import urllib.request
from pathlib import Path

try:
    from scripts.project_config import project_id
except ModuleNotFoundError:  # pragma: no cover
    from project_config import project_id

REVISION = "bcb519856ca93a666b1e48a9daef3f88c9b572a0"
SOURCE = f"https://huggingface.co/ckiplab/albert-tiny-chinese-ner/resolve/{REVISION}/"
# Same pins as rag_core.core.name_ner; README.md is the author's model card, kept as MODEL_CARD.md.
FILES = {
    "pytorch_model.bin": "03f6e38f92ada4b59b88ae9122a50a0c98b85f07722ff1234048928e55ed10d3",
    "config.json": "4828a80f3c7eb67514f3d9c76ed2544149bad4e498f6b74e4978b48a542b5b5b",
    "vocab.txt": "45bbac6b341c319adc98a532532882e91a9cefc0329aa57bac9ae761c27b291c",
    "README.md": "064477eeb90f5b3307150bf954ca622296d62c5528424d04b9530f1ebb547170",
}
LICENSE_URL = "https://www.gnu.org/licenses/gpl-3.0.txt"
LICENSE_SHA256 = "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986"

NOTICE = f"""# CKIP ALBERT Tiny Chinese NER — redistribution notice

These files are an unmodified copy of the model `ckiplab/albert-tiny-chinese-ner`, kept in this
private bucket so the Anti-Harassment Bot backend does not depend on a third-party host.

- Author: Mu Yang at CKIP, Institute of Information Science, Academia Sinica
  (https://ckip.iis.sinica.edu.tw, https://github.com/ckiplab/ckip-transformers)
- Original: https://huggingface.co/ckiplab/albert-tiny-chinese-ner/tree/{REVISION}
- Revision: {REVISION}
- Licence: GNU General Public License v3.0 (see LICENSE; model card `license: gpl-3.0`)
- Changes: none. `MODEL_CARD.md` is the author's README.md from the same revision.

SHA-256:
{chr(10).join(f"- {('MODEL_CARD.md' if name == 'README.md' else name)}: {digest}" for name, digest in FILES.items())}

This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY;
without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
See the GNU General Public License for more details.

此目錄為 CKIP `albert-tiny-chinese-ner` 模型的未修改副本，依 GPL-3.0 授權散布；
授權全文見 LICENSE，作者與來源如上。
"""


def fetch(url: str, target: Path, digest: str) -> None:
    with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 - pinned https sources
        target.write_bytes(response.read())
    actual = hashlib.sha256(target.read_bytes()).hexdigest()
    if actual != digest:
        raise SystemExit(f"{target.name}: SHA-256 {actual} does not match the pinned {digest}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--project", default=project_id())
    parser.add_argument("--apply", action="store_true", help="upload after verifying")
    args = parser.parse_args()
    destination = f"gs://{args.project}-models/name-ner/{REVISION}/"
    with tempfile.TemporaryDirectory() as folder:
        staging = Path(folder)
        for name, digest in FILES.items():
            fetch(
                SOURCE + name, staging / ("MODEL_CARD.md" if name == "README.md" else name), digest
            )
        fetch(LICENSE_URL, staging / "LICENSE", LICENSE_SHA256)
        (staging / "NOTICE.md").write_text(NOTICE, encoding="utf-8")
        print(f"Verified {len(FILES) + 1} files; destination {destination}")
        if not args.apply:
            print("Plan only; pass --apply to upload.")
            return
        subprocess.run(
            [
                "gcloud",
                "storage",
                "cp",
                *map(str, sorted(staging.iterdir())),
                destination,
                "--project",
                args.project,
            ],
            check=True,
        )
        print("Uploaded.")


if __name__ == "__main__":
    main()
