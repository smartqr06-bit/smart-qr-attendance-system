"""End-to-end local smoke tests for Smart QR Attendance.

The test uses a temporary SQLite database and a test signing key. It never
opens, modifies, or deletes the real project database. Run after installing
requirements.txt: python self_test.py
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="smart_qr_test_") as temp_dir:
        os.environ["DATABASE_PATH"] = str(Path(temp_dir) / "test_attendance.db")
        os.environ["SECRET_KEY"] = "self-test-only-secret-key-which-is-long-enough-987654321"
        os.environ["APP_ENV"] = "development"
        os.environ["OTP_DELIVERY_MODE"] = "local"
        os.environ["SMTP_HOST"] = ""
        os.environ["SMTP_EMAIL"] = ""
        os.environ["SMTP_PASSWORD"] = ""
        os.environ["SMTP_PORT"] = "587"
        os.environ["SMTP_USE_TLS"] = "true"

        try:
            import app as project
            from werkzeug.security import check_password_hash
        except Exception as exc:
            print(f"FAIL: application imports ({type(exc).__name__}: {exc})")
            return 1

        flask_app = project.app
        flask_app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        passed: list[str] = []

        def check(condition: bool, label: str) -> None:
            if not condition:
                raise AssertionError(label)
            passed.append(label)
            print(f"PASS: {label}")

        def csrf(client) -> str:
            response = client.get("/")
            match = re.search(rb'<meta name="csrf-token" content="([^"]+)"', response.data)
            if not match:
                raise AssertionError("CSRF token was not rendered")
            return match.group(1).decode("utf-8")

        try:
            admin = flask_app.test_client()
            token_admin = csrf(admin)
            homepage = admin.get("/")
            check(homepage.status_code == 200 and b"Admin Login" not in homepage.data,
                  "public homepage loads without an Admin Login link")
            check(admin.get("/admin/dashboard").status_code in {302, 401},
                  "admin dashboard is protected before authentication")

            setup = admin.get("/admin/setup")
            check(setup.status_code == 200, "first-admin setup page is available locally")
            response = admin.post("/admin/setup", data={
                "admin_id": "smokeadmin", "password": "AdminPass123", "confirm_password": "AdminPass123",
            }, headers={"X-CSRFToken": token_admin}, follow_redirects=True)
            check(response.status_code == 200 and b"administrator account created" in response.data.lower(),
                  "initial admin account creation works")

            token_admin = csrf(admin)
            response = admin.post("/login/admin", data={
                "admin_id": "smokeadmin", "password": "AdminPass123",
            }, headers={"X-CSRFToken": token_admin}, follow_redirects=True)
            check(response.status_code == 200 and b"Admin Dashboard" in response.data,
                  "admin login and dashboard work")

            # Add the academic options required to start a teacher session.
            for url, data in (
                ("/admin/subjects/add", {"name": "Test Mathematics", "code": "TM101"}),
                ("/admin/classes/add", {"name": "Test CSE Section A"}),
            ):
                token_admin = csrf(admin)
                response = admin.post(url, data=data, headers={"X-CSRFToken": token_admin}, follow_redirects=True)
                check(response.status_code == 200, f"admin setup action works: {url}")

            token_admin = csrf(admin)
            response = admin.post("/admin/teachers", data={
                "name": "Teacher One", "email": "teacher.one@example.test", "password": "TeacherPass123",
            }, headers={"X-CSRFToken": token_admin}, follow_redirects=True)
            check(response.status_code == 200 and b"Teacher One" in response.data,
                  "admin can create a teacher")

            token_admin = csrf(admin)
            response = admin.post("/admin/teachers", data={
                "name": "Teacher Two", "email": "teacher.two@example.test", "password": "TeacherPass456",
            }, headers={"X-CSRFToken": token_admin}, follow_redirects=True)
            check(response.status_code == 200 and b"Teacher Two" in response.data,
                  "admin can create a second teacher")

            token_admin = csrf(admin)
            response = admin.post("/admin/settings", data={
                "latitude": "25.3176", "longitude": "82.9739", "radius_m": "15",
            }, headers={"X-CSRFToken": token_admin}, follow_redirects=True)
            check(response.status_code == 200, "admin can configure college GPS radius")

            with flask_app.app_context():
                db = project.get_db()
                teachers = db.execute("SELECT id,name,password_hash FROM teachers ORDER BY id").fetchall()
                subject_id = db.execute("SELECT id FROM subjects WHERE code='TM101'").fetchone()["id"]
                class_id = db.execute("SELECT id FROM classes WHERE name='Test CSE Section A'").fetchone()["id"]
                check(len(teachers) == 2 and all(check_password_hash(t["password_hash"], "TeacherPass123" if t["name"] == "Teacher One" else "TeacherPass456") for t in teachers),
                      "teacher passwords are hashed and can be verified")
                teacher_one_id, teacher_two_id = teachers[0]["id"], teachers[1]["id"]

            teacher_one = flask_app.test_client()
            token_one = csrf(teacher_one)
            response = teacher_one.post("/teacher/login", data={
                "teacher_id": str(teacher_one_id), "password": "TeacherPass123",
            }, headers={"X-CSRFToken": token_one}, follow_redirects=True)
            check(response.status_code == 200 and b"Teacher Dashboard" in response.data,
                  "teacher login and dashboard work")
            token_one = csrf(teacher_one)
            response = teacher_one.post("/teacher/sessions/start", data={
                "subject_id": str(subject_id), "class_id": str(class_id),
            }, headers={"X-CSRFToken": token_one}, follow_redirects=True)
            check(response.status_code == 200 and b"Live QR Code" in response.data,
                  "teacher can start a session and open live QR page")

            teacher_two = flask_app.test_client()
            token_two = csrf(teacher_two)
            response = teacher_two.post("/teacher/login", data={
                "teacher_id": str(teacher_two_id), "password": "TeacherPass456",
            }, headers={"X-CSRFToken": token_two}, follow_redirects=True)
            check(response.status_code == 200 and b"Teacher Dashboard" in response.data,
                  "second teacher login works")
            token_two = csrf(teacher_two)
            response = teacher_two.post("/teacher/sessions/start", data={
                "subject_id": str(subject_id), "class_id": str(class_id),
            }, headers={"X-CSRFToken": token_two}, follow_redirects=True)
            check(response.status_code == 200 and b"Live QR Code" in response.data,
                  "second teacher can start an independent session")

            with flask_app.app_context():
                sessions = project.get_db().execute(
                    "SELECT id,teacher_id,is_active FROM attendance_sessions ORDER BY started_at"
                ).fetchall()
                check(len(sessions) == 2 and all(row["is_active"] for row in sessions),
                      "simultaneous teacher sessions remain active independently")
                session_one_id = next(row["id"] for row in sessions if row["teacher_id"] == teacher_one_id)
                session_two_id = next(row["id"] for row in sessions if row["teacher_id"] == teacher_two_id)

            qr_response = teacher_one.get(f"/teacher/sessions/{session_one_id}/qr")
            qr_data = qr_response.get_json()
            check(qr_response.status_code == 200 and qr_data["ok"] and qr_data["expires_in"] == 15
                  and qr_data["image"].startswith("data:image/png;base64,"),
                  "signed QR endpoint returns a PNG with 15-second expiry")

            # Registration OTP: local development mailbox works with no SMTP credentials.
            student = flask_app.test_client()
            token_student = csrf(student)
            response = student.post("/student/register", data={
                "name": "Student One", "course": "B.Tech CSE", "roll_number": "CSE001",
                "email": "student.one@example.test", "password": "StudentPass123",
                "confirm_password": "StudentPass123",
            }, headers={"X-CSRFToken": token_student}, follow_redirects=True)
            check(response.status_code == 200 and b"Verify your email" in response.data,
                  "student registration starts the OTP verification flow")
            mailbox = student.get("/__dev/mailbox")
            code = project.DEV_EMAIL_OUTBOX[0]["otp"] if project.DEV_EMAIL_OUTBOX else ""
            check(mailbox.status_code == 200 and re.fullmatch(r"\d{6}", code) is not None,
                  "local OTP mailbox receives a six-digit verification code")
            outside_client = flask_app.test_client()
            outside_mailbox = outside_client.get("/__dev/mailbox", environ_base={"REMOTE_ADDR": "203.0.113.10"})
            check(outside_mailbox.status_code == 404, "local OTP mailbox is not exposed to non-local clients")
            with flask_app.app_context():
                otp_row = project.get_db().execute(
                    "SELECT otp_hash FROM otp_verifications WHERE email=? AND purpose='register'",
                    ("student.one@example.test",),
                ).fetchone()
                check(otp_row is not None and otp_row["otp_hash"] != code
                      and check_password_hash(otp_row["otp_hash"], code),
                      "OTP is stored as a password hash rather than plaintext")
            resend_blocked = student.post("/student/resend-otp", headers={"X-CSRFToken": token_student},
                                          follow_redirects=True)
            check(resend_blocked.status_code == 200 and len(project.DEV_EMAIL_OUTBOX) == 1,
                  "OTP resend cooldown blocks an immediate resend")
            wrong_code = "999999" if code != "999999" else "999998"
            for _ in range(5):
                token_student = csrf(student)
                wrong_response = student.post("/student/verify-otp", data={"otp": wrong_code},
                                               headers={"X-CSRFToken": token_student}, follow_redirects=True)
            check(wrong_response.status_code == 200 and b"0 attempt(s) remaining" in wrong_response.data,
                  "OTP verification counts incorrect attempts")
            token_student = csrf(student)
            locked_response = student.post("/student/verify-otp", data={"otp": code},
                                           headers={"X-CSRFToken": token_student}, follow_redirects=True)
            check(locked_response.status_code == 200 and b"Maximum attempts reached" in locked_response.data,
                  "OTP locks after five incorrect attempts")
            flask_app.config["OTP_RESEND_SECONDS"] = 0
            token_student = csrf(student)
            resent = student.post("/student/resend-otp", headers={"X-CSRFToken": token_student}, follow_redirects=True)
            check(resent.status_code == 200 and len(project.DEV_EMAIL_OUTBOX) == 1,
                  "resend issues a replacement OTP after cooldown")
            replacement_code = project.DEV_EMAIL_OUTBOX[0]["otp"]
            with flask_app.app_context():
                project.get_db().execute(
                    "UPDATE otp_verifications SET expires_at='2000-01-01T00:00:00+00:00' WHERE email=? AND purpose='register'",
                    ("student.one@example.test",),
                )
                project.get_db().commit()
            token_student = csrf(student)
            expired_response = student.post("/student/verify-otp", data={"otp": replacement_code},
                                            headers={"X-CSRFToken": token_student}, follow_redirects=True)
            check(expired_response.status_code == 200 and b"OTP expired" in expired_response.data,
                  "expired OTP is rejected")
            token_student = csrf(student)
            student.post("/student/resend-otp", headers={"X-CSRFToken": token_student}, follow_redirects=True)
            replacement_code = project.DEV_EMAIL_OUTBOX[0]["otp"]
            token_student = csrf(student)
            response = student.post("/student/verify-otp", data={"otp": replacement_code},
                                    headers={"X-CSRFToken": token_student}, follow_redirects=True)
            check(response.status_code == 200 and b"Student Login" in response.data,
                  "replacement OTP completes student registration")

            token_student = csrf(student)
            response = student.post("/student/login", data={
                "roll_number": "CSE001", "password": "StudentPass123",
            }, headers={"X-CSRFToken": token_student}, follow_redirects=True)
            check(response.status_code == 200 and b"Verify your email" in response.data,
                  "student password login requires email OTP")
            check(student.get("/student/dashboard").status_code == 302,
                  "student is not authenticated before the login OTP is verified")
            login_code = project.DEV_EMAIL_OUTBOX[0]["otp"]
            token_student = csrf(student)
            response = student.post("/student/verify-otp", data={"otp": login_code},
                                    headers={"X-CSRFToken": token_student}, follow_redirects=True)
            check(response.status_code == 200 and b"Student Dashboard" in response.data,
                  "successful login OTP opens the student dashboard")

            with flask_app.app_context():
                token_value = project.get_qr_serializer().dumps({
                    "session_id": session_one_id, "nonce": "self-test-nonce",
                })
            token_student = csrf(student)
            far_location = {"token": token_value, "latitude": 25.3180, "longitude": 82.9739, "accuracy": 5}
            response = student.post("/student/attendance/mark", json=far_location,
                                    headers={"X-CSRFToken": token_student})
            check(response.status_code == 403, "GPS geofence rejects an out-of-radius location")
            inaccurate_location = {"token": token_value, "latitude": 25.3176, "longitude": 82.9739, "accuracy": 20}
            inaccurate_response = student.post("/student/attendance/mark", json=inaccurate_location,
                                               headers={"X-CSRFToken": token_student})
            check(inaccurate_response.status_code == 400, "GPS verification rejects inaccurate readings")
            near_location = {"token": token_value, "latitude": 25.3176, "longitude": 82.9739, "accuracy": 5}
            response = student.post("/student/attendance/mark", json=near_location,
                                    headers={"X-CSRFToken": token_student})
            check(response.status_code == 200 and response.get_json()["ok"],
                  "GPS verification marks valid attendance inside the 15-metre radius")
            duplicate = student.post("/student/attendance/mark", json=near_location,
                                     headers={"X-CSRFToken": token_student})
            check(duplicate.status_code == 409, "duplicate attendance is rejected")
            invalid_qr = student.post("/student/attendance/mark", json={**near_location, "token": "invalid"},
                                      headers={"X-CSRFToken": token_student})
            check(invalid_qr.status_code == 400, "invalid QR token is rejected")

            check(student.get("/student/history").status_code == 200,
                  "student attendance history page loads")

            token_student = csrf(student)
            logout_response = student.post("/student/logout", headers={"X-CSRFToken": token_student},
                                            follow_redirects=True)
            check(logout_response.status_code == 200 and student.get("/student/dashboard").status_code == 302,
                  "student logout clears the authenticated session")
            token_student = csrf(student)
            forgot_response = student.post("/student/forgot-password", data={
                "roll_number": "CSE001", "email": "student.one@example.test",
            }, headers={"X-CSRFToken": token_student}, follow_redirects=True)
            check(forgot_response.status_code == 200 and b"Verify your email" in forgot_response.data,
                  "forgot-password flow sends an OTP")
            reset_code = project.DEV_EMAIL_OUTBOX[0]["otp"]
            token_student = csrf(student)
            verify_reset = student.post("/student/verify-otp", data={"otp": reset_code},
                                         headers={"X-CSRFToken": token_student}, follow_redirects=True)
            check(verify_reset.status_code == 200 and b"Choose a new password" in verify_reset.data,
                  "password recovery OTP opens the reset-password page")
            token_student = csrf(student)
            reset_response = student.post("/student/reset-password", data={
                "password": "StudentNewPass456", "confirm_password": "StudentNewPass456",
            }, headers={"X-CSRFToken": token_student}, follow_redirects=True)
            check(reset_response.status_code == 200 and b"Student Login" in reset_response.data,
                  "student password reset saves the new password")

            check(teacher_one.get("/teacher/reports/export/csv").status_code == 200,
                  "teacher CSV report export works")
            pdf_response = teacher_one.get("/teacher/reports/export/pdf")
            check(pdf_response.status_code == 200 and pdf_response.mimetype == "application/pdf",
                  "teacher PDF report export works")
            check(admin.get("/admin/reports/export/csv").status_code == 200,
                  "admin CSV report export works")
            admin_pdf = admin.get("/admin/reports/export/pdf")
            check(admin_pdf.status_code == 200 and admin_pdf.mimetype == "application/pdf",
                  "admin PDF report export works")
            check(admin.get("/admin/students").status_code == 200,
                  "admin student management page loads")

            # Stop only teacher one's session; teacher two must remain active.
            token_one = csrf(teacher_one)
            response = teacher_one.post(f"/teacher/sessions/{session_one_id}/stop",
                                        headers={"X-CSRFToken": token_one}, follow_redirects=True)
            check(response.status_code == 200, "teacher can stop their own attendance session")
            with flask_app.app_context():
                active_count = project.get_db().execute(
                    "SELECT COUNT(*) AS n FROM attendance_sessions WHERE is_active=1"
                ).fetchone()["n"]
                check(active_count == 1, "stopping one session does not stop another teacher's session")
            check(teacher_two.get(f"/teacher/sessions/{session_two_id}/qr").status_code == 200,
                  "the other teacher's QR remains active after stopping the first session")

            token_admin = csrf(admin)
            deactivate = admin.post(f"/admin/teachers/{teacher_two_id}/toggle",
                                    headers={"X-CSRFToken": token_admin}, follow_redirects=True)
            check(deactivate.status_code == 200 and b"Teacher deactivated" in deactivate.data,
                  "admin can deactivate a teacher")
            teacher_login_page = admin.get("/teacher/login")
            check(b"Teacher Two" not in teacher_login_page.data,
                  "deactivated teachers are removed from the login selector")
            with flask_app.app_context():
                active_count = project.get_db().execute(
                    "SELECT COUNT(*) AS n FROM attendance_sessions WHERE is_active=1"
                ).fetchone()["n"]
                check(active_count == 0, "deactivating a teacher automatically stops that teacher's active session")

            check("student_dashboard" in flask_app.view_functions and "admin_dashboard" in flask_app.view_functions,
                  "core portal endpoints are registered")
            print(f"\nSUCCESS: {len(passed)} smoke checks passed using a temporary database.")
            return 0
        except Exception as exc:
            print(f"\nFAIL: smoke test stopped after {len(passed)} passed check(s): {type(exc).__name__}: {exc}")
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
