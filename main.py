"""Standalone paper and receipt extraction CLI."""
import argparse
import csv
import json
import os
from pathlib import Path

from src.parser.paper import extract_paper
from src.parser.image_extractor import extract_receipt


def main():
    parser=argparse.ArgumentParser(description="Extract metadata from research papers or payment receipts")
    parser.add_argument("file",type=Path)
    parser.add_argument("--receipt",action="store_true",help="Parse a payment receipt instead of a paper")
    parser.add_argument("--grobid-url",help="Explicitly allow paper upload to this GROBID service")
    parser.add_argument("--output-dir","--output_dir",type=Path,help="Optional directory for JSON and CSV output")
    args=parser.parse_args()
    try:
        data=args.file.read_bytes()
        if args.grobid_url:
            os.environ["GROBID_URL"]=args.grobid_url
        result=extract_receipt(data) if args.receipt else extract_paper(data,bool(args.grobid_url))
        output = json.dumps(result, ensure_ascii=False, indent=2)
        if args.output_dir:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            (args.output_dir / f"{args.file.stem}.json").write_text(output, encoding="utf-8")
            with (args.output_dir / f"{args.file.stem}.csv").open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=list(result))
                writer.writeheader()
                writer.writerow({key: "; ".join(map(str, value)) if isinstance(value, list) else value
                                 for key, value in result.items()})
        print(output)
    except (OSError,ValueError) as exc:
        parser.exit(1,f"Extraction failed: {exc}\n")

if __name__=="__main__":
    main()
