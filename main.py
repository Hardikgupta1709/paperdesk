"""Standalone paper and receipt extraction CLI."""
import argparse
import json
import os
from pathlib import Path

from src.parser.paper import extract_paper
from src.parser.image_extractor import extract_receipt
from src.utils.file_utils import save_to_json, save_to_csv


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
        if args.output_dir:
            args.output_dir.mkdir(parents=True,exist_ok=True)
            save_to_json(result,args.output_dir/(args.file.stem+".json"))
            save_to_csv(result,args.output_dir/(args.file.stem+".csv"))
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (OSError,ValueError) as exc:
        parser.exit(1,f"Extraction failed: {exc}\n")

if __name__=="__main__":
    main()
