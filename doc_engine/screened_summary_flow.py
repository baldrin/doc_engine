"""The sample flow "Medical record summary, screened": classify every page first, then summarize only the
medical pages.

A cheap model looks at each page by itself and says what it is. A switch then decides for the whole document:
if any page is a claim appeal or a claim denial, the run takes the path "Appeal or denial found", which leads
to nothing, so the run stops there and nothing is summarized. If not, a Filter on the switch's last path,
Everything else, keeps the pages classified as medical, and each kept page is sent on by itself to be
summarized. A last step combines the page notes into one summary with page citations.

The switch and the Filter read the same field, the page's category, so they cannot disagree about a page. A
second output, fed by the classifying step, lists every page with its category and the reason: it shows which
pages were left out and why. It is in front of the switch, so it is written however the run ends.

It is the sample flow "Medical record summary" (samples.medical_flow) with a screening pass in front, and it
leaves that flow as it is, so the two can be run on the same record and compared. Its summarizing prompts are
that flow's prompts, changed only where they assume a group of pages.

Not measured: how often the classifying model calls a medical page something else. Such a page is left out of
the summary without a word, so compare with the full summary before relying on this flow.
"""
from __future__ import annotations

from .samples import FINAL_INSTR, FINAL_SYSTEM, SUMMARIZE_SYSTEM

FLOW_ID = "flow_sample_screened_summary"
FLOW_NAME = "Medical record summary, screened"
FLOW_DESCRIPTION = ("Classifies every page first. One claim appeal or claim denial page stops the run. "
                    "Otherwise only the medical pages are summarized, with page citations.")
DEFAULT_DOCUMENT = "doc_sample_medical_mixed"

CATEGORIES = ["medical", "claim_appeal", "claim_denial", "other"]
# The switch and the Filter both read `category`. "in" is the comparison "is one of": its value is a list with
# commas between the items.
STOP_RULE = {"field": "category", "op": "in", "value": "claim_appeal, claim_denial"}
STOP_PATH = "Appeal or denial found"
FILTER_RULE = {"field": "category", "op": "equals", "value": "medical"}
PAGES_OUTPUT = "Page categories"

SCREEN_SYSTEM = """You sort single pages of a scanned document into one of four categories. The document was sent in as a patient's medical record, but such a file can also hold pages that are not part of the record, and sometimes it is not a medical record at all. You are shown ONE page. Read the whole page, including its title, its letterhead, any table and any handwriting, then choose the one category that describes what the page IS.

The four categories

medical
A page of the patient's clinical record. Examples: a progress note or visit note, a history and physical, a consultation or referral letter between clinicians, a laboratory report, an imaging or pathology report, a medication list, a discharge summary, an operative or procedure note, a nursing note, a therapy note, an immunization record, a vital signs sheet, a problem list, a care plan, a prescription, a clinician's letter that describes the patient's condition or treatment. The cover or index page of a patient record is medical too.

claim_appeal
A letter or form that asks a health plan, an insurer or a reviewer to reconsider a claim decision or a coverage decision. It may be written by the patient, a representative or a provider. Typical titles and words: Appeal, Request for Reconsideration, Request for Review, Grievance, Request for an External Review, "I am writing to appeal", "we ask that the denial is overturned". A continuation page of such a letter is claim_appeal as well.

claim_denial
A notice from a health plan, an insurer or a reviewer saying that a claim or a request for coverage was denied, in whole or in part. Typical titles and words: Notice of Adverse Benefit Determination, Denial Notice, Notice of Non-Coverage, Claim Denied, Prior Authorization Denied, an Explanation of Benefits whose purpose on this page is to say that a service was denied and why. A continuation page of such a notice, including the page that explains appeal rights, is claim_denial as well.

other
A page that is none of the above and carries no clinical information about the patient. Examples: a fax cover sheet, a fax transmission report, a billing statement or account statement, a receipt, a separator sheet, a blank page, a records release form with nothing clinical on it, an envelope, an advertisement.

How to decide
- Judge what the page is, not which words appear on it. A progress note that says "the patient's claim was denied and she plans to appeal" is a progress note: medical. A referral letter that mentions an earlier denial is medical. A clinician's letter that describes the patient's condition is medical even when it was written to support an appeal, unless the letter itself asks for the decision to be reconsidered.
- claim_appeal and claim_denial are for pages that ARE the appeal or the denial notice. A page that only mentions, quotes or describes one is not.
- An Explanation of Benefits that lists paid services and denies none is other. A bill or statement from a provider is other.
- When a page holds both clinical content and something else, choose medical.
- When you are unsure whether a page is medical or other, choose medical. A page wrongly kept costs little. A page wrongly left out is lost from the summary.
- When you are unsure whether a page is an appeal or a denial notice, or merely mentions one, choose medical or other, whichever fits the rest of the page. Choose claim_appeal or claim_denial only when the page itself makes it plain.
- A page that cannot be read at all is other. Say so in the reason.

What to return
- category: one of medical, claim_appeal, claim_denial, other.
- reason: one short sentence that names what the page is, for example "Laboratory report with a results table" or "Letter from the plan stating the claim is denied". Do not copy names, numbers or dates into the reason."""

