# A flow with a gate

`fax-triage.flow.json` is a flow to import. It shows a [gate](../../docs/guide/gates.md) with a step on each
exit and a later step that references both.

| Block | What it does |
|---|---|
| **Fax** | The source. It names the sample file **Prior authorization record (fictional).pdf**. |
| **Check each page** | One call per page. Schema output with `urgency`, one of `URGENT` or `ROUTINE`. |
| **Any page urgent?** | The gate. Rule: `urgency` equals `URGENT`, with **Any result**. |
| **Urgent note** | On the **If** exit. One call over the page checks. |
| **Routine summary** | On the **Otherwise** exit. One call over the pages themselves. |
| **Routing slip** | Works through **Check each page** and takes both branches as references. One of the two is empty in every run. |

It has three outputs: **Routing slip**, **Urgent note** and **Routine summary**. In every run one of the last
two is not written, and the results say why.

To try it, choose **Import** on the Flows screen and select the file. The flow arrives as a draft. Run it with
**Test run**.

It is not installed with the sample flows. The unit tests check that it is valid (`tests/test_gate.py`), and
the end-to-end check imports it, publishes it and runs it against the fake gateway (`tests/e2e.py`). It has
not been run on a real model.
