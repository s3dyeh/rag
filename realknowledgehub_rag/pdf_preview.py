"""Host the PDF preview with the VLLM configured for the RAG project."""

from argparse import ArgumentParser
from pathlib import Path

from s3dyeh.gradio_ui import launch
from .books import PDF_CONFIG, pdf_reader


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--config", type=Path, default=PDF_CONFIG)
    parser.add_argument("--book", type=Path, action="append")
    options = parser.parse_args()
    launch(options.port, options.config, options.book, vllm=pdf_reader(options.config))


if __name__ == "__main__":
    main()
