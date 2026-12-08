import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app import create_app
from models import AuditLog, Prescription, User, db
from security import totp_code, verify_audit_chain


def make_app(csrf=False):
    return create_app({
        "TESTING": True,
        "WTF_CSRF_ENABLED": csrf,
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "SECRET_KEY": "test-secret-key-for-hmac",
    })


def reg(c, **kw):
    return c.post("/register", data=kw, follow_redirects=True)


def login(c, email, pw="password123"):
    return c.post("/login", data={"email": email, "password": pw}, follow_redirects=True)


class PrescribeTestSuite(unittest.TestCase):
    def setUp(self):
        self.app = make_app(csrf=False)
        with self.app.app_context():
            adm = User(name="Admin", email="admin@x.com", role="admin", approved=True)
            adm.set_password("adminpass1")
            db.session.add(adm)
            db.session.commit()

    def test_end_to_end_roles_safety_qr_dispense_and_audit(self):
        doc, pat, pat2, pharm, adm = (self.app.test_client() for _ in range(5))

        # 1. Register users
        reg(doc, role="doctor", name="Meera", email="doc@x.com", password="password123",
            registration_no="MCI-123", specialization="Internal Medicine", clinic_name="CarePlus")
        reg(pharm, role="pharmacist", name="Vikram", email="pharm@x.com", password="password123",
            pharmacy_license="DL-999", pharmacy_name="Apollo Desk")
        reg(pat, role="patient", name="Aarav", email="ravi@x.com", password="password123",
            age="10", gender="Male", weight_kg="30", allergies="Penicillin")
        reg(pat2, role="patient", name="Sita", email="sita@x.com", password="password123",
            age="45", gender="Female")

        # 2. Unapproved doctor & pharmacist blocked from login
        self.assertIn(b"awaiting admin approval", login(doc, "doc@x.com").data)
        self.assertEqual(doc.get("/doctor").status_code, 302)
        self.assertIn(b"awaiting admin approval", login(pharm, "pharm@x.com").data)
        self.assertEqual(pharm.get("/pharmacist").status_code, 302)

        # 3. Admin approves both
        login(adm, "admin@x.com", "adminpass1")
        admin_page = adm.get("/admin").data
        self.assertIn(b"MCI-123", admin_page)
        self.assertIn(b"DL-999", admin_page)
        with self.app.app_context():
            doc_id = User.query.filter_by(email="doc@x.com").one().id
            pharm_id = User.query.filter_by(email="pharm@x.com").one().id
        adm.post(f"/admin/approve/{doc_id}")
        adm.post(f"/admin/approve/{pharm_id}")

        self.assertIn(b"CarePlus", login(doc, "doc@x.com").data)
        self.assertIn(b"Apollo Desk", login(pharm, "pharm@x.com").data)

        # 4. Safety Engine: Penicillin allergy blocks Amoxicillin without override
        r_blocked = doc.post("/doctor/new", data={
            "patient_email": "ravi@x.com",
            "diagnosis": "Tonsillitis",
            "medicine": ["Amoxicillin 500mg"],
            "dosage": ["500mg"],
            "frequency": ["TDS"],
            "duration": ["5 days"],
        }, follow_redirects=True)
        self.assertIn(b"Allergy conflict", r_blocked.data)
        self.assertIn(b"override justification", r_blocked.data)

        # 5. Safety Engine: Ciprofloxacin contraindicated for age 10
        r_age = doc.post("/api/safety-check", json={
            "patient_email": "ravi@x.com",
            "items": [{"medicine": "Ciprofloxacin 500mg", "dosage": "500mg", "frequency": "BD"}],
        }).get_json()
        self.assertTrue(r_age["requires_override"])
        self.assertTrue(any(a["category"] == "Age Contraindication" for a in r_age["alerts"]))

        # 6. Safety Engine: Warfarin + Aspirin interaction + duplicate Paracetamol
        r_int = doc.post("/api/safety-check", json={
            "patient_email": "sita@x.com",
            "items": [
                {"medicine": "Warfarin 5mg", "dosage": "5mg", "frequency": "OD"},
                {"medicine": "Aspirin 75mg", "dosage": "75mg", "frequency": "OD"},
                {"medicine": "Paracetamol 500mg", "dosage": "500mg", "frequency": "BD"},
                {"medicine": "Paracetamol 650mg (Dolo)", "dosage": "650mg", "frequency": "BD"},
            ],
        }).get_json()
        cats = {a["category"] for a in r_int["alerts"]}
        self.assertIn("Drug Interaction", cats)
        self.assertIn("Duplicate Ingredient", cats)

        # 7. Clean Rx creation (mismatched form list lengths handled safely)
        r_ok = doc.post("/doctor/new", data={
            "patient_email": "ravi@x.com",
            "diagnosis": "Viral fever",
            "vitals": "Temp 101F",
            "notes": "Rest and fluids",
            "follow_up": "2026-12-20",
            "medicine": ["Paracetamol 500mg", "ORS Sachet (Electrolytes)", ""],
            "dosage": ["1 tab", "1 sachet"],
            "frequency": ["BD"],
            "duration": ["3 days", "3 days", ""],
        }, follow_redirects=True)
        self.assertIn(b"PR-", r_ok.data)
        self.assertIn(b"Viral fever", r_ok.data)

        with self.app.app_context():
            rx = Prescription.query.first()
            rx_id = rx.id
            v1_token = rx.qr_token

        # 8. Edit Rx -> creates v2 snapshot and invalidates v1 QR as superseded
        r_edit = doc.post(f"/doctor/rx/{rx_id}/edit", data={
            "diagnosis": "Viral fever with rhinitis",
            "edit_reason": "Added Cetirizine",
            "medicine": ["Paracetamol 500mg", "Cetirizine 10mg"],
            "dosage": ["1 tab", "10mg"],
            "frequency": ["BD", "OD"],
            "duration": ["3 days", "5 days"],
            "timing": ["After food", "Bedtime"],
        }, follow_redirects=True)
        self.assertIn(b"v2", r_edit.data)
        self.assertIn(b"Version History", r_edit.data)

        with self.app.app_context():
            v2_token = db.session.get(Prescription, rx_id).qr_token
        self.assertNotEqual(v1_token, v2_token)

        # Old v1 QR reports superseded; tampered QR reports invalid
        self.assertIn(b"SUPERSEDED VERSION", pharm.get(f"/verify?token={v1_token}").data)
        self.assertIn(b"TAMPERED OR INVALID", pharm.get(f"/verify?token={v2_token[:-4]}ZZZZ").data)
        v2_page = pharm.get(f"/verify?token={v2_token}").data
        self.assertIn(b"AUTHENTIC &amp; ACTIVE", v2_page)
        self.assertIn(b"Open Prescription PDF", v2_page)
        # Signed token opens PDF via /verify/pdf; tampered token is rejected with 403
        anon = self.app.test_client()
        vpdf = anon.get(f"/verify/pdf?token={v2_token}")
        self.assertEqual(vpdf.status_code, 200)
        self.assertEqual(vpdf.data[:4], b"%PDF")
        self.assertEqual(anon.get(f"/verify/pdf?token={v2_token[:-4]}ZZZZ").status_code, 403)

        # 9. Pharmacist dispenses Rx once -> second attempt blocked
        r_disp = pharm.post(f"/pharmacist/dispense/{rx_id}", data={"dispense_notes": "Dispensed batch #42"}, follow_redirects=True)
        self.assertIn(b"ALREADY DISPENSED", r_disp.data)
        r_disp2 = pharm.post(f"/pharmacist/dispense/{rx_id}", follow_redirects=True)
        self.assertIn(b"Blocked:", r_disp2.data)

        # 10. Patient portal, PDF, ICS, Dose Log, and Access Control
        login(pat, "ravi@x.com")
        self.assertIn(b"Viral fever with rhinitis", pat.get("/patient").data)
        pdf_res = pat.get(f"/prescription/{rx_id}/pdf")
        self.assertEqual(pdf_res.status_code, 200)
        self.assertEqual(pdf_res.data[:4], b"%PDF")
        ics_res = pat.get(f"/prescription/{rx_id}/reminder.ics")
        self.assertEqual(ics_res.status_code, 200)
        self.assertIn(b"BEGIN:VCALENDAR", ics_res.data)

        login(pat2, "sita@x.com")
        self.assertEqual(pat2.get(f"/prescription/{rx_id}").status_code, 403)
        self.assertEqual(pat2.get(f"/prescription/{rx_id}/pdf").status_code, 403)
        self.assertEqual(pat.get("/doctor").status_code, 403)
        self.assertEqual(doc.get("/patient").status_code, 403)
        self.assertEqual(pat.get("/admin").status_code, 403)
        self.assertEqual(self.app.test_client().get(f"/prescription/{rx_id}").status_code, 302)

        # 11. XSS Escaping
        doc.post("/doctor/new", data={
            "patient_email": "ravi@x.com",
            "diagnosis": "<script>alert(1)</script>",
            "medicine": ["Paracetamol 500mg"],
        })
        self.assertNotIn(b"<script>alert(1)</script>", pat.get("/patient").data)

        # 12. Audit Chain Verification + Tamper Detection
        with self.app.app_context():
            entries = AuditLog.query.order_by(AuditLog.seq.asc()).all()
            self.assertGreater(len(entries), 5)
            self.assertTrue(verify_audit_chain(entries)["valid"])

            # Simulate attacker mutating audit row #2 directly in DB
            entries[1].details = "TAMPERED_BY_ATTACKER"
            res = verify_audit_chain(entries)
            self.assertFalse(res["valid"])
            self.assertEqual(res["broken_seq"], entries[1].seq)

    def test_voice_parser_and_autocomplete(self):
        c = self.app.test_client()
        reg(c, role="doctor", name="Doc", email="v@x.com", password="password123", registration_no="R1")
        with self.app.app_context():
            u = User.query.filter_by(email="v@x.com").one()
            u.approved = True
            db.session.commit()
        login(c, "v@x.com")

        ac = c.get("/api/medicines?q=amox").get_json()
        self.assertTrue(any("Amoxicillin" in x["name"] for x in ac["results"]))

        parsed = c.post("/api/parse-voice", json={
            "transcript": "Diagnosis Acute Viral Fever. Paracetamol 650mg twice daily for 3 days after food, Pantoprazole 40mg once daily empty stomach for 5 days. Advice hydrate well. Follow up in 4 days."
        }).get_json()
        self.assertEqual(parsed["diagnosis"], "Acute Viral Fever")
        self.assertEqual(parsed["follow_up_days"], 4)
        self.assertEqual(len(parsed["items"]), 2)

    def test_2fa_totp_and_rate_limiter(self):
        c = self.app.test_client()
        reg(c, role="patient", name="TwoFA", email="tfa@x.com", password="password123")
        login(c, "tfa@x.com")

        # Start 2FA setup
        c.post("/account/security", data={"action": "start_2fa"})
        with c.session_transaction() as sess:
            secret = sess["setup_totp_secret"]
        code = totp_code(secret)
        r = c.post("/account/security", data={"action": "confirm_2fa", "code": code})
        self.assertIn(b"Two-Factor Authentication is <strong>ENABLED</strong>", r.data)

        c.post("/logout")
        # Password alone redirects to /login/2fa
        r2 = c.post("/login", data={"email": "tfa@x.com", "password": "password123"})
        self.assertEqual(r2.status_code, 302)
        self.assertIn("/login/2fa", r2.headers["Location"])

        # Wrong 2FA blocked, right 2FA succeeds
        self.assertIn(b"Invalid", c.post("/login/2fa", data={"code": "000000"}).data)
        r3 = c.post("/login/2fa", data={"code": totp_code(secret)}, follow_redirects=True)
        self.assertIn(b"My Prescriptions", r3.data)

        # Rate limiter triggers 429 on 6th attempt
        c2 = self.app.test_client()
        for _ in range(5):
            c2.post("/login", data={"email": "tfa@x.com", "password": "wrongpassword"})
        r_lim = c2.post("/login", data={"email": "tfa@x.com", "password": "wrongpassword"})
        self.assertEqual(r_lim.status_code, 429)

    def test_csrf_enforced(self):
        app = make_app(csrf=True)
        c = app.test_client()
        self.assertEqual(c.get("/").status_code, 200)
        self.assertEqual(c.get("/features").status_code, 200)
        self.assertEqual(c.post("/login", data={"email": "a@b.c", "password": "x"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
