"""Static frontend and Python syntax verification; no Node dependencies needed."""
import ast
import re
from pathlib import Path
root=Path(__file__).resolve().parent.parent
for path in [root/"server.py",root/"app.py",root/"main.py",*root.joinpath("src").rglob("*.py"),*root.joinpath("tests").rglob("*.py")]:
    ast.parse(path.read_text(),filename=str(path))
for name in ("index.html","styles.css","app.js"):
    assert (root/"frontend"/name).stat().st_size>0
assert not re.search(r"^\s*VOLUME\s", (root/"Dockerfile").read_text(), re.I | re.M), "Mount persistent data through Compose or the hosting platform."
print("Paperdesk: frontend assets and Python source verified.")
