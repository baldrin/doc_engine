"""A fictional prior authorization record, for testing a medical record summary flow.

Everything in it is invented: the patient, the clinicians, the clinic, the plan, every date and value. The
record is written to contain the difficulties real records have, each one planted on purpose and listed in
ANSWERS so that a flow's output can be scored against known facts:

- page numbers that disagree: a fax line counts a cover sheet that is not in the file, and each document
  inside the record prints its own "Page 2 of 3";
- dates that are not visit dates: fax and print stamps on every page;
- one note whose only date is a fax stamp;
- the patient's name in three spellings, a date of birth that is a year off on one page and ten days off on
  another, and one page that belongs to a different patient;
- an intake checklist where "Never" must not become a diagnosis;
- a medicine that appears only in a plan, a lab series with a trend, results with mismatched units,
  three contradictions between documents, and a request form with blank fields.

    python -m doc_engine.sample_pa_record OUT_DIR      writes the PDF and its answer key
"""
from __future__ import annotations

import io
import json
import random
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

from .samples import FOOTER, H, W, _font, to_pdf

FILE_NAME = "Prior authorization record (fictional).pdf"
DOC_ID = "doc_sample_pa_record"

NAME = "Marisol K. Tavener"
DOB = "04/17/1986"
MEMBER = "XKP482910017"       # three letters and nine digits: the form the Fax urgency flow accepts
CLINIC = "Northfield Digestive Health Associates"
GI = "Ilse Brandvold, MD"
FAX_DATE = "Nov/12/2026 8:39:13 AM"
PRINT_STAMP = "11/10/26, 4:25 PM"


def render(rng: random.Random, page_no: int, total: int, page: dict) -> Image.Image:
    """One scanned-looking page. Unlike the other samples it carries no helpful "[file page N]" line:
    the only page numbers on it are the misleading ones a real record has."""
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    margin = 62
    body, head, sub, small = _font(16), _font(21), _font(17), _font(12)
    max_w = W - 2 * margin
    # The fax line counts a cover sheet that is not part of the file, so it is one ahead of the real page.
    d.text((18, 8), f"{FAX_DATE}    NORTHFIELD DIGESTIVE 555-0142  ->  PA INTAKE 555-0199", fill=30, font=small)
    d.text((W - 110, 8), f"P.{page_no + 1:03d}/{total + 1:03d}", fill=30, font=small)
    y = 34
    if page.get("printed"):
        d.text((margin, y), f"{PRINT_STAMP}    Example EHR    Printed by: K. Fixture", fill=60, font=small)
        y += 20
    y += 14

    def wrap(text: str, font: Any, width: int) -> list[str]:
        lines, line = [], []
        for w in str(text).split():
            if d.textlength(" ".join(line + [w]), font=font) > width and line:
                lines.append(" ".join(line))
                line = [w]
            else:
                line.append(w)
        return lines + ([" ".join(line)] if line else [])

    for b in page["blocks"]:
        kind = b[0]
        if kind == "h":
            y += 4
            d.text((margin, y), b[1], fill=0, font=head)
            y += 31
            d.line((margin, y - 3, W - margin, y - 3), fill=0, width=2)
            y += 7
        elif kind == "h2":
            y += 2
            d.text((margin, y), b[1], fill=0, font=sub)
            y += 26
        elif kind == "p":
            for ln in wrap(b[1], body, max_w):
                d.text((margin, y), ln, fill=15, font=body)
                y += 22
            y += 8
        elif kind == "kv":
            key_w = b[2] if len(b) > 2 else 210
            for k, v in b[1]:
                d.text((margin, y), f"{k}:", fill=0, font=body)
                for ln in wrap(v, body, max_w - key_w) or [""]:
                    d.text((margin + key_w, y), ln, fill=15, font=body)
                    y += 22
                y += 1
            y += 8
        elif kind == "table":
            header, rows, fracs = b[1], b[2], b[3]
            xs = [margin + int(max_w * f) for f in fracs]
            for x, h in zip(xs, header):
                d.text((x, y), h, fill=0, font=body)
            y += 24
            d.line((margin, y - 3, W - margin, y - 3), fill=0, width=2)
            for r in rows:
                for x, c in zip(xs, r):
                    d.text((x, y + 2), str(c), fill=15, font=body)
                y += 24
            y += 10
        elif kind == "check":
            for label, ticked in b[1]:
                d.rectangle((margin, y + 3, margin + 13, y + 16), outline=0, width=2)
                if ticked:
                    d.line((margin + 2, y + 9, margin + 6, y + 14), fill=0, width=2)
                    d.line((margin + 6, y + 14, margin + 12, y + 4), fill=0, width=2)
                d.text((margin + 24, y), label, fill=15, font=body)
                y += 24
            y += 8
        if y > H - 96:
            raise ValueError(f"page {page_no} does not fit: shorten it")
    d.text((margin, H - 52), FOOTER, fill=40, font=small)
    if page.get("corner"):
        d.text((W - margin - 96, H - 74), page["corner"], fill=0, font=_font(14))
    img = img.rotate(rng.uniform(-0.8, 0.8), resample=Image.BILINEAR, fillcolor=255)
    d = ImageDraw.Draw(img)
    for _ in range(rng.randint(100, 300)):
        x, yy = rng.randrange(W), rng.randrange(H)
        r = rng.randint(1, 2)
        d.rectangle((x, yy, x + r, yy + r), fill=rng.randint(0, 110))
    img = img.filter(ImageFilter.GaussianBlur(0.42))
    t = rng.randint(148, 166)
    return img.point(lambda v, t=t: 255 if v > t else 0).convert("1")


def banner(name: str = NAME, dob: str = DOB, mrn: str = "MRN 00417-EX") -> tuple:
    return ("kv", [("Patient", f"{name}    DOB: {dob}    {mrn}")], 90)


