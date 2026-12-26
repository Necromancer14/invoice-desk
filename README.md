# Invoice Desk

A Saudi e-invoice intake and review desk. The model reads and explains. Code decides. A person approves.

**Live demo: https://invoice-desk-ct8w.onrender.com** (pick a role to look around; all data is made up). The first page can take about a minute while the free server wakes up.

The source code is private while I prepare it as a product. I am happy to walk through it on a call.

![A changed bank account is stopped](images/highrisk.jpg)

## What it does

- **Reads** invoices in English and Arabic from text, PDF, photo and UBL XML, with a built-in reader or an optional AI model.
- **Checks** them with 20 rule types kept as versioned data: ZATCA e-invoicing fields, totals, duplicates, vendor master, changed bank accounts and purchase orders.
- **Asks a person** when something is doubtful. A copilot looks up the evidence and suggests. It cannot approve or reject.
- **Records** every step in an audit log, with month-end Excel reports in English and Arabic ([sample](invoice-desk-report-sample.xlsx)).
- **Answers questions** about the rules with quoted passages from official ZATCA documents, and refuses when nothing relevant is found.

| Dashboard | Copilot |
|---|---|
| ![Dashboard](images/dashboard.jpg) | ![Copilot](images/copilot.jpg) |

| Audit log | Arabic |
|---|---|
| ![Audit log](images/audit.jpg) | ![Arabic dashboard](images/arabicdash.jpg) |

## How it is built

FastAPI, React and TypeScript, LangGraph for the review flow with a pause for human approval, LangChain for structured extraction and the copilot, LangSmith for evaluation. SQLite on the public demo. A second deployment was made on Azure with Terraform: Container Apps, PostgreSQL with pgvector, Key Vault, Azure AI Foundry and Application Insights, deployed from GitHub Actions without a stored password.

![Architecture](images/architecture.png)

![Invoice flow](images/invoice-flow.png)

## Measured

All figures come from made-up invoices and small samples, one run each. They are regression checks, not claims about real invoices.

- 92 synthetic invoices with known answers. The built-in reader and rules: 0 unsafe approvals, 0 wrong rejections, 85.9% matching decisions (the rest went to a person).
- An early run of `gpt-oss-120b` approved one invoice it should not have. That led to checks in code that compare what the model read with the printed text. The last run had none.
- About 2,000 automated tests.

## What it is not

It does not check signatures or certificates, sends nothing to ZATCA, and makes no live bank or VAT lookup. It is not a certified e-invoicing solution.

Copyright (c) 2026 Maaz Mahmood Fazal. All rights reserved.