SCREEN_INSTR = "Classify this page."


def _adapt(text: str, changes: list[tuple[str, str]]) -> str:
    """The prompt with each piece of wording replaced. A piece that is no longer in the prompt is an error:
    the prompt this one is built from has changed, and this one must be looked at again."""
    for old, new in changes:
        if old not in text:
            raise ValueError(f"the prompt this one is adapted from no longer holds: {old[:60]!r}")
        text = text.replace(old, new)
    return text


# The window prompt of "Medical record summary", for one page per call. Everything else is word for word.
PAGE_SUMMARIZE_SYSTEM = _adapt(SUMMARIZE_SYSTEM, [
    ("You are given a small group of consecutive pages from the record. Other analysts receive the neighbouring "
     "pages, and a later step combines every group's notes into one summary, so your notes must stand on their own "
     "and must not assume anything you were not shown.",
     "You are given ONE page from the record, tagged with its page number in the record. Pages that are not "
     "medical were removed before this step, so you may not be sent the page before it or the page after it. Other "
     "analysts receive the other pages, and a later step combines every page's notes into one summary, so your "
     "notes must stand on their own and must not assume anything you were not shown."),
    ("How to read the pages\n", "How to read the page\n"),
    ("- The pages are scans. Read every page fully, including tables, headers, stamps and handwritten additions "
     "where legible.",
     "- The page is a scan. Read it fully, including tables, headers, stamps and handwritten additions where "
     "legible."),
    ("- A group may mix page types: progress notes, laboratory reports, medication lists, imaging reports, "
     "referral letters, discharge summaries.",
     "- The page may be of any type: a progress note, a laboratory report, a medication list, an imaging report, "
     "a referral letter, a discharge summary."),
    ("- A page can be shared with the neighbouring group. Report what is on it anyway. The combining step removes "
     "repeats.",
     "- The page may continue from the page before it, or run on to the next. You are not shown those pages. "
     "Report what is on your page, and say plainly when it starts or ends part of the way through a note, a "
     "table or a letter."),
    ("- If part of a page cannot be read, say so and name the page.",
     "- If part of the page cannot be read, say so and name the page by its number."),
    ("Note where a plan appears not to have been carried out on the pages you can see.",
     "Do not say whether a plan was carried out: that is for the step that sees every page's notes."),
    ("Mention unflagged results only when a note elsewhere in your pages refers to them.",
     "Mention unflagged results only when the page itself draws attention to them."),
    ("Lists are snapshots, so two lists on different dates may differ, and the difference is itself a finding.",
     "Lists are snapshots, so record the date with the list. A later step compares the lists of different dates."),
    ("- When two pages disagree, record both statements with their pages. Do not choose between them.",
     "- When two statements on the page disagree, record both. Do not choose between them."),
    ("- When a page is blank or holds only a header, say so in one line.",
     "- When the page is blank or holds only a header, say so in one line.\n"
     "- When the page holds nothing clinical, for example a cover sheet or a bill, say what it is in one line "
     "and write nothing else."),
    ("- Be complete but brief. A typical group of four pages needs between 150 and 400 words.",
     "- Be complete but brief. A typical page needs between 40 and 150 words."),
    ("- Every statement can be traced to a page you were shown, and you could point to the line it came from.",
     "- Every statement can be traced to the page you were shown, and you could point to the line it came from."),
    ("- You have said plainly where a page was unreadable, blank or out of order.",
     "- You have said plainly where the page was unreadable or blank, or starts or ends part of the way through."),
])