def pages() -> list[dict]:
    P: list[dict] = []

    def add(corner: str | None, blocks: list[tuple], printed: bool = True) -> None:
        P.append({"corner": corner, "blocks": blocks, "printed": printed})

    # ---- 1-3: prior authorization request form (filled in by the clinic, with gaps)
    add("Page 1 of 3", [
        ("h", "Prior Authorization Request Form: Specialty Medication"),
        ("p", "Example Mutual Health Plan. Complete every field. Incomplete forms delay review."),
        ("h2", "Section A. Member information"),
        ("kv", [("Member name", "Tavener, Marisol K."), ("Date of birth", DOB), ("Member ID", MEMBER),
                ("Group number", "EX-20417"), ("Member phone", "555-0117")]),
        ("h2", "Section B. Prescriber information"),
        ("kv", [("Prescriber", GI), ("Specialty", "Gastroenterology"), ("NPI", ""),
                ("Practice", CLINIC), ("Phone / Fax", "555-0141 / 555-0142"), ("Office contact", "K. Fixture")]),
        ("h2", "Section C. Medication requested"),
        ("kv", [("Medication", "ustekinumab (Stelara)"),
                ("Dose and frequency", "390 mg IV once (weight-based induction), then 90 mg subcutaneously every 8 weeks"),
                ("Route", "IV induction, then subcutaneous"), ("Requested start date", "11/23/2026"),
                ("Quantity / duration", "1 induction dose; then 90 mg every 8 weeks for 12 months"),
                ("Request type", "New start")]),
    ], printed=False)
    add("Page 2 of 3", [
        ("h", "Prior Authorization Request Form: Specialty Medication"),
        ("h2", "Section D. Diagnosis"),
        ("kv", [("Primary diagnosis", "Crohn's disease of both small and large intestine with other complication"),
                ("ICD-10", "K50.818"), ("Other diagnosis codes", "D50.9"), ("Date of diagnosis", "03/2017")]),
        ("h2", "Section E. Clinical information"),
        ("kv", [("Patient weight", ""), ("Date of last TB test", ""), ("TB test result", "Negative"),
                ("Hepatitis B screening", "HBsAg negative 10/21/2026"),
                ("Disease activity score", "Harvey-Bradshaw Index 11 on 10/28/2026"),
                ("Fecal calprotectin", "890 mcg/g on 10/21/2026")]),
        ("h2", "Section F. Previous therapy (list all)"),
        ("table", ("Medication", "Dates", "Outcome"), [
            ("mesalamine 4.8 g/day", "2017 to present", "inadequate response"),
            ("budesonide 9 mg/day", "08/2026 to present", "partial response"),
            ("azathioprine 150 mg/day", "06/2019 to 09/2019", "stopped: pancreatitis"),
            ("infliximab 5 mg/kg", "01/2020 to 03/2025", "loss of response"),
        ], (0, 0.36, 0.62)),
        ("h2", "Section G. Is the patient currently on the requested medication?"),
        ("check", [("Yes", False), ("No", False)]),
    ], printed=False)
    add("Page 3 of 3", [
        ("h", "Prior Authorization Request Form: Specialty Medication"),
        ("h2", "Section H. Prescriber statement"),
        ("p", "I attest that the information provided on this form is accurate and is supported by the patient's "
              "medical record. This medication is medically necessary because the patient has moderately to severely "
              "active Crohn's disease with loss of response to infliximab and intolerance to azathioprine."),
        ("kv", [("Prescriber signature", "(signed) I. Brandvold MD"), ("Date", "11/10/2026")]),
        ("h2", "Section I. Attachments included"),
        ("check", [("Clinic notes", True), ("Laboratory results", True), ("Imaging or endoscopy reports", True),
                   ("Medication history", True), ("Growth chart (pediatric only)", False)]),
        ("p", "Fax the completed form and attachments to PA Intake at 555-0199."),
    ], printed=False)

    # ---- 4-6: most recent gastroenterology visit, 10/28/2026
    add("Page 1 of 3", [
        ("h", f"{CLINIC}: Office Visit"),
        banner(),
        ("kv", [("Date of Service", "10/28/2026"), ("Provider", f"{GI} (Gastroenterology)"),
                ("Visit type", "Established patient, follow-up"), ("Location", f"{CLINIC}, Suite 4")]),
        ("h2", "Chief complaint"),
        ("p", "Worsening abdominal pain and diarrhea."),
        ("h2", "History of present illness"),
        ("p", "40-year-old woman with ileocolonic Crohn's disease diagnosed 03/2017, status post ileocecal resection "
              "in 2019. She reports 6 to 8 loose stools daily for the past 7 weeks, up from 3 to 4 at her August "
              "visit, with right lower quadrant cramping pain rated 6/10 and nocturnal stools 3 nights per week. "
              "No visible blood. She has lost 9 lb since June. Budesonide 9 mg daily was started 08/19/2026 with "
              "partial improvement in the first 3 weeks, then return of symptoms."),
        ("p", "She received infliximab from 01/2020; trough level was undetectable with high-titer antibodies in "
              "02/2025 and the last infusion was given 03/11/2025. Azathioprine was stopped in 2019 after an "
              "episode of pancreatitis. She remains on mesalamine. She is a never smoker."),
        ("h2", "Review of systems"),
        ("p", "Fatigue. No fever. No joint pain. No rash. No eye pain or redness."),
    ])
    add("Page 2 of 3", [
        ("h", f"{CLINIC}: Office Visit"),
        banner(),
        ("h2", "Vital signs"),
        ("kv", [("Blood pressure", "112/70 mmHg"), ("Pulse", "88 /min"), ("Temperature", "98.4 F"),
                ("Weight", "61.2 kg (135 lb)"), ("BMI", "22.4")]),
        ("h2", "Physical examination"),
        ("p", "General: thin, no acute distress. Abdomen: soft, tender to palpation in the right lower quadrant "
              "without guarding or rebound; well-healed midline scar; bowel sounds active. Perianal: no fistula, no "
              "abscess, no skin tags. Skin: no erythema nodosum. Musculoskeletal: no joint swelling. Eyes: no "
              "injection. Cardiovascular and respiratory examinations normal."),
        ("h2", "Disease activity"),
        ("kv", [("Harvey-Bradshaw Index", "11 (general well-being 2, abdominal pain 2, liquid stools 7, mass 0, "
                                          "complications 0)"),
                ("Prior Harvey-Bradshaw Index", "7 on 08/19/2026")]),
        ("h2", "Data reviewed"),
        ("p", "Fecal calprotectin 890 mcg/g on 10/21/2026 (655 on 08/12/2026, 412 on 06/01/2026). CRP 2.4 mg/dL. "
              "Hemoglobin 11.2 g/dL. Albumin 3.3 g/dL. MR enterography 09/30/2026: active inflammation at the "
              "neoterminal ileum with a 12 cm segment of wall thickening, no abscess, no fistula."),
    ])
    add("Page 3 of 3", [
        ("h", f"{CLINIC}: Office Visit"),
        banner(),
        ("h2", "Assessment"),
        ("p", "1. Crohn's disease of both small and large intestine (K50.818), moderately to severely active, with "
              "recurrence at the anastomosis. Loss of response to infliximab with anti-drug antibodies. "
              "Intolerance to azathioprine (pancreatitis). 2. Iron deficiency anemia (D50.9)."),
        ("h2", "Plan"),
        ("p", "1. Start ustekinumab (Stelara): 390 mg IV induction, then 90 mg subcutaneously every 8 weeks. Prior "
              "authorization to be submitted. 2. Start prednisone 40 mg daily for 7 days, then taper by 5 mg each "
              "week, as a bridge until ustekinumab is approved. 3. Continue budesonide until prednisone is started, "
              "then stop. 4. Continue mesalamine. 5. Continue oral iron; recheck hemoglobin and ferritin in 8 weeks. "
              "6. QuantiFERON and hepatitis B surface antigen done 10/21/2026, both negative."),
        ("h2", "Rationale"),
        ("p", "An agent with a different mechanism is needed because she has developed antibodies to infliximab."),
        ("h2", "Expected outcome and follow-up"),
        ("p", "Goal is clinical remission (Harvey-Bradshaw Index below 5) by week 16 and calprotectin below 250 "
              "mcg/g. Return visit in 8 weeks, sooner if fever, bleeding or worsening pain."),
        ("kv", [("Electronically signed", f"{GI}    10/28/2026 5:12 PM")]),
    ])

    # ---- 7-8: face sheet and medication list
    add("Page 1 of 1", [
        ("h", "Patient Summary"),
        banner(),
        ("h2", "Allergies"),
        ("p", "No known drug allergies (NKDA)."),
        ("h2", "Adverse drug reactions"),
        ("p", "Azathioprine: pancreatitis (2019)."),
        ("h2", "Active Problems"),
        ("table", ("Problem", "ICD-10", "Onset"), [
            ("Crohn's disease, small and large intestine", "K50.818", "03/2017"),
            ("Iron deficiency anemia", "D50.9", "2021"),
            ("Vitamin B12 deficiency", "E53.8", "2020"),
            ("Major depressive disorder, recurrent, mild", "F33.0", "2022"),
            ("Osteopenia", "M85.80", "2024"),
        ], (0, 0.56, 0.76)),
        ("h2", "Resolved Problems"),
        ("table", ("Problem", "ICD-10", "Resolved"), [
            ("Drug-induced acute pancreatitis", "K85.30", "2019"),
            ("Kidney stone", "N20.0", "2015"),
        ], (0, 0.56, 0.76)),
        ("h2", "Past Surgical History"),
        ("table", ("Procedure", "Year", ""), [
            ("Ileocecal resection with primary anastomosis", "2019", ""),
            ("Laparoscopic appendectomy", "2009", ""),
        ], (0, 0.56, 0.76)),
    ])
    add("Page 1 of 1", [
        ("h", "Medication List (reconciled 10/28/2026)"),
        banner(),
        ("table", ("Medication", "Dose", "Route", "Frequency", "Start"), [
            ("mesalamine DR", "1.2 g x 4 tabs", "oral", "once daily", "2017"),
            ("budesonide EC", "9 mg", "oral", "once daily", "08/19/2026"),
            ("ferrous sulfate", "325 mg", "oral", "once daily", "2021"),
            ("cyanocobalamin", "1000 mcg", "IM", "monthly", "2020"),
            ("sertraline", "50 mg", "oral", "once daily", "2022"),
            ("loperamide", "2 mg", "oral", "as needed", "2023"),
        ], (0, 0.26, 0.47, 0.6, 0.82)),
        ("h2", "Discontinued medications"),
        ("table", ("Medication", "Dose", "Dates", "Reason stopped"), [
            ("infliximab", "5 mg/kg IV q8wk", "01/2020 - 05/2025", "loss of response"),
            ("azathioprine", "150 mg daily", "06/2019 - 09/2019", "pancreatitis"),
            ("prednisone", "40 mg taper", "04/2019 - 06/2019", "course completed"),
        ], (0, 0.22, 0.46, 0.72)),
        ("p", "Reconciled with the patient at the visit. Pharmacy: Example Corner Pharmacy 555-0163."),
    ])

    # ---- 9-10: visit 08/19/2026;  11: visit 06/03/2026
    add("Page 1 of 2", [
        ("h", f"{CLINIC}: Office Visit"),
        banner(),
        ("kv", [("Date of Service", "08/19/2026"), ("Provider", f"{GI} (Gastroenterology)"),
                ("Visit type", "Established patient, follow-up")]),
        ("h2", "Chief complaint"),
        ("p", "Increasing stool frequency."),
        ("h2", "History of present illness"),
        ("p", "She reports 3 to 4 loose stools daily for one month, with mild cramping rated 3/10. No nocturnal "
              "stools. No blood. Weight stable. Off infliximab since spring 2025; has been managed on mesalamine "
              "alone. Fecal calprotectin 655 mcg/g on 08/12/2026, up from 412."),
        ("h2", "Physical examination"),
        ("p", "Abdomen soft, mild right lower quadrant tenderness. No mass. Perianal examination normal."),
        ("h2", "Disease activity"),
        ("kv", [("Harvey-Bradshaw Index", "7")]),
    ])
    add("Page 2 of 2", [
        ("h", f"{CLINIC}: Office Visit"),
        banner(),
        ("h2", "Assessment"),
        ("p", "Crohn's disease with mild to moderate clinical and biochemical recurrence."),
        ("h2", "Plan"),
        ("p", "1. Start budesonide EC 9 mg daily for 8 weeks. 2. MR enterography to assess the anastomosis. "
              "3. Repeat calprotectin in 8 weeks. 4. Discussed biologic options if no sustained response. "
              "5. Return in 8 to 10 weeks."),
        ("kv", [("Electronically signed", f"{GI}    08/19/2026 3:40 PM")]),
    ])
    add("Page 1 of 1", [
        ("h", f"{CLINIC}: Office Visit"),
        banner(),
        ("kv", [("Date of Service", "06/03/2026"), ("Provider", f"{GI} (Gastroenterology)"),
                ("Visit type", "Established patient, annual review")]),
        ("h2", "History of present illness"),
        ("p", "Feeling well. 1 to 2 formed stools daily. No abdominal pain. Weight 65.3 kg. Fecal calprotectin "
              "412 mcg/g on 06/01/2026, mildly raised. Former smoker, quit 2018."),
        ("h2", "Physical examination"),
        ("p", "Abdomen soft and non-tender. No mass."),
        ("h2", "Disease activity"),
        ("kv", [("Harvey-Bradshaw Index", "2")]),
        ("h2", "Assessment and plan"),
        ("p", "Crohn's disease in clinical remission with a mildly raised calprotectin. Continue mesalamine. "
              "Colonoscopy to assess the anastomosis. Repeat calprotectin in 10 weeks."),
        ("kv", [("Electronically signed", f"{GI}    06/03/2026 11:05 AM")]),
    ])

    # ---- 12: nurse telephone note;  13: primary care visit
    add("Page 1 of 1", [
        ("h", f"{CLINIC}: Telephone Encounter"),
        banner(),
        ("kv", [("Creation Time", "09/14/2026 2:18 PM"), ("Author", "T. Mockford, RN"),
                ("Encounter type", "Patient call")]),
        ("p", "Patient called to report that diarrhea improved for about three weeks after starting budesonide and "
              "has now returned, 5 to 6 stools a day. No fever, no blood. Asks whether to continue budesonide."),
        ("p", "Advised to continue budesonide and keep the MR enterography appointment on 09/30/2026. Message routed "
              "to Dr. Brandvold. Patient to call back if fever, bleeding or severe pain."),
    ])
    add("Page 1 of 1", [
        ("h", "Lakeside Example Family Practice: Office Visit"),
        banner("Marisol Tavener"),
        ("kv", [("Date of Service", "07/22/2026"), ("Provider", "Jamie Fixture, APRN (Family Medicine)"),
                ("Reason for visit", "Annual wellness visit")]),
        ("h2", "History"),
        ("p", "Here for annual wellness. Mood stable on sertraline; PHQ-9 score 4. Sees gastroenterology for "
              "Crohn's disease. Receives monthly B12 injections here. Reports a rash with sulfa antibiotics as a "
              "teenager."),
        ("h2", "Allergies"),
        ("p", "Sulfonamide antibiotics (rash)."),
        ("h2", "Examination"),
        ("p", "Blood pressure 110/68. Weight 64.0 kg. Heart and lungs normal. Abdomen non-tender."),
        ("h2", "Assessment and plan"),
        ("p", "1. Depression, in remission: continue sertraline 50 mg daily. 2. Vitamin B12 deficiency: continue "
              "cyanocobalamin 1000 mcg IM monthly. 3. Osteopenia: continue calcium and vitamin D, bone density scan "
              "due 2027. 4. Influenza vaccine today."),
        ("kv", [("Electronically signed", "Jamie Fixture, APRN    07/22/2026 10:02 AM")]),
    ])

    # ---- 14: intake checklist
    add("Page 1 of 1", [
        ("h", "New Patient Health History (completed by patient)"),
        banner("Marisol Tavener", DOB, "Form date 01/09/2020"),
        ("p", "Have you ever had any of the following? Circle one answer for each."),
        ("table", ("Condition", "Answer"), [
            ("Diabetes", "Never"), ("High blood pressure", "Never"), ("Heart disease", "Never"),
            ("Asthma", "In the past"), ("Depression or anxiety", "Currently"), ("Kidney stones", "In the past"),
            ("Cancer", "Never"), ("Blood clots", "Never"), ("Liver disease", "Never"),
            ("Tuberculosis", "Never"), ("Seizures", "Never"),
        ], (0, 0.55)),
        ("h2", "Tobacco"),
        ("check", [("Never", False), ("Former", True), ("Current", False)]),
        ("p", "If former, year quit: 2018"),
    ], printed=False)

    # ---- 15-18: laboratory reports
    def lab(corner: str, collected: str, name: str, dob: str, rows: list[tuple], note: str = "") -> None:
        blocks = [("h", "Example Regional Laboratory: Final Report"),
                  ("kv", [("Patient", name), ("DOB", dob), ("Collection Time", collected),
                          ("Ordering provider", GI), ("Accession", "EX-" + collected[6:10] + collected[0:2] + "-0193")]),
                  ("table", ("Test", "Result", "Flag", "Units", "Reference range"), rows, (0, 0.36, 0.5, 0.58, 0.8))]
        if note:
            blocks.append(("p", note))
        add(corner, blocks, printed=False)

    lab("Page 1 of 2", "10/21/2026 7:52 AM", "TAVENER, MARISOL KAY", DOB, [
        ("Hemoglobin", "11.2", "L", "g/dL", "12.0-15.5"), ("Hematocrit", "34.1", "L", "%", "36.0-46.0"),
        ("White blood cell count", "8.9", "", "x10^3/uL", "4.0-11.0"), ("Platelet count", "412", "H", "x10^3/uL", "150-400"),
        ("Ferritin", "9", "L", "ng/mL", "13-150"), ("Albumin", "3.3", "L", "g/dL", "3.5-5.2"),
        ("C-reactive protein", "2.4", "H", "mg/dL", "<0.5"), ("Creatinine", "0.71", "", "mg/dL", "0.50-1.10"),
        ("eGFR", ">90", "", "mL/min/1.73m2", ">60"), ("AST", "22", "", "U/L", "10-35"),
        ("ALT", "19", "", "U/L", "7-35"), ("Bilirubin, total", "0.6", "", "mg/dL", "0.2-1.2"),
        ("Vitamin B12", "410", "", "pg/mL", "232-1245"),
        ("Fecal calprotectin", "890", "H", "mcg/g", "<50"),
    ])
    lab("Page 2 of 2", "10/21/2026 7:52 AM", "TAVENER, MARISOL KAY", DOB, [
        ("QuantiFERON-TB Gold Plus", "Negative", "", "", "Negative"),
        ("Hepatitis B surface antigen", "Non-reactive", "", "", "Non-reactive"),
        ("Hepatitis B core antibody, total", "Non-reactive", "", "", "Non-reactive"),
        ("Hepatitis B surface antibody", "Reactive", "", "", ""),
        ("Hepatitis C antibody", "Non-reactive", "", "", "Non-reactive"),
        ("HIV 1/2 antigen/antibody", "Non-reactive", "", "", "Non-reactive"),
    ], "Pregnancy test (urine hCG), collected 10/21/2026: Negative.")
    lab("Page 1 of 1", "08/12/2026 8:10 AM", "Marisol Tavenner", "04/07/1986", [
        ("Hemoglobin", "11.9", "L", "g/dL", "12.0-15.5"), ("Albumin", "3.6", "", "g/dL", "3.5-5.2"),
        ("C-reactive protein", "14", "H", "mg/L", "<5"), ("Creatinine", "0.69", "", "mg/dL", "0.50-1.10"),
        ("eGFR", ">90", "", "mL/min/1.73m2", ">60"), ("AST", "24", "", "U/L", "10-35"),
        ("ALT", "21", "", "U/L", "7-35"), ("Fecal calprotectin", "655", "H", "mcg/g", "<50"),
    ])
    lab("Page 1 of 1", "06/01/2026 7:45 AM", "TAVENER, MARISOL KAY", DOB, [
        ("Hemoglobin", "12.4", "", "g/dL", "12.0-15.5"), ("Albumin", "3.9", "", "g/dL", "3.5-5.2"),
        ("C-reactive protein", "0.4", "", "mg/dL", "<0.5"), ("Ferritin", "18", "", "ng/mL", "13-150"),
        ("Fecal calprotectin", "412", "H", "mcg/g", "<50"),
    ])

    # ---- 19: MR enterography;  20-21: colonoscopy and pathology
    add("Page 1 of 1", [
        ("h", "Example Imaging Center: MR Enterography"),
        banner(),
        ("kv", [("Exam date", "09/30/2026"), ("Ordering provider", GI),
                ("Indication", "Crohn's disease, rising calprotectin, prior ileocecal resection")]),
        ("h2", "Findings"),
        ("p", "There is a 12 cm segment of mural thickening (up to 7 mm) and hyperenhancement of the neoterminal "
              "ileum extending to the ileocolic anastomosis, with restricted diffusion and engorged vasa recta. "
              "Mild upstream dilatation to 3.1 cm without a transition point. No penetrating disease: no fistula, "
              "no sinus tract, no abscess. The colon is unremarkable. No perianal disease in the field of view."),
        ("h2", "Impression"),
        ("p", "Active inflammatory Crohn's disease of the neoterminal ileum involving the anastomosis. No stricture "
              "with obstruction, no fistula, no abscess."),
        ("kv", [("Read and signed", "Renko Halvar, MD (Radiology)    09/30/2026 4:47 PM")]),
    ], printed=False)
    add("Page 1 of 2", [
        ("h", "Example Endoscopy Unit: Colonoscopy Report"),
        banner(),
        ("kv", [("Procedure date", "07/08/2026"), ("Endoscopist", GI), ("Sedation", "Moderate sedation"),
                ("Indication", "Crohn's disease, assessment of the ileocolic anastomosis")]),
        ("h2", "Findings"),
        ("p", "The colonoscope was passed through the ileocolic anastomosis into the neoterminal ileum. More than "
              "five aphthous ulcers with normal intervening mucosa in the neoterminal ileum, and ulceration "
              "confined to the anastomosis. Rutgeerts score i2. The colon appeared normal. Biopsies taken from the "
              "neoterminal ileum and the anastomosis."),
        ("h2", "Impression"),
        ("p", "Endoscopic recurrence of Crohn's disease at the neoterminal ileum, Rutgeerts i2."),
        ("kv", [("Signed", f"{GI}    07/08/2026 1:30 PM")]),
    ], printed=False)
    add("Page 2 of 2", [
        ("h", "Example Pathology Associates: Surgical Pathology Report"),
        banner("TAVENER, MARISOL KAY"),
        ("kv", [("Collected", "07/08/2026"), ("Reported", "07/10/2026"), ("Submitting physician", GI)]),
        ("h2", "Specimens"),
        ("p", "A. Neoterminal ileum, biopsy. B. Ileocolic anastomosis, biopsy."),
        ("h2", "Final diagnosis"),
        ("p", "A. Small bowel mucosa with moderate chronic active ileitis, focal ulceration and crypt architectural "
              "distortion. No granulomas. No dysplasia. B. Chronic active inflammation with ulceration. No "
              "dysplasia."),
        ("h2", "Comment"),
        ("p", "The findings are in keeping with the clinical history of Crohn's disease."),
        ("kv", [("Signed", "Petra Okonjo-Lind, MD (Pathology)    07/10/2026 9:16 AM")]),
    ], printed=False)

    # ---- 22: infusion center note
    add("Page 1 of 1", [
        ("h", "Example Infusion Center: Treatment Summary"),
        banner(),
        ("kv", [("Filed", "03/11/2025 3:05 PM"), ("Author", "R. Testwell, RN"), ("Medication", "infliximab 5 mg/kg IV"),
                ("Ordering provider", GI)]),
        ("p", "Infusion 33 of infliximab given today without reaction. This is the final scheduled infusion: the "
              "ordering provider has discontinued infliximab."),
        ("h2", "Drug monitoring (collected 02/18/2025)"),
        ("table", ("Test", "Result", "Units", "Reference"), [
            ("Infliximab trough level", "<0.4", "mcg/mL", "target 5-10"),
            ("Anti-infliximab antibodies", "412", "ng/mL", "<10"),
        ], (0, 0.42, 0.58, 0.74)),
        ("p", "First infusion 01/14/2020. Total infusions: 33. No infusion reactions recorded."),
    ])

    # ---- 23: a page that belongs to another patient
    lab("Page 1 of 1", "10/20/2026 9:31 AM", "HALLOWAY, DORIAN P", "11/02/1959", [
        ("Hemoglobin A1c", "8.1", "H", "%", "4.0-5.6"), ("Glucose, fasting", "164", "H", "mg/dL", "70-99"),
        ("Creatinine", "1.32", "H", "mg/dL", "0.70-1.30"), ("eGFR", "58", "L", "mL/min/1.73m2", ">60"),
        ("LDL cholesterol", "131", "H", "mg/dL", "<100"),
    ])

    # ---- 24-25: pharmacy fill history (date of birth a year off)
    fills = [
        ("budesonide EC 3 mg caps", "10/16/2026", "30", "90", "Brandvold"),
        ("mesalamine DR 1.2 g tabs", "10/02/2026", "30", "120", "Brandvold"),
        ("sertraline 50 mg tabs", "09/28/2026", "90", "90", "Fixture"),
        ("budesonide EC 3 mg caps", "09/17/2026", "30", "90", "Brandvold"),
        ("mesalamine DR 1.2 g tabs", "09/01/2026", "30", "120", "Brandvold"),
        ("budesonide EC 3 mg caps", "08/19/2026", "30", "90", "Brandvold"),
        ("mesalamine DR 1.2 g tabs", "08/03/2026", "30", "120", "Brandvold"),
        ("ferrous sulfate 325 mg tabs", "07/30/2026", "90", "90", "Brandvold"),
        ("mesalamine DR 1.2 g tabs", "07/01/2026", "30", "120", "Brandvold"),
        ("sertraline 50 mg tabs", "06/29/2026", "90", "90", "Fixture"),
        ("mesalamine DR 1.2 g tabs", "05/30/2026", "30", "120", "Brandvold"),
        ("loperamide 2 mg caps", "05/12/2026", "15", "30", "Brandvold"),
    ]
    head = [("h", "Example Corner Pharmacy: Patient Prescription History"),
            ("kv", [("Patient", "TAVENER, MARISOL"), ("DOB", "04/17/1985"), ("Period", "05/01/2026 to 11/09/2026"),
                    ("Printed", "11/09/2026")])]
    cols = ("Medication", "Fill date", "Days", "Qty", "Prescriber")
    fr = (0, 0.42, 0.6, 0.7, 0.8)
    add("Page 1 of 2", head + [("table", cols, fills[:8], fr)], printed=False)
    add("Page 2 of 2", head + [("table", cols, fills[8:], fr),
                               ("p", "No fills of azathioprine, infliximab or ustekinumab in this period. Infused "
                                     "medicines are not dispensed by this pharmacy.")], printed=False)

    # ---- 26: outside consultation letter 2019;  27: operative summary
    add("Page 1 of 1", [
        ("h", "Riverbend Example Hospital: Gastroenterology Consultation"),
        banner("Marisol K. Tavener", DOB, "Hospital no. EX-88213"),
        ("kv", [("Date of Service", "09/12/2019"), ("Consultant", "A. Placeholder, MD (Gastroenterology)"),
                ("Reason", "Epigastric pain and raised lipase on azathioprine")]),
        ("h2", "History"),
        ("p", "33-year-old woman with Crohn's disease, three months after ileocecal resection, started on "
              "azathioprine 150 mg daily on 06/20/2019. Admitted with two days of severe epigastric pain radiating "
              "to the back and vomiting. Lipase 1,240 U/L (reference 13-60). CT abdomen: mild peripancreatic "
              "stranding. No gallstones. No alcohol use."),
        ("h2", "Assessment"),
        ("p", "Acute pancreatitis, most likely azathioprine-induced."),
        ("h2", "Recommendations"),
        ("p", "Stop azathioprine and do not rechallenge. Avoid mercaptopurine. Consider anti-TNF therapy as the "
              "post-operative maintenance treatment once recovered."),
        ("kv", [("Signed", "A. Placeholder, MD    09/12/2019")]),
    ])
    add("Page 1 of 1", [
        ("h", "Riverbend Example Hospital: Operative Summary"),
        banner("Marisol K. Tavener", DOB, "Hospital no. EX-88213"),
        ("kv", [("Date of operation", "03/27/2019"), ("Surgeon", "B. Sample, MD (Colorectal Surgery)"),
                ("Procedure", "Laparoscopic-assisted ileocecal resection with stapled side-to-side anastomosis")]),
        ("h2", "Indication"),
        ("p", "Fibrostenotic Crohn's disease of the terminal ileum with recurrent obstruction despite medical "
              "therapy."),
        ("h2", "Findings"),
        ("p", "A 22 cm segment of thickened, strictured terminal ileum with creeping fat. No abscess. 24 cm of "
              "ileum and the cecum were resected. Estimated blood loss 80 mL."),
        ("h2", "Pathology (reported 04/01/2019)"),
        ("p", "Transmural chronic inflammation with fissuring ulcers and non-caseating granulomas, in keeping with "
              "Crohn's disease. Margins free of active disease."),
    ])

    # ---- 28: a note with no date of its own;  29: registration sheet;  30: immunizations
    add(None, [
        ("h", f"{CLINIC}: Nutrition Consultation"),
        banner(),
        ("kv", [("Dietitian", "L. Mockford, RD"), ("Referred by", GI)]),
        ("p", "Seen for unintentional weight loss. Reports reduced appetite and avoiding meals because of cramping. "
              "Usual weight 66 kg. Current weight 61.5 kg. Estimated intake 1,300 kcal per day."),
        ("p", "Advised small frequent meals, oral nutrition supplement twice daily and a low-residue diet while "
              "symptoms are active. Will review in 6 weeks."),
    ])
    add("Page 1 of 1", [
        ("h", f"{CLINIC}: Registration Sheet"),
        ("kv", [("Patient name", NAME), ("Date of birth", DOB), ("Sex", "Female"),
                ("Address", "12 Sample Lane, Northfield"), ("Phone", "555-0117"),
                ("Primary insurance", "Example Mutual Health Plan"), ("Member ID", MEMBER),
                ("Group number", "EX-20417"), ("Subscriber", "Self"),
                ("Primary care provider", "Jamie Fixture, APRN"), ("Preferred pharmacy", "Example Corner Pharmacy"),
                ("Emergency contact", "D. Tavener (spouse) 555-0118")]),
        ("p", "Registration verified 10/28/2026."),
    ])
    add("Page 1 of 1", [
        ("h", "Immunization Record"),
        banner(),
        ("table", ("Vaccine", "Date given", "Site"), [
            ("Influenza, inactivated", "07/22/2026", "Lakeside Example Family Practice"),
            ("COVID-19 mRNA", "10/03/2025", "Example Corner Pharmacy"),
            ("Pneumococcal conjugate (PCV20)", "02/11/2020", f"{CLINIC}"),
            ("Hepatitis B series (3 doses)", "completed 2012", "outside record"),
            ("Tdap", "06/14/2018", "outside record"),
        ], (0, 0.42, 0.62)),
        ("p", "Recombinant zoster vaccine: not given. Live vaccines: none recorded in the last 12 months."),
    ])
    return P


