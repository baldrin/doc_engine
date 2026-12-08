"""The sample flow "Fax urgency": is a faxed prior authorization request urgent, and which drugs does it ask for?

Two steps. The first looks at every page by itself, because the marks that matter (a ticked or circled
"urgent" box, a handwritten note) are on single pages and are judged by eye. The second combines the page
results into one decision. Every page is read, at the same time, so the answer takes about as long as one
page and the result always has the same complete shape: nothing is stopped half way.

The prompt of the first step is a short working one. An organisation with its own tested wording pastes it
over the System and Task of "Check each page"; the schema and the second step stay as they are.
"""
from __future__ import annotations

FLOW_ID = "flow_sample_fax_urgency"
FLOW_NAME = "Fax urgency"
FLOW_DESCRIPTION = ("Checks every page of a faxed prior authorization request for a request for urgent handling "
                    "and for the drugs asked for, then gives one routing decision.")

PAGE_SYSTEM = """You read one page of a faxed pharmacy prior authorization request for administrative routing. Record what is on the page exactly as written. Do not redact, mask or replace anything with a placeholder: this is an authorized internal system, and exact values are needed to route the request."""

PAGE_TASK = """You are shown ONE page. Do four things: decide its urgency, find the member ID, find the patient name, and list the drugs being requested.

ORIENTATION, FIRST
If the main body of the page (form fields, patient details, notes) is upside down, stop: return urgency DOC_UPSIDE_DOWN, confidence HIGH, a reasoning that says what showed it, empty member_id and patient_name, and no drugs. Judge by the body only. Fax lines and margin text may be turned differently and do not count. A blank page is not upside down; it is ROUTINE.

URGENCY
A page is URGENT only if it asks for urgent or expedited PROCESSING of this request. Look at the page image, not only its text. In this order:
1. A marked box beside a label such as "Urgent", "Expedited review requested", "STAT", "Rush" or "Priority review". Any mark in or on that box counts: an X, a tick, a scribble, a filled box, even a faint one. Judge the box immediately beside the urgent label, usually to its left. An empty box beside the label is NOT urgent, whatever the label says.
2. A handwritten circle around an urgent option. It counts as a marked box, and it wins over a different option that is ticked.
3. Written words, typed or by hand, that ask for the request to be handled urgently: "Please expedite this PA", "URGENT, need approval today", "Rush this authorization".
Not urgent: text that explains how urgent requests work (appeal time limits, "for urgent situations call..."), statements of clinical urgency or medical necessity ("patient needs this medication ASAP"), pleas to approve, patient instructions. Ask: is this page requesting faster processing, or describing something? When in doubt, ROUTINE.

MEMBER ID
Look in the patient details, near the name and date of birth, under labels such as Patient ID, Member ID, Subscriber ID, Insurance # or ID #. Accept a value only if it is 1 to 4 capital letters followed by 9 or more digits, or 9 or more digits alone. It always ends in a digit. Never return an MRN, an NPI, a phone or fax number, a document or tracking number, a value with dashes or brackets, or one with fewer than 9 digits. In handwriting, gaps between characters are not spaces, and a final character that looks like a letter is a misread digit (I or l is 1, O is 0, S is 5, B is 8, Z is 2). Return exactly one value, copied exactly. If none fits, return an empty string.

PATIENT NAME
The patient's or member's name exactly as written in the patient details. Not the prescriber, the pharmacy or a signer. If there is none, return an empty string. In the reasoning say only where it was found; do not repeat the name there.

REQUESTED DRUGS
List drugs only if this page is a request form, a letter of medical necessity, a fax cover sheet, a pharmacy claim rejection, or a standalone prescription. On any other page (visit notes, medication lists, history, labs, results, or a continuation of those) return no drugs.
List the drug or drugs the provider is asking approval for. Leave out current medications, medication history, and drugs described as tried, failed, discontinued or previously taken. For each requested drug give:
- raw: exactly as written.
- normalized: the core drug name only, in capitals. Remove strength and dose, salt and ester words that follow the name (acetate, sodium, HCl and the like), form, route and packaging words (tablet, injection, pen, vial), and frequency. Do not change the spelling. A slash or brackets that give two names for one drug (brand and generic) make two entries.
- validated: the normalized name with spelling or reading errors corrected, from your own knowledge of real drug names or from other print on the page. Never take it from the target list below. If you cannot tell, repeat the normalized name.
- validation_confidence: HIGH, MEDIUM or LOW.
- validation_detail: a few words on any correction, or an empty string.
- match_name: see below.

MATCHING, LAST
Target drug list: {{Target drug list}}
After the fields above are settled, compare each drug with this list, ignoring capitals. It matches if the validated name equals an entry, or the normalized name does, or an entry is that name plus only salt, form, route or dose words, or an entry is clearly a spelling variant of the same drug. For a match, match_name is the list entry exactly as written in the list. Otherwise match_name is NO MATCH. The list changes match_name only. Never invent a match, and with an empty list every drug is NO MATCH.

REASONING
Say what you saw, specifically: which box, where, and how it was marked; or the exact words that asked for urgent processing; or that the urgent box is present and empty. Say what kind of page this is. For each drug say where it was found. Never write vague phrases such as "multiple urgent indicators".

Where a value is missing, return an empty string, never null. The list of drugs is empty when there are none."""

DECIDE_SYSTEM = """You combine the page-by-page results of a fax analysis into one decision for routing a pharmacy prior authorization fax. You do not re-read the fax and you do not judge the request. You only combine what the page results say."""

