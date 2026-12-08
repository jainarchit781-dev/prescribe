# Prescribe — Smart Prescription & Medication Safety Platform

A full-stack B.Tech Major Project built with **Flask + SQLAlchemy + ReportLab**. Designed to eliminate handwritten prescription errors, missed drug interactions, allergy conflicts, and prescription fraud/reuse across four dedicated portals (**Doctor**, **Patient**, **Pharmacist**, and **Admin**).

> **Clinical Compliance Note:** Built as a B.Tech Major Project. Production deployment with real patient records requires practitioner credentialing and compliance with applicable health data privacy laws (e.g., India's DPDP Act 2023).

## Key Features

### 1. Clinical Safety & AI Productivity (Doctor Portal)
- **4-Layer Medication Safety Engine** (`formulary.py`):
  - **Allergy & Cross-Reactivity Alerts**: Automatically checks patient allergies including drug classes (e.g., Penicillin allergy flags Amoxicillin & Augmentin; Sulfa flags Cotrimoxazole; NSAID flags Ibuprofen/Diclofenac/Aceclofenac).
  - **Drug–Drug Interactions**: Checks pairs within the prescription *and* against the patient's other active prescriptions (e.g., Warfarin + Aspirin/NSAIDs, Clopidogrel + Omeprazole, Enalapril + Spironolactone, Sertraline + Tramadol).
  - **Duplicate Ingredient & Class Detection**: Prevents accidental double dosing (e.g., Paracetamol + Dolo 650).
  - **Age & Weight Dose Guardrails**: Flags pediatric contraindications (e.g., Aspirin < 16 yrs, Ciprofloxacin < 18 yrs) and excessive daily mg limits.
  - **Mandatory Override Attestation**: High-severity alerts block submission unless the doctor records an explicit clinical rationale (logged permanently).
- **Voice-to-Prescription Dictation**: Browser Web Speech API + server-side clinical NLP parser (`/api/parse-voice`) with one-click sample dictations.
- **Medicine Autocomplete & Templates**: Searchable formulary (`/api/medicines`), starter clinical protocols, custom saved templates, and one-click **Repeat Prescription**.
- **Analytics Dashboard**: KPI metrics, 7-day prescribing chart, and top diagnoses breakdown.
- **Immutable Version History**: Amending an active prescription snapshots the previous version and increments `v1 -> v2`, automatically invalidating older QR codes.

### 2. Anti-Fraud & Cryptographic Authenticity (Pharmacist + Public Verifier)
- **HMAC-SHA256 Signed QR Codes**: Embedded on both the web view and downloadable ReportLab PDF (`pdf.py`), backed by a canonical SHA-256 content hash.
- **Public + Pharmacist Verifier (`/verify`)**: Verifies signature integrity, detects tampered tokens or superseded versions, and redacts sensitive clinical details for unauthenticated QR scans.
- **Single-Dispense Lock**: Verified pharmacists mark prescriptions **DISPENSED** to prevent duplicate fulfillment at multiple pharmacies.

### 3. Patient Engagement & Transparency (Patient Portal)
- **Health & Allergy Profile**: Manage allergies, blood group, weight, chronic conditions, and emergency contacts.
- **Plain-Language Guide (English & हिंदी / Hinglish)**: Clear patient-friendly instructions for every prescribed medicine.
- **Daily Dose Adherence Tracker** + downloadable **Calendar Reminder (`.ics`)**.

### 4. Security & Governance (Admin Portal)
- **Credential Verification**: Doctors (medical registration no.) and Pharmacists (pharmacy license no.) remain locked until approved by an Admin.
- **Two-Factor Authentication (RFC 6238 TOTP)**: Pure-Python TOTP with authenticator QR setup and one-time recovery codes (`/account/security`).
- **Tamper-Evident Hash-Chained Audit Log (`/admin/audit`)**: Every action links its SHA-256 hash to the previous entry (`prev_hash -> entry_hash`) with live chain-integrity verification.
- **Sliding-Window Login Rate Limiter**, CSRF protection, HttpOnly/SameSite cookies, and XSS auto-escaping.

---

## Quick Start (macOS / Linux)

```bash
cd rxportal
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Optional: seed realistic demo users & prescriptions across all 4 portals
flask --app app seed-demo

# Start server accessible from both Mac & Phone via one unified URL
flask --app app run --host 0.0.0.0 --port 5050
```

### Demo Accounts (created by `seed-demo`)
| Role | Email | Password | Notes |
|---|---|---|---|
| **Doctor** | `doctor@prescribe.demo` | `DoctorPass123!` | Approved · Dr. Meera Nair |
| **Patient** | `patient@prescribe.demo` | `PatientPass123!` | Aarav · Allergies: `Penicillin, Sulfa` |
| **Pharmacist** | `pharmacy@prescribe.demo` | `PharmaPass123!` | Approved · Apollo Care Pharmacy |
| **Admin** | `admin@prescribe.demo` | `AdminPass123!` | Approves pending docs & checks audit chain |

## Run Automated Tests

```bash
python -m unittest discover -s tests -v
```
