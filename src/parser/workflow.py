"""Explicit, request-scoped parser stages (not durable background jobs)."""

PAPER = {
    "validating": {"grobid", "local_pdf", "failed"},
    "grobid": {"fallback", "complete", "failed"},
    "fallback": {"local_pdf", "failed"},
    "local_pdf": {"ocr", "metadata", "failed"},
    "ocr": {"metadata", "failed"},
    "metadata": {"complete", "partial", "failed"},
}
RECEIPT = {
    "validating": {"pdf_text", "image_decode", "failed"}, "pdf_text": {"ocr", "extract_fields", "failed"},
    "image_decode": {"ocr", "failed"}, "ocr": {"extract_fields", "failed"},
    "extract_fields": {"complete", "partial", "failed"},
}
RETRY = {"idle":{"requesting"},"requesting":{"retry_wait","succeeded","failed"},"retry_wait":{"requesting"}}


class Pipeline:
    def __init__(self, transitions, initial="validating"):
        self.transitions, self.state, self.history = transitions, initial, [initial]

    def move(self, state):
        if state not in self.transitions.get(self.state, set()):
            raise RuntimeError(f"Invalid parser transition {self.state} -> {state}")
        self.state=state
        self.history.append(state)

    def fail(self):
        if "failed" in self.transitions.get(self.state,set()):
            self.move("failed")