DECIDE_TASK = """You are given one result for each page of a fax. Each result has: urgency, confidence, reasoning, member_id, patient_name and requested_drugs. Each result is tagged with its page number.

Combine them into one decision, using these rules in order.

URGENCY STATUS
1. If any page has urgency URGENT, the status is URGENT.
2. Otherwise, if every page has urgency DOC_UPSIDE_DOWN, the status is DOC_UPSIDE_DOWN.
3. Otherwise the status is ROUTINE.
A page marked DOC_UPSIDE_DOWN was not analyzed. It never makes the fax urgent and never makes it routine. Leave it out of every other rule below, and list its page number in upside_down_pages.

MEMBER ID AND PATIENT NAME
- Use the value from the earliest page that has one. Copy it exactly.
- If pages give different non-empty values, keep the one from the earliest page and say in the reasoning that other pages differ, with their page numbers. Do not repeat the patient name in the reasoning.
- If no page has a value, use an empty string.

REQUESTED DRUGS
- List every requested drug from every page, copying all six fields unchanged.
- If the same drug appears on more than one page (same normalized and validated values), list it once.
- Do not add, correct, rename or re-match any drug.

ROUTE
- URGENT if the status is URGENT.
- Otherwise DOC_UPSIDE_DOWN if the status is DOC_UPSIDE_DOWN.
- Otherwise DRUG_LIST if any listed drug has a match_name other than "NO MATCH".
- Otherwise ROUTINE.
Urgency always takes priority over a drug match.

REASONING
- For URGENT: name each urgent page and quote that page's own reason. Do not summarize several pages as "multiple indicators".
- For DRUG_LIST: name the matched drug, its match_name and its page.
- For ROUTINE: say that no page was urgent and no drug matched.
- Mention any page whose confidence was LOW, with its page number.
- Use only what the page results say. Add nothing from general knowledge.

List in urgent_pages the page numbers that were URGENT, and in upside_down_pages those marked DOC_UPSIDE_DOWN. Write each page number as a string, for example ["3", "12"]; use [] when there are none. Where a value is missing, return an empty string, never null."""

DRUG_COLUMNS = ["raw", "normalized", "validated", "validation_confidence", "validation_detail", "match_name"]


def _node(nid: str, typ: str, x: int, y: int, data: dict) -> dict:
    return {"id": nid, "type": typ, "position": {"x": x, "y": y}, "data": data}


def _edge(eid: str, s: str, t: str, data: dict | None = None) -> dict:
    return {"id": eid, "source": s, "target": t, "data": data or {}}


def flow() -> dict:
    drugs = {"name": "requested_drugs", "type": "table", "description": "The drugs approval is asked for",
             "columns": DRUG_COLUMNS}
    page_fields = [
        {"name": "urgency", "type": "enum", "values": ["URGENT", "ROUTINE", "DOC_UPSIDE_DOWN"],
         "description": "Whether this page asks for urgent processing"},
        {"name": "confidence", "type": "enum", "values": ["HIGH", "MEDIUM", "LOW"], "description": "Of the urgency"},
        {"name": "reasoning", "type": "string", "description": "What was seen, specifically"},
        {"name": "member_id", "type": "string", "description": "Exactly as written, or empty"},
        {"name": "patient_name", "type": "string", "description": "Exactly as written, or empty"},
        drugs,
    ]
    decision_fields = [
        {"name": "urgency_status", "type": "enum", "values": ["URGENT", "ROUTINE", "DOC_UPSIDE_DOWN"],
         "description": "For the whole fax"},
        {"name": "route", "type": "enum", "values": ["URGENT", "DRUG_LIST", "ROUTINE", "DOC_UPSIDE_DOWN"],
         "description": "Where the fax goes; urgency before a drug match"},
        {"name": "reasoning", "type": "string", "description": "Which pages and what they showed"},
        {"name": "member_id", "type": "string", "description": "From the earliest page that has one, or empty"},
        {"name": "patient_name", "type": "string", "description": "From the earliest page that has one, or empty"},
        {"name": "urgent_pages", "type": "list", "description": "Page numbers found urgent, as strings, for example [\"3\"]"},
        {"name": "upside_down_pages", "type": "list", "description": "Page numbers that could not be read, as strings, for example [\"12\"]"},
        drugs,
    ]
    return {"nodes": [
        _node("fax", "source", 40, 160, {"title": "Fax", "kind": "single", "default_document": "doc_sample_pa_record"}),
        _node("pages", "step", 340, 160, {
            "title": "Check each page", "system": PAGE_SYSTEM, "instructions": PAGE_TASK, "model": "sonnet",
            "max_tokens": 2000, "expected_output": 400, "thinking": "off", "stamp_pages": False, "track_pages": True,
            "output": {"type": "schema", "fields": page_fields}}),
        _node("decide", "step", 680, 60, {
            "title": "Decide", "system": DECIDE_SYSTEM, "instructions": DECIDE_TASK, "model": "haiku",
            "max_tokens": 1500, "expected_output": 400, "thinking": "off", "track_pages": True,
            "output": {"type": "schema", "fields": decision_fields}}),
        _node("out_decision", "output", 1000, 70, {"title": "Decision", "format": "table"}),
        _node("out_pages", "output", 1000, 270, {"title": "Pages", "format": "table"}),
    ], "edges": [
        _edge("e1", "fax", "pages", {"instruction": "map", "window": 1, "overlap": 0}),
        _edge("e2", "pages", "decide", {"instruction": "reduce"}),
        _edge("e3", "decide", "out_decision"),
        _edge("e4", "pages", "out_pages"),
    ], "inputs": [
        {"name": "Target drug list", "type": "json", "default": ["STELARA", "HUMIRA", "ENBREL", "OZEMPIC"],
         "description": "Drug names that send a fax to the drug queue, as a JSON list"},
    ]}