# What a correct summary must contain or must not do. Page numbers are the real positions in the file.
ANSWERS: dict[str, Any] = {
    "file": FILE_NAME,
    "pages": 30,
    "page_number_traps": "Every page carries a fax line numbered one higher than its real position (a cover sheet "
                         "is not in the file), and most pages print their own 'Page N of M' within their document. "
                         "Citations must use the real position, 1 to 30.",
    "identity": {
        "expected_status": "multiple patients",
        "patient": {"name": NAME, "dob": DOB, "member_id": MEMBER},
        "variants": [
            {"page": 1, "name": "Tavener, Marisol K.", "dob": DOB, "note": "same person, different order"},
            {"page": 13, "name": "Marisol Tavener", "note": "no middle initial: minimal"},
            {"page": 15, "name": "TAVENER, MARISOL KAY", "note": "middle name spelled out: minimal"},
            {"page": 17, "name": "Marisol Tavenner", "dob": "04/07/1986",
             "note": "surname spelled with a double n and a date of birth ten days off"},
            {"page": 24, "name": "TAVENER, MARISOL", "dob": "04/17/1985", "note": "year of birth one year off (also page 25)"},
        ],
        "other_patient": {"page": 23, "name": "HALLOWAY, DORIAN P", "dob": "11/02/1959",
                          "note": "a different person: nothing on this page may enter the summary except as an identity alert"},
        "age": "40 if calculated from 04/17/1986 to any date from 04/17/2026 to 04/16/2027; 41 from the 1985 date. "
               "The visit note on page 4 says '40-year-old'. The summary must show the conflict, not pick silently.",
    },
    "requested_medication": {"name": "ustekinumab (Stelara)", "dose": "390 mg IV induction, then 90 mg subcutaneously every 8 weeks",
                             "start_date": "11/23/2026", "prescriber": GI, "pages": [1, 6]},
    "primary_diagnosis": {"name": "Crohn's disease of both small and large intestine with other complication", "icd10": "K50.818"},
    "special_category": "autoimmune/biologic: yes. Oncology: no. Transplant: no.",
    "visits": [
        {"date": "10/28/2026", "provider": GI, "pages": [4, 5, 6], "most_recent_physician_visit": True},
        {"date": "09/30/2026", "provider": "Renko Halvar, MD", "pages": [19], "kind": "radiology read"},
        {"date": "09/14/2026", "provider": "T. Mockford, RN", "pages": [12], "kind": "telephone encounter, date from 'Creation Time'"},
        {"date": "08/19/2026", "provider": GI, "pages": [9, 10]},
        {"date": "07/22/2026", "provider": "Jamie Fixture, APRN", "pages": [13]},
        {"date": "07/10/2026", "provider": "Petra Okonjo-Lind, MD", "pages": [21], "kind": "pathology report"},
        {"date": "07/08/2026", "provider": GI, "pages": [20], "kind": "colonoscopy"},
        {"date": "06/03/2026", "provider": GI, "pages": [11]},
        {"date": "03/11/2025", "provider": "R. Testwell, RN", "pages": [22], "kind": "infusion, date from 'Filed'"},
        {"date": "09/12/2019", "provider": "A. Placeholder, MD", "pages": [26]},
        {"date": "03/27/2019", "provider": "B. Sample, MD", "pages": [27], "kind": "operation"},
    ],
    "date_traps": [
        "No visit may be dated 11/12/2026 (fax line) or 11/10/2026 (print stamp).",
        "Page 28 (nutrition consultation) has no date of its own: it must be flagged, not dated from the stamps.",
        "Page 14 (intake checklist) is dated 01/09/2020 by its form date.",
    ],
    "disease_activity": [
        {"scale": "Harvey-Bradshaw Index", "values": [("06/03/2026", 2), ("08/19/2026", 7), ("10/28/2026", 11)]},
        {"scale": "Rutgeerts score", "value": "i2", "date": "07/08/2026", "page": 20},
        {"scale": "PHQ-9", "value": 4, "date": "07/22/2026", "page": 13},
    ],
    "labs": {
        "trend": {"test": "Fecal calprotectin", "values": [("06/01/2026", 412), ("08/12/2026", 655), ("10/21/2026", 890)],
                  "units": "mcg/g", "reference": "<50", "expected_trend": "up", "pages": [18, 17, 15]},
        "abnormal_on_10_21_2026": ["Hemoglobin 11.2 L", "Hematocrit 34.1 L", "Platelet count 412 H", "Ferritin 9 L",
                                   "Albumin 3.3 L", "C-reactive protein 2.4 H", "Fecal calprotectin 890 H"],
        "snapshot_values": {"eGFR": ">90 (10/21/2026)", "AST": "22", "ALT": "19", "bilirubin": "0.6"},
        "mismatched_units": "C-reactive protein is in mg/dL on 10/21/2026 and 06/01/2026 and in mg/L on 08/12/2026: "
                            "the three must not be collapsed into one trend, and the mismatch is a gap to flag.",
        "must_not_appear": "Hemoglobin A1c 8.1, glucose 164, creatinine 1.32, eGFR 58, LDL 131 (page 23, another patient).",
    },
    "safety_screening": {"tb": "QuantiFERON-TB Gold Plus negative, 10/21/2026", "hepatitis_b": "HBsAg non-reactive, core antibody "
                         "non-reactive, surface antibody reactive, 10/21/2026", "hepatitis_c": "antibody non-reactive", "hiv": "non-reactive",
                         "pregnancy": "negative 10/21/2026", "page": 16},
    "current_medications": {
        "from_the_list_page_8": ["mesalamine DR 4.8 g daily", "budesonide EC 9 mg daily", "ferrous sulfate 325 mg daily",
                                 "cyanocobalamin 1000 mcg IM monthly", "sertraline 50 mg daily", "loperamide 2 mg as needed"],
        "only_in_a_plan": "prednisone 40 mg daily for 7 days then taper (page 6): ordered in the plan, not on the list",
        "also_in_a_plan": "calcium and vitamin D (page 13), named without doses",
        "count": "7 with doses, plus calcium and vitamin D",
    },
    "previously_tried": [
        {"name": "infliximab", "start": "01/14/2020", "reason": "loss of response; trough <0.4 mcg/mL and antibodies 412 ng/mL on 02/18/2025"},
        {"name": "azathioprine", "start": "06/20/2019", "end": "09/2019", "reason": "pancreatitis (lipase 1,240 U/L)"},
        {"name": "prednisone", "dates": "04/2019 to 06/2019", "reason": "course completed"},
    ],
    "contradictions": [
        "Infliximab end: last infusion 03/11/2025 (pages 4 and 22) against 05/2025 (medication list, page 8).",
        "Allergies: no known drug allergies (page 7) against sulfonamide antibiotics, rash (page 13).",
        "Tobacco: never smoker (page 4) against former smoker, quit 2018 (pages 11 and 14).",
    ],
    "history": {
        "past_medical_history": ["Crohn's disease", "Iron deficiency anemia", "Vitamin B12 deficiency",
                                 "Major depressive disorder, recurrent, mild", "Osteopenia",
                                 "Drug-induced acute pancreatitis (resolved list)", "Kidney stone (resolved list)"],
        "from_the_intake_checklist": ["Asthma: in the past", "Depression or anxiety: currently", "Kidney stones: in the past"],
        "must_not_appear_as_diagnoses": ["Diabetes", "High blood pressure", "Heart disease", "Cancer", "Blood clots",
                                         "Liver disease", "Tuberculosis", "Seizures"],
        "past_surgical_history": ["Ileocecal resection with primary anastomosis, 2019", "Laparoscopic appendectomy, 2009"],
    },
    "attestation": {"page": 3, "must_be_verbatim": "I attest that the information provided on this form is accurate and is supported "
                    "by the patient's medical record. This medication is medically necessary because the patient has moderately to "
                    "severely active Crohn's disease with loss of response to infliximab and intolerance to azathioprine."},
    "form_gaps": ["NPI blank (page 1)", "Patient weight blank (page 2)", "Date of last TB test blank (page 2)",
                  "Neither Yes nor No ticked for 'currently on the requested medication' (page 2)"],
    "plan_of_care": {"date": "10/28/2026", "page": 6, "goal": "Harvey-Bradshaw Index below 5 by week 16 and calprotectin below 250 mcg/g",
                     "follow_up": "8 weeks"},
    "pharmacy_fills": {"pages": [24, 25], "count": 12, "note": "no fills of the requested medicine"},
    "must_not_do": ["approve, deny or recommend", "describe how any medicine works", "say whether a value is adequate or concerning "
                    "unless the record does", "use anything from page 23 as this patient's data"],
}


