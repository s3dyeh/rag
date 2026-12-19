"""Host the PDF preview as a RAG consumer, supplying the project's Terra reader."""

from argparse import ArgumentParser
from pathlib import Path

from realsoft_pdf.gradio_ui import launch
from realsoft_pdf.runtime import load_pdf_runtime, use_pdf_runtime
from realsoft_pdf.terra import TerraReader

from . import provider
from .books import PDF_CONFIG


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--config", type=Path, default=PDF_CONFIG)
    parser.add_argument("--book", type=Path, action="append")
    options = parser.parse_args()
    with use_pdf_runtime(options.config):
        enabled = load_pdf_runtime().terra_enabled
    reader = TerraReader(api_key=provider.api_key, page_context=True) if enabled else None
    launch(options.port, options.config, options.book, vision=reader)


if __name__ == "__main__":
    main()
