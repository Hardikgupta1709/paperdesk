"""Serializable extraction outputs without a dataframe dependency."""
import csv
import json
from pathlib import Path


def save_to_json(data, output_path):
    Path(output_path).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")


def save_to_csv(data, output_path):
    with open(output_path,"w",newline="",encoding="utf-8") as output:
        writer=csv.DictWriter(output,fieldnames=list(data))
        writer.writeheader()
        writer.writerow({k:"; ".join(map(str,v)) if isinstance(v,list) else v for k,v in data.items()})