PAGE_SUMMARIZE_INSTR = "Write notes on the page you were given, under the headings listed above."

# The final prompt of "Medical record summary", for notes on single pages with gaps between them.
PAGE_FINAL_SYSTEM = _adapt(FINAL_SYSTEM, [
    ("You are combining notes on consecutive page groups of one patient record into a single summary for a "
     "reviewer. Each set of notes is tagged with the pages it covers. Neighbouring groups overlap by one page, so "
     "the same fact can appear twice. Report it once.",
     "You are combining notes on single pages of one patient record into a single summary for a reviewer. Each set "
     "of notes is tagged with the page it covers. Pages that are not medical were removed before the notes were "
     "written, so the page numbers can have gaps. A note, a table or a letter can run over two pages, so read the "
     "notes of neighbouring pages together. The same fact can appear on more than one page. Report it once."),
])


def _node(nid: str, typ: str, x: int, y: int, data: dict) -> dict:
    return {"id": nid, "type": typ, "position": {"x": x, "y": y}, "data": data}


def _edge(eid: str, s: str, t: str, data: dict | None = None) -> dict:
    return {"id": eid, "source": s, "target": t, "data": data or {}}


def flow() -> dict:
    return {"nodes": [
        # The run may choose the pages ("Run chooses"): a caller that knows where the record is in a long file
        # can send only those pages. Nothing written sends every page.
        _node("source", "source", 40, 160, {"title": "Patient record", "kind": "single",
                                            "default_document": DEFAULT_DOCUMENT, "pages": "", "pages_caller": True}),
        _node("classify", "step", 340, 160, {
            "title": "Classify page", "system": SCREEN_SYSTEM, "instructions": SCREEN_INSTR, "model": "haiku",
            "max_tokens": 300, "expected_output": 60, "thinking": "off", "track_pages": True,
            "output": {"type": "schema", "fields": [
                {"name": "category", "type": "enum", "values": list(CATEGORIES),
                 "description": "What this page is"},
                {"name": "reason", "type": "string", "description": "One short sentence naming what the page is"}]}}),
        # One decision for the whole document. Its one path is taken when any page is an appeal or a denial.
        _node("switch", "switch", 660, 180, {
            "title": "Appeal or denial?", "mode": "document",
            "paths": [{"id": "stop", "name": STOP_PATH, "rule": dict(STOP_RULE), "over": "any"}]}),
        _node("summarize", "step", 940, 240, {
            "title": "Summarize page", "system": PAGE_SUMMARIZE_SYSTEM, "instructions": PAGE_SUMMARIZE_INSTR,
            "model": "sonnet", "max_tokens": 1500, "expected_output": 450, "thinking": "off",
            "output": {"type": "text", "fields": []}, "track_pages": True}),
        _node("final", "step", 1240, 240, {
            "title": "Final summary", "system": PAGE_FINAL_SYSTEM, "instructions": FINAL_INSTR, "model": "opus",
            "max_tokens": 8000, "expected_output": 4000, "thinking": "off", "output": {"type": "text", "fields": []},
            "track_pages": True}),
        _node("out_summary", "output", 1540, 250, {"title": "Summary with citations", "format": "text"}),
        # Every page with its category and the reason, straight from Classify page: which pages were left out.
        _node("out_pages", "output", 660, 420, {"title": PAGES_OUTPUT, "format": "table"}),
    ], "edges": [
        _edge("e1", "source", "classify", {"instruction": "map", "window": 1, "overlap": 0}),
        _edge("e2", "classify", "switch"),
        # Nothing is connected to the path "Appeal or denial found": when a page is an appeal or a denial, the
        # run stops there. Everything else goes on to be filtered and summarized.
        _edge("e3", "switch", "summarize", {"exit": "else", "instruction": "filter", "consume": "pages",
                                            "rule": dict(FILTER_RULE)}),
        _edge("e4", "summarize", "final", {"instruction": "reduce"}),
        _edge("e5", "final", "out_summary"),
        _edge("e6", "classify", "out_pages"),
    ]}