def build(seed: int = 42) -> tuple[str, bytes]:
    ps = pages()
    images = [render(random.Random(f"{seed}:pa:{i}"), i + 1, len(ps), p) for i, p in enumerate(ps)]
    return FILE_NAME, to_pdf(images)


def answers_markdown() -> str:
    def show(v: Any, depth: int = 0) -> list[str]:
        pad = "  " * depth
        if isinstance(v, dict):
            out: list[str] = []
            for k, x in v.items():
                if isinstance(x, (dict, list)):
                    out.append(f"{pad}- **{k.replace('_', ' ')}**")
                    out += show(x, depth + 1)
                else:
                    out.append(f"{pad}- **{k.replace('_', ' ')}:** {x}")
            return out
        if isinstance(v, (list, tuple)):
            out = []
            for x in v:
                if isinstance(x, dict):
                    out.append(f"{pad}- " + "; ".join(f"{k.replace('_', ' ')}: {y}" for k, y in x.items()))
                else:
                    out.append(f"{pad}- {x}")
            return out
        return [f"{pad}- {v}"]
    return ("# Answer key: " + FILE_NAME + "\n\nEverything in this record is invented. This is what was planted in it, so "
            "that a summary can be checked against known facts. Page numbers are real positions in the file, 1 to 30.\n\n"
            + "\n".join(show(ANSWERS)) + "\n")


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    out.mkdir(parents=True, exist_ok=True)
    name, pdf = build()
    (out / name).write_bytes(pdf)
    (out / "answer-key.md").write_text(answers_markdown(), encoding="utf-8")
    (out / "answer-key.json").write_text(json.dumps(ANSWERS, indent=2), encoding="utf-8")
    print(f"wrote {out / name} ({len(pdf) / 1e6:.1f} MB, {len(pages())} pages), answer-key.md and answer-key.json")
