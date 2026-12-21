# A flow with a switch

`fax-triage.flow.json` is a flow to import. Its name is **Fax triage with a switch**. It shows a
[switch](../../docs/guide/switches.md) with a step on each path and a later step that references both.

| Block | What it does |
|---|---|
| **Fax** | The source. It names the sample file **Prior authorization record (fictional).pdf**. |
| **Check each page** | One call per page. Schema output with `urgency`, one of `URGENT` or `ROUTINE`. |
| **Any page urgent?** | The switch. It decides for the whole document. It has one path, **Urgent**: `urgency` equals `URGENT`, met when any result matches. Its last path is **Everything else**, as for every switch. |
| **Urgent note** | On the path **Urgent**. One call over the page checks. |
| **Routine summary** | On **Everything else**. One call over the pages themselves. |
| **Routing slip** | Works through **Check each page** and takes the two steps above as references. One of the two is empty in every run. |

It has three outputs: **Routing slip**, **Urgent note** and **Routine summary**. In every run one of the last
two is not written, and the results say why.

To try it, choose **Import** on the Flows screen and select the file. The flow arrives as a draft. Run it with
**Test run**. A caller of the public endpoint reaches it, once published, as `fax-triage-with-a-switch`.

It is not installed with the sample flows. The unit tests check that it is valid (`tests/test_switch.py`), and
the end-to-end check imports it, publishes it and runs it against the fake gateway (`tests/e2e.py`). It has
not been run on a real model.

## A flow that sorts each page

`sort-pages.flow.json` is a second flow to import. Its name is **Medical record summary, sorted by page**. Its
switch, **Sort pages**, decides for each page.

| Path | Rule | What happens to its pages |
|---|---|---|
| **Appeal or denial** | `category` is one of `claim_appeal`, `claim_denial` | One call over all of them writes **Appeal and denial note**. |
| **Medical** | `category` equals `medical` | Summarized four pages per call, then combined into **Summary with citations**. |
| **Everything else** | | Nothing. The results list these pages. |

A path that receives no pages does not run, and its output is returned as not written with the reason. Run it
on **Patient record with other pages.pdf** (12 medical pages of 16) or **Claim appeal letter.pdf** (two appeal
pages). It is not installed with the sample flows. A unit test checks that it is valid. It has been run on the
fake gateway only.
